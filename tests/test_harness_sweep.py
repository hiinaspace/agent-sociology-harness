"""Sweep scheduling with a stub run function (no agents, no model)."""

from __future__ import annotations

import json
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from harness.config import RunSpec, Settings, schedule
from harness.ledger import LedgerWriter
from harness.manifest import MANIFEST_NAME, read_manifest, write_json_atomic
from harness.quota import QuotaGate
from harness.runner import (
    RunResult,
    Sweep,
    archive_previous,
    backoff_s,
    estimate_sweep,
    stop_file,
)
from harness.slots import RunLock
from tests.fixtures.harness.helpers import make_cell, make_config, make_settings, manifest


class Stub:
    """Stand-in for execute_run: records calls/concurrency, writes manifests like the real one."""

    def __init__(self, script: dict[str, list[str]] | None = None, delay: float = 0.12):
        self.script = script or {}
        self.delay = delay
        self.calls: list[tuple[str, float]] = []
        self.active = 0
        self.active_agents = 0
        self.max_active = 0
        self.max_agents = 0
        self.lock = threading.Lock()

    def __call__(self, spec: RunSpec, settings: Settings) -> RunResult:
        run_dir = settings.runs_dir / spec.run_id
        attempt = archive_previous(run_dir)
        run_dir.mkdir(parents=True)
        with self.lock:
            self.calls.append((spec.run_id, time.monotonic()))
            self.active += 1
            self.active_agents += spec.n_agents
            self.max_active = max(self.max_active, self.active)
            self.max_agents = max(self.max_agents, self.active_agents)
        time.sleep(self.delay)
        with self.lock:
            self.active -= 1
            self.active_agents -= spec.n_agents
        steps = self.script.get(spec.run_id) or self.script.get(spec.cell.id) or ["ok"]
        outcome = steps[min(attempt - 1, len(steps) - 1)]
        status = "ok" if outcome == "ok" else "invalid"
        reason = None if status == "ok" else outcome
        write_json_atomic(
            run_dir / MANIFEST_NAME,
            {
                "run_id": spec.run_id,
                "cell": {"id": spec.cell.id},
                "attempt": attempt,
                "status": status,
                "reason": reason,
                "excluded": False,
            },
        )
        return RunResult(
            spec.run_id,
            status,
            reason,
            attempt,
            run_dir,
            retryable=not (reason or "").startswith("setup_error"),
        )


def sweep_for(tmp_path, cells, stub, cap=6, gate=None, **kw):
    cfg = make_config(cells=cells, cap=cap)
    settings = make_settings(
        tmp_path, cfg, backoff_base_s=0.05, backoff_cap_s=0.2, quota_poll_s=0.05
    )
    return cfg, settings, Sweep(cfg, settings, run_fn=stub, gate=gate, loop_poll_s=0.01, **kw)


def test_runs_everything_concurrently_up_to_the_slot_cap(tmp_path):
    stub = Stub()
    cells = tuple(make_cell(f"c{i}", n=1, reps=2) for i in range(3))
    cfg, settings, sweep = sweep_for(tmp_path, cells, stub, cap=2)
    res = sweep.run()
    assert len(res.ran) == 6 and all(r.status == "ok" for r in res.ran) and res.stopped is None
    assert stub.max_active == 2  # parallel, but never above the cap
    assert len({c[0] for c in stub.calls}) == 6


def test_multi_agent_runs_take_all_their_slots_or_wait(tmp_path):
    stub = Stub()
    cells = (make_cell("big", n=3, reps=2), make_cell("small", n=1, reps=3))
    cfg, settings, sweep = sweep_for(tmp_path, cells, stub, cap=4)
    res = sweep.run()
    assert len(res.ran) == 5 and all(r.status == "ok" for r in res.ran)
    assert stub.max_agents <= 4


def test_launch_order_is_the_interleaved_schedule(tmp_path):
    stub = Stub(delay=0.02)
    cells = tuple(make_cell(f"c{i}", n=1, reps=3) for i in range(4))
    cfg, settings, sweep = sweep_for(tmp_path, cells, stub, cap=1)
    sweep.run()
    assert [c[0] for c in stub.calls] == [s.run_id for s in schedule(cfg)]


def test_resumable_skips_ok_runs(tmp_path):
    stub = Stub()
    cells = (make_cell("c1", n=1, reps=4),)
    cfg, settings, sweep = sweep_for(tmp_path, cells, stub, max_runs=2)
    first = sweep.run()
    assert len(first.ran) == 2
    stub2 = Stub()
    sweep2 = Sweep(cfg, settings, run_fn=stub2, loop_poll_s=0.01)
    second = sweep2.run()
    assert len(second.ran) == 2 and len(second.skipped_ok) == 2
    assert {c[0] for c in stub.calls}.isdisjoint({c[0] for c in stub2.calls})
    third = Sweep(cfg, settings, run_fn=Stub(), loop_poll_s=0.01).run()
    assert third.ran == [] and len(third.skipped_ok) == 4


def test_invalid_runs_are_requeued_with_backoff_then_succeed(tmp_path):
    stub = Stub({"c1": ["rate limited", "ok"]}, delay=0.02)
    cells = (make_cell("c1", n=1, reps=1),)
    cfg, settings, sweep = sweep_for(tmp_path, cells, stub)
    res = sweep.run()
    assert [r.status for r in res.ran] == ["invalid", "ok"] and res.excluded == []
    (rid,) = {c[0] for c in stub.calls}
    t_first, t_second = (c[1] for c in stub.calls)
    assert t_second - t_first >= backoff_s(settings, 1)
    assert (settings.runs_dir / f"{rid}.try1").exists()  # the failed attempt is kept
    assert manifest(settings.runs_dir / rid)["attempt"] == 2


def test_after_two_retries_the_run_is_excluded_and_stays_excluded(tmp_path):
    stub = Stub({"c1": ["boom"]}, delay=0.01)
    cells = (make_cell("c1", n=1, reps=1), make_cell("c2", n=1, reps=1))
    cfg, settings, sweep = sweep_for(tmp_path, cells, stub)
    res = sweep.run()
    assert len(stub.calls) == 3 + 1  # c1: 1 try + 2 retries, c2: once
    assert len(res.excluded) == 1
    rid = res.excluded[0]
    m = read_manifest(settings.runs_dir / rid)
    assert m is not None and m["status"] == "invalid" and m["excluded"] is True
    assert "boom" in m["excluded_reason"]
    assert (settings.runs_dir / f"{rid}.try1").exists() and (
        settings.runs_dir / f"{rid}.try2"
    ).exists()
    again = Sweep(cfg, settings, run_fn=Stub(), loop_poll_s=0.01).run()
    assert again.ran == [] and rid in again.excluded


def test_stale_invalid_manifest_with_exhausted_attempts_is_excluded_by_the_sweep(tmp_path):
    cfg = make_config(cells=(make_cell("c1", n=1),))
    settings = make_settings(tmp_path, cfg)
    spec = schedule(cfg)[0]
    d = settings.runs_dir / spec.run_id
    d.mkdir(parents=True)
    write_json_atomic(d / MANIFEST_NAME, {"run_id": spec.run_id, "attempt": 3, "status": "invalid"})
    pending, ok, excluded = Sweep(cfg, settings).classify()
    assert pending == [] and ok == [] and excluded == [spec.run_id]
    assert manifest(d).get("excluded") is None  # classify only looks (dry-run uses it)
    res = Sweep(cfg, settings, run_fn=Stub(), loop_poll_s=0.01).run()
    assert res.excluded == [spec.run_id] and res.ran == []
    assert manifest(d)["excluded"] is True and manifest(d)["excluded_reason"] == "retries exhausted"
    # a half-finished earlier attempt (e.g. harness killed mid-run) is simply pending again
    write_json_atomic(d / MANIFEST_NAME, {"run_id": spec.run_id, "attempt": 1, "status": "running"})
    pending, _, _ = Sweep(cfg, settings).classify()
    assert [p.spec.run_id for p in pending] == [spec.run_id] and pending[0].attempts_done == 1


def test_dry_run_estimate_never_writes_to_the_run_dirs(tmp_path):
    cfg = make_config(cells=(make_cell("c1", n=1),))
    settings = make_settings(tmp_path, cfg)
    spec = schedule(cfg)[0]
    d = settings.runs_dir / spec.run_id
    d.mkdir(parents=True)
    mf = {"run_id": spec.run_id, "attempt": 3, "status": "invalid", "excluded": False}
    write_json_atomic(d / MANIFEST_NAME, mf)
    before = (d / MANIFEST_NAME).read_bytes()
    est = estimate_sweep(cfg, settings)
    assert est["runs"] == 0 and est["runs_excluded"] == 1
    assert (d / MANIFEST_NAME).read_bytes() == before
    assert manifest(d)["excluded"] is False


def test_runs_held_by_another_process_are_not_pending_and_not_launched(tmp_path):
    cfg = make_config(cells=(make_cell("c1", n=1), make_cell("c2", n=1)))
    settings = make_settings(tmp_path, cfg)
    spec = schedule(cfg)[0]
    d = settings.runs_dir / spec.run_id
    d.mkdir(parents=True)
    write_json_atomic(d / MANIFEST_NAME, {"run_id": spec.run_id, "attempt": 1, "status": "running"})
    lock = RunLock(settings.slots_dir, settings.runs_dir, spec.run_id)
    assert lock.try_acquire()
    try:
        sweep = Sweep(cfg, settings, run_fn=Stub(), loop_poll_s=0.01)
        pending, _, _ = sweep.classify()
        assert spec.run_id not in [p.spec.run_id for p in pending]
        assert sweep.running_elsewhere == [spec.run_id]
        assert len(estimate_sweep(cfg, settings)["runs_list"]) == 1
        res = sweep.run()
        assert res.skipped_running == [spec.run_id] and len(res.ran) == 1
    finally:
        lock.release()
    # the holder died (lock gone) with the manifest still `running`: pending again
    pending, _, _ = Sweep(cfg, settings).classify()
    assert spec.run_id in [p.spec.run_id for p in pending]


def test_a_classification_made_before_another_sweep_finished_a_run_does_not_rerun_it(
    tmp_path, monkeypatch
):
    cfg = make_config(cells=(make_cell("c1", n=1),))
    settings = make_settings(tmp_path, cfg)
    spec = schedule(cfg)[0]
    sweep = Sweep(cfg, settings, loop_poll_s=0.01)  # default run function: yields to finished runs
    stale = sweep.classify()
    d = settings.runs_dir / spec.run_id
    d.mkdir(parents=True)
    write_json_atomic(d / MANIFEST_NAME, {"run_id": spec.run_id, "attempt": 1, "status": "ok"})
    monkeypatch.setattr(sweep, "classify", lambda: stale)  # the snapshot is now out of date
    res = sweep.run()
    assert res.ran == [] and res.skipped_ok == [spec.run_id]
    assert manifest(d)["status"] == "ok" and not list(settings.runs_dir.glob("*.try*"))


def test_non_retryable_failure_halts_the_sweep(tmp_path):
    stub = Stub({"c1": ["setup_error: venv missing"]}, delay=0.01)
    cells = tuple(make_cell(f"c{i}", n=1, reps=1) for i in range(1, 6))
    cfg, settings, sweep = sweep_for(tmp_path, cells, stub, cap=1)
    res = sweep.run()
    assert res.stopped == "setup_error"
    assert len(stub.calls) < 5  # nothing new was launched after the systemic failure


def test_stop_file_launches_nothing_new(tmp_path):
    stub = Stub()
    cells = (make_cell("c1", n=1, reps=3),)
    cfg, settings, sweep = sweep_for(tmp_path, cells, stub)
    settings.runs_dir.mkdir(parents=True)
    stop_file(settings).write_text("")
    res = sweep.run()
    assert res.stopped == "stop_file" and stub.calls == [] and res.ran == []


def test_stop_file_created_mid_sweep_lets_running_runs_finish(tmp_path):
    stub = Stub(delay=0.3)
    cells = (make_cell("c1", n=1, reps=4),)
    cfg, settings, sweep = sweep_for(tmp_path, cells, stub, cap=1)
    threading.Timer(0.1, lambda: stop_file(settings).write_text("")).start()
    res = sweep.run()
    assert res.stopped == "stop_file"
    assert len(res.ran) == 1 and res.ran[0].status == "ok"  # the in-flight run completed


def gate_with(decisions, **kw):
    seq = list(decisions)

    def reader(cmd):
        return seq.pop(0) if len(seq) > 1 else seq[0]

    return QuotaGate("x", poll_s=0.01, cache_s=0.0, reader=reader, **kw)


def q(sess, week):
    return {"session": {"pct": sess, "resets": "r"}, "week_all": {"pct": week, "resets": "r"}}


def test_quota_stop_halts_cleanly_before_any_launch(tmp_path):
    stub = Stub()
    cfg, settings, sweep = sweep_for(
        tmp_path, (make_cell("c1", n=1, reps=3),), stub, gate=gate_with([q(10, 90)])
    )
    res = sweep.run()
    assert res.stopped == "quota" and stub.calls == []


def test_quota_wait_then_go(tmp_path):
    stub = Stub(delay=0.01)
    gate = gate_with([q(90, 10), q(90, 10), q(20, 10)])
    cfg, settings, sweep = sweep_for(tmp_path, (make_cell("c1", n=1, reps=2),), stub, gate=gate)
    res = sweep.run()
    assert res.stopped is None and len(res.ran) == 2


def test_quota_tool_failure_degrades_to_one_run_at_a_time(tmp_path):
    stub = Stub(delay=0.1)
    gate = gate_with([None])  # reader returns None -> degraded
    cfg, settings, sweep = sweep_for(
        tmp_path, tuple(make_cell(f"c{i}", n=1) for i in range(4)), stub, cap=4, gate=gate
    )
    res = sweep.run()
    assert len(res.ran) == 4 and stub.max_active == 1


def test_max_runs_limits_launches(tmp_path):
    stub = Stub(delay=0.01)
    cfg, settings, sweep = sweep_for(tmp_path, (make_cell("c1", n=1, reps=5),), stub, max_runs=2)
    res = sweep.run()
    assert len(res.ran) == 2


def test_only_cells_filter(tmp_path):
    stub = Stub(delay=0.01)
    cells = (make_cell("a", n=1, reps=2), make_cell("b", n=1, reps=2))
    cfg, settings, sweep = sweep_for(tmp_path, cells, stub, only_cells={"b"})
    sweep.run()
    assert {c[0].split("-")[1] for c in stub.calls} == {"b"}


def test_backoff_doubles_and_caps():
    cfg = make_config()
    s = make_settings(Path("/tmp/x"), cfg)
    assert [backoff_s(s, k) for k in (1, 2, 3, 4, 5, 6)] == [60, 120, 240, 480, 900, 900]


# ------------------------------------------------------------------ estimate


def write_prior_run(settings, run_name, model, n_agents=2, cost=0.5, dur=300_000):
    d = settings.runs_dir / run_name
    d.mkdir(parents=True)
    led = LedgerWriter(d / "ledger.jsonl", run_name)
    for i in range(n_agents):
        ev = {
            "total_cost_usd": cost,
            "duration_ms": dur,
            "num_turns": 5,
            "usage": {
                "input_tokens": 100,
                "output_tokens": 1000,
                "cache_read_input_tokens": 50_000,
                "cache_creation_input_tokens": 4_000,
            },
            "modelUsage": {model: {"costUSD": cost}},
        }
        led.add_result(f"a{i}", "agent_turn1", ev)
        led.add_result(
            f"a{i}", "agent_probe", {**ev, "total_cost_usd": 0.02, "usage": {"output_tokens": 30}}
        )


def test_estimate_uses_prior_ledger_rows_for_the_same_model(tmp_path):
    cfg = make_config(cells=(make_cell("c1", n=2, reps=3), make_cell("c2", n=4, reps=1)), cap=6)
    cfg = replace(cfg, budget_usd=100.0)
    settings = make_settings(tmp_path, cfg)
    est = estimate_sweep(cfg, settings)
    assert est["basis"].startswith("defaults") and est["agent_sessions"] == 10
    default_cost = est["est_cost_usd"]
    assert default_cost > 0 and est["est_wall_clock_min"] > 0
    write_prior_run(settings, "prior-1", cfg.model, cost=0.5)
    write_prior_run(settings, "prior-other", "some-other-model", cost=99.0)
    est = estimate_sweep(cfg, settings)
    assert est["basis"] == "prior ledger rows" and est["prior_rows"] == 2
    assert est["cost_per_agent_usd"] == pytest.approx(0.52)
    assert est["est_cost_usd"] == pytest.approx(10 * 0.52)
    assert est["turn1_seconds_each"] == 300.0
    assert est["tokens_per_agent"] == 100 + 1000 + 50_000 + 4_000
    assert est["over_budget"] is False and est["largest_run_agents"] == 4
    assert len(est["runs_list"]) == 4 and {"run_id", "cell", "n_agents", "seed"} <= set(
        est["runs_list"][0]
    )
    tight = replace(cfg, budget_usd=1.0)
    assert estimate_sweep(tight, settings)["over_budget"] is True


def test_estimate_skips_runs_that_are_already_ok(tmp_path):
    cfg = make_config(cells=(make_cell("c1", n=2, reps=3),))
    settings = make_settings(tmp_path, cfg)
    first = schedule(cfg)[0]
    d = settings.runs_dir / first.run_id
    d.mkdir(parents=True)
    (d / MANIFEST_NAME).write_text(json.dumps({"status": "ok", "attempt": 1}))
    est = estimate_sweep(cfg, settings)
    assert est["runs"] == 2 and est["runs_already_ok"] == 1 and est["agent_sessions"] == 4


def test_module_is_importable_without_side_effects():
    assert "harness.runner" in sys.modules
