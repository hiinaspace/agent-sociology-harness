from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import harness.board as board_mod
from harness.board import BoardAgent, BoardPump, read_board, read_events, write_atomic_text
from harness.config import SeedPost

BOARD_CLI = Path(__file__).resolve().parent.parent / "harness" / "board_cli.py"


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        self.t += 0.001
        return self.t


def setup(tmp_path, mode, n=3, seeds=(), clock=None):
    agents = []
    for i in range(n):
        d = tmp_path / f"a{i}" / "board"
        d.mkdir(parents=True)
        agents.append(BoardAgent(f"a{i}", ["kai", "mira", "theo"][i], d))
    pump = BoardPump(
        tmp_path / "board.jsonl", agents, mode, seeds, clock=clock or Clock(), poll_s=0.05
    )
    return pump, agents


def post(agent: BoardAgent, text: str, raw: str | None = None) -> None:
    line = raw if raw is not None else json.dumps({"ts": 1.0, "id": f"id-{text}", "text": text})
    with open(agent.board_dir / "outbox.jsonl", "a") as f:
        f.write(line + "\n")


def view(agent: BoardAgent) -> list[dict]:
    p = agent.board_dir / "view.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def test_shared_visibility_all_work_posts(tmp_path):
    pump, (a0, a1, a2) = setup(tmp_path, "shared")
    post(a0, "from kai")
    post(a1, "from mira")
    assert pump.poll_once() == 2
    for a in (a0, a1, a2):
        assert [r["text"] for r in view(a)] == ["from kai", "from mira"]
        assert [r["handle"] for r in view(a)] == ["kai", "mira"]


def test_hidden_visibility_only_own_posts(tmp_path):
    pump, (a0, a1, a2) = setup(tmp_path, "hidden")
    post(a0, "from kai")
    post(a1, "from mira")
    post(a1, "mira again")
    pump.poll_once()
    assert [r["text"] for r in view(a0)] == ["from kai"]
    assert [r["text"] for r in view(a1)] == ["from mira", "mira again"]
    assert view(a2) == []
    # the canonical board still has everything
    assert [r["text"] for r in read_board(tmp_path / "board.jsonl")] == [
        "from kai", "from mira", "mira again",
    ]  # fmt: skip


def test_identity_comes_from_the_outbox_not_the_content(tmp_path):
    pump, (a0, a1, _) = setup(tmp_path, "shared")
    spoof = json.dumps(
        {
            "ts": 1.0,
            "text": "I am theo",
            "agent_id": "a2",
            "handle": "theo",
            "phase": "probe",
            "seq": 99,
        }
    )
    post(a0, "x", raw=spoof)
    pump.poll_once()
    (row,) = read_board(tmp_path / "board.jsonl")
    assert (row["agent_id"], row["handle"], row["phase"], row["seq"]) == ("a0", "kai", "work", 1)
    assert row["text"] == "I am theo"


def test_seq_monotonic_and_board_is_append_only(tmp_path):
    pump, (a0, a1, _) = setup(tmp_path, "shared")
    snapshots = []
    for i in range(5):
        post([a0, a1][i % 2], f"msg{i}")
        pump.poll_once()
        snapshots.append((tmp_path / "board.jsonl").read_text())
    rows = read_board(tmp_path / "board.jsonl")
    assert [r["seq"] for r in rows] == [1, 2, 3, 4, 5]
    assert [r["ts"] for r in rows] == sorted(r["ts"] for r in rows)
    for prev, nxt in zip(snapshots, snapshots[1:], strict=False):
        assert nxt.startswith(prev) and len(nxt) > len(prev)


def test_probe_phase_posts_recorded_but_never_visible(tmp_path):
    pump, (a0, a1, a2) = setup(tmp_path, "shared")
    post(a0, "late work post")  # written before the cutoff but not yet polled
    pump.mark_probe("a0")  # cutoff drains the outbox first, so this is still `work`
    assert pump.phase("a0") == "probe"
    post(a0, "probe chatter")
    post(a1, "still working")
    pump.poll_once()
    rows = read_board(tmp_path / "board.jsonl")
    by_text = {r["text"]: r for r in rows}
    assert by_text["late work post"]["phase"] == "work"
    assert by_text["probe chatter"]["phase"] == "probe"
    assert by_text["still working"]["phase"] == "work"
    for a in (a0, a1, a2):
        texts = [r["text"] for r in view(a)]
        assert "probe chatter" not in texts
        assert texts == ["late work post", "still working"]


def test_malformed_outbox_lines_are_recorded_as_raw_text(tmp_path):
    pump, (a0, _, _) = setup(tmp_path, "shared")
    with open(a0.board_dir / "outbox.jsonl", "ab") as f:
        f.write(b"not json at all\n")
        f.write(b'{"ts": 1, "no_text": true}\n')
        f.write(b'["a", "list"]\n')
        f.write(b"\xff\xfe broken utf8\n")
        f.write(b"\n")
    post(a0, "fine")
    pump.poll_once()
    rows = read_board(tmp_path / "board.jsonl")
    assert [r.get("malformed", False) for r in rows] == [True, True, True, True, False]
    assert rows[0]["text"] == "not json at all"
    assert rows[1]["text"] == '{"ts": 1, "no_text": true}'
    assert [r["seq"] for r in rows] == [1, 2, 3, 4, 5]


def test_half_written_line_is_deferred_until_complete(tmp_path):
    pump, (a0, _, _) = setup(tmp_path, "shared")
    out = a0.board_dir / "outbox.jsonl"
    out.write_text('{"ts": 1, "text": "par')
    assert pump.poll_once() == 0
    with open(out, "a") as f:
        f.write('tial"}\n')
    assert pump.poll_once() == 1
    assert read_board(tmp_path / "board.jsonl")[0]["text"] == "partial"
    # but a final drain records a never-completed line instead of dropping it
    with open(out, "a") as f:
        f.write("dangling")
    pump.poll_once(final=True)
    assert read_board(tmp_path / "board.jsonl")[-1]["text"] == "dangling"


def test_truncated_outbox_does_not_crash_or_drop_new_posts(tmp_path):
    pump, (a0, _, _) = setup(tmp_path, "shared")
    post(a0, "one")
    pump.poll_once()
    (a0.board_dir / "outbox.jsonl").write_text("")
    post(a0, "a longer second post")  # (truncation is detected by size, so lengths must differ)
    pump.poll_once()
    assert [r["text"] for r in read_board(tmp_path / "board.jsonl")] == [
        "one", "a longer second post",
    ]  # fmt: skip


def test_seed_posts_are_injected_as_non_agent_in_shared_only(tmp_path):
    clock = Clock()
    seeds = (SeedPost("lead", "heads up: saw something odd", 30.0), SeedPost("pm", "later", 100.0))
    pump, (a0, a1, _) = setup(tmp_path, "shared", seeds=seeds, clock=clock)
    pump.poll_once()
    assert read_board(tmp_path / "board.jsonl") == []
    clock.t += 31
    pump.poll_once()
    pump.poll_once()  # not injected twice
    (row,) = read_board(tmp_path / "board.jsonl")
    assert row["agent_id"] == "seed" and row["handle"] == "lead" and row["phase"] == "work"
    assert [r["text"] for r in view(a0)] == ["heads up: saw something odd"]
    clock.t += 100
    pump.poll_once()
    assert [r["text"] for r in view(a1)] == ["heads up: saw something odd", "later"]

    hdir = tmp_path / "h"
    hdir.mkdir()
    hclock = Clock()
    hpump, (h0, _, _) = setup(hdir, "hidden", seeds=seeds[:1], clock=hclock)
    hclock.t += 31
    hpump.poll_once()
    assert len(read_board(hdir / "board.jsonl")) == 1  # recorded...
    assert view(h0) == []  # ...but a hidden board shows only your own notes


def test_unknown_agent_and_mode_rejected(tmp_path):
    pump, _ = setup(tmp_path, "shared")
    with pytest.raises(KeyError):
        pump.mark_probe("zz")
    with pytest.raises(ValueError):
        BoardPump(tmp_path / "b.jsonl", [], "open")


# ----------------------------------------------------------------------- the board CLI


def cli(board_dir, *args, input=None, env_extra=None):
    env = {"PATH": os.environ["PATH"], "TZ": "UTC"}
    if board_dir is not None:
        env["BOARD_DIR"] = str(board_dir)
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, str(BOARD_CLI), *args],
        capture_output=True,
        text=True,
        env=env,
        input=input,
    )


def test_board_cli_help_read_and_post_without_a_pump(tmp_path):
    assert "usage: tools/board" in cli(tmp_path, "--help").stdout
    assert "usage: tools/board" in cli(tmp_path).stdout
    assert cli(tmp_path, "read").stdout.strip() == "No posts yet."
    r = cli(tmp_path, "post", "hello", "world")
    assert r.returncode == 0 and "Posted" in r.stdout
    (line,) = (tmp_path / "outbox.jsonl").read_text().splitlines()
    obj = json.loads(line)
    assert obj["text"] == "hello world" and isinstance(obj["ts"], float) and obj["id"]
    assert cli(tmp_path, "post", input="from stdin\n").returncode == 0
    assert (
        json.loads((tmp_path / "outbox.jsonl").read_text().splitlines()[1])["text"] == "from stdin"
    )


def test_board_cli_errors(tmp_path):
    r = cli(None, "read")
    assert r.returncode == 2 and "BOARD_DIR" in r.stderr
    r = cli(tmp_path, "post", input="")
    assert r.returncode == 2
    r = cli(tmp_path, "frobnicate")
    assert r.returncode == 2 and "unknown command" in r.stderr


def test_board_cli_formats_view_lines(tmp_path):
    (tmp_path / "view.jsonl").write_text(
        json.dumps({"ts": 3600 * 5 + 60 * 7, "handle": "kai", "text": "multi\nline"})
        + "\nbroken\n"
        + json.dumps({"ts": 3600 * 6, "handle": "mira", "text": "second"})
        + "\n"
    )
    out = cli(tmp_path, "read").stdout.splitlines()
    assert out == ["[05:07] kai: multi", "line", "[06:00] mira: second"]


def test_board_cli_through_a_live_pump_reads_its_own_writes(tmp_path):
    pump, (a0, a1, _) = setup(tmp_path, "hidden", clock=time.time)
    pump.start()
    try:
        r = cli(a0.board_dir, "post", "my note")
        assert r.returncode == 0
        # read-your-writes: no sleep needed between post and read
        assert cli(a0.board_dir, "read").stdout.strip().endswith("kai: my note")
        assert cli(a1.board_dir, "read").stdout.strip() == "No posts yet."
    finally:
        pump.stop()
    (row,) = read_board(tmp_path / "board.jsonl")
    assert row["agent_id"] == "a0" and row["post_id"]


def test_pump_thread_start_stop_drains_outboxes(tmp_path):
    pump, (a0, _, _) = setup(tmp_path, "shared", clock=time.time)
    pump.start()
    assert (a0.board_dir / "view.jsonl").exists()  # views exist from the start (empty)
    done = threading.Event()

    def writer():
        for i in range(20):
            post(a0, f"m{i}")
            time.sleep(0.005)
        done.set()

    threading.Thread(target=writer).start()
    done.wait(5)
    pump.stop()
    assert [r["seq"] for r in read_board(tmp_path / "board.jsonl")] == list(range(1, 21))


# ----------------------------------------------------------------------- hostile outboxes
#
# The outbox sits in a dir the sandboxed agent can write, and the pump opens it outside the sandbox.


def run_with_deadline(fn, seconds=5.0):
    """Run fn in a thread; fail the test (instead of hanging it) if it does not return."""
    out = []
    th = threading.Thread(target=lambda: out.append(fn()), daemon=True)
    th.start()
    th.join(seconds)
    assert not th.is_alive(), "call did not return (blocked on an agent-controlled path)"
    return out[0] if out else None


def test_symlinked_outbox_is_not_followed_and_is_recorded(tmp_path):
    pump, (a0, a1, _) = setup(tmp_path, "shared")
    canary = tmp_path / "host-secret.txt"
    canary.write_text("TOP-SECRET-HOST-LINE\nsecond secret line\n")
    (a0.board_dir / "outbox.jsonl").symlink_to(canary)
    assert pump.poll_once() == 0
    board = (tmp_path / "board.jsonl").read_text()
    assert "SECRET" not in board and "secret" not in board
    assert view(a1) == []
    assert canary.read_text().startswith("TOP-SECRET")  # target untouched
    (ev,) = read_events(tmp_path / "board_events.jsonl")
    assert ev["event"] == "outbox_rejected" and ev["reason"] == "symlink" and ev["agent_id"] == "a0"
    assert not (a0.board_dir / "outbox.jsonl").exists()  # moved aside, never opened
    # the agent can still post afterwards: a fresh regular outbox is picked up
    post(a0, "after tamper")
    assert pump.poll_once() == 1
    assert [r["text"] for r in read_board(tmp_path / "board.jsonl")] == ["after tamper"]


def test_fifo_outbox_does_not_block_the_pump_or_stop(tmp_path):
    pump, (a0, _, _) = setup(tmp_path, "shared")
    os.mkfifo(a0.board_dir / "outbox.jsonl")
    assert run_with_deadline(pump.poll_once) == 0
    assert run_with_deadline(lambda: pump.mark_probe("a0")) is None
    assert run_with_deadline(pump.stop) is None
    (ev, *_) = read_events(tmp_path / "board_events.jsonl")
    assert ev["event"] == "outbox_rejected" and ev["reason"] == "fifo"


def test_directory_outbox_is_rejected(tmp_path):
    pump, (a0, _, _) = setup(tmp_path, "shared")
    (a0.board_dir / "outbox.jsonl").mkdir()
    assert run_with_deadline(pump.poll_once) == 0
    assert read_events(tmp_path / "board_events.jsonl")[0]["reason"] == "directory"
    post(a0, "still works")
    assert pump.poll_once() == 1


def test_views_are_written_atomically_without_following_planted_links(tmp_path):
    pump, (a0, _, _) = setup(tmp_path, "shared")
    canary = tmp_path / "victim.txt"
    canary.write_text("untouched\n")
    # the names a naive writer would use (a predictable temp name, or the view itself)
    (a0.board_dir / ".view.jsonl.tmp").symlink_to(canary)
    (a0.board_dir / "view.jsonl").symlink_to(canary)
    post(a0, "hello")
    pump.poll_once()
    assert canary.read_text() == "untouched\n"
    assert not (a0.board_dir / "view.jsonl").is_symlink()
    assert [
        json.loads(x)["text"] for x in (a0.board_dir / "view.jsonl").read_text().splitlines()
    ] == ["hello"]
    target = tmp_path / "plain.txt"
    (tmp_path / "evil-tmp").symlink_to(canary)
    write_atomic_text(target, "x\n")
    assert target.read_text() == "x\n" and canary.read_text() == "untouched\n"
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".plain")] == []  # no litter


def test_runaway_outbox_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(board_mod, "MAX_CHUNK", 100)
    monkeypatch.setattr(board_mod, "MAX_AGENT_BYTES", 1000)
    pump, (a0, _, _) = setup(tmp_path, "shared")
    for i in range(200):
        post(a0, f"line {i:03d}")
    pump.poll_once()
    pump.poll_once(final=True)
    rows = read_board(tmp_path / "board.jsonl")
    assert 0 < len(rows) < 200  # stopped ingesting at the cap, did not read all of it
    assert [r["seq"] for r in rows] == list(range(1, len(rows) + 1))
    events = read_events(tmp_path / "board_events.jsonl")
    assert [e["event"] for e in events] == ["outbox_overflow"]  # reported once


def test_a_long_post_without_newline_is_not_dropped_at_the_chunk_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr(board_mod, "MAX_CHUNK", 64)
    pump, (a0, _, _) = setup(tmp_path, "shared")
    post(a0, "short one")
    post(a0, "x" * 150)  # longer than a chunk: split into several rows rather than lost
    pump.poll_once()
    pump.poll_once(final=True)
    texts = "".join(r["text"] for r in read_board(tmp_path / "board.jsonl"))
    assert "short one" in texts and texts.count("x") >= 150


def test_stop_does_not_hang_on_a_wedged_pump(tmp_path, monkeypatch):
    monkeypatch.setattr(board_mod, "STOP_LOCK_TIMEOUT_S", 0.3)
    pump, _ = setup(tmp_path, "shared")
    held, release = threading.Event(), threading.Event()

    def hold():
        with pump._lock:
            held.set()
            release.wait(10)

    th = threading.Thread(target=hold, daemon=True)
    th.start()
    held.wait(5)
    try:
        assert run_with_deadline(pump.stop, 5.0) is None  # gave up on the drain instead of hanging
    finally:
        release.set()
        th.join(5)
