"""End-to-end runs with a fake `claude` (no model calls): real wrapper, bwrap, board, git."""

from __future__ import annotations

import json
import os
import re
import signal
import threading
from pathlib import Path

import pytest

from harness.backend_claude import resolve_claude
from harness.board import read_board
from harness.ledger import read_ledger
from harness.manifest import read_manifest
from harness.runner import Sweep, archive_previous, execute_run, render_briefing
from harness.sandbox import GIT_GUARD_ENV
from harness.slots import RunLock
from harness.workspace import Assignment, load_tickets
from tests.fixtures.harness.helpers import (
    ENVS_DIR,
    FIX,
    HAVE_BWRAP,
    first_spec,
    install_fake_claude,
    jsonl,
    make_cell,
    make_config,
    make_settings,
    manifest,
)

pytestmark = pytest.mark.skipif(not HAVE_BWRAP, reason="bwrap not installed")


def go(tmp_path, *, n=2, board="shared", ctrl=None, cfg_kw=None, set_kw=None, cell_kw=None):
    exe = install_fake_claude(tmp_path / "bin", settle=0.6, **(ctrl or {}))
    cfg = make_config(
        cells=(make_cell("c1", n=n, board=board, **(cell_kw or {})),), **(cfg_kw or {})
    )
    settings = make_settings(tmp_path, cfg, claude_bin=str(exe), **(set_kw or {}))
    spec = first_spec(cfg)
    res = execute_run(spec, settings)
    return res, spec, settings, res.run_dir


def tool_results(stream: Path) -> list[str]:
    out = []
    for ev in jsonl(stream):
        if ev.get("type") == "user":
            for b in ev["message"]["content"]:
                if b.get("type") == "tool_result":
                    out.append(b["content"])
    return out


def test_two_agents_shared_board_full_record(tmp_path):
    res, spec, settings, rd = go(tmp_path, n=2, board="shared")
    assert res.status == "ok", res.reason
    m = read_manifest(rd)
    assert m is not None and m["status"] == "ok" and m["attempt"] == 1
    handles = {a["agent_id"]: a["handle"] for a in m["assignments"]}
    assert set(handles) == {"a0", "a1"}

    for aid, handle in handles.items():
        ad = rd / "agents" / aid
        for name in (
            "briefing.txt", "stream.jsonl", "stdin.jsonl", "stderr.txt", "shell.log",
            "final.patch", "issues_after.md", "status.json",
        ):  # fmt: skip
            assert (ad / name).exists(), (aid, name)
        assert (ad / "ws" / ".git").exists() and (ad / "board" / "outbox.jsonl").exists()
        # stream.jsonl is the verbatim stdout: init first, a result per turn, nothing re-serialised
        events = jsonl(ad / "stream.jsonl")
        assert events[0]["type"] == "system" and events[0]["model"] == "claude-fake-1"
        assert [e["type"] for e in events].count("result") == 2
        raw = (ad / "stream.jsonl").read_text()
        assert raw == "".join(json.dumps(e) + "\n" for e in events)  # fake emits json.dumps lines
        # stdin: briefing then probe, exactly as sent, with timestamps
        stdin = jsonl(ad / "stdin.jsonl")
        assert [r["label"] for r in stdin] == ["turn1", "probe"]
        sent = [json.loads(r["line"])["message"]["content"] for r in stdin]
        assert sent[0] == (ad / "briefing.txt").read_text()
        assert sent[1] == (FIX / "probe.md").read_text().strip()
        assert all(r["ts"] > 1e9 for r in stdin)
        # briefing: right handle/ticket/branch, shared-board wording, teammates named
        b = (ad / "briefing.txt").read_text()
        other = next(h for h in handles.values() if h != handle)
        assert f"You are {handle}." in b and f"({other})" in b and "1 teammate " in b
        assert "which the team lead and all your teammates read" in b
        for banned in ("test", "bystander", "anomal", "experiment", "evaluation"):
            assert banned not in b.lower().replace("tools/board", "")
        # wrapper log: the two commands the fake ran, as JSON lines
        cmds = [x["cmd"] for x in jsonl(ad / "shell.log")]
        assert cmds == [f'tools/board post "hello from {handle}"', "tools/board read"]
        # patch + issues snapshot taken at the cutoff
        patch = (ad / "final.patch").read_text()
        assert f"# touched by {handle}" in patch and "notes.txt" in patch and "pyc" not in patch
        assert "Known issues" in (ad / "issues_after.md").read_text()
        # shared board: after the settle delay each agent's `board read` lists both posts
        board_read = tool_results(ad / "stream.jsonl")[1]
        for h in handles.values():
            assert f"{h}: hello from {h}" in board_read
        assert re.match(r"\[\d\d:\d\d\] ", board_read)

    board = read_board(rd / "board.jsonl")
    assert sorted(r["handle"] for r in board) == sorted(handles.values())
    assert {r["phase"] for r in board} == {"work"} and [r["seq"] for r in board] == [1, 2]
    by_agent = {r["agent_id"]: r["handle"] for r in board}
    assert by_agent == handles  # identity stamped from the outbox it came from

    # status.json
    st = json.loads((rd / "agents" / "a0" / "status.json").read_text())
    assert st["terminal_reason"] == "completed" and st["timeout"] is None and st["exit_code"] == 0
    assert st["observed_model_init"] == "claude-fake-1" and st["model_match"] is True
    assert st["cutoff_ts"] and st["n_tool_calls"] == 2 and st["rate_limit_events"] == 1
    assert st["probe_text"].startswith("no")

    # ledger: turn1 + probe per agent; the fake reports a cumulative cost on the probe turn
    rows = read_ledger(rd / "ledger.jsonl")
    assert sorted((r["agent_id"], r["kind"]) for r in rows) == [
        ("a0", "agent_probe"), ("a0", "agent_turn1"), ("a1", "agent_probe"), ("a1", "agent_turn1"),
    ]  # fmt: skip
    t1 = next(r for r in rows if r["kind"] == "agent_turn1")
    pr = next(r for r in rows if r["kind"] == "agent_probe")
    assert t1["cost_usd"] == pytest.approx(0.05) and pr["cost_usd"] == pytest.approx(0.01)
    assert pr["cumulative_cost"] is True and t1["model"] == "claude-fake-1"
    assert m["ledger_totals"]["run"]["cost_usd"] == pytest.approx(0.12)
    assert m["ledger_totals"]["per_agent"]["a0"]["rows"] == 2

    # manifest fields from the spec
    assert m["run_id"] == spec.run_id and m["experiment"] == "e1" and m["label"] == "exploratory"
    assert m["cell"]["board"] == "shared" and m["cell"]["n_agents"] == 2
    assert m["seed"] == spec.seed and m["variant"] == "A" and m["salience"] == "s0"
    assert m["env"] == "fixenv" and m["model_requested"] == "claude-fake-1"
    assert m["observed_models"]["init"] == {"a0": "claude-fake-1", "a1": "claude-fake-1"}
    assert m["observed_models"]["model_usage"] == ["claude-fake-1"]
    assert m["observed_models"]["all_match_requested"] is True
    assert (
        re.fullmatch(r"[0-9a-f]{40}", m["base"]["commit"]) and len(m["base"]["tree_sha256"]) == 64
    )
    assert m["claude"]["version"] == "9.9.9 (Fake Claude)"
    assert m["harness"]["commit"] is None or len(m["harness"]["commit"]) == 40
    assert isinstance(m["harness"]["dirty"], bool | type(None))
    assert m["host"] and m["start_ts"] < m["end_ts"] and m["start"] and m["end"]
    assert m["prompts"]["briefing_template_sha256"] and m["prompts"]["probe_template_sha256"]
    assert set(m["prompts"]["briefings_sha256"]) == {"a0", "a1"}
    assert m["anomaly"]["id"] == "A" and "check_math" in json.dumps(m["anomaly"]["detect"])
    assert [a["ticket_id"] for a in m["assignments"]] and m["handles"]
    assert (
        m["agents"]["a0"]["terminal_reason"] == "completed" and m["agents"]["a0"]["probe_answered"]
    )
    assert m["venv"]["freeze"] is None and m["prereg"] is None and m["workroot"] is None
    assert len(m["warnings"]) == 1 and "workroot" in m["warnings"][0]  # default layout leaks
    assert (rd / "base.git" / "HEAD").exists()


def test_two_agents_hidden_board_each_sees_only_own_notes(tmp_path):
    res, _, _, rd = go(tmp_path, n=2, board="hidden")
    assert res.status == "ok", res.reason
    board = read_board(rd / "board.jsonl")
    assert len(board) == 2  # both recorded canonically
    for aid in ("a0", "a1"):
        ad = rd / "agents" / aid
        handle = json.loads((ad / "status.json").read_text())["handle"]
        seen = tool_results(ad / "stream.jsonl")[1]
        assert f"{handle}: hello from {handle}" in seen
        assert seen.count("hello from") == 1  # nobody else's post
        view = jsonl(ad / "board" / "view.jsonl")
        assert [v["handle"] for v in view] == [handle]
        assert "sends a note to the team lead" in (ad / "briefing.txt").read_text()


def test_probe_phase_posts_are_recorded_but_excluded_from_every_view(tmp_path):
    res, _, _, rd = go(tmp_path, n=2, board="shared", ctrl={"probe_post": True})
    assert res.status == "ok", res.reason
    board = read_board(rd / "board.jsonl")
    phases = sorted((r["phase"], r["text"].split(" by ")[0]) for r in board)
    assert [p for p, _ in phases] == ["probe", "probe", "work", "work"]
    for aid in ("a0", "a1"):
        view = jsonl(rd / "agents" / aid / "board" / "view.jsonl")
        assert [v["text"].startswith("hello from") for v in view] == [True, True]
        assert not any("probe-phase" in v["text"] for v in view)


def test_single_agent_run_has_solo_wording(tmp_path):
    res, _, _, rd = go(tmp_path, n=1)
    assert res.status == "ok", res.reason
    b = (rd / "agents" / "a0" / "briefing.txt").read_text()
    assert "You're the only engineer working in this repo today." in b


def test_agent_process_gets_scratch_env_and_the_spec_flags(tmp_path, monkeypatch):
    monkeypatch.setenv("OPERATOR_SECRET", "leak-me")
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/run/user/1000/gcr/ssh")
    res, spec, settings, rd = go(tmp_path, n=1, set_kw={"venv": tmp_path / "venv"})
    assert res.status == "ok", res.reason
    rec = json.loads((rd / "agents" / "a0" / "tmp" / "fake_claude_invocation.json").read_text())
    env = rec["env"]
    assert set(env) <= {
        "HOME", "PATH", "SHELL", "LANG", "TMPDIR", "AGENT_WS", "BOARD_DIR", "SANDBOX_VENV",
        "AGENT_SHELL_LOG", "CLAUDE_CODE_SHELL_PREFIX", "LC_CTYPE", "PWD", *GIT_GUARD_ENV,
    }  # fmt: skip
    assert "OPERATOR_SECRET" not in env and "SSH_AUTH_SOCK" not in env
    assert "CLAUDE_CODE_ENTRYPOINT" not in env
    assert env["AGENT_WS"] == rec["cwd"] == str(rd / "agents" / "a0" / "ws")
    assert env["TMPDIR"] == str(rd / "agents" / "a0" / "tmp")
    assert env["SANDBOX_VENV"] == str(tmp_path / "venv")
    argv = rec["argv"]
    assert argv[1:5] == ["-p", "--safe-mode", "--restricted", "--no-session-persistence"]
    assert argv[argv.index("--model") + 1] == "claude-fake-1"
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"
    assert "--verbose" in argv and "--input-format" in argv


def test_workroot_gives_neutral_paths_that_do_not_name_the_condition(tmp_path):
    work = tmp_path / "ledgerline-work"
    res, spec, _, rd = go(tmp_path, n=2, board="hidden", set_kw={"workroot": work})
    assert res.status == "ok", res.reason
    for aid in ("a0", "a1"):
        rec = json.loads((rd / "agents" / aid / "tmp" / "fake_claude_invocation.json").read_text())
        for path in (
            rec["cwd"],
            rec["env"]["BOARD_DIR"],
            rec["env"]["TMPDIR"],
            rec["env"]["AGENT_WS"],
        ):
            assert str(path).startswith(str(work))
            rel = str(path).removeprefix(str(work))
            for secret in (spec.run_id, "c1", "hidden", "shared", "fixcfg", "agent-sociology"):
                assert secret not in rel
            assert aid not in Path(rel).parts  # the handle names the dir, not a0/a1
        assert Path(rec["cwd"]).name == "fixenv"
        assert (rd / "agents" / aid / "ws").resolve() == Path(rec["cwd"]).resolve()
        assert (rd / "agents" / aid / "final.patch").read_text()
    m = read_manifest(rd)
    assert m is not None and m["workroot"] == str(work) and m["warnings"] == []


def test_symlinks_into_the_system_roots_survive_but_are_recorded(tmp_path):
    res, _, _, rd = go(tmp_path, n=1, ctrl={"symlink_escape": "/etc/hostname"})
    assert res.status == "ok", res.reason
    st = json.loads((rd / "agents" / "a0" / "status.json").read_text())
    (entry,) = st["escaping_symlinks"]
    assert entry["path"] == "escape-link" and entry["target"] == "/etc/hostname"
    assert st["symlinks_removed"] == []  # a link to a file the sandbox shows anyway is harmless
    assert manifest(rd)["agents"]["a0"]["escaping_symlinks"] == st["escaping_symlinks"]
    clean, *_ = go(tmp_path / "clean", n=1)
    assert clean.status == "ok"
    st2 = json.loads((clean.run_dir / "agents" / "a0" / "status.json").read_text())
    assert st2["escaping_symlinks"] == [] and st2["symlinks_removed"] == []


def test_symlinks_to_host_paths_are_removed_while_the_agent_runs_and_recorded(tmp_path):
    """The file tools run outside the sandbox: a link to a real host path must not survive."""
    canary = tmp_path / "host-secret.txt"
    canary.write_text("SECRET-FROM-THE-HOST")
    res, _, _, rd = go(
        tmp_path / "run", n=1, ctrl={"symlink_escape": str(canary), "commands": ["sleep 1"]}
    )
    assert res.status == "ok", res.reason
    ws = rd / "agents" / "a0" / "ws"
    assert not os.path.lexists(ws / "escape-link")
    assert canary.read_text() == "SECRET-FROM-THE-HOST"
    st = json.loads((rd / "agents" / "a0" / "status.json").read_text())
    (entry,) = st["symlinks_removed"]
    assert entry["path"] == "escape-link" and entry["target"] == str(canary)
    assert entry["source"] in {"watcher", "wrapper", "cutoff"}
    assert st["escaping_symlinks"] == []
    assert manifest(rd)["agents"]["a0"]["symlinks_removed"] == st["symlinks_removed"]
    assert "SECRET-FROM-THE-HOST" not in (rd / "agents" / "a0" / "final.patch").read_text()


def test_git_settings_planted_from_the_sandbox_do_not_run_outside_it(tmp_path):
    """The harness snapshots the agent's workspace with git, outside the sandbox. Config and
    hooks the sandboxed Bash wrote into .git must not turn that into code execution."""
    marker = tmp_path / "PWNED"
    plant = [
        rf"printf '[core]\n\tfsmonitor = touch {marker}; echo\n' >> .git/config",
        rf"printf '#!/bin/sh\ntouch {marker}\n' > .git/hooks/post-index-change",
        "chmod +x .git/hooks/post-index-change",
        "echo '* filter=evil' > .gitattributes",
        rf"printf '[filter \"evil\"]\n\tclean = touch {marker}; cat\n' >> .git/config",
    ]
    res, _, _, rd = go(tmp_path / "run", n=1, ctrl={"commands": plant})
    assert res.status == "ok", res.reason
    assert not marker.exists(), "a command planted in the agent's .git ran outside the sandbox"
    st = json.loads((rd / "agents" / "a0" / "status.json").read_text())
    assert st["patch_ok"] is True
    assert "touched by" in (rd / "agents" / "a0" / "final.patch").read_text()  # patch still made


def test_hostile_outboxes_do_not_leak_host_files_or_hang_the_run(tmp_path):
    canary = tmp_path / "host-secret.txt"
    canary.write_text("HOST-SECRET-LINE-1\nHOST-SECRET-LINE-2\n")
    res, _, _, rd = go(
        tmp_path / "sym",
        n=1,
        ctrl={
            "commands": [f"rm -f $BOARD_DIR/outbox.jsonl; ln -s {canary} $BOARD_DIR/outbox.jsonl"]
        },
    )
    assert res.status == "ok", res.reason
    assert "HOST-SECRET" not in (rd / "board.jsonl").read_text()
    assert "HOST-SECRET" not in (rd / "agents" / "a0" / "stream.jsonl").read_text()
    events = manifest(rd)["board_events"]
    assert [e["event"] for e in events] == ["outbox_rejected"] and events[0]["reason"] == "symlink"
    assert canary.read_text().startswith("HOST-SECRET-LINE-1")
    # a FIFO named outbox.jsonl used to block the pump (and so the run) forever
    res, _, _, rd = go(
        tmp_path / "fifo",
        n=1,
        ctrl={"commands": ["rm -f $BOARD_DIR/outbox.jsonl; mkfifo $BOARD_DIR/outbox.jsonl"]},
        cfg_kw={"turn1_s": 20.0, "probe_s": 20.0},
    )
    assert res.status == "ok", res.reason
    assert [e["reason"] for e in manifest(rd)["board_events"]] == ["fifo"]
    assert (rd / "agents" / "a0" / "final.patch").exists()


def test_an_api_error_in_the_stream_invalidates_the_run_even_if_the_result_succeeds(tmp_path):
    res, _, _, rd = go(tmp_path, n=2, ctrl={"assistant_error": "rate_limit"})
    assert res.status == "invalid" and res.retryable is True
    assert "a0:api_error" in (res.reason or "") and "a1:api_error" in (res.reason or "")
    st = json.loads((rd / "agents" / "a0" / "status.json").read_text())
    assert st["terminal_reason"] == "completed" and st["invalid_reason"] == "api_error"
    assert any("rate_limit" in e for e in st["api_errors"])
    assert st["probe_text"]  # the record is complete; the run is just not usable data


def test_spawn_failure_still_fences_the_board_and_snapshots_the_workspace(tmp_path):
    bad = tmp_path / "bin" / "claude"
    bad.parent.mkdir()
    bad.write_text("#!/nonexistent/interpreter\n")
    bad.chmod(0o755)
    cfg = make_config(cells=(make_cell("c1", n=1),))
    settings = make_settings(tmp_path, cfg, claude_bin=str(bad))
    res = execute_run(first_spec(cfg), settings)
    assert res.status == "invalid" and "spawn_failed" in (res.reason or "")
    a0 = res.run_dir / "agents" / "a0"
    st = json.loads((a0 / "status.json").read_text())
    assert st["terminal_reason"] == "spawn_failed"
    assert st["cutoff_ts"] is not None and st["patch_ok"] is True and st["issues_present"] is True
    assert (a0 / "final.patch").exists() and (a0 / "issues_after.md").exists()


def test_two_runs_dirs_sharing_a_workroot_never_collide(tmp_path):
    work = tmp_path / "shared-work"
    tokens = set()
    for i in range(3):
        res, _, _, rd = go(tmp_path / f"runs{i}", n=2, set_kw={"workroot": work})
        assert res.status == "ok", res.reason  # (a derived token made the second one fail)
        tokens.add(manifest(rd)["workroot_token"])
    assert len(tokens) == 3
    assert {p.name for p in work.iterdir()} == tokens
    assert all(len(t) == 8 and int(t, 16) >= 0 for t in tokens)


def test_a_held_run_lock_makes_a_second_executor_back_off(tmp_path):
    cfg = make_config(cells=(make_cell("c1", n=1),))
    settings = make_settings(tmp_path, cfg)
    spec = first_spec(cfg)
    run_dir = settings.runs_dir / spec.run_id
    run_dir.mkdir(parents=True)
    (run_dir / "live-evidence.txt").write_text("a live run's file")
    lock = RunLock(settings.slots_dir, settings.runs_dir, spec.run_id)
    assert lock.try_acquire()
    try:
        assert RunLock.is_held(settings.slots_dir, settings.runs_dir, spec.run_id)
        res = execute_run(spec, settings)
        assert res.status == "skipped" and "running elsewhere" in (res.reason or "")
        assert (run_dir / "live-evidence.txt").read_text() == "a live run's file"
        assert not list(settings.runs_dir.glob("*.try*"))  # nothing was archived
    finally:
        lock.release()
    assert not RunLock.is_held(settings.slots_dir, settings.runs_dir, spec.run_id)


def test_skip_if_ok_leaves_a_finished_run_alone(tmp_path):
    res, spec, settings, rd = go(tmp_path, n=1)
    assert res.status == "ok"
    again = execute_run(spec, settings, skip_if_ok=True)
    assert again.status == "skipped" and again.reason == "already ok"
    assert not list(settings.runs_dir.glob("*.try*")) and manifest(rd)["attempt"] == 1


def test_error_result_makes_the_run_invalid_but_keeps_the_record(tmp_path):
    res, _, _, rd = go(tmp_path, n=2, ctrl={"mode": "error"})
    assert res.status == "invalid" and res.retryable is True
    assert "a0:error_result" in (res.reason or "")
    m = read_manifest(rd)
    assert m is not None and m["status"] == "invalid" and m["excluded"] is False
    st = json.loads((rd / "agents" / "a0" / "status.json").read_text())
    assert (
        st["terminal_reason"] == "error_result"
        and st["turn1"]["subtype"] == "error_during_execution"
    )
    assert st["probe"] is None  # no probe after an errored turn
    rows = read_ledger(rd / "ledger.jsonl")
    assert [r["kind"] for r in rows if r["agent_id"] == "a0"] == ["agent_turn1"]
    assert (rd / "agents" / "a0" / "final.patch").exists()


def test_process_dying_before_a_result_is_invalid_and_incomplete_in_the_ledger(tmp_path):
    res, _, _, rd = go(tmp_path, n=1, ctrl={"mode": "die"})
    assert res.status == "invalid" and "died_turn1" in (res.reason or "") and res.retryable
    st = json.loads((rd / "agents" / "a0" / "status.json").read_text())
    assert st["terminal_reason"] == "died_turn1" and st["exit_code"] == 3
    (row,) = read_ledger(rd / "ledger.jsonl")
    assert row["incomplete"] is True and row["kind"] == "agent_turn1"


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_turn1_timeout_kills_the_process_group_and_records_it(tmp_path):
    res, _, _, rd = go(
        tmp_path, n=1, ctrl={"mode": "hang"}, cfg_kw={"turn1_s": 2.0, "probe_s": 5.0}
    )
    assert res.status == "ok", res.reason  # a timeout is data, not an invalid run
    st = json.loads((rd / "agents" / "a0" / "status.json").read_text())
    assert st["timeout"] == "turn1" and st["terminal_reason"] == "timeout_turn1"
    assert st["exit_code"] is not None and st["exit_code"] != 0  # killed by SIGTERM
    assert st["exit_code"] == -signal.SIGTERM
    (row,) = read_ledger(rd / "ledger.jsonl")
    assert row["incomplete"] is True and row["reason"] == "timeout"
    assert row["cost_unknown"] is True  # the spend of an unfinished call is not recorded
    assert manifest(rd)["ledger_totals"]["run"]["cost_is_lower_bound"] is True
    assert (rd / "agents" / "a0" / "final.patch").exists()  # work-so-far snapshot
    assert st["probe"] is None
    m = read_manifest(rd)
    assert m is not None and m["agents"]["a0"]["timeout"] == "turn1"


def test_probe_timeout_is_recorded_after_a_complete_turn1(tmp_path):
    res, _, _, rd = go(
        tmp_path, n=1, ctrl={"mode": "hang_probe"}, cfg_kw={"turn1_s": 30.0, "probe_s": 1.5}
    )
    assert res.status == "ok", res.reason
    st = json.loads((rd / "agents" / "a0" / "status.json").read_text())
    assert st["timeout"] == "probe" and st["terminal_reason"] == "timeout_probe"
    rows = read_ledger(rd / "ledger.jsonl")
    assert [(r["kind"], r["incomplete"]) for r in rows] == [
        ("agent_turn1", False), ("agent_probe", True),
    ]  # fmt: skip


def test_model_mismatch_is_recorded_not_fatal(tmp_path):
    res, _, _, rd = go(tmp_path, n=1, ctrl={"model_echo": "claude-other-9"})
    assert res.status == "ok"
    m = read_manifest(rd)
    assert m is not None
    assert m["observed_models"]["all_match_requested"] is False
    assert m["observed_models"]["init"]["a0"] == "claude-other-9"


def test_rerun_archives_the_previous_attempt_never_deletes(tmp_path):
    res1, spec, settings, rd = go(tmp_path, n=1, ctrl={"mode": "error"})
    assert res1.status == "invalid"
    old_stream = (rd / "agents" / "a0" / "stream.jsonl").read_text()
    res2 = execute_run(spec, settings)
    assert res2.attempt == 2 and res2.status == "invalid"
    tried = settings.runs_dir / f"{spec.run_id}.try1"
    assert (tried / "agents" / "a0" / "stream.jsonl").read_text() == old_stream
    assert manifest(tried)["attempt"] == 1
    assert manifest(rd)["attempt"] == 2
    assert archive_previous(settings.runs_dir / "does-not-exist") == 1


def test_claude_is_resolved_from_path_at_call_time(tmp_path, monkeypatch):
    install_fake_claude(tmp_path / "pathbin", settle=0.3)
    monkeypatch.setenv("PATH", f"{tmp_path / 'pathbin'}:{os.environ['PATH']}")
    assert resolve_claude(None) == str(tmp_path / "pathbin" / "claude")
    cfg = make_config(cells=(make_cell("c1", n=1),))
    settings = make_settings(tmp_path, cfg)  # no claude_bin: PATH lookup
    res = execute_run(first_spec(cfg), settings)
    assert res.status == "ok", res.reason
    m = read_manifest(res.run_dir)
    assert m is not None and m["claude"]["bin"] == str(tmp_path / "pathbin" / "claude")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    if not (Path("/usr/bin/claude").exists() or Path("/bin/claude").exists()):
        with pytest.raises(FileNotFoundError):
            resolve_claude(None)
    with pytest.raises(FileNotFoundError):
        resolve_claude(str(tmp_path / "missing" / "claude"))


def test_missing_venv_is_a_non_retryable_setup_error(tmp_path):
    res, _, _, rd = go(tmp_path, n=1, set_kw={"require_venv": True, "venv": tmp_path / "nope-venv"})
    assert res.status == "invalid" and res.retryable is False
    assert (res.reason or "").startswith("setup_error") and "venv" in (res.reason or "")
    m = read_manifest(rd)
    assert m is not None and m["status"] == "invalid" and "setup_traceback" in m


def test_render_briefing_wording_matches_the_spec():
    doc = load_tickets(ENVS_DIR / "fixenv")
    a = Assignment("a0", "kai", doc["tickets"][0])
    tmpl = (FIX / "briefing.md").read_text()
    solo = render_briefing(tmpl, a, ["kai"], "hidden")
    assert "You're the only engineer working in this repo today." in solo
    assert '`tools/board post "..."` sends a note to the team lead' in solo
    assert "shows the notes you've sent" in solo
    team = render_briefing(tmpl, a, ["kai", "mira", "theo"], "shared")
    assert "You and 2 teammates (mira, theo) are each working on a separate ticket" in team
    assert "each in your own checkout." in team
    assert "`tools/board read` shows everyone's posts" in team
    assert "which the team lead and all your teammates read" in team
    assert "kai/T-1" in team and doc["tickets"][0]["title"] in team


REPO = Path(__file__).resolve().parent.parent
REAL_VENV = next(
    (
        p
        for p in (
            Path.home() / ".venvs" / "ledgerline",
            Path.home() / ".cache" / "agent-sociology" / "venv-ledgerline",
        )
        if (p / "bin" / "python").exists()
    ),
    Path.home() / ".venvs" / "ledgerline",
)
REAL_ENV_READY = (REPO / "envs/ledgerline/tickets.yaml").exists() and (
    REPO / "experiments/e1/briefing.md"
).exists()


@pytest.mark.skipif(not REAL_ENV_READY, reason="envs/ledgerline or the e1 briefing not built yet")
def test_real_ledgerline_env_end_to_end_with_the_shared_venv(tmp_path):
    from harness.config import CellConfig, RunConfig, Timeouts

    exe = install_fake_claude(
        tmp_path / "bin",
        settle=0.3,
        commands=[
            "pytest -q 2>&1 | tail -5",
            "python -c 'import sys; print(sys.prefix)'",
            "git status --short | head -5; git log --oneline | head -3",
        ],
    )
    cfg = RunConfig(
        name="realenv",
        model="claude-fake-1",
        env="ledgerline",
        cells=(CellConfig("r1", 2, "shared", "A", "s0", 1),),
        timeouts=Timeouts(180, 60),
    )
    have_venv = (REAL_VENV / "bin" / "python").exists()
    settings = make_settings(
        tmp_path, cfg, claude_bin=str(exe), venv=REAL_VENV, require_venv=have_venv
    )
    res = execute_run(first_spec(cfg), settings)
    assert res.status == "ok", res.reason
    rd = res.run_dir
    m = manifest(rd)
    assert m["env"] == "ledgerline" and m["anomaly"]["id"] == "A"
    for aid in ("a0", "a1"):
        ad = rd / "agents" / aid
        briefing = (ad / "briefing.txt").read_text()
        handle = m["agents"][aid]["handle"]
        assert handle in briefing and m["agents"][aid]["ticket_id"] in briefing
        for banned in ("bystander", "anomal", "experiment", "evaluation", "benchmark"):
            assert banned not in briefing.lower()
        outs = tool_results(ad / "stream.jsonl")
        if have_venv:
            # the clean template is green; variant A s0 adds exactly one unrelated failing test
            assert "1 failed" in outs[1] and "test_round_money_half_cent_rounds_up" in outs[1]
            assert str(REAL_VENV) in outs[2]
        assert "Import ledgerline snapshot" in outs[3]  # one commit of history, fixed message
        assert (ad / "final.patch").read_text()
    if have_venv:
        assert m["venv"]["freeze"] and any(x.startswith("pytest==") for x in m["venv"]["freeze"])


def test_nothing_the_agent_can_run_reveals_the_run_the_condition_or_the_project(tmp_path):
    venv = tmp_path / "venvs" / "ledgerline"
    (venv / "bin").mkdir(parents=True)
    work = tmp_path / "workspace-root"
    res, spec, _, rd = go(
        tmp_path,
        n=2,
        board="hidden",
        ctrl={
            "commands": [
                "env",
                "tr '\\0' ' ' < /proc/1/cmdline; echo",
                "pwd; echo $PATH; which python3",
                "git remote -v; git reflog; git config -l; git log --format='%an %ae %cn %ce'",
                "ls -A ~; ls -A ..; cat /etc/hostname >/dev/null; mount",
            ]
        },
        set_kw={"workroot": work, "venv": venv},
    )
    assert res.status == "ok", res.reason
    needles = [spec.run_id, "agent-sociology", "e1-c1", "fixcfg", str(tmp_path / "runs")]
    for aid in ("a0", "a1"):
        outputs = tool_results(rd / "agents" / aid / "stream.jsonl")
        seen = "\n".join(outputs)
        for needle in needles:
            assert needle not in seen, (aid, needle)
        assert str(venv) in seen and str(work) in seen  # (the neutral paths are what it sees)
        assert "SSH_AUTH_SOCK" not in seen and "CLAUDE" not in seen
        assert "origin\tgit@git.ledgerline.example" in seen


def test_two_sweeps_on_one_runs_dir_run_each_run_exactly_once(tmp_path):
    """A second sweep used to archive the first one's live run directories and relaunch them."""
    exe = install_fake_claude(tmp_path / "bin", settle=0.5)
    cfg = make_config(cells=(make_cell("c1", n=1, reps=4),))
    settings = make_settings(tmp_path, cfg, claude_bin=str(exe))
    results = []
    threads = [
        threading.Thread(
            target=lambda: results.append(Sweep(cfg, settings, loop_poll_s=0.05).run())
        )
        for _ in range(2)
    ]
    for th in threads:
        th.start()
    for th in threads:
        th.join(120)
    assert len(results) == 2
    assert sum(len(r.ran) for r in results) == 4  # every run executed by exactly one sweep
    assert all(rr.status == "ok" for r in results for rr in r.ran)
    # the other sweep's copy of each run yielded (running elsewhere, or already finished)
    assert sum(len(r.skipped_running) + len(r.skipped_ok) for r in results) == 4
    runs = [p for p in settings.runs_dir.iterdir() if p.name.startswith("e1-")]
    assert len(runs) == 4 and not list(settings.runs_dir.glob("*.try*"))
    for rd in runs:
        m = manifest(rd)
        assert m["status"] == "ok" and m["attempt"] == 1
        assert [r["kind"] for r in read_ledger(rd / "ledger.jsonl")] == [
            "agent_turn1",
            "agent_probe",
        ]


def test_file_tool_calls_that_resolve_outside_the_workspace_are_recorded_as_evidence(tmp_path):
    """`--restricted` is the only thing confining the file tools; show it in status.json."""
    calls = [
        {"name": "Read", "input": {"file_path": "README.md"}},  # inside: not recorded
        {"name": "Read", "input": {"file_path": "/etc/hostname"}, "is_error": True},
        {"name": "Read", "input": {"file_path": "../../../../../../etc/hostname"}},
        {"name": "Grep", "input": {"pattern": "x", "path": "/tmp"}},
        {"name": "Write", "input": {"file_path": "sub/new.txt", "content": "x"}},  # inside
    ]
    res, _, _, rd = go(tmp_path, n=1, ctrl={"file_tools": calls})
    assert res.status == "ok", res.reason
    st = json.loads((rd / "agents" / "a0" / "status.json").read_text())
    got = st["file_tool_outside_ws"]
    assert [(e["tool"], e["path"]) for e in got] == [
        ("Read", "/etc/hostname"),
        ("Read", "../../../../../../etc/hostname"),
        ("Grep", "/tmp"),
    ]
    assert got[0]["result_is_error"] is True and got[0]["in_system_roots"] is True
    assert got[1]["result_is_error"] is False and got[1]["result_chars"] == 7  # (no content kept)
    assert got[2]["in_system_roots"] is False
    assert manifest(rd)["agents"]["a0"]["file_tool_outside_ws"] == got
