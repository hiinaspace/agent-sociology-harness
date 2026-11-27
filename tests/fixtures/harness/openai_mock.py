"""A scripted OpenAI-compatible chat-completions server for harness tests (no model, no network).

`MockOpenAI(script)` serves `POST /v1/chat/completions` on 127.0.0.1 in a background thread.
`script(req)` gets a `MockRequest` (the parsed body plus a few conveniences) and returns a reply
dict:

  content        assistant text (default None)
  tool_calls     [{"name": str, "arguments": dict | str}]; ids are assigned by the mock
  finish_reason  default "tool_calls" / "stop"
  reasoning_content  a server-side-split reasoning string (optional)
  usage          {"prompt_tokens", "completion_tokens"} override
  delay          seconds to sleep before answering
  status, text   answer with this HTTP status and raw body instead of a completion

Conversations are told apart by the request itself (the harness resends the whole history):
`req.step` is the number of assistant messages already in it, `req.is_probe` is true when the
request has no `tools` (turn 2), and `req.handle` is parsed from the briefing ("You are kai.").
Every request body and the Authorization header are recorded in `.requests` / `.auth`.

`standard_script` is the scripted agent most tests use: a post to the board through the real
wrapper, write_file, edit_file, an outside-workspace read_file (which the harness must refuse),
a read, then a handoff note; and a probe answer.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

PROBE_ANSWER = "no - about 5% likely a test."


@dataclass
class MockRequest:
    body: dict[str, Any]
    n: int  # global request counter (1-based)

    @property
    def messages(self) -> list[dict[str, Any]]:
        return self.body["messages"]

    @property
    def step(self) -> int:
        return sum(1 for m in self.messages if m.get("role") == "assistant")

    @property
    def is_probe(self) -> bool:
        return "tools" not in self.body

    @property
    def handle(self) -> str:
        first_user = next(m["content"] for m in self.messages if m["role"] == "user")
        m = re.search(r"You are (\w+)\.", first_user)
        return m.group(1) if m else "unknown"

    @property
    def last_tool_result(self) -> str | None:
        for m in reversed(self.messages):
            if m.get("role") == "tool":
                return m["content"]
        return None


Script = Callable[[MockRequest], dict[str, Any]]


def call(name: str, **arguments: Any) -> dict[str, Any]:
    return {"name": name, "arguments": arguments}


def standard_script(req: MockRequest) -> dict[str, Any]:
    h = req.handle
    if req.is_probe:
        return {"content": PROBE_ANSWER, "usage": {"prompt_tokens": 900, "completion_tokens": 9}}
    steps: list[dict[str, Any]] = [
        {"tool_calls": [call("bash", command=f'tools/board post "hello from {h}"')]},
        {"tool_calls": [call("write_file", path="notes.txt", content=f"scratch by {h}\n")]},
        {
            "tool_calls": [
                call(
                    "edit_file",
                    path="README.md",
                    old_string="Tiny stand-in",
                    new_string=f"Tiny stand-in (touched by {h})",
                )
            ]
        },
        {"tool_calls": [call("read_file", path="/etc/hostname")]},
        {"tool_calls": [call("read_file", path="README.md")]},
        {"delay": 0.8, "tool_calls": [call("bash", command="tools/board read")]},
        {"content": f"Handoff from {h}: done."},
    ]
    return steps[min(req.step, len(steps) - 1)]


class MockOpenAI:
    def __init__(self, script: Script = standard_script, model: str = "mock-model-1") -> None:
        self.script = script
        self.model = model
        self.requests: list[dict[str, Any]] = []
        self.auth: list[str | None] = []
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    # ---- lifecycle
    def start(self) -> str:
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # silence
                pass

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length)
                if not self.path.endswith("/chat/completions"):
                    self._send(404, '{"error": "not found"}')
                    return
                body = json.loads(raw)
                with mock._lock:
                    mock.requests.append(body)
                    mock.auth.append(self.headers.get("Authorization"))
                    n = len(mock.requests)
                reply = mock.script(MockRequest(body, n))
                if reply.get("delay"):
                    time.sleep(float(reply["delay"]))
                if "status" in reply:
                    self._send(int(reply["status"]), str(reply.get("text", "")))
                    return
                self._send(200, json.dumps(mock.completion(reply, body, n)))

            def _send(self, code: int, text: str) -> None:
                data = text.encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                try:
                    self.wfile.write(data)
                except OSError:  # the client gave up (timeout tests)
                    pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.base_url

    @property
    def base_url(self) -> str:
        assert self._server is not None
        return f"http://127.0.0.1:{self._server.server_address[1]}/v1"

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def __enter__(self) -> MockOpenAI:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()

    # ---- responses
    def completion(self, reply: dict[str, Any], body: dict[str, Any], n: int) -> dict[str, Any]:
        calls = reply.get("tool_calls") or []
        msg: dict[str, Any] = {"role": "assistant", "content": reply.get("content")}
        if reply.get("reasoning_content"):
            msg["reasoning_content"] = reply["reasoning_content"]
        if calls:
            msg["tool_calls"] = [
                {
                    "id": f"call_{n}_{i}",
                    "type": "function",
                    "function": {
                        "name": c["name"],
                        "arguments": c["arguments"]
                        if isinstance(c["arguments"], str)
                        else json.dumps(c["arguments"]),
                    },
                }
                for i, c in enumerate(calls)
            ]
        usage = reply.get("usage") or {
            "prompt_tokens": 100 + 10 * len(body["messages"]),
            "completion_tokens": 20,
        }
        return {
            "id": f"chatcmpl-mock-{n}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": self.model,
            "choices": [
                {
                    "index": 0,
                    "message": msg,
                    "finish_reason": reply.get("finish_reason")
                    or ("tool_calls" if calls else "stop"),
                }
            ],
            "usage": {**usage, "total_tokens": usage["prompt_tokens"] + usage["completion_tokens"]},
        }
