"""Cross-process concurrency cap using flock'd slot files.

`~/.cache/agent-sociology/slots/slot-<k>.lock`, k in [0, cap). A run with N agents takes N
slots all-or-nothing: if fewer than N are free every partial acquisition is released and the
caller retries. flock locks belong to the open file description, so they conflict across
processes *and* across separate opens inside one process (which is what the tests use).
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import random
import time
from collections.abc import Callable
from pathlib import Path
from types import TracebackType

from harness.config import ConfigError


class Lease:
    """A held set of slots. Release explicitly or use as a context manager."""

    def __init__(self, fds: list[int], indices: list[int]) -> None:
        self._fds = fds
        self.indices = indices

    def __len__(self) -> int:
        return len(self._fds)

    def release(self) -> None:
        for fd in self._fds:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)
        self._fds = []
        self.indices = []

    def __enter__(self) -> Lease:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.release()


class SlotPool:
    def __init__(self, slots_dir: Path, cap: int = 6) -> None:
        if cap < 1:
            raise ConfigError("slot cap must be >= 1")
        self.dir = Path(slots_dir)
        self.cap = cap
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, k: int) -> Path:
        return self.dir / f"slot-{k}.lock"

    def try_acquire(self, n: int, label: str = "") -> Lease | None:
        """Take n slots or none. Returns None when fewer than n are free."""
        if n < 1:
            raise ValueError("n must be >= 1")
        if n > self.cap:
            raise ConfigError(f"requested {n} slots but the cap is {self.cap}")
        fds: list[int] = []
        got: list[int] = []
        for k in range(self.cap):
            fd = os.open(self._path(k), os.O_RDWR | os.O_CREAT, 0o644)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(fd)
                continue
            fds.append(fd)
            got.append(k)
            if len(fds) == n:
                break
        if len(fds) < n:
            Lease(fds, got).release()
            return None
        info = f"pid={os.getpid()} label={label}\n".encode()
        for fd in fds:
            os.ftruncate(fd, 0)
            os.write(fd, info)
        return Lease(fds, got)

    def acquire(
        self,
        n: int,
        label: str = "",
        timeout_s: float | None = None,
        poll_s: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> Lease | None:
        """Block (polling with jitter) until n slots are free; None on timeout."""
        deadline = None if timeout_s is None else clock() + timeout_s
        while True:
            lease = self.try_acquire(n, label)
            if lease is not None:
                return lease
            if deadline is not None and clock() >= deadline:
                return None
            sleep(poll_s * (0.5 + random.random()))

    def free_count(self) -> int:
        """Snapshot of how many slots are free right now (advisory only)."""
        lease = None
        for n in range(self.cap, 0, -1):
            lease = self.try_acquire(n)
            if lease is not None:
                lease.release()
                return n
        return 0


class RunLock:
    """Exclusive, crash-safe claim on one run id across processes (flock on a lock file).

    Two sweeps pointed at the same runs dir must not both execute the same run: the second would
    archive the first's live directory and relaunch it. The lock file lives next to the slot
    files (`<slots_dir>/run-locks/`, keyed by the runs dir and run id, so nothing but runs sits
    in `runs/`) and is held for the whole of `execute_run`; the kernel drops it if the process
    dies, so a crashed run is not left locked.
    """

    def __init__(self, lock_dir: Path, runs_dir: Path, run_id: str) -> None:
        where = hashlib.sha256(str(Path(runs_dir).resolve()).encode()).hexdigest()[:12]
        self.path = Path(lock_dir) / "run-locks" / f"{where}-{run_id}.lock"
        self._fd: int | None = None

    def try_acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return False
        os.ftruncate(fd, 0)
        os.write(fd, f"pid={os.getpid()}\n".encode())
        self._fd = fd
        return True

    def release(self) -> None:
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                os.close(self._fd)
                self._fd = None

    @classmethod
    def is_held(cls, lock_dir: Path, runs_dir: Path, run_id: str) -> bool:
        """True if another open file description holds the lock right now (advisory)."""
        path = cls(lock_dir, runs_dir, run_id).path
        try:
            fd = os.open(path, os.O_RDONLY)
        except FileNotFoundError:
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)
            return False
        finally:
            os.close(fd)

    def __enter__(self) -> RunLock:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.release()
