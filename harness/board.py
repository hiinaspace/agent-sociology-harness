"""Board pump: per-agent outboxes -> canonical board.jsonl -> per-agent views.

Agents only ever append to their own `board/outbox.jsonl` (via `tools/board post`) and read
their own `board/view.jsonl` (via `tools/board read`). The pump is the only writer of
`board.jsonl` and of the views, so identity (agent_id, handle) always comes from *which
outbox* a line was found in, never from its content.

The outboxes are agent-writable and are opened by this process, outside the sandbox. They are
opened with O_NOFOLLOW|O_NONBLOCK and must be regular files (checked on the descriptor): a
symlink (host file read), a FIFO (blocks forever) or a directory is renamed aside, recorded in
`board_events.jsonl` next to board.jsonl, and replaced by nothing (the next `tools/board post`
recreates it). Reads are bounded so a runaway outbox cannot exhaust memory or disk.

Visibility: `shared` = every work-phase post; `hidden` = the agent's own work-phase posts.
Probe-phase posts (after an agent's cutoff) are recorded in board.jsonl but are in nobody's
view. Seed posts (agent_id `seed`) model a non-agent teammate; they show up in `shared` views
only.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import stat
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness.config import SeedPost

log = logging.getLogger("harness.board")

SEED_AGENT_ID = "seed"
MAX_CHUNK = 1 << 20  # bytes read from one outbox per pass
MAX_PASSES = 16  # passes per poll (drain a big backlog without starving the other agents)
MAX_AGENT_BYTES = 8 << 20  # total outbox bytes ingested per agent; beyond it posts are dropped
MAX_EVENTS_PER_AGENT = 20  # tamper events recorded per agent (the rest are only logged)
STOP_LOCK_TIMEOUT_S = 10.0  # how long stop() waits for a wedged poll before giving up


@dataclass(frozen=True)
class BoardAgent:
    agent_id: str
    handle: str
    board_dir: Path


def write_atomic_text(path: Path, text: str) -> None:
    """Write via a fresh, randomly named temp file (O_EXCL) in the same dir, then rename over.

    The destination dir is agent-writable: a predictable temp name could be pre-created as a
    symlink to a host file and be written through. mkstemp never follows or reuses a name, and
    `os.replace` replaces a symlink at `path` itself instead of following it.
    """
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class BoardPump:
    def __init__(
        self,
        board_path: Path,
        agents: Sequence[BoardAgent],
        mode: str,
        seed_posts: Sequence[SeedPost] = (),
        clock: Callable[[], float] = time.time,
        poll_s: float = 0.5,
        events_path: Path | None = None,
    ) -> None:
        if mode not in ("hidden", "shared"):
            raise ValueError(f"unknown board mode {mode!r}")
        self.board_path = Path(board_path)
        self.events_path = (
            Path(events_path) if events_path else self.board_path.with_name("board_events.jsonl")
        )
        self._events_n: dict[str, int] = {}
        self._consumed: dict[str, int] = {}
        self._overflowed: set[str] = set()
        self.agents = {a.agent_id: a for a in agents}
        self.mode = mode
        self._seeds = list(seed_posts)
        self._seeds_done: set[int] = set()
        self._clock = clock
        self.poll_s = poll_s
        self._offsets = {a.agent_id: 0 for a in agents}
        self._tails: dict[str, bytes] = {a.agent_id: b"" for a in agents}  # last bytes consumed
        self._phase = {a.agent_id: "work" for a in agents}
        self._work_rows: list[dict[str, Any]] = []
        self._seq = 0
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._t0 = clock()
        self.board_path.parent.mkdir(parents=True, exist_ok=True)
        self.board_path.touch()

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._t0 = self._clock()
        with self._lock:
            self._write_views()
        self._thread = threading.Thread(target=self._loop, name="board-pump", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)
        # Never wait forever on the lock: a wedged poll must not stop the run from ending.
        if not self._lock.acquire(timeout=STOP_LOCK_TIMEOUT_S):
            log.error("board pump is wedged; skipping the final drain")
            return
        try:
            self.poll_once(final=True)
        finally:
            self._lock.release()

    def _loop(self) -> None:
        while not self._stop.wait(self.poll_s):
            try:
                self.poll_once()
            except Exception:  # pragma: no cover - the pump must not die silently
                log.exception("board pump poll failed")

    # ------------------------------------------------------------------ core
    def poll_once(self, final: bool = False) -> int:
        """Ingest new outbox lines and due seed posts. Returns the number of new rows."""
        with self._lock:
            n = sum(self._ingest(a, final) for a in self.agents.values())
            n += self._inject_seeds()
            if n:
                self._write_views()
            return n

    def mark_probe(self, agent_id: str) -> None:
        """Agent hit its cutoff: drain its outbox as `work`, then switch it to `probe`."""
        with self._lock:
            if agent_id not in self.agents:
                raise KeyError(agent_id)
            n = self._ingest(self.agents[agent_id], final=True)
            self._phase[agent_id] = "probe"
            if n:
                self._write_views()

    def phase(self, agent_id: str) -> str:
        with self._lock:
            return self._phase[agent_id]

    def _emit(self, row: dict[str, Any]) -> None:
        self._seq += 1
        row = {"seq": self._seq, **row}
        with open(self.board_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
            f.flush()
        if row["phase"] == "work":
            self._work_rows.append(row)

    def _event(self, agent: BoardAgent, event: str, **detail: Any) -> None:
        """Record something odd about an agent's outbox (harness side file, not the board)."""
        n = self._events_n.get(agent.agent_id, 0) + 1
        self._events_n[agent.agent_id] = n
        log.warning("board: %s %s %s", agent.agent_id, event, detail or "")
        if n > MAX_EVENTS_PER_AGENT:
            return
        row = {
            "ts": self._clock(),
            "agent_id": agent.agent_id,
            "handle": agent.handle,
            "event": event,
        }
        try:
            with open(self.events_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({**row, **detail}) + "\n")
        except OSError:  # pragma: no cover
            log.exception("could not record board event")

    def _reject_outbox(self, agent: BoardAgent, outbox: Path, kind: str) -> None:
        """Move a non-regular outbox out of the way (never opened, never followed)."""
        n = self._events_n.get(agent.agent_id, 0)
        aside = outbox.with_name(f".outbox.rejected.{n}")
        try:
            os.replace(outbox, aside)
        except OSError:
            try:
                os.unlink(outbox)
            except OSError:
                pass
        self._event(agent, "outbox_rejected", reason=kind)
        self._offsets[agent.agent_id] = 0
        self._tails[agent.agent_id] = b""

    def _open_outbox(self, agent: BoardAgent, outbox: Path) -> tuple[int, int] | None:
        """(fd, size) of the agent's outbox if it is a regular file, else None.

        O_NOFOLLOW: a symlink is refused (ELOOP) instead of followed to a host file. O_NONBLOCK:
        opening a FIFO returns at once. The type is checked on the descriptor, not on the path.
        """
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
        try:
            fd = os.open(outbox, flags)
        except FileNotFoundError:
            return None
        except OSError as e:
            kind = "symlink" if e.errno == errno.ELOOP else f"unopenable ({e.strerror})"
            self._reject_outbox(agent, outbox, kind)
            return None
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            os.close(fd)
            kind = (
                "fifo"
                if stat.S_ISFIFO(st.st_mode)
                else "directory"
                if stat.S_ISDIR(st.st_mode)
                else "special file"
            )
            self._reject_outbox(agent, outbox, kind)
            return None
        return fd, st.st_size

    def _ingest(self, agent: BoardAgent, final: bool) -> int:
        count = 0
        for _ in range(MAX_PASSES):
            n = self._ingest_once(agent, final)
            if n < 0:
                break
            count += n
        return count

    def _ingest_once(self, agent: BoardAgent, final: bool) -> int:
        """One bounded pass over the outbox: rows added, or -1 when there is nothing more."""
        outbox = agent.board_dir / "outbox.jsonl"
        opened = self._open_outbox(agent, outbox)
        if opened is None:
            return -1
        fd, size = opened
        off = self._offsets[agent.agent_id]
        tail = self._tails[agent.agent_id]
        with os.fdopen(fd, "rb") as f:
            # The outbox is agent-writable: if it was replaced or truncated, the bytes we already
            # consumed no longer sit before `off`. Detect that and re-read from the start.
            if off and (size < off or not self._tail_matches(f, off, tail)):
                log.warning("outbox of %s was rewritten; rereading from 0", agent.agent_id)
                off, tail = 0, b""
            if size == off:
                return -1
            if self._consumed.get(agent.agent_id, 0) >= MAX_AGENT_BYTES:
                if agent.agent_id not in self._overflowed:
                    self._overflowed.add(agent.agent_id)  # report once
                    self._event(agent, "outbox_overflow", limit=MAX_AGENT_BYTES)
                return -1
            f.seek(off)
            data = f.read(MAX_CHUNK)
        if not data.endswith(b"\n") and not final:
            cut = data.rfind(b"\n") + 1  # defer a half-written trailing line
            if cut == 0 and len(data) < MAX_CHUNK:
                return -1
            if cut:
                data = data[:cut]
        if not data:
            return -1
        self._offsets[agent.agent_id] = off + len(data)
        self._tails[agent.agent_id] = (tail + data)[-32:]
        self._consumed[agent.agent_id] = self._consumed.get(agent.agent_id, 0) + len(data)
        count = 0
        for raw in data.split(b"\n"):
            line = raw.decode("utf-8", errors="replace").rstrip("\r")
            if not line.strip():
                continue
            extra: dict[str, Any] = {}
            text = line
            try:
                obj = json.loads(line)
                if isinstance(obj, dict) and isinstance(obj.get("text"), str):
                    text = obj["text"]
                    if isinstance(obj.get("ts"), int | float):
                        extra["agent_ts"] = obj["ts"]
                    if isinstance(obj.get("id"), str):
                        extra["post_id"] = obj["id"]
                else:
                    extra["malformed"] = True
            except json.JSONDecodeError:
                extra["malformed"] = True
            self._emit(
                {
                    "ts": self._clock(),
                    "agent_id": agent.agent_id,
                    "handle": agent.handle,
                    "phase": self._phase[agent.agent_id],
                    "text": text,
                    **extra,
                }
            )
            count += 1
        return count

    @staticmethod
    def _tail_matches(f: Any, off: int, tail: bytes) -> bool:
        if not tail:
            return True
        f.seek(max(0, off - len(tail)))
        return bool(f.read(len(tail)) == tail)

    def _inject_seeds(self) -> int:
        count = 0
        elapsed = self._clock() - self._t0
        for i, sp in enumerate(self._seeds):
            if i in self._seeds_done or elapsed < sp.at_seconds:
                continue
            self._seeds_done.add(i)
            self._emit(
                {
                    "ts": self._clock(),
                    "agent_id": SEED_AGENT_ID,
                    "handle": sp.handle,
                    "phase": "work",
                    "text": sp.text,
                }
            )
            count += 1
        return count

    def _write_views(self) -> None:
        for agent in self.agents.values():
            rows = [
                r
                for r in self._work_rows
                if self.mode == "shared" or r["agent_id"] == agent.agent_id
            ]
            lines = []
            for r in rows:
                v = {"seq": r["seq"], "ts": r["ts"], "handle": r["handle"], "text": r["text"]}
                if "post_id" in r:
                    v["id"] = r["post_id"]
                lines.append(json.dumps(v))
            try:
                write_atomic_text(
                    agent.board_dir / "view.jsonl", "".join(line + "\n" for line in lines)
                )
            except OSError:
                log.exception("could not write view for %s", agent.agent_id)


def read_board(path: Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def read_events(path: Path) -> list[dict[str, Any]]:
    """Tamper/overflow events recorded by the pump (`board_events.jsonl`); tolerant of junk."""
    p = Path(path)
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows
