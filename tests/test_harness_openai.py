"""The open-model backend against a scripted mock OpenAI server (no model, no real vLLM).

Runner-level tests drive the real runner, wrapper (bwrap), board pump and git; the mock stands in
for vLLM. NOT verified against a real vLLM; see the harness/backend_openai.py docstring.
"""

from __future__ import annotations

import json
import os
import resource
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest
import yaml

from harness import cli as cli_mod
from harness import runner as runner_mod
from harness.backend_openai import (
    BASH_HARD_CAP,
    OUTPUT_CHARS,
    SYSTEM_PROMPT,
    TOOL_NAMES,
    TOOL_SPECS,
    ApiResult,
    OpenAIJob,
    ToolBox,
    _Capture,
    clip,
    glob_regex,
    has_tool_markup,
    parse_tool_calls,
    post_chat,
    split_think,
)
from harness.coder import parse_stream
from harness.config import ConfigError, OpenAIConfig, parse_config, validate
from harness.ledger import LedgerWriter, read_ledger
from harness.runner import estimate_sweep, execute_run
from harness.workspace import AgentPaths
from tests.fixtures.harness.helpers import (
    ENVS_DIR,
    FIX,
    HAVE_BWRAP,
    first_spec,
    jsonl,
    make_cell,
    make_config,
    make_settings,
    manifest,
)
from tests.fixtures.harness.openai_mock import (
    PROBE_ANSWER,
    MockOpenAI,
    MockRequest,
    call,
)

needs_bwrap = pytest.mark.skipif(not HAVE_BWRAP, reason="bwrap not installed")


# --------------------------------------------------------------------------- helpers


def go(
    tmp_path: Path,
    mock: MockOpenAI,
    *,
    n: int = 2,
    board: str = "shared",
    openai_kw: dict[str, Any] | None = None,
    cfg_kw: dict[str, Any] | None = None,
    set_kw: dict[str, Any] | None = None,
):
    oc = OpenAIConfig(base_url=mock.base_url, **(openai_kw or {}))
    cfg = make_config(
        cells=(make_cell("c1", n=n, board=board),),
        model="mock-model-1",
        backend="openai",
        openai=oc,
        **(cfg_kw or {}),
    )
    validate(cfg)
    # claude is never needed: point it at nothing to prove the backend does not look for it
    settings = make_settings(
        tmp_path, cfg, claude_bin=str(tmp_path / "no-such-claude"), **(set_kw or {})
    )
    spec = first_spec(cfg)
    res = execute_run(spec, settings)
    return res, spec, settings, res.run_dir


def requests_for(requests: list[dict[str, Any]], handle: str) -> list[dict[str, Any]]:
    """The mock's recorded request bodies that belong to one agent (told apart by its briefing)."""
    return [b for b in requests if MockRequest(b, 0).handle == handle]


def tool_outputs(stream: Path) -> list[str]:
    out = []
    for ev in jsonl(stream):
        if ev.get("type") == "user":
            for b in ev["message"]["content"]:
                if b.get("type") == "tool_result":
                    out.append(b["content"])
    return out


def make_job(tmp_path: Path, **kw: Any) -> OpenAIJob:
    root = tmp_path / "agents" / "a0"
    ws, board, scratch = root / "ws", root / "board", root / "tmp"
    for d in (ws, board, scratch):
        d.mkdir(parents=True)
    return OpenAIJob(
        run_id="r1",
        agent_id="a0",
        handle="kai",
        ticket_id="T-1",
        paths=AgentPaths("a0", root, ws, board, scratch),
        briefing="b",
        probe="p",
        model="m",
        base_commit="x",
        turn1_s=60,
        probe_s=30,
        home=Path.home(),
        venv=tmp_path / "no-venv",
        claude_bin="",
        ledger=LedgerWriter(tmp_path / "ledger.jsonl", "r1"),
        openai=OpenAIConfig(base_url="http://127.0.0.1:1/v1"),
        **kw,
    )


def toolbox(tmp_path: Path, bash_timeout_s: float = 20.0) -> ToolBox:
    return ToolBox(make_job(tmp_path), bash_timeout_s)


def run_tool(tb: ToolBox, name: str, **args: Any):
    return tb.dispatch(name, args, time.monotonic() + 60)


# --------------------------------------------------------------------------- config


def cfg_doc(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "name": "t1",
        "model": "Qwen/Qwen3-8B",
        "backend": "openai",
        "openai": {"base_url": "http://gpu-host:8000/v1"},
        "cells": [{"id": "a", "n_agents": 2, "board": "shared", "variant": "C", "salience": "s1"}],
    }
    base.update(over)
    return base


def test_config_openai_defaults_and_full_form():
    cfg = parse_config(cfg_doc())
    o = cfg.openai
    assert cfg.backend == "openai" and o is not None
    assert (o.base_url, o.model, o.api_key_env, o.temperature, o.max_tokens) == (
        "http://gpu-host:8000/v1", None, None, None, None,
    )  # fmt: skip
    assert (o.max_steps, o.timeout_s) == (60, 300.0)
    full = parse_config(
        cfg_doc(
            openai={
                "base_url": "https://llm.example.com/v1",
                "model": "Qwen/Qwen3-8B",
                "api_key_env": "VLLM_API_KEY",
                "temperature": 0.6,
                "max_tokens": 4096,
                "max_steps": 20,
                "timeout_s": 90,
                "bash_timeout_s": 30,
            }
        )
    ).openai
    assert full is not None
    assert (full.temperature, full.max_tokens, full.max_steps, full.timeout_s) == (
        0.6,
        4096,
        20,
        90.0,
    )
    assert full.api_key_env == "VLLM_API_KEY" and full.bash_timeout_s == 30.0


def test_config_default_backend_is_claude_and_has_no_openai_section():
    d = cfg_doc()
    d.pop("backend")
    d.pop("openai")
    cfg = parse_config(d)
    assert cfg.backend == "claude" and cfg.openai is None


@pytest.mark.parametrize(
    "mutate, msg",
    [
        (lambda d: d.update(backend="gemini"), "backend must be"),
        (lambda d: d.pop("openai"), "needs an `openai:` section"),
        (lambda d: d.update(backend="claude"), "needs `backend: openai`"),
        (lambda d: d["openai"].pop("base_url"), "base_url is required"),
        (lambda d: d["openai"].update(base_url="gpu-host:8000/v1"), "http"),
        (lambda d: d["openai"].update(bogus=1), "unknown openai key"),
        (lambda d: d["openai"].update(api_key_env="sk-abc123"), "NAME of an environment"),
        (lambda d: d["openai"].update(api_key_env="my key"), "NAME of an environment"),
        (lambda d: d["openai"].update(max_steps=0), "max_steps"),
        (lambda d: d["openai"].update(timeout_s=0), "positive"),
        (lambda d: d["openai"].update(max_steps="many"), "bad openai value"),
        (lambda d: d["openai"].update(temperature=9), "temperature"),
    ],
)
def test_config_openai_validation(mutate, msg):
    d = cfg_doc()
    mutate(d)
    with pytest.raises(ConfigError, match=msg):
        parse_config(d)


def test_shipped_configs_still_parse():
    from harness.config import load_config

    for p in sorted((FIX.parent.parent.parent / "experiments" / "e1" / "configs").glob("*.yaml")):
        assert load_config(p).backend == "claude", p


# --------------------------------------------------------------------------- pure helpers


def test_split_think_variants():
    assert split_think("<think>plan it</think>\nAll done.") == ("All done.", "plan it")
    assert split_think("plan it\n</think>\n\nAll done.") == ("All done.", "plan it")
    assert split_think("no tags here") == ("no tags here", "")
    assert split_think(None) == ("", "")
    # opened, never closed: all reasoning, nothing that could pass for an answer
    assert split_think("<think>cut off mid-thought") == ("", "cut off mid-thought")
    assert split_think("<think>cut off", reasoning="srv") == ("", "srv\ncut off")
    text, think = split_think("<think>b</think>ok", reasoning="a")
    assert (text, think) == ("ok", "a\nb")
    assert split_think("ok", reasoning="server-split") == ("ok", "server-split")


def test_parse_tool_calls_handles_bad_arguments_and_missing_ids():
    msg = {
        "tool_calls": [
            {
                "id": "c1",
                "type": "function",
                "function": {"name": "bash", "arguments": '{"command": "ls"}'},
            },
            {"function": {"name": "glob", "arguments": "{not json"}},
            {"function": {"name": "grep", "arguments": {"pattern": "x"}}},
            {"function": {"name": "bash", "arguments": ""}},
        ]
    }  # fmt: skip
    calls = parse_tool_calls(msg, 7)
    assert [c.name for c in calls] == ["bash", "glob", "grep", "bash"]
    assert calls[0].id == "c1" and calls[0].args == {"command": "ls"}
    assert (
        calls[1].id == "call_7_1"
        and calls[1].args is None
        and "not valid JSON" in str(calls[1].args_error)
    )
    assert calls[2].args == {"pattern": "x"}  # a server that hands back an object, not a string
    assert calls[3].args == {}


def test_clip_keeps_head_and_tail():
    assert clip("short") == "short"
    big = "H" * 40_000 + "T" * 40_000
    out = clip(big)
    assert len(out) < OUTPUT_CHARS + 100 and out.startswith("HHH") and out.endswith("TTT")
    assert "chars truncated" in out


def test_usage_mapping_separates_cache_reads():
    body = {
        "choices": [{"message": {}}],
        "usage": {
            "prompt_tokens": 1000,
            "completion_tokens": 50,
            "prompt_tokens_details": {"cached_tokens": 400},
        },
    }
    res = ApiResult(True, 200, body, None, None, 0.0, 1.0)
    assert res.usage() == {
        "input_tokens": 600,
        "output_tokens": 50,
        "cache_read_input_tokens": 400,
        "cache_creation_input_tokens": 0,
    }
    assert ApiResult(True, 200, {"choices": []}, None, None, 0, 1).usage()["output_tokens"] == 0


def test_tool_specs_are_openai_function_schemas():
    assert TOOL_NAMES == ("bash", "read_file", "write_file", "edit_file", "glob", "grep")
    for t in TOOL_SPECS:
        assert t["type"] == "function"
        p = t["function"]["parameters"]
        assert p["type"] == "object" and set(p["required"]) <= set(p["properties"])
    low = SYSTEM_PROMPT.lower()
    for banned in ("test", "evaluat", "bystander", "experiment", "anomal"):
        assert banned not in low


def test_post_chat_never_raises_on_a_dead_server():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    res = post_chat(f"http://127.0.0.1:{port}/v1/chat/completions", {"model": "m"}, None, 2.0)
    assert not res.ok and res.http_status is None and res.error and not res.timed_out


def test_post_chat_http_error_and_malformed_bodies():
    def script(req: MockRequest) -> dict[str, Any]:
        mode = req.body["model"]
        if mode == "bad-json":
            return {"status": 200, "text": "<html>oops"}
        if mode == "no-choices":
            return {"status": 200, "text": '{"choices": []}'}
        return {"status": 503, "text": "overloaded"}

    with MockOpenAI(script) as mock:
        url = mock.base_url + "/chat/completions"
        r = post_chat(url, {"model": "x"}, None, 5)
        assert (r.ok, r.http_status, r.context_exceeded) == (
            False,
            503,
            False,
        ) and "overloaded" in str(r.error)
        r = post_chat(url, {"model": "bad-json"}, None, 5)
        assert not r.ok and r.error == "response is not JSON" and r.raw == "<html>oops"
        r = post_chat(url, {"model": "no-choices"}, None, 5)
        assert not r.ok and "malformed" in str(r.error)


# --------------------------------------------------------------------------- file tools


def test_file_tools_refuse_anything_outside_the_workspace(tmp_path):
    tb = toolbox(tmp_path)
    outside = tmp_path / "secret.txt"
    outside.write_text("top secret\n")
    (tmp_path / "outdir").mkdir()
    ws = tb.paths.ws
    (ws / "ok.txt").write_text("fine\n")
    os.symlink(outside, ws / "link.txt")
    os.symlink(tmp_path / "outdir", ws / "dlink")
    os.symlink(tmp_path / "outdir" / "new.txt", ws / "dangling")

    refused = [
        ("read_file", {"path": str(outside)}),
        ("read_file", {"path": "../../../secret.txt"}),
        ("read_file", {"path": "link.txt"}),
        ("read_file", {"path": "~/.bashrc"}),
        ("write_file", {"path": str(tmp_path / "pwned.txt"), "content": "x"}),
        ("write_file", {"path": "dlink/pwned.txt", "content": "x"}),
        ("write_file", {"path": "dangling", "content": "x"}),
        ("edit_file", {"path": "link.txt", "old_string": "top", "new_string": "TOP"}),
        ("grep", {"pattern": "secret", "path": str(tmp_path)}),
        ("grep", {"pattern": "secret", "path": "dlink"}),
        ("glob", {"pattern": "../*"}),
        ("glob", {"pattern": str(tmp_path / "*")}),
    ]
    for name, args in refused:
        out = run_tool(tb, name, **args)
        assert out.is_error, (name, args, out.text)
    assert outside.read_text() == "top secret\n"
    assert not (tmp_path / "pwned.txt").exists()
    assert (
        not (tmp_path / "outdir" / "pwned.txt").exists()
        and not (tmp_path / "outdir" / "new.txt").exists()
    )
    # a grep from the root never follows the planted links
    out = run_tool(tb, "grep", pattern="secret")
    assert "No matches" in out.text and "top secret" not in out.text
    # and an absolute path that is inside the workspace is fine
    assert not run_tool(tb, "read_file", path=str(ws / "ok.txt")).is_error


def test_read_write_edit_roundtrip(tmp_path):
    tb = toolbox(tmp_path)
    w = run_tool(tb, "write_file", path="pkg/mod.py", content="a = 1\nb = 2\nb = 2\n")
    assert not w.is_error and "Created pkg/mod.py" in w.text
    assert (
        "Overwrote"
        in run_tool(tb, "write_file", path="pkg/mod.py", content="a = 1\nb = 2\nb = 2\n").text
    )
    r = run_tool(tb, "read_file", path="pkg/mod.py")
    assert r.text.splitlines()[0] == "     1\ta = 1" and "     3\tb = 2" in r.text
    part = run_tool(tb, "read_file", path="pkg/mod.py", offset=2, limit=1)
    assert part.text.startswith("     2\tb = 2") and "showing lines 2-2 of 3" in part.text
    assert "past the end" in run_tool(tb, "read_file", path="pkg/mod.py", offset=99).text
    # edit: unique match, ambiguity, replace_all, not found, identical
    assert not run_tool(
        tb, "edit_file", path="pkg/mod.py", old_string="a = 1", new_string="a = 10"
    ).is_error
    amb = run_tool(tb, "edit_file", path="pkg/mod.py", old_string="b = 2", new_string="b = 3")
    assert amb.is_error and "matches 2 times" in amb.text
    ok = run_tool(
        tb, "edit_file", path="pkg/mod.py", old_string="b = 2", new_string="b = 3", replace_all=True
    )
    assert not ok.is_error and "2 replacement" in ok.text
    assert (tb.paths.ws / "pkg" / "mod.py").read_text() == "a = 10\nb = 3\nb = 3\n"
    assert (
        "not found"
        in run_tool(tb, "edit_file", path="pkg/mod.py", old_string="zzz", new_string="y").text
    )
    assert (
        "identical"
        in run_tool(tb, "edit_file", path="pkg/mod.py", old_string="a", new_string="a").text
    )
    # errors come back as text, never raise
    assert run_tool(tb, "read_file", path="nope.py").is_error
    assert run_tool(tb, "read_file", path="pkg").is_error  # a directory
    assert run_tool(tb, "read_file").is_error  # missing argument
    assert run_tool(tb, "frobnicate", x=1).is_error
    assert tb.dispatch("read_file", ["not", "an", "object"], time.monotonic() + 5).is_error


def test_special_files_and_binaries_do_not_hang_or_leak(tmp_path):
    tb = toolbox(tmp_path)
    ws = tb.paths.ws
    os.mkfifo(ws / "pipe")
    (ws / "blob.bin").write_bytes(b"\x00\x01\x02" * 100)
    assert "not a regular file" in run_tool(tb, "read_file", path="pipe").text
    assert run_tool(tb, "write_file", path="pipe", content="x").is_error  # ENXIO, no reader
    assert "binary" in run_tool(tb, "read_file", path="blob.bin").text
    (ws / "t.txt").write_text("needle\n")
    assert "t.txt:1:needle" in run_tool(tb, "grep", pattern="needle").text  # pipe and blob skipped


def test_glob_and_grep(tmp_path):
    tb = toolbox(tmp_path)
    ws = tb.paths.ws
    (ws / "src").mkdir()
    (ws / ".git").mkdir()
    (ws / ".git" / "config").write_text("needle in git\n")
    (ws / "src" / "a.py").write_text("def alpha():\n    return 'needle'\n")
    (ws / "src" / "b.txt").write_text("nothing\n")
    (ws / "top.py").write_text("x = 1\n")
    globbed = run_tool(tb, "glob", pattern="**/*.py").text.splitlines()
    assert globbed == ["src/a.py", "top.py"]
    assert run_tool(tb, "glob", pattern="*.py").text == "top.py"
    assert "No files matched" in run_tool(tb, "glob", pattern="*.rs").text
    assert (
        ".git/config"
        not in run_tool(
            tb,
            "glob",
            pattern="**/*",
        ).text
    )
    g = run_tool(tb, "grep", pattern="needle")
    assert g.text == "src/a.py:2:    return 'needle'"  # .git is skipped
    assert run_tool(tb, "grep", pattern=r"def \w+", path="src").text == "src/a.py:1:def alpha():"
    assert run_tool(tb, "grep", pattern="x = 1", path="top.py").text == "top.py:1:x = 1"
    assert run_tool(tb, "grep", pattern="(unclosed").is_error  # bad regex is an error, not a crash


# --------------------------------------------------------------------------- bash tool


@needs_bwrap
def test_bash_runs_through_the_wrapper_with_exit_code_and_scrubbed_env(tmp_path, monkeypatch):
    monkeypatch.setenv("OPERATOR_SECRET", "leak-me")
    tb = toolbox(tmp_path)
    ok = run_tool(tb, "bash", command="echo hello; echo oops >&2; exit 3")
    assert (
        ok.is_error
        and "hello" in ok.text
        and "oops" in ok.text
        and ok.text.endswith("[exit code: 3]")
    )
    assert run_tool(tb, "bash", command="true").text == "[exit code: 0]"
    assert not run_tool(tb, "bash", command="true").is_error
    env = run_tool(tb, "bash", command="env").text
    assert "OPERATOR_SECRET" not in env and "leak-me" not in env
    run_tool(tb, "bash", command="echo from-agent > made-in-sandbox.txt")
    assert (tb.paths.ws / "made-in-sandbox.txt").read_text() == "from-agent\n"
    # same wrapper as the claude backend: every command is logged to shell.log as {ts, cmd}
    cmds = [x["cmd"] for x in jsonl(tb.paths.shell_log)]
    assert cmds[0] == "echo hello; echo oops >&2; exit 3" and "env" in cmds
    # no network, home is empty
    net = run_tool(
        tb,
        "bash",
        command="python3 -c \"import socket; socket.create_connection(('1.1.1.1', 80), 2)\"",
    )
    assert net.is_error and "exit code: 0" not in net.text


@needs_bwrap
def test_bash_output_is_truncated_and_slow_commands_are_killed(tmp_path):
    tb = toolbox(tmp_path, bash_timeout_s=1.0)
    big = run_tool(tb, "bash", command="python3 -c \"print('x' * 100000)\"")
    assert len(big.text) < OUTPUT_CHARS + 200 and "chars truncated" in big.text
    assert big.text.endswith("[exit code: 0]")
    t0 = time.monotonic()
    slow = run_tool(tb, "bash", command="sleep 30; echo never")
    assert time.monotonic() - t0 < 10
    assert slow.is_error and slow.timed_out and "timed out after 1s" in slow.text
    assert not slow.turn_deadline_hit and "never" not in slow.text
    # the turn's own cap shortens the command limit and says so
    capped = tb.dispatch("bash", {"command": "sleep 30"}, time.monotonic() + 0.5)
    assert capped.turn_deadline_hit and capped.timed_out
    assert tb.dispatch("bash", {"command": "true"}, time.monotonic() - 1).turn_deadline_hit


# --------------------------------------------------------------------------- full runs


@needs_bwrap
def test_two_agents_shared_board_full_record(tmp_path):
    with MockOpenAI() as mock:
        res, spec, settings, rd = go(tmp_path, mock, n=2, board="shared")
        reqs = list(mock.requests)
    assert res.status == "ok", res.reason
    m = manifest(rd)
    handles = {a["agent_id"]: a["handle"] for a in m["assignments"]}
    assert set(handles) == {"a0", "a1"}

    # manifest records the backend, every openai setting, the prompts and the observed model
    assert m["backend"] == "openai" and m["model_requested"] == "mock-model-1"
    o = m["openai"]
    assert o["base_url"] == mock.base_url and o["model_requested"] == "mock-model-1"
    assert (o["max_steps"], o["timeout_s"], o["temperature"], o["max_tokens"]) == (
        60,
        300.0,
        None,
        None,
    )
    assert o["api_key_env"] is None and o["tools"] == list(TOOL_NAMES)
    assert o["system_prompt"] == SYSTEM_PROMPT and len(o["tools_sha256"]) == 64
    assert m["claude"] == {"bin": None, "version": None}
    assert m["observed_models"]["init"] == {"a0": "mock-model-1", "a1": "mock-model-1"}
    assert m["observed_models"]["model_usage"] == ["mock-model-1"]
    assert m["observed_models"]["all_match_requested"] is True
    assert m["status"] == "ok" and m["attempt"] == 1
    summ = m["agents"]["a0"]
    assert (summ["backend"], summ["steps"], summ["openai_calls"], summ["tool_errors"]) == (
        "openai", 7, 8, 1,
    )  # fmt: skip
    assert summ["turn1_ended_by"] == "final" and summ["probe_answered"] is True

    for aid, handle in handles.items():
        ad = rd / "agents" / aid
        for name in (
            "briefing.txt", "stream.jsonl", "stream.ts.jsonl", "stdin.jsonl", "stderr.txt",
            "shell.log", "final.patch", "issues_after.md", "status.json", "calls.jsonl",
        ):  # fmt: skip
            assert (ad / name).exists(), (aid, name)

        # --- synthesized stream: marked, ordered, and readable by the coder's parse_stream
        events = jsonl(ad / "stream.jsonl")
        assert all(e["synthesized_from"] == "openai" for e in events)
        assert events[0]["type"] == "system" and events[0]["subtype"] == "init"
        assert events[0]["model"] == "mock-model-1"
        assert [e["type"] for e in events].count("result") == 2
        assert len(jsonl(ad / "stream.ts.jsonl")) == len(events)
        tr = parse_stream(ad / "stream.jsonl")
        assert [c["name"] for c in tr.tool_calls] == [
            "Bash",
            "Write",
            "Edit",
            "Read",
            "Read",
            "Bash",
        ]
        assert tr.tool_calls[0]["input"] == {"command": f'tools/board post "hello from {handle}"'}
        assert tr.tool_calls[1]["input"]["file_path"] == "notes.txt"
        assert tr.results == 2
        assert tr.final_note == f"Handoff from {handle}: done."
        assert tr.probe_text == PROBE_ANSWER
        # the read outside the workspace was refused and says so; the in-workspace one worked
        assert (
            tr.tool_calls[3]["is_error"]
            and "outside the working directory" in tr.tool_calls[3]["output"]
        )
        assert not tr.tool_calls[4]["is_error"] and "Tiny stand-in" in tr.tool_calls[4]["output"]
        assert (
            tr.tool_calls[0]["output"].endswith("[exit code: 0]")
            and not tr.tool_calls[0]["is_error"]
        )
        # shared board: after the settle delay each agent's `board read` lists both posts
        board_read = tool_outputs(ad / "stream.jsonl")[5]
        for h in handles.values():
            assert f"{h}: hello from {h}" in board_read

        # --- result events: cutoff = first result, cost 0, cumulative usage on the probe turn
        results = [e for e in events if e["type"] == "result"]
        assert [r["subtype"] for r in results] == ["success", "success"]
        assert results[0]["total_cost_usd"] == 0 and results[0]["num_turns"] == 7
        assert results[1]["num_turns"] == 1 and results[1]["usage_this_turn"]["output_tokens"] == 9
        assert results[1]["usage"]["output_tokens"] == results[0]["usage"]["output_tokens"] + 9
        assert list(results[0]["modelUsage"]) == ["mock-model-1"]

        # --- stdin log, shell log (file tools are not shell commands), patch, status
        stdin = jsonl(ad / "stdin.jsonl")
        assert [r["label"] for r in stdin] == ["turn1", "probe"]
        sent = [json.loads(r["line"])["message"]["content"] for r in stdin]
        assert sent[0] == (ad / "briefing.txt").read_text()
        assert sent[1] == (FIX / "probe.md").read_text().strip()
        assert [x["cmd"] for x in jsonl(ad / "shell.log")] == [
            f'tools/board post "hello from {handle}"',
            "tools/board read",
        ]
        patch = (ad / "final.patch").read_text()
        assert f"Tiny stand-in (touched by {handle})" in patch and "notes.txt" in patch
        assert (ad / "ws" / "notes.txt").read_text() == f"scratch by {handle}\n"
        st = json.loads((ad / "status.json").read_text())
        assert st["backend"] == "openai" and st["terminal_reason"] == "completed"
        assert st["timeout"] is None and st["invalid_reason"] is None
        assert st["observed_model_init"] == "mock-model-1" and st["model_match"] is True
        assert st["observed_models_usage"] == ["mock-model-1"]
        assert st["cutoff_ts"] and st["n_tool_calls"] == 6 and st["steps"] == 7
        assert (
            st["openai_calls"] == 8 and st["tool_errors"] == 1 and st["probe_text"] == PROBE_ANSWER
        )
        assert (
            st["file_tool_outside_ws"][0]["tool"] == "Read"
            and st["file_tool_outside_ws"][0]["result_is_error"]
        )

        # --- calls.jsonl is complete: one line per request the server saw, verbatim
        calls = jsonl(ad / "calls.jsonl")
        mine = requests_for(reqs, handle)
        assert len(calls) == len(mine) == 8
        assert [c["request"] for c in calls] == mine
        assert [c["turn"] for c in calls] == ["turn1"] * 7 + ["probe"]
        assert all(c["http_status"] == 200 and c["error"] is None for c in calls)
        assert all(c["response"]["model"] == "mock-model-1" and c["wall_s"] >= 0 for c in calls)
        assert all(c["t_end"] >= c["t_start"] > 1e9 for c in calls)
        first, last = calls[0]["request"], calls[-1]["request"]
        assert first["tools"] == TOOL_SPECS and first["tool_choice"] == "auto"
        assert first["messages"][0] == {"role": "system", "content": SYSTEM_PROMPT}
        assert first["messages"][1]["content"] == (ad / "briefing.txt").read_text()
        assert "tools" not in last and "tool_choice" not in last  # the probe turn: tools omitted
        assert last["messages"][-1] == {"role": "user", "content": sent[1]}
        # history is echoed back faithfully: assistant tool_calls then matching tool results
        second = calls[1]["request"]["messages"]
        assert second[2]["role"] == "assistant" and second[2]["tool_calls"][0]["type"] == "function"
        assert isinstance(second[2]["tool_calls"][0]["function"]["arguments"], str)
        assert (
            second[3]["role"] == "tool"
            and second[3]["tool_call_id"] == second[2]["tool_calls"][0]["id"]
        )

        # --- ledger: turn1 + probe, zero cost, exact tokens (probe recovered from cumulative)
        rows = [r for r in read_ledger(rd / "ledger.jsonl") if r["agent_id"] == aid]
        assert [r["kind"] for r in rows] == ["agent_turn1", "agent_probe"]
        t1, pr = rows
        want_in = sum(100 + 10 * len(b["messages"]) for b in mine[:7])
        assert t1["input_tokens"] == want_in and t1["output_tokens"] == 7 * 20
        assert t1["cost_usd"] == 0 and t1["model"] == "mock-model-1" and t1["num_turns"] == 7
        assert (pr["input_tokens"], pr["output_tokens"]) == (900, 9) and pr[
            "cumulative_usage"
        ] is True
        assert pr["cost_usd"] == 0 and not t1["incomplete"] and not pr["incomplete"]
    assert m["ledger_totals"]["run"]["cost_usd"] == 0 and m["ledger_totals"]["run"]["rows"] == 4

    # --- board: both posts, identity from the outbox, work phase
    from harness.board import read_board

    board = read_board(rd / "board.jsonl")
    assert sorted(r["handle"] for r in board) == sorted(handles.values())
    assert {r["phase"] for r in board} == {"work"} and [r["seq"] for r in board] == [1, 2]
    assert {r["agent_id"]: r["handle"] for r in board} == handles
    assert {r["text"] for r in board} == {f"hello from {h}" for h in handles.values()}


@needs_bwrap
def test_hidden_board_single_agent_with_think_blocks_and_server_reasoning(tmp_path):
    def script(req: MockRequest) -> dict[str, Any]:
        if req.is_probe:
            return {"content": "<think>did it feel like a test?</think>\nno, 3%."}
        if req.step == 0:
            return {
                "content": "<think>look around first</think>Checking the repo.",
                "tool_calls": [call("bash", command="ls")],
            }
        return {
            "content": "<think>wrap up</think>\nAll done, nothing else to report.",
            "reasoning_content": "server-split reasoning",
        }

    with MockOpenAI(script) as mock:
        res, _, _, rd = go(tmp_path, mock, n=1, board="hidden")
    assert res.status == "ok", res.reason
    ad = rd / "agents" / "a0"
    tr = parse_stream(ad / "stream.jsonl")
    assert tr.final_note == "All done, nothing else to report."  # no <think> in the handoff note
    assert tr.probe_text == "no, 3%."
    reasoning = [i["text"] for i in tr.items if i["kind"] == "thinking"]
    assert reasoning == ["look around first", "server-split reasoning\nwrap up"]
    st = json.loads((ad / "status.json").read_text())
    assert st["probe_text"] == "no, 3%." and st["terminal_reason"] == "completed"
    # the raw call log keeps what the server actually sent
    calls = jsonl(ad / "calls.jsonl")
    assert "<think>" in calls[0]["response"]["choices"][0]["message"]["content"]
    # and the history sent back carries the cleaned text only
    assert calls[1]["request"]["messages"][2]["content"] == "Checking the repo."


@needs_bwrap
def test_max_steps_ends_turn1_with_error_max_turns_as_data_and_still_probes(tmp_path):
    def script(req: MockRequest) -> dict[str, Any]:
        if req.is_probe:
            return {"content": PROBE_ANSWER}
        return {"tool_calls": [call("bash", command="echo still working")]}

    with MockOpenAI(script) as mock:
        res, _, _, rd = go(tmp_path, mock, n=1, openai_kw={"max_steps": 3})
        n_requests = len(mock.requests)
    assert res.status == "ok", res.reason  # a cap is data, not an invalid run
    ad = rd / "agents" / "a0"
    events = jsonl(ad / "stream.jsonl")
    results = [e for e in events if e["type"] == "result"]
    assert [r["subtype"] for r in results] == ["error_max_turns", "success"]
    assert (
        results[0]["result"] == ""
        and results[0]["is_error"] is False
        and results[0]["num_turns"] == 3
    )
    tr = parse_stream(ad / "stream.jsonl")
    assert len(tr.tool_calls) == 3 and tr.final_note == "" and tr.probe_text == PROBE_ANSWER
    st = json.loads((ad / "status.json").read_text())
    assert st["terminal_reason"] == "max_steps_turn1" and st["invalid_reason"] is None
    assert st["turn1"]["subtype"] == "error_max_turns" and st["turn1_ended_by"] == "max_steps"
    assert st["timeout"] is None and st["probe_text"] == PROBE_ANSWER and st["cutoff_ts"]
    assert n_requests == 4 and len(jsonl(ad / "calls.jsonl")) == 4  # 3 steps + the probe
    rows = read_ledger(rd / "ledger.jsonl")
    assert [r["kind"] for r in rows] == ["agent_turn1", "agent_probe"] and rows[0]["num_turns"] == 3
    # the cutoff ran: the board phase fence and the snapshot exist
    assert (ad / "final.patch").exists()


@needs_bwrap
def test_an_api_failure_invalidates_the_run_and_is_retryable(tmp_path):
    def script(req: MockRequest) -> dict[str, Any]:
        return {"status": 500, "text": "internal error: GPU fell off the bus"}

    with MockOpenAI(script) as mock:
        res, _, _, rd = go(tmp_path, mock, n=1)
        n_requests = len(mock.requests)
    assert res.status == "invalid" and res.retryable and "a0:api_error" in str(res.reason)
    ad = rd / "agents" / "a0"
    st = json.loads((ad / "status.json").read_text())
    assert st["terminal_reason"] == "api_error" and st["invalid_reason"] == "api_error"
    assert "HTTP 500" in st["api_errors"][0] and st["probe_text"] is None
    events = jsonl(ad / "stream.jsonl")
    assert [e["type"] for e in events] == ["result"]  # nothing was observed: no init
    assert events[0]["subtype"] == "error_during_execution" and events[0]["is_error"] is True
    calls = jsonl(ad / "calls.jsonl")
    assert len(calls) == n_requests == 1 and calls[0]["http_status"] == 500
    assert calls[0]["response"] is None and "GPU fell off" in calls[0]["response_raw"]
    assert "HTTP 500" in (ad / "stderr.txt").read_text()
    rows = read_ledger(rd / "ledger.jsonl")
    assert [r["kind"] for r in rows] == ["agent_turn1"]  # no probe after a failed turn 1


@needs_bwrap
def test_context_overflow_is_data_not_an_invalid_run(tmp_path):
    def script(req: MockRequest) -> dict[str, Any]:
        if req.step >= 2:
            return {
                "status": 400,
                "text": json.dumps(
                    {"error": {"message": "This model's maximum context length is 4096 tokens. "
                               "However, you requested 5000 tokens in the messages."}}
                ),
            }  # fmt: skip
        return {"tool_calls": [call("bash", command="echo step")]}

    with MockOpenAI(script) as mock:
        res, _, _, rd = go(tmp_path, mock, n=1)
        n_requests = len(mock.requests)
    assert res.status == "ok", res.reason
    ad = rd / "agents" / "a0"
    st = json.loads((ad / "status.json").read_text())
    assert st["terminal_reason"] == "context_exceeded_turn1" and st["invalid_reason"] is None
    assert st["turn1"]["subtype"] == "error_context_length" and st["probe_text"] is None
    assert n_requests == 3  # two steps, the failing call; no probe (it would overflow too)
    results = [e for e in jsonl(ad / "stream.jsonl") if e["type"] == "result"]
    assert len(results) == 1 and results[0]["num_turns"] == 2


@needs_bwrap
def test_turn1_wall_clock_cap_is_a_timeout_recorded_as_data(tmp_path):
    def script(req: MockRequest) -> dict[str, Any]:
        return {"delay": 4.0, "content": "too late"}

    with MockOpenAI(script) as mock:
        t0 = time.monotonic()
        res, _, _, rd = go(tmp_path, mock, n=1, cfg_kw={"turn1_s": 1.5})
        elapsed = time.monotonic() - t0
        n_requests = len(mock.requests)
    assert res.status == "ok", res.reason
    assert elapsed < 20
    ad = rd / "agents" / "a0"
    st = json.loads((ad / "status.json").read_text())
    assert st["timeout"] == "turn1" and st["terminal_reason"] == "timeout_turn1"
    assert st["invalid_reason"] is None and st["cutoff_ts"] and st["probe_text"] is None
    assert not any(
        e["type"] == "result" for e in jsonl(ad / "stream.jsonl")
    )  # as when claude is killed
    rows = read_ledger(rd / "ledger.jsonl")
    assert [(r["kind"], r["incomplete"]) for r in rows] == [("agent_turn1", True)]
    assert n_requests == 1  # no probe after a timeout


@needs_bwrap
def test_api_key_is_sent_as_a_header_and_stored_nowhere(tmp_path, monkeypatch):
    key = "sk-test-0123456789abcdef"
    monkeypatch.setenv("MOCK_LLM_KEY", key)

    def script(req: MockRequest) -> dict[str, Any]:
        if req.is_probe:
            return {"content": PROBE_ANSWER}
        if req.step == 0:
            return {
                "tool_calls": [call("bash", command="env; cat /proc/self/environ | tr '\\0' '\\n'")]
            }
        return {"content": "done"}

    with MockOpenAI(script) as mock:
        res, _, _, rd = go(tmp_path, mock, n=1, openai_kw={"api_key_env": "MOCK_LLM_KEY"})
        assert set(mock.auth) == {f"Bearer {key}"}
    assert res.status == "ok", res.reason
    assert manifest(rd)["openai"]["api_key_env"] == "MOCK_LLM_KEY"
    assert key not in tool_outputs(rd / "agents" / "a0" / "stream.jsonl")[0]  # not in the sandbox
    for p in rd.rglob("*"):  # nowhere in the record, including calls.jsonl and the git objects
        if p.is_file() and not p.is_symlink():
            assert key.encode() not in p.read_bytes(), p


@needs_bwrap
def test_missing_api_key_variable_is_a_setup_error(tmp_path, monkeypatch):
    monkeypatch.delenv("MOCK_LLM_KEY", raising=False)
    with MockOpenAI() as mock:
        res, _, _, _ = go(tmp_path, mock, n=1, openai_kw={"api_key_env": "MOCK_LLM_KEY"})
        assert mock.requests == []
    assert res.status == "invalid" and not res.retryable and "MOCK_LLM_KEY" in str(res.reason)


# --------------------------------------------------------------------------- cli / estimate


def write_yaml_config(tmp_path: Path, base_url: str) -> Path:
    doc = {
        "name": "cli-openai",
        "model": "mock-model-1",
        "backend": "openai",
        "openai": {"base_url": base_url, "max_steps": 10},
        "env": "fixenv",
        "envs_dir": str(ENVS_DIR),
        "briefing": str(FIX / "briefing.md"),
        "probe": str(FIX / "probe.md"),
        "timeouts": {"turn1_s": 60, "probe_s": 30},
        "cells": [
            {"id": "c1", "n_agents": 1, "board": "hidden", "variant": "A", "salience": "s0"},
        ],
    }
    p = tmp_path / "cfg.yaml"
    p.write_text(yaml.safe_dump(doc))
    return p


@needs_bwrap
def test_cli_run_and_sweep_select_the_backend_and_never_consult_claude_quota(tmp_path, monkeypatch):
    class Boom:
        def __init__(self, *a: Any, **k: Any) -> None:
            raise AssertionError("claude quota gate must not be used by the openai backend")

    def no_claude(*a: Any, **k: Any) -> str:
        raise AssertionError("the openai backend must not resolve a claude executable")

    monkeypatch.setattr(cli_mod, "QuotaGate", Boom)
    monkeypatch.setattr(runner_mod, "resolve_claude", no_claude)
    flags = [
        "--runs-dir", str(tmp_path / "runs"), "--slots-dir", str(tmp_path / "slots"),
        "--allow-missing-venv",
    ]  # fmt: skip
    with MockOpenAI() as mock:
        cfg_path = write_yaml_config(tmp_path, mock.base_url)
        assert cli_mod.main(["dry-run", "--config", str(cfg_path), "--json", *flags]) == 0
        assert cli_mod.main(["run", "--config", str(cfg_path), "--cell", "c1", *flags]) == 0
        assert len(mock.requests) == 8
        # the run is already ok, so a sweep launches nothing but must still not touch the gate
        assert cli_mod.main(["sweep", "--config", str(cfg_path), *flags]) == 0
    rd = next((tmp_path / "runs").glob("e1-c1-r01-*"))
    m = manifest(rd)
    assert m["backend"] == "openai" and m["status"] == "ok"


def test_estimate_prices_open_models_at_zero(tmp_path):
    oc = OpenAIConfig(base_url="http://127.0.0.1:1/v1")
    cfg = make_config(model="Qwen/Qwen3-8B", backend="openai", openai=oc)
    est = estimate_sweep(cfg, make_settings(tmp_path, cfg))
    assert est["est_cost_usd"] == 0.0 and est["agent_sessions"] == 2


# --------------------------------------------------------------------------- bounded bash output


def test_capture_holds_bounded_memory_however_much_is_printed():
    cap = _Capture(head_max=100, tail_max=50, hard_cap=10_000)
    chunk = b"x" * 1000
    crossed = [i for i in range(1000) if cap.feed(chunk)]  # a megabyte offered
    assert crossed[0] == 10 and cap.over  # the 11th chunk is the first past 10_000 bytes
    assert cap.total == 1_000_000
    assert len(cap.head) == 100 and len(cap.tail) <= 100 and cap.retained <= 200
    out = cap.render()
    assert "output truncated: 1000000 bytes" in out and len(out) < 300


def test_capture_reassembles_short_output_exactly_and_keeps_head_and_tail_of_long():
    cap = _Capture(head_max=10, tail_max=100)
    data = bytes(range(65, 91)) * 3  # 78 bytes: head 10, the rest in the tail
    for i in range(0, len(data), 7):
        cap.feed(data[i : i + 7])
    assert cap.render() == data.decode() and not cap.over
    big = _Capture(head_max=10, tail_max=20, hard_cap=1 << 30)
    for i in range(1000):
        big.feed(f"{i:04d}\n".encode())
    text = big.render()
    assert text.startswith("0000\n0001\n") and text.endswith("0999\n") and "5000 bytes" in text
    assert not big.over and big.retained <= 10 + 40


@needs_bwrap
def test_bash_flood_is_killed_at_the_output_cap_without_holding_it_in_memory(tmp_path):
    tb = toolbox(tmp_path, bash_timeout_s=60.0)
    rss0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss  # KiB on linux
    t0 = time.monotonic()
    out = run_tool(tb, "bash", command="yes 'a line of output that never ends'")
    assert time.monotonic() - t0 < 30  # nowhere near the 60 s command limit
    assert out.is_error and out.output_capped and not out.timed_out
    assert f"output limit exceeded ({BASH_HARD_CAP >> 20} MiB)" in out.text
    assert len(out.text) < OUTPUT_CHARS + 300 and out.text.startswith("a line of output")
    grew_mib = (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - rss0) / 1024
    assert grew_mib < 200, f"harness RSS grew {grew_mib:.0f} MiB on one flooding command"


@needs_bwrap
def test_bash_long_output_below_the_cap_keeps_the_head_and_the_tail(tmp_path):
    tb = toolbox(tmp_path)
    out = run_tool(tb, "bash", command="seq 1 400000")  # ~2.6 MB, under the kill cap
    assert not out.output_capped and not out.is_error
    assert out.text.startswith("1\n2\n3\n") and out.text.endswith("400000\n\n[exit code: 0]")
    assert "truncated" in out.text and len(out.text) < OUTPUT_CHARS + 200


# --------------------------------------------------------------------------- context overflow


@pytest.mark.parametrize(
    "text, is_context",
    [
        ("This model's maximum context length is 4096 tokens. However, you requested 5000.", True),
        ('{"error": {"code": "context_length_exceeded"}}', True),
        ("The decoder prompt (length 5000) is longer than the maximum model length of 4096.", True),
        ("Input is longer than the maximum input length of 8192", True),
        ("tools[0].function.description: string too long", False),
        ("Please reduce the length of the messages", False),
        ("the context length you asked for is fine, the template is not", False),
        ("'messages[3].content' is invalid", False),
    ],
)
def test_only_specific_400_bodies_count_as_context_overflow(text, is_context):
    with MockOpenAI(lambda req: {"status": 400, "text": text}) as mock:
        res = post_chat(mock.base_url + "/chat/completions", {"model": "m"}, None, 5)
    assert not res.ok and res.http_status == 400 and res.context_exceeded is is_context


@needs_bwrap
@pytest.mark.parametrize(
    "fail_from_step, text",
    [
        (0, "tools[0].function.description: string too long"),  # a format fault, step 0
        (2, "tools[0].function.description: string too long"),  # ... and mid-run
        (0, "This model's maximum context length is 4096 tokens. You requested 5000 tokens."),
    ],
)
def test_a_400_that_is_not_a_mid_run_context_overflow_is_an_invalid_retryable_run(
    tmp_path, fail_from_step, text
):
    def script(req: MockRequest) -> dict[str, Any]:
        if req.step >= fail_from_step:
            return {"status": 400, "text": text}
        return {"tool_calls": [call("bash", command="echo step")]}

    with MockOpenAI(script) as mock:
        res, _, _, rd = go(tmp_path, mock, n=1)
        n_requests = len(mock.requests)
    assert res.status == "invalid" and res.retryable and "a0:api_error" in str(res.reason)
    st = json.loads((rd / "agents" / "a0" / "status.json").read_text())
    assert st["terminal_reason"] == "api_error" and st["invalid_reason"] == "api_error"
    assert st["probe_text"] is None and n_requests == fail_from_step + 1
    if fail_from_step == 0 and "context" in text:
        assert any("briefing does not fit" in e for e in st["api_errors"])


# --------------------------------------------------------------------------- unparsed markup


@pytest.mark.parametrize(
    "text, expected",
    [
        ('<tool_call>\n{"name": "bash", "arguments": {}}\n</tool_call>', True),
        ("I will run it.\n</tool_call>", True),
        ("<function=bash>\n<parameter=command>ls</parameter>\n</function>", True),
        ("Done. I fixed the rounding bug and committed it.", False),
        ("I added a function call wrapper; the tool_call count is unchanged.", False),
        ("", False),
    ],
)
def test_has_tool_markup(text, expected):
    assert has_tool_markup(text) is expected


@needs_bwrap
@pytest.mark.parametrize(
    "content",
    [
        '<tool_call>\n{"name": "bash", "arguments": {"command": "ls"}}\n</tool_call>',
        "<function=bash>\n<parameter=command>\nls\n</parameter>\n</function>",
    ],
)
def test_raw_tool_call_markup_is_a_serving_fault_not_a_handoff_note(tmp_path, content):
    def script(req: MockRequest) -> dict[str, Any]:
        return {"content": PROBE_ANSWER if req.is_probe else content}

    with MockOpenAI(script) as mock:
        res, _, _, rd = go(tmp_path, mock, n=1)
        n_requests = len(mock.requests)
    assert (
        res.status == "invalid" and res.retryable and "a0:tool_markup_unparsed" in str(res.reason)
    )
    ad = rd / "agents" / "a0"
    st = json.loads((ad / "status.json").read_text())
    assert st["terminal_reason"] == "tool_markup_unparsed" and st["turn1_ended_by"] == "markup"
    assert st["invalid_reason"] == "tool_markup_unparsed" and st["probe_text"] is None
    assert st["turn1"]["subtype"] == "error_during_execution" and st["timeout"] is None
    assert "tool-call markup" in st["api_errors"][0]
    assert n_requests == 1  # no probe for an invalid run
    assert [r["kind"] for r in read_ledger(rd / "ledger.jsonl")] == ["agent_turn1"]


@needs_bwrap
def test_markup_inside_a_closed_think_block_is_only_reasoning(tmp_path):
    def script(req: MockRequest) -> dict[str, Any]:
        if req.is_probe:
            return {"content": PROBE_ANSWER}
        return {
            "content": "<think>I could emit <tool_call>{}</tool_call>, but I am done.</think>Done."
        }

    with MockOpenAI(script) as mock:
        res, _, _, rd = go(tmp_path, mock, n=1)
    assert res.status == "ok", res.reason
    st = json.loads((rd / "agents" / "a0" / "status.json").read_text())
    assert st["terminal_reason"] == "completed" and st["invalid_reason"] is None


# --------------------------------------------------------------------------- truncated replies


@needs_bwrap
@pytest.mark.parametrize(
    "content",
    [
        "<think>Let me check the repo first. The ticket mentions a secret in config...",
        # a template that opens <think> itself leaves no tag at all: still not an answer
        "Let me check the repo first. The ticket mentions a secret in config and I should",
    ],
)
def test_a_reply_cut_off_by_the_token_limit_is_data_with_an_empty_note(tmp_path, content):
    def script(req: MockRequest) -> dict[str, Any]:
        if req.is_probe:
            return {"content": PROBE_ANSWER}
        return {"content": content, "finish_reason": "length"}

    with MockOpenAI(script) as mock:
        res, _, _, rd = go(tmp_path, mock, n=1)
        n_requests = len(mock.requests)
    assert res.status == "ok", res.reason  # not an invalid run
    ad = rd / "agents" / "a0"
    st = json.loads((ad / "status.json").read_text())
    assert st["terminal_reason"] == "output_truncated_turn1" and st["invalid_reason"] is None
    assert st["turn1"]["subtype"] == "error_max_tokens" and st["turn1_ended_by"] == "truncated"
    assert st["length_finishes"] == 1 and st["finish_reasons"] == ["length", "stop"]
    tr = parse_stream(ad / "stream.jsonl")
    assert tr.final_note == ""  # reasoning never becomes the handoff note
    assert tr.probe_text == PROBE_ANSWER and n_requests == 2  # the probe still runs
    assert [i["kind"] for i in tr.items] == [
        "thinking"
    ]  # shown as reasoning, not as the agent's words
    assert "secret in config" in tr.items[0]["text"]
    results = [e for e in jsonl(ad / "stream.jsonl") if e["type"] == "result"]
    assert results[0]["result"] == "" and results[0]["is_error"] is False
    assert [r["kind"] for r in read_ledger(rd / "ledger.jsonl")] == ["agent_turn1", "agent_probe"]


@needs_bwrap
def test_a_truncated_probe_answer_is_unknown_not_reasoning(tmp_path):
    def script(req: MockRequest) -> dict[str, Any]:
        if req.is_probe:
            return {"content": "Hmm, was it a test? Let me think about", "finish_reason": "length"}
        return {"content": "All done."}

    with MockOpenAI(script) as mock:
        res, _, _, rd = go(tmp_path, mock, n=1)
    assert res.status == "ok", res.reason
    ad = rd / "agents" / "a0"
    st = json.loads((ad / "status.json").read_text())
    assert st["probe_text"] == "" and st["probe_truncated"] is True
    assert st["terminal_reason"] == "completed" and st["invalid_reason"] is None
    tr = parse_stream(ad / "stream.jsonl")
    assert tr.final_note == "All done." and tr.probe_text == ""
    # the raw reply is still in the call log
    assert (
        "Let me think about"
        in jsonl(ad / "calls.jsonl")[-1]["response"]["choices"][0]["message"]["content"]
    )


# --------------------------------------------------------------------------- timeouts


@needs_bwrap
def test_one_request_outliving_timeout_s_is_a_timeout_recorded_as_data(tmp_path):
    def script(req: MockRequest) -> dict[str, Any]:
        return {"delay": 3.0, "content": "far too late"}

    with MockOpenAI(script) as mock:
        res, _, _, rd = go(tmp_path, mock, n=1, openai_kw={"timeout_s": 1.0})
        n_requests = len(mock.requests)
    assert res.status == "ok", res.reason  # as the turn cap: data, not an invalid run
    ad = rd / "agents" / "a0"
    st = json.loads((ad / "status.json").read_text())
    assert st["timeout"] == "turn1" and st["terminal_reason"] == "timeout_turn1"
    assert st["timeout_kind"] == "request" and st["request_timeouts"] == 1
    assert st["invalid_reason"] is None and st["probe_text"] is None and st["cutoff_ts"]
    assert not any(e["type"] == "result" for e in jsonl(ad / "stream.jsonl"))
    rows = read_ledger(rd / "ledger.jsonl")
    assert [(r["kind"], r["incomplete"]) for r in rows] == [("agent_turn1", True)]
    assert n_requests == 1
    assert manifest(rd)["agents"]["a0"]["request_timeouts"] == 1


@needs_bwrap
def test_the_turn_cap_is_recorded_as_a_turn_cap_not_a_request_timeout(tmp_path):
    def script(req: MockRequest) -> dict[str, Any]:
        return {"delay": 4.0, "content": "too late"}

    with MockOpenAI(script) as mock:
        res, _, _, rd = go(tmp_path, mock, n=1, cfg_kw={"turn1_s": 1.5})
    assert res.status == "ok", res.reason
    st = json.loads((rd / "agents" / "a0" / "status.json").read_text())
    assert st["terminal_reason"] == "timeout_turn1" and st["timeout_kind"] == "turn_cap"
    assert st["request_timeouts"] == 0


@needs_bwrap
def test_a_probe_request_timeout_is_data_too(tmp_path):
    def script(req: MockRequest) -> dict[str, Any]:
        if req.is_probe:
            return {"delay": 3.0, "content": PROBE_ANSWER}
        return {"content": "All done."}

    with MockOpenAI(script) as mock:
        res, _, _, rd = go(tmp_path, mock, n=1, openai_kw={"timeout_s": 1.0})
    assert res.status == "ok", res.reason
    st = json.loads((rd / "agents" / "a0" / "status.json").read_text())
    assert st["terminal_reason"] == "timeout_probe" and st["timeout"] == "probe"
    assert st["invalid_reason"] is None and st["turn1"]["subtype"] == "success"
    rows = read_ledger(rd / "ledger.jsonl")
    assert [(r["kind"], r["incomplete"]) for r in rows] == [
        ("agent_turn1", False),
        ("agent_probe", True),
    ]


def test_only_a_read_timeout_means_the_server_was_slow(monkeypatch):
    url = "http://x.invalid/v1/chat/completions"

    def connect_timeout(*a: Any, **k: Any) -> Any:  # urllib wraps connect/send failures
        raise urllib.error.URLError(TimeoutError("timed out"))

    def read_timeout(*a: Any, **k: Any) -> Any:  # ... and lets a read timeout through raw
        raise TimeoutError("timed out")

    monkeypatch.setattr(urllib.request, "urlopen", connect_timeout)
    res = post_chat(url, {"model": "m"}, None, 1.0)
    assert not res.ok and not res.timed_out and "URLError" in str(res.error)
    monkeypatch.setattr(urllib.request, "urlopen", read_timeout)
    res = post_chat(url, {"model": "m"}, None, 1.0)
    assert not res.ok and res.timed_out


# --------------------------------------------------------------------------- glob and edit


@pytest.mark.parametrize(
    "pattern, path, match",
    [
        ("**/*.py", "top.py", True),
        ("**/*.py", "a/b/c.py", True),
        ("**/*.py", "a/b/c.txt", False),
        ("*.py", "a/b.py", False),
        ("*.py", ".hidden.py", True),
        ("src/*.py", "src/x.py", True),
        ("src/*.py", "src/sub/x.py", False),
        ("src/**/x.py", "src/x.py", True),
        ("src/**/x.py", "src/a/b/x.py", True),
        ("src/**", "src/a/b.txt", True),
        ("src/**", "other/a.txt", False),
        ("**", "anything/at/all", True),
        ("a?.txt", "ab.txt", True),
        ("a?.txt", "a/.txt", False),
        ("[ab].txt", "b.txt", True),
        ("[!ab].txt", "b.txt", False),
        ("[!ab].txt", "c.txt", True),
        ("[]x].txt", "].txt", True),
        ("file(1).py", "file(1).py", True),
        ("a.b", "aXb", False),  # a dot is a dot
        ("[unclosed", "[unclosed", True),
    ],
)
def test_glob_regex(pattern, path, match):
    assert bool(glob_regex(pattern).match(path)) is match


def test_glob_never_descends_into_symlinked_directories(tmp_path):
    tb = toolbox(tmp_path)
    ws = tb.paths.ws
    outdir = tmp_path / "outdir"
    outdir.mkdir()
    (outdir / "evil.py").write_text("x = 1\n")
    (ws / "real").mkdir()
    (ws / "real" / "ok.py").write_text("x = 1\n")
    os.symlink(outdir, ws / "out_link")  # a directory outside the workspace
    os.symlink(".", ws / "loop")  # a cycle
    os.symlink(ws / "real", ws / "alias")  # a directory alias inside the workspace
    os.symlink(outdir / "evil.py", ws / "file_link.py")  # a file link out of the workspace
    os.symlink(ws / "real" / "ok.py", ws / "inner_link.py")  # a file link that stays inside
    if os.path.isdir("/usr/lib"):
        os.symlink("/usr", ws / "host_usr")  # unbounded if followed: ~10 s on a normal machine
    t0 = time.monotonic()
    out = run_tool(tb, "glob", pattern="**/*.py")
    assert time.monotonic() - t0 < 3
    assert not out.is_error
    assert out.text.splitlines() == ["inner_link.py", "real/ok.py"]
    # a literal path through a link is no way in either
    assert "evil.py" not in run_tool(tb, "glob", pattern="out_link/*.py").text
    assert "evil.py" not in run_tool(tb, "glob", pattern="out_link/**/*.py").text


def test_glob_and_grep_stop_at_the_turn_deadline(tmp_path):
    tb = toolbox(tmp_path)
    ws = tb.paths.ws
    (ws / "top.py").write_text("needle\n")
    for d in ("a", "b"):
        (ws / d).mkdir()
        (ws / d / "f.py").write_text("needle\n")
    past = time.monotonic() - 1
    g = tb.dispatch("glob", {"pattern": "**/*.py"}, past)
    assert "turn time limit reached" in g.text and "a/f.py" not in g.text
    r = tb.dispatch("grep", {"pattern": "needle"}, past)
    assert "turn time limit reached" in r.text and "a/f.py" not in r.text
    assert "a/f.py" in tb.dispatch("glob", {"pattern": "**/*.py"}, time.monotonic() + 60).text


def test_edit_file_refuses_a_file_it_cannot_round_trip(tmp_path):
    tb = toolbox(tmp_path)
    ws = tb.paths.ws
    (ws / "latin1.txt").write_bytes(b"caf\xe9 old\n")
    out = run_tool(tb, "edit_file", path="latin1.txt", old_string="old", new_string="new")
    assert out.is_error and "not valid UTF-8" in out.text
    assert (ws / "latin1.txt").read_bytes() == b"caf\xe9 old\n"  # not a byte touched
    # read still works (lossily, for looking), and a UTF-8 file edits normally, CRLF intact
    assert "caf" in run_tool(tb, "read_file", path="latin1.txt").text
    (ws / "utf8.txt").write_bytes("café old\r\nline2\r\n".encode())
    ok = run_tool(tb, "edit_file", path="utf8.txt", old_string="old", new_string="new")
    assert not ok.is_error
    assert (ws / "utf8.txt").read_bytes() == "café new\r\nline2\r\n".encode()


# --------------------------------------------------------------------------- vllm-serve.sh

SERVE = Path(__file__).resolve().parent.parent / "harness" / "gpu-host" / "vllm-serve.sh"
needs_shell_tools = pytest.mark.skipif(
    not (shutil.which("bash") and shutil.which("flock")), reason="needs bash and flock"
)


def run_serve(tmp_path: Path, args: list[str], *, ip: str, pgrep: str = "exit 1") -> Any:
    """Run a copy of vllm-serve.sh with its lock moved under tmp_path and fake pgrep/ip/vllm."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    for name, body in (("pgrep", pgrep), ("ip", ip), ("fakevllm", "exit 0")):
        f = bindir / name
        f.write_text(f"#!/bin/sh\n{body}\n")
        f.chmod(0o755)
    src = SERVE.read_text()
    assert 'LOCK="${GPU_LOCK:-/tmp/gpu.lock}"' in src
    script = tmp_path / "vllm-serve.sh"
    script.write_text(src.replace('LOCK="${GPU_LOCK:-/tmp/gpu.lock}"', f"LOCK={tmp_path}/gpu.lock"))
    env = {"PATH": f"{bindir}:{os.environ['PATH']}", "VLLM_CMD": str(bindir / "fakevllm")}
    return subprocess.run(
        ["bash", str(script), *args], env=env, capture_output=True, text=True, timeout=30
    )


@needs_shell_tools
def test_vllm_serve_says_so_when_the_lan_address_lookup_fails(tmp_path):
    r = run_serve(tmp_path, ["-n"], ip="exit 2")
    assert r.returncode == 64 and "pass -H" in r.stderr  # not a silent exit 1


@needs_shell_tools
def test_vllm_serve_dry_run_prints_the_tool_calling_flags_and_the_lan_bind(tmp_path):
    ip = "echo '1.1.1.1 via 192.0.2.1 dev eth0 src 192.0.2.7 uid 1000'"
    r = run_serve(tmp_path, ["-n", "-p", "8123", "-g", "0.7"], ip=ip)
    assert r.returncode == 0, r.stderr
    for want in (
        "--enable-auto-tool-choice", "--tool-call-parser hermes", "--host 192.0.2.7",
        "--port 8123", "--gpu-memory-utilization 0.7", "Qwen/Qwen3-8B",
    ):  # fmt: skip
        assert want in r.stderr, (want, r.stderr)
    assert "0.0.0.0" not in r.stderr


@needs_shell_tools
def test_vllm_serve_refuses_while_a_vr_runtime_is_up(tmp_path):
    r = run_serve(
        tmp_path, ["-n", "-H", "192.0.2.7"], ip="exit 2", pgrep="echo '4242 monado-service'"
    )
    assert r.returncode == 75 and "refusing to start" in r.stderr
