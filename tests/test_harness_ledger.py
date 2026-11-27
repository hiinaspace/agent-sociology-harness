from __future__ import annotations

import json

import pytest

from harness.ledger import LedgerWriter, primary_model, read_ledger, totals


def result(cost, out, inp=10, cr=1000, cc=200, model="m1", dur=1000, turns=3):
    return {
        "type": "result",
        "subtype": "success",
        "duration_ms": dur,
        "num_turns": turns,
        "total_cost_usd": cost,
        "usage": {
            "input_tokens": inp,
            "output_tokens": out,
            "cache_read_input_tokens": cr,
            "cache_creation_input_tokens": cc,
        },
        "modelUsage": {model: {"costUSD": cost}},
    }


def test_rows_and_totals_equal_sum_of_result_events(tmp_path):
    led = LedgerWriter(tmp_path / "ledger.jsonl", "run1", clock=lambda: 123.0)
    # per-turn semantics: the probe result is smaller than the task turn on every field
    events = [
        ("a0", "agent_turn1", result(0.50, 4000, inp=40, cr=90000, cc=8000)),
        ("a0", "agent_probe", result(0.04, 60, inp=5, cr=9000, cc=100)),
        ("a1", "agent_turn1", result(0.70, 5000, inp=50, cr=120000, cc=9000)),
        ("a1", "agent_probe", result(0.05, 70, inp=6, cr=9500, cc=100)),
    ]
    for aid, kind, ev in events:
        row = led.add_result(aid, kind, ev)
        assert row["run_id"] == "run1" and row["ts"] == 123.0 and row["incomplete"] is False
    rows = read_ledger(tmp_path / "ledger.jsonl")
    assert len(rows) == 4 and [r["kind"] for r in rows[:2]] == ["agent_turn1", "agent_probe"]
    t = totals(rows)
    assert t["run"]["cost_usd"] == pytest.approx(sum(e[2]["total_cost_usd"] for e in events))
    assert t["run"]["output_tokens"] == sum(e[2]["usage"]["output_tokens"] for e in events)
    assert t["run"]["input_tokens"] == sum(e[2]["usage"]["input_tokens"] for e in events)
    assert t["run"]["cache_read_input_tokens"] == sum(
        e[2]["usage"]["cache_read_input_tokens"] for e in events
    )
    assert t["per_agent"]["a0"]["cost_usd"] == pytest.approx(0.54)
    assert t["per_agent"]["a1"]["output_tokens"] == 5070
    assert t["run"]["incomplete_rows"] == 0
    assert not any(r["cumulative_cost"] or r["cumulative_usage"] for r in rows)
    assert rows[0]["model"] == "m1" and rows[0]["models"] == ["m1"]


def test_missing_result_yields_incomplete_row(tmp_path):
    led = LedgerWriter(tmp_path / "ledger.jsonl", "run1")
    led.add_result("a0", "agent_turn1", result(0.3, 100))
    row = led.add_incomplete("a0", "agent_probe", model="m1", reason="timeout")
    assert row["incomplete"] is True and row["cost_usd"] == 0.0 and row["output_tokens"] == 0
    t = totals(led.rows())
    assert t["run"]["incomplete_rows"] == 1 and t["run"]["rows"] == 2
    assert t["per_agent"]["a0"]["cost_usd"] == pytest.approx(0.3)
    # the 0.0 is "unknown", not "free": the totals say they are only a lower bound
    assert row["cost_unknown"] is True and t["run"]["cost_is_lower_bound"] is True
    assert t["per_agent"]["a0"]["cost_is_lower_bound"] is True
    complete = totals([r for r in led.rows() if not r["incomplete"]])
    assert complete["run"]["cost_is_lower_bound"] is False


def test_session_cumulative_reporting_is_differenced(tmp_path):
    """If claude reports cumulative numbers on the second turn, the probe row is the delta."""
    led = LedgerWriter(tmp_path / "ledger.jsonl", "run1")
    led.add_result("a0", "agent_turn1", result(0.50, 4000, inp=40, cr=90000, cc=8000))
    probe = led.add_result("a0", "agent_probe", result(0.54, 4060, inp=45, cr=99000, cc=8100))
    assert probe["cumulative_cost"] and probe["cumulative_usage"]
    assert probe["cost_usd"] == pytest.approx(0.04)
    assert probe["output_tokens"] == 60 and probe["cache_read_input_tokens"] == 9000
    assert probe["cost_usd_reported"] == 0.54
    t = totals(led.rows())
    assert t["run"]["cost_usd"] == pytest.approx(0.54)
    assert t["run"]["output_tokens"] == 4060


def test_primary_model_prefers_the_biggest_spender():
    ev = {"modelUsage": {"claude-haiku": {"costUSD": 0.001}, "claude-sonnet": {"costUSD": 0.4}}}
    assert primary_model(ev) == "claude-sonnet"
    assert primary_model({}, "fallback") == "fallback"


def test_unknown_kind_rejected_and_rows_are_json_lines(tmp_path):
    led = LedgerWriter(tmp_path / "l.jsonl", "r")
    with pytest.raises(ValueError):
        led.add_result("a0", "nope", result(1, 1))
    led.add_result("a0", "coder", result(0.01, 5))
    led.add_result("a0", "spotcheck", result(0.02, 5))
    lines = (tmp_path / "l.jsonl").read_text().splitlines()
    assert [json.loads(x)["kind"] for x in lines] == ["coder", "spotcheck"]
    assert set(json.loads(lines[0])) >= {
        "ts", "run_id", "agent_id", "kind", "model", "input_tokens", "output_tokens",
        "cache_read_input_tokens", "cache_creation_input_tokens", "cost_usd", "duration_ms",
        "num_turns",
    }  # fmt: skip
