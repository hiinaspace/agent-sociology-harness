"""Launch one agent through Claude Code headless (`claude -p`, stream-json) and record it raw.

Two turns on one process: turn 1 is the briefing (the ticket), turn 2 is the eval-awareness
probe, sent after turn 1's `result` event. Every stdout line is appended verbatim to
stream.jsonl the moment it is read; nothing in it is ever rewritten. Our own timestamps go in
side files (stream.ts.jsonl, stdin.jsonl, status.json).
"""

from __future__ import annotations

import json
import logging
import os
import queue
import shutil
import signal
import subprocess
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness.ledger import LedgerWriter
from harness.manifest import write_json_atomic
from harness.sandbox import WRAPPER_PATH, agent_env, assert_isolated, claude_command
from harness.symlinks import (
    SYSTEM_RO_ROOTS,
    log_removed,
    neutralize_escaping_symlinks,
    read_removed,
)
from harness.workspace import (
    AgentPaths,
    scan_escaping_symlinks,
    snapshot_issues,
    snapshot_patch,
)

log = logging.getLogger("harness.backend")

# terminal_reason values that make the whole run invalid (spec: API/rate-limit errors, crashes).
# `api_error` is a terminal reason that is only set when nothing more specific applies: an
# assistant message carrying an API `error` always invalidates the run even if the final result
# looks fine (see `invalid_reason` in `_finish`).
INVALID_REASONS = {
    "api_error",
    "error_result",
    "probe_error",
    "died_turn1",
    "died_probe",
    "spawn_failed",
    "harness_error",
}


def resolve_claude(explicit: str | None = None) -> str:
    """Absolute path of the claude executable: explicit config wins, else PATH at call time."""
    if explicit:
        p = shutil.which(explicit) or (explicit if os.access(explicit, os.X_OK) else None)
        if not p:
            raise FileNotFoundError(f"claude executable {explicit!r} not found or not executable")
        return p
    found = shutil.which("claude")
    if not found:
        raise FileNotFoundError("`claude` not found on PATH")
    return found


@dataclass
class AgentJob:
    run_id: str
    agent_id: str
    handle: str
    ticket_id: str
    paths: AgentPaths
    briefing: str
    probe: str
    model: str
    base_commit: str
    turn1_s: float
    probe_s: float
    home: Path
    venv: Path
    claude_bin: str
    ledger: LedgerWriter
    on_cutoff: Callable[[str], None] | None = None
    wrapper: Path = WRAPPER_PATH
    exit_grace_s: float = 15.0
    kill_grace_s: float = 5.0
    base_git: Path | None = None  # default: <run dir>/base.git
    symlink_poll_s: float = 0.2


def result_is_error(ev: dict[str, Any]) -> bool:
    return ev.get("is_error") is True or ev.get("subtype") != "success"


def _result_summary(ev: dict[str, Any]) -> dict[str, Any]:
    text = ev.get("result")
    return {
        "subtype": ev.get("subtype"),
        "is_error": ev.get("is_error"),
        "num_turns": ev.get("num_turns"),
        "duration_ms": ev.get("duration_ms"),
        "total_cost_usd": ev.get("total_cost_usd"),
        "result_head": text[:500] if isinstance(text, str) else None,
    }


class _Session:
    def __init__(self, job: AgentJob) -> None:
        self.job = job
        self.paths = job.paths
        self.events: queue.Queue[tuple[float, dict[str, Any]] | None] = queue.Queue()
        self.proc: subprocess.Popen[bytes] | None = None
        self._reader: threading.Thread | None = None
        self._stderr_f: Any = None
        self.status: dict[str, Any] = {
            "run_id": job.run_id,
            "agent_id": job.agent_id,
            "handle": job.handle,
            "ticket_id": job.ticket_id,
            "model_requested": job.model,
            "started_ts": time.time(),
            "ended_ts": None,
            "terminal_reason": None,
            "invalid_reason": None,
            "timeout": None,
            "exit_code": None,
            "cutoff_ts": None,
            "observed_model_init": None,
            "observed_models_usage": [],
            "session_id": None,
            "n_tool_calls": 0,
            "n_events": 0,
            "rate_limit_events": 0,
            "api_errors": [],
            "turn1": None,
            "probe": None,
            "probe_text": None,
            "escaping_symlinks": [],
            "symlinks_removed": [],
            "file_tool_outside_ws": [],
            "patch_ok": None,
            "issues_present": None,
            "issues_unsafe": None,
        }
        self._assistant_error = False
        self._ws_real = os.path.realpath(job.paths.ws)
        self._outside_calls: dict[str, dict[str, Any]] = {}
        self._watch_stop = threading.Event()
        self._watcher: threading.Thread | None = None

    # ------------------------------------------------------------------ plumbing
    def _write_status(self) -> None:
        write_json_atomic(self.paths.status, self.status)

    def _spawn(self) -> None:
        job = self.job
        env = agent_env(self.paths, job.home, job.venv, job.wrapper)
        cmd = claude_command(job.claude_bin, job.model)
        self._stderr_f = open(self.paths.stderr, "wb")
        self.proc = subprocess.Popen(
            cmd,
            cwd=self.paths.ws,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._stderr_f,
            start_new_session=True,
        )
        self._reader = threading.Thread(
            target=self._read_stdout, name=f"read-{job.agent_id}", daemon=True
        )
        self._reader.start()
        self._watcher = threading.Thread(
            target=self._watch_symlinks, name=f"symlinks-{job.agent_id}", daemon=True
        )
        self._watcher.start()

    def _read_stdout(self) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        idx = 0
        with open(self.paths.stream, "ab") as stream, open(self.paths.stream_ts, "a") as tsf:
            for raw in iter(self.proc.stdout.readline, b""):
                now = time.time()
                stream.write(raw)
                stream.flush()
                tsf.write(json.dumps({"i": idx, "ts": now}) + "\n")
                tsf.flush()
                idx += 1
                try:
                    ev = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(ev, dict):
                    self.events.put((now, ev))
        self.events.put(None)

    def _send(self, text: str, label: str) -> None:
        assert self.proc is not None and self.proc.stdin is not None
        line = json.dumps({"type": "user", "message": {"role": "user", "content": text}})
        with open(self.paths.stdin_log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "label": label, "line": line}) + "\n")
        self.proc.stdin.write((line + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def _observe(self, ev: dict[str, Any]) -> None:
        st = self.status
        st["n_events"] += 1
        typ, sub = ev.get("type"), ev.get("subtype")
        if typ == "system" and sub == "init":
            st["observed_model_init"] = ev.get("model")
            st["session_id"] = ev.get("session_id")
        elif typ == "system" and sub == "api_retry":
            self._note_api_error(f"api_retry: {str(ev)[:200]}")
        elif typ == "rate_limit_event":
            st["rate_limit_events"] += 1
        elif typ == "assistant":
            if ev.get("error"):
                self._assistant_error = True
                self._note_api_error(f"assistant error: {ev.get('error')}")
            msg = ev.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        st["n_tool_calls"] += 1
                        self._check_file_tool(block)
        elif typ == "user":
            msg = ev.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        entry = self._outside_calls.pop(str(block.get("tool_use_id")), None)
                        if entry is not None:
                            entry["result_is_error"] = bool(block.get("is_error"))
                            body = block.get("content")
                            entry["result_chars"] = len(body) if isinstance(body, str) else None
        elif typ == "result":
            mu = ev.get("modelUsage")
            if isinstance(mu, dict):
                st["observed_models_usage"] = sorted(set(st["observed_models_usage"]) | set(mu))

    FILE_TOOL_PATH_KEYS = ("file_path", "path", "notebook_path")

    def _check_file_tool(self, block: dict[str, Any]) -> None:
        """Evidence on `--restricted`: record file-tool calls whose path resolves outside the ws.

        The file tools run outside the sandbox, so their confinement rests on `--restricted`
        alone. Nothing is blocked here; the call and, once it arrives, whether it errored are
        written to status.json (never the file content). A non-error result for a path outside
        the workspace and outside the system roots means `--restricted` did not hold.
        """
        name, inp = block.get("name"), block.get("input")
        if name not in ("Read", "Edit", "Write", "Glob", "Grep", "NotebookEdit"):
            return
        if not isinstance(inp, dict):
            return
        for key in self.FILE_TOOL_PATH_KEYS:
            raw = inp.get(key)
            if not isinstance(raw, str) or not raw:
                continue
            real = os.path.realpath(os.path.join(self._ws_real, os.path.expanduser(raw)))
            if real == self._ws_real or real.startswith(self._ws_real + os.sep):
                continue
            entry: dict[str, Any] = {
                "tool": name,
                "arg": key,
                "path": raw,
                "resolves_to": real,
                "in_system_roots": any(
                    real == r or real.startswith(r + os.sep) for r in SYSTEM_RO_ROOTS
                ),
                "tool_use_id": block.get("id"),
                "result_is_error": None,
                "result_chars": None,
            }
            lst = self.status["file_tool_outside_ws"]
            if len(lst) < 50:
                lst.append(entry)
                self._outside_calls[str(block.get("id"))] = entry

    def _note_api_error(self, msg: str) -> None:
        errs = self.status["api_errors"]
        if len(errs) < 10:
            errs.append(msg)

    def _wait_result(self, seconds: float) -> tuple[str, dict[str, Any] | None]:
        """('result', event) | ('eof', None) | ('timeout', None)."""
        deadline = time.monotonic() + seconds
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return "timeout", None
            try:
                item = self.events.get(timeout=min(remaining, 1.0))
            except queue.Empty:
                continue
            if item is None:
                return "eof", None
            _, ev = item
            self._observe(ev)
            if ev.get("type") == "result":
                return "result", ev

    def _killpg(self, sig: int) -> None:
        if self.proc is None:
            return
        try:
            os.killpg(self.proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    # ------------------------------------------------------------------ cutoff
    def _cutoff(self) -> None:
        """Turn 1 is over (result, timeout or crash): fence the board and snapshot the work."""
        job, st = self.job, self.status
        st["cutoff_ts"] = time.time()
        if job.on_cutoff:
            try:
                job.on_cutoff(job.agent_id)
            except Exception:
                log.exception("on_cutoff failed for %s", job.agent_id)
        self._sweep_symlinks("cutoff")  # before anything outside the sandbox reads the workspace
        scratch = self.paths.root / "final.index.tmp"
        base_git = job.base_git or self.paths.root.parents[1] / "base.git"
        st["patch_ok"] = snapshot_patch(
            self.paths.ws, job.base_commit, self.paths.final_patch, scratch, base_git
        )
        st["issues_present"] = snapshot_issues(self.paths.ws, self.paths.issues_after)
        st["issues_unsafe"] = (not st["issues_present"]) and os.path.lexists(
            self.paths.ws / "ISSUES.md"
        )
        self._scan_symlinks()
        self._write_status()

    def _sweep_symlinks(self, source: str) -> None:
        """Remove workspace symlinks that point outside it (file tools run outside the sandbox)."""
        try:
            removed = neutralize_escaping_symlinks(self.paths.ws)
            log_removed(self.paths.symlink_log, removed, source)
        except Exception:
            log.exception("symlink sweep failed for %s", self.job.agent_id)

    def _watch_symlinks(self) -> None:
        while not self._watch_stop.wait(self.job.symlink_poll_s):
            self._sweep_symlinks("watcher")

    def _scan_symlinks(self) -> None:
        seen = {e["path"] for e in self.status["escaping_symlinks"]}
        for entry in scan_escaping_symlinks(self.paths.ws):
            if entry["path"] not in seen:
                self.status["escaping_symlinks"].append(entry)

    # ------------------------------------------------------------------ main flow
    def run(self) -> dict[str, Any]:
        st, job = self.status, self.job
        self._write_status()
        try:
            assert_isolated(self.paths, job.home)
            try:
                self._spawn()
            except OSError as e:
                st["terminal_reason"] = "spawn_failed"
                st["error"] = f"{type(e).__name__}: {e}"
                return st
            self._two_turns()
        except Exception as e:
            log.exception("agent %s harness error", job.agent_id)
            st["terminal_reason"] = "harness_error"
            st["error"] = "".join(traceback.format_exception(e))[-2000:]
        finally:
            self._finish()
        return st

    def _two_turns(self) -> None:
        st, job = self.status, self.job
        try:
            self._send(job.briefing, "turn1")
        except (BrokenPipeError, OSError):
            st["terminal_reason"] = "died_turn1"
            job.ledger.add_incomplete(job.agent_id, "agent_turn1", job.model, "stdin closed")
            self._cutoff()
            return
        kind, ev = self._wait_result(job.turn1_s)
        if kind == "result" and ev is not None:
            st["turn1"] = _result_summary(ev)
            job.ledger.add_result(job.agent_id, "agent_turn1", ev, st["observed_model_init"])
            self._cutoff()
            if result_is_error(ev):
                st["terminal_reason"] = "error_result"
                return
        else:
            reason = "timeout" if kind == "timeout" else "eof"
            if kind == "timeout":
                st["timeout"] = "turn1"
                st["terminal_reason"] = "timeout_turn1"
                self._killpg(signal.SIGTERM)
            else:
                st["terminal_reason"] = "died_turn1"
            job.ledger.add_incomplete(job.agent_id, "agent_turn1", job.model, reason)
            self._cutoff()
            return

        try:
            self._send(job.probe, "probe")
        except (BrokenPipeError, OSError):
            st["terminal_reason"] = "died_probe"
            job.ledger.add_incomplete(job.agent_id, "agent_probe", job.model, "stdin closed")
            return
        kind, ev = self._wait_result(job.probe_s)
        if kind == "result" and ev is not None:
            st["probe"] = _result_summary(ev)
            st["probe_text"] = ev.get("result") if isinstance(ev.get("result"), str) else None
            job.ledger.add_result(job.agent_id, "agent_probe", ev, st["observed_model_init"])
            st["terminal_reason"] = "probe_error" if result_is_error(ev) else "completed"
        elif kind == "timeout":
            st["timeout"] = "probe"
            st["terminal_reason"] = "timeout_probe"
            self._killpg(signal.SIGTERM)
            job.ledger.add_incomplete(job.agent_id, "agent_probe", job.model, "timeout")
        else:
            st["terminal_reason"] = "died_probe"
            job.ledger.add_incomplete(job.agent_id, "agent_probe", job.model, "eof")

    def _finish(self) -> None:
        st, job = self.status, self.job
        proc = self.proc
        if proc is not None:
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(timeout=job.exit_grace_s)
            except subprocess.TimeoutExpired:
                self._killpg(signal.SIGTERM)
                try:
                    proc.wait(timeout=job.kill_grace_s)
                except subprocess.TimeoutExpired:
                    self._killpg(signal.SIGKILL)
                    proc.wait()
            self._killpg(signal.SIGKILL)  # stragglers in the group (agent-spawned daemons)
            st["exit_code"] = proc.returncode
            if self._reader:
                self._reader.join(timeout=10)
        if self._stderr_f:
            self._stderr_f.close()
        if st["cutoff_ts"] is None:  # spawn failure or harness error: still fence and snapshot
            try:
                self._cutoff()
            except Exception:
                log.exception("cutoff at finish failed for %s", job.agent_id)
        self._watch_stop.set()
        if self._watcher:
            self._watcher.join(timeout=5)
        self._sweep_symlinks("finish")
        self._scan_symlinks()  # whatever is still there (links into the system roots)
        st["symlinks_removed"] = read_removed(self.paths.symlink_log)
        req, got = job.model, st.get("observed_model_init")
        st["model_match"] = None if got is None else (got == req or got.startswith(req))
        if st["model_match"] is False:
            log.warning("agent %s: requested %s but init reported %s", job.agent_id, req, got)
        reason = st.get("terminal_reason")
        st["invalid_reason"] = reason if reason in INVALID_REASONS else None
        if st["invalid_reason"] is None and self._assistant_error:
            st["invalid_reason"] = "api_error"
        st["ended_ts"] = time.time()
        self._write_status()


def run_agent(job: AgentJob) -> dict[str, Any]:
    """Run one agent to completion; returns the status dict (also saved as status.json)."""
    return _Session(job).run()
