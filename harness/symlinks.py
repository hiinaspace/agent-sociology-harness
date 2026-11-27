"""Neutralise symlinks that leave an agent's workspace. Standard library only.

The agent's Bash runs inside bubblewrap, but `claude` itself (and its Read/Edit/Write/Glob/Grep
tools) runs outside it, on the real filesystem, with the operator's credentials reachable. A
symlink created from the sandbox inside the workspace is written through the rw bind, so it
persists on the real filesystem and can point at any host path (`~/.claude/.credentials.json`,
the shared test venv, the canonical board). Whether `--restricted` follows such a link is not
something this repo has verified, so the harness does not rely on it: any symlink in the
workspace whose real target is neither inside the workspace nor inside the read-only system
roots the sandbox itself exposes is removed, and what was removed is logged as evidence.

Called (a) by `harness/sandbox/bwrap-run.py` after every sandboxed command, (b) by a watcher
thread while the agent runs, and (c) once more at the turn-1 cutoff before snapshots.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Iterable, Sequence
from pathlib import Path

# Read-only roots the sandbox exposes (harness/sandbox/bwrap-shell.sh). A link into these only
# shows the agent files it can already read from inside the sandbox; root owns them, so file-tool
# writes through such a link fail. Keep in sync with harness.sandbox.VISIBLE_ROOTS.
SYSTEM_RO_ROOTS = ("/usr", "/etc", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32")


def _inside(real: str, roots: Iterable[str]) -> bool:
    return any(real == r or real.startswith(r.rstrip(os.sep) + os.sep) for r in roots)


def neutralize_escaping_symlinks(
    root: str | os.PathLike[str],
    ro_roots: Sequence[str] = SYSTEM_RO_ROOTS,
    limit: int = 200,
) -> list[dict[str, str]]:
    """Unlink every symlink under `root` that resolves outside it (and outside `ro_roots`).

    Never follows links (`os.walk(followlinks=False)`, `os.unlink` on the link itself). Returns
    one record per removed link: `{path, target, resolves_to}` (`path` relative to root).
    """
    root = os.fspath(root)
    if os.path.islink(root) or not os.path.isdir(root):
        return []
    real_root = os.path.realpath(root)
    allowed = [real_root, *(os.path.realpath(r) for r in ro_roots)]
    removed: list[dict[str, str]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for name in [*dirnames, *filenames]:
            p = os.path.join(dirpath, name)
            if not os.path.islink(p):
                continue
            try:
                target = os.readlink(p)
                real = os.path.realpath(p)
                if _inside(real, allowed):
                    continue
                os.unlink(p)
            except OSError:
                continue  # raced with the agent or already gone; the next sweep retries
            removed.append(
                {"path": os.path.relpath(p, root), "target": target, "resolves_to": real}
            )
            if len(removed) >= limit:
                return removed
    return removed


def log_removed(log_path: str | os.PathLike[str], removed: Iterable[dict[str, str]], source: str):
    """Append one JSON line per removed link (harness-side file, never bound into the sandbox)."""
    removed = list(removed)
    if not removed:
        return
    with open(log_path, "a", encoding="utf-8") as f:
        for entry in removed:
            f.write(json.dumps({"ts": time.time(), "source": source, **entry}) + "\n")


def read_removed(log_path: str | os.PathLike[str]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    try:
        with open(log_path, encoding="utf-8") as f:
            for line in f:
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    out.append(obj)
    except FileNotFoundError:
        pass
    return out


def main(argv: list[str]) -> int:
    """`python3 -I symlinks.py <workspace> [<log file>]`: one sweep, for manual use."""
    if not argv:
        sys.stderr.write("usage: symlinks.py <workspace> [<log file>]\n")
        return 2
    removed = neutralize_escaping_symlinks(argv[0])
    if len(argv) > 1:
        log_removed(Path(argv[1]), removed, "manual")
    for e in removed:
        print(f"removed {e['path']} -> {e['target']} (resolves to {e['resolves_to']})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
