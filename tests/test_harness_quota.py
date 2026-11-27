from __future__ import annotations

import json
import stat

from harness.quota import DEGRADED, GO, STOP, WAIT, QuotaGate, decide, read_quota


def q(sess, week):
    return {
        "session": {"pct": sess, "resets": "10pm (America/Denver)"},
        "week_all": {"pct": week, "resets": "Sat"},
        "week_fable": {"pct": 99, "resets": "Sat"},
    }


def test_decide_thresholds():
    assert decide(q(2, 20)).action == GO
    assert decide(q(84, 87)).action == GO
    assert decide(q(85, 20)).action == WAIT
    assert decide(q(10, 88)).action == STOP
    assert decide(q(99, 99)).action == STOP  # stop beats wait
    assert decide(q(10, 20)).max_concurrent_runs is None
    d = decide(None)
    assert d.action == DEGRADED and d.max_concurrent_runs == 1
    # per-model bars (week_fable) are optional and ignored
    assert decide({"session": {"pct": 1}, "week_all": {"pct": 1}}).action == GO


def script(tmp_path, body, name="claude-quota"):
    p = tmp_path / name
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return str(p)


def test_read_quota_from_command(tmp_path):
    cmd = script(tmp_path, f"echo '{json.dumps(q(2, 20))}'")
    got = read_quota(cmd)
    assert got is not None and got["week_all"]["pct"] == 20
    assert read_quota(script(tmp_path, "exit 1", "bad")) is None
    assert read_quota(script(tmp_path, "echo not-json", "junk")) is None
    assert read_quota(script(tmp_path, "echo '{}'", "empty")) is None
    assert read_quota(str(tmp_path / "does-not-exist")) is None


def test_gate_waits_until_session_drops_and_caches():
    now = [0.0]
    readings = [q(90, 10), q(88, 10), q(40, 10)]
    calls = []

    def reader(cmd):
        calls.append(now[0])
        return readings[min(len(calls) - 1, len(readings) - 1)]

    def sleep(s):
        now[0] += s

    gate = QuotaGate("x", poll_s=300, cache_s=30, sleep=sleep, clock=lambda: now[0], reader=reader)
    d = gate.wait_until_ok()
    assert d.action == GO and len(calls) == 3
    assert calls[1] - calls[0] >= 300 and calls[2] - calls[1] >= 300  # 5 minute polling
    n = len(calls)
    assert gate.check().action == GO and len(calls) == n  # cached within cache_s
    now[0] += 31
    gate.check()
    assert len(calls) == n + 1


def test_gate_wait_can_be_aborted():
    now = [0.0]

    def sleep(s):
        now[0] += s

    gate = QuotaGate("x", poll_s=300, sleep=sleep, clock=lambda: now[0], reader=lambda c: q(95, 1))
    stop_after = [3]

    def abort():
        stop_after[0] -= 1
        return stop_after[0] < 0

    assert gate.wait_until_ok(abort).action == WAIT
