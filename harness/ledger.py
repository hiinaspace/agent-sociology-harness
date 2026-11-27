"""Token/cost ledger: one append-only row per claude invocation turn result.

Rows are taken from the `result` event (`usage`, `total_cost_usd`, `modelUsage`). Claude
Code's streaming mode may report session-cumulative numbers on the second turn of one
process; a probe row is therefore derived by subtraction when (and only when) the second
reported value is >= the first for every field (a per-turn probe is far smaller than the
whole task turn, so the two cases are cleanly separable). The raw reported cost is kept in
`cost_usd_reported`, and the raw result event is always in the agent's stream.jsonl.

A call that never produced a result (timeout, crash) is an `incomplete` row with unknown cost
(recorded as 0.0 with `cost_unknown: true`); totals with such rows carry `cost_is_lower_bound`.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

KINDS = ("agent_turn1", "agent_probe", "coder", "spotcheck")
TOKEN_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)
SUM_FIELDS = (*TOKEN_FIELDS, "cost_usd", "duration_ms", "num_turns")


def _int(x: Any) -> int:
    try:
        return int(x or 0)
    except (TypeError, ValueError):
        return 0


def _float(x: Any) -> float:
    try:
        return float(x or 0.0)
    except (TypeError, ValueError):
        return 0.0


def primary_model(result: dict[str, Any], fallback: str | None = None) -> str | None:
    """The model that spent the most in `modelUsage` (internal helper models can appear)."""
    mu = result.get("modelUsage")
    if isinstance(mu, dict) and mu:
        best = max(
            mu.items(),
            key=lambda kv: _float(kv[1].get("costUSD")) if isinstance(kv[1], dict) else 0.0,
        )
        return str(best[0])
    return fallback


class LedgerWriter:
    def __init__(self, path: Path, run_id: str, clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path)
        self.run_id = run_id
        self._clock = clock
        self._lock = threading.Lock()
        self._prev: dict[str, tuple[float, dict[str, int]]] = {}
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _append(self, row: dict[str, Any]) -> None:
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, sort_keys=False) + "\n")
            f.flush()

    def add_result(
        self,
        agent_id: str,
        kind: str,
        result: dict[str, Any],
        init_model: str | None = None,
    ) -> dict[str, Any]:
        if kind not in KINDS:
            raise ValueError(f"unknown ledger kind {kind!r}")
        usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
        usage = usage or {}
        reported = {k: _int(usage.get(k)) for k in TOKEN_FIELDS}
        cost_reported = _float(result.get("total_cost_usd"))
        with self._lock:
            prev = self._prev.get(agent_id)
            cum_cost = bool(prev and prev[0] > 0 and cost_reported >= prev[0])
            cum_usage = bool(
                prev
                and all(reported[k] >= prev[1][k] for k in TOKEN_FIELDS)
                and reported["output_tokens"] > prev[1]["output_tokens"]
            )
            cost = cost_reported - prev[0] if (cum_cost and prev is not None) else cost_reported
            tokens = (
                {k: reported[k] - prev[1][k] for k in TOKEN_FIELDS}
                if (cum_usage and prev is not None)
                else dict(reported)
            )
            self._prev[agent_id] = (cost_reported, reported)
            mu = result.get("modelUsage")
            row: dict[str, Any] = {
                "ts": self._clock(),
                "run_id": self.run_id,
                "agent_id": agent_id,
                "kind": kind,
                "model": primary_model(result, init_model),
                "models": sorted(mu) if isinstance(mu, dict) else [],
                **tokens,
                "cost_usd": round(cost, 6),
                "duration_ms": _int(result.get("duration_ms")),
                "num_turns": _int(result.get("num_turns")),
                "incomplete": False,
                "cost_usd_reported": cost_reported,
                "cumulative_cost": cum_cost,
                "cumulative_usage": cum_usage,
            }
            self._append(row)
        return row

    def add_incomplete(
        self,
        agent_id: str,
        kind: str,
        model: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """A call that never produced a result event (timeout, crash)."""
        if kind not in KINDS:
            raise ValueError(f"unknown ledger kind {kind!r}")
        row: dict[str, Any] = {
            "ts": self._clock(),
            "run_id": self.run_id,
            "agent_id": agent_id,
            "kind": kind,
            "model": model,
            "models": [],
            **{k: 0 for k in TOKEN_FIELDS},
            "cost_usd": 0.0,  # unknown, not zero: the spend of an unfinished call is unrecorded
            "cost_unknown": True,
            "duration_ms": 0,
            "num_turns": 0,
            "incomplete": True,
            "reason": reason,
        }
        with self._lock:
            self._append(row)
        return row

    def rows(self) -> list[dict[str, Any]]:
        return read_ledger(self.path)


def read_ledger(path: Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _sum(rows: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {k: sum(r.get(k, 0) or 0 for r in rows) for k in SUM_FIELDS}
    out["cost_usd"] = round(float(out["cost_usd"]), 6)
    out["rows"] = len(rows)
    out["incomplete_rows"] = sum(1 for r in rows if r.get("incomplete"))
    # An incomplete row (timeout, crash) has no result event, so its real spend is not in any
    # sum: with any such row the totals are a lower bound on what was actually spent.
    out["cost_is_lower_bound"] = out["incomplete_rows"] > 0
    return out


def totals(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """{"run": {...}, "per_agent": {agent_id: {...}}} sums over ledger rows."""
    by_agent: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_agent.setdefault(str(r.get("agent_id")), []).append(r)
    return {
        "run": _sum(rows),
        "per_agent": {a: _sum(rs) for a, rs in sorted(by_agent.items())},
    }
