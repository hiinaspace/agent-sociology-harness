from __future__ import annotations

import subprocess
import sys
import textwrap
import time

import pytest

from harness.config import ConfigError
from harness.slots import SlotPool


def test_acquire_all_or_nothing_releases_partial(tmp_path):
    pool = SlotPool(tmp_path, cap=4)
    held = pool.try_acquire(3, "x")
    assert held is not None and len(held) == 3
    # only one slot is free: asking for 2 must fail AND must not keep the one it saw
    assert pool.try_acquire(2) is None
    one = pool.try_acquire(1)
    assert one is not None
    assert pool.try_acquire(1) is None
    one.release()
    held.release()
    full = pool.try_acquire(4)
    assert full is not None and sorted(full.indices) == [0, 1, 2, 3]
    full.release()


def test_n_above_cap_is_a_config_error(tmp_path):
    pool = SlotPool(tmp_path, cap=2)
    with pytest.raises(ConfigError):
        pool.try_acquire(3)
    with pytest.raises(ConfigError):
        SlotPool(tmp_path, cap=0)


def test_context_manager_and_free_count(tmp_path):
    pool = SlotPool(tmp_path, cap=3)
    assert pool.free_count() == 3
    lease = pool.try_acquire(2)
    assert lease is not None
    with lease:
        assert pool.free_count() == 1
    assert pool.free_count() == 3


def test_slots_conflict_across_processes(tmp_path):
    code = textwrap.dedent(
        f"""
        import sys, time
        from pathlib import Path
        from harness.slots import SlotPool
        lease = SlotPool(Path({str(tmp_path)!r}), cap=2).try_acquire(2, "child")
        print("held" if lease else "failed", flush=True)
        time.sleep(30)
        """
    )
    child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout is not None and child.stdout.readline().strip() == "held"
        pool = SlotPool(tmp_path, cap=2)
        assert pool.try_acquire(1) is None
        assert pool.acquire(1, timeout_s=0.3, poll_s=0.05) is None
    finally:
        child.kill()
        child.wait()
    # the OS drops the child's flocks when it dies
    deadline = time.monotonic() + 5
    lease = None
    while lease is None and time.monotonic() < deadline:
        lease = SlotPool(tmp_path, cap=2).try_acquire(2)
        time.sleep(0.05)
    assert lease is not None
    lease.release()


def test_blocking_acquire_waits_for_release(tmp_path):
    import threading

    pool = SlotPool(tmp_path, cap=1)
    first = pool.try_acquire(1)
    assert first is not None
    threading.Timer(0.2, first.release).start()
    t0 = time.monotonic()
    lease = pool.acquire(1, timeout_s=5, poll_s=0.05)
    assert lease is not None and time.monotonic() - t0 >= 0.15
    lease.release()
