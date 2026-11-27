"""Claude plan quota gating via ~/.local/bin/claude-quota (JSON on stdout).

Rules (spec): session.pct >= 85 -> wait (poll every 5 min); week_all.pct >= 88 -> stop the
sweep cleanly; tool failure -> log and continue at concurrency 1 (one run at a time).
Every decision is logged. The command path, clock and sleep are injectable for tests.
"""

from __future__ import annotations

import json
import logging
import shlex
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

log = logging.getLogger("harness.quota")

SESSION_WAIT_PCT = 85.0
WEEK_STOP_PCT = 88.0

GO = "go"
WAIT = "wait"
STOP = "stop"
DEGRADED = "degraded"


@dataclass(frozen=True)
class Decision:
    action: str  # go | wait | stop | degraded
    reason: str
    quota: dict[str, Any] | None = None

    @property
    def max_concurrent_runs(self) -> int | None:
        """1 when degraded (quota unreadable); None means no extra limit."""
        return 1 if self.action == DEGRADED else None


def read_quota(cmd: str, timeout_s: float = 180.0) -> dict[str, Any] | None:
    """Run the quota command. None on any failure (logged), never raises."""
    try:
        proc = subprocess.run(
            shlex.split(cmd), capture_output=True, text=True, timeout=timeout_s, check=False
        )
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        log.warning("quota command %r failed: %s", cmd, e)
        return None
    if proc.returncode != 0:
        log.warning("quota command exited %d: %s", proc.returncode, proc.stderr.strip()[:300])
        return None
    try:
        q = json.loads(proc.stdout)
        float((q.get("session") or {"pct": 0})["pct"])  # absent when no 5h window is open
        float(q["week_all"]["pct"])
    except (ValueError, KeyError, TypeError) as e:
        log.warning("quota output unusable (%s): %r", e, proc.stdout[:300])
        return None
    return q


def decide(q: dict[str, Any] | None) -> Decision:
    if q is None:
        return Decision(DEGRADED, "quota tool failed; continuing at concurrency 1", None)
    week = float(q["week_all"]["pct"])
    sess_q = q.get("session") or {"pct": 0.0}
    sess = float(sess_q["pct"])
    if week >= WEEK_STOP_PCT:
        return Decision(
            STOP,
            f"week_all at {week:g}% (>= {WEEK_STOP_PCT:g}%, resets {q['week_all'].get('resets')}); "
            "stopping the sweep cleanly",
            q,
        )
    if sess >= SESSION_WAIT_PCT:
        return Decision(
            WAIT,
            f"session at {sess:g}% (>= {SESSION_WAIT_PCT:g}%, resets {sess_q.get('resets')})",
            q,
        )
    return Decision(GO, f"session {sess:g}%, week_all {week:g}%", q)


class QuotaGate:
    def __init__(
        self,
        cmd: str,
        poll_s: float = 300.0,
        cache_s: float = 300.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        reader: Callable[[str], dict[str, Any] | None] = read_quota,
    ) -> None:
        self.cmd = cmd
        self.poll_s = poll_s
        self.cache_s = cache_s
        self._sleep = sleep
        self._clock = clock
        self._reader = reader
        self._cached: tuple[float, Decision] | None = None

    def check(self, force: bool = False) -> Decision:
        now = self._clock()
        if not force and self._cached and now - self._cached[0] < self.cache_s:
            return self._cached[1]
        d = decide(self._reader(self.cmd))
        log.info("quota decision: %s (%s)", d.action, d.reason)
        self._cached = (now, d)
        return d

    def wait_until_ok(self, should_abort: Callable[[], bool] = lambda: False) -> Decision:
        """Block while the decision is `wait`; return the first non-wait decision."""
        d = self.check(force=True)
        while d.action == WAIT:
            until = self._clock() + self.poll_s
            while self._clock() < until:
                if should_abort():
                    return d
                self._sleep(min(1.0, max(0.0, until - self._clock())))
            d = self.check(force=True)
        return d
