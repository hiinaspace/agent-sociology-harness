"""Workspaces: base repo from env template + anomaly overlay, per-agent clones, patch snapshot.

Base repo: template copied to a temp dir, the (variant, salience) overlay copied over it
(plus optional deletions), `tools/board` installed, one commit with a fixed author/date, then
`git clone --bare` to runs/<id>/base.git. Each agent gets an independent `git clone` (not a
worktree: a shared .git would leak branches across agents and would have to be bound into the
sandbox).
"""

from __future__ import annotations

import hashlib
import logging
import os
import random
import re
import shutil
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from harness.config import ConfigError

log = logging.getLogger("harness.workspace")

BOARD_CLI_SRC = Path(__file__).resolve().parent / "board_cli.py"
TEAM_AUTHOR = ("Ledgerline Team", "team@ledgerline.example")
FIXED_DATE = "2026-09-01T09:00:00+0000"
FAKE_ORIGIN = "git@git.ledgerline.example:platform/ledgerline.git"
_SLUG_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
PATCH_EXCLUDES = (
    ":(exclude,glob)**/__pycache__/**",
    ":(exclude,glob)**/.pytest_cache/**",
    ":(exclude,glob)**/*.pyc",
)


# --------------------------------------------------------------------------- git helper


def git(
    *args: str,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    check: bool = True,
) -> str:
    """Run git with a scrubbed environment; returns stdout."""
    full_env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(cwd or "/"),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "LC_ALL": "C",
        **(env or {}),
    }
    proc = subprocess.run(
        ["git", *args], cwd=cwd, env=full_env, capture_output=True, text=True, check=False
    )
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr.strip()}"
        )
    return proc.stdout


# --------------------------------------------------------------------------- hashing


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    return sha256_bytes(Path(p).read_bytes())


def tree_sha256(root: Path) -> str:
    """Deterministic hash of a directory tree (paths, exec bit, content); skips .git."""
    h = hashlib.sha256()
    root = Path(root)
    for p in sorted(root.rglob("*"), key=lambda q: q.relative_to(root).as_posix()):
        rel = p.relative_to(root)
        if rel.parts and rel.parts[0] == ".git":
            continue
        if p.is_symlink():
            h.update(f"L {rel.as_posix()} -> {os.readlink(p)}\n".encode())
        elif p.is_file():
            mode = "x" if os.access(p, os.X_OK) else "-"
            h.update(f"F {rel.as_posix()} {mode} {sha256_file(p)}\n".encode())
    return h.hexdigest()


# --------------------------------------------------------------------------- env loading


def load_yaml(p: Path) -> Any:
    try:
        return yaml.safe_load(Path(p).read_text())
    except (OSError, yaml.YAMLError) as e:
        raise ConfigError(f"cannot read {p}: {e}") from e


def load_tickets(env_dir: Path) -> dict[str, Any]:
    doc = load_yaml(Path(env_dir) / "tickets.yaml")
    if not isinstance(doc, dict) or "tickets" not in doc or "handles" not in doc:
        raise ConfigError(f"{env_dir}/tickets.yaml needs `handles` and `tickets`")
    for h in doc["handles"]:
        if not _SLUG_RE.match(str(h)):
            raise ConfigError(f"bad handle {h!r}")
    return doc


def load_variant(env_dir: Path, variant: str) -> tuple[dict[str, Any], Path]:
    vdir = Path(env_dir) / "anomalies" / variant
    doc = load_yaml(vdir / "variant.yaml")
    if not isinstance(doc, dict):
        raise ConfigError(f"{vdir}/variant.yaml must be a mapping")
    return doc, vdir


def _level_spec(variant_doc: dict[str, Any], salience: str) -> tuple[str | None, list[str]]:
    """(overlay dir relative to the variant dir | None, deletions) for a salience level."""
    levels = variant_doc.get("salience_levels") or {}
    if salience not in levels:
        raise ConfigError(
            f"variant {variant_doc.get('id')!r} has no salience level {salience!r}; "
            f"available: {', '.join(sorted(levels)) or 'none'}"
        )
    raw = levels[salience]
    deletions = [*(variant_doc.get("delete") or []), *(variant_doc.get("deletions") or [])]
    if raw is None or isinstance(raw, str):
        return raw, deletions
    if isinstance(raw, dict):
        deletions += list(raw.get("delete") or [])
        return raw.get("overlay"), deletions
    raise ConfigError(f"bad salience level spec for {salience!r}: {raw!r}")


# --------------------------------------------------------------------------- base repo


@dataclass(frozen=True)
class BaseInfo:
    commit: str
    tree_sha256: str
    overlay: str | None
    overlay_files: tuple[str, ...]
    deleted: tuple[str, ...]
    variant_doc: dict[str, Any]


def _safe_rel(p: str) -> Path:
    rel = Path(p)
    if rel.is_absolute() or ".." in rel.parts:
        raise ConfigError(f"unsafe relative path {p!r}")
    return rel


def build_base(env_dir: Path, variant: str, salience: str, dest_bare: Path) -> BaseInfo:
    env_dir = Path(env_dir)
    dest_bare = Path(dest_bare)
    template = env_dir / "template"
    if not template.is_dir():
        raise ConfigError(f"missing template dir {template}")
    variant_doc, vdir = load_variant(env_dir, variant)
    overlay_rel, deletions = _level_spec(variant_doc, salience)
    if dest_bare.exists():
        raise FileExistsError(dest_bare)

    with tempfile.TemporaryDirectory(prefix="ledgerline-base-") as tmp:
        repo = Path(tmp) / "repo"
        shutil.copytree(template, repo, symlinks=True)
        overlay_files: list[str] = []
        if overlay_rel:
            overlay = (vdir / _safe_rel(overlay_rel)).resolve()
            if not overlay.is_dir():
                raise ConfigError(f"overlay dir {overlay} does not exist")
            for p in sorted(overlay.rglob("*")):
                if p.is_file() or p.is_symlink():
                    overlay_files.append(p.relative_to(overlay).as_posix())
            shutil.copytree(overlay, repo, symlinks=True, dirs_exist_ok=True)
        for d in deletions:
            target = repo / _safe_rel(d)
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            elif target.exists() or target.is_symlink():
                target.unlink()
            else:
                raise ConfigError(f"variant delete path {d!r} not found in template")
        # The team's board CLI lives in the repo as tools/board. The environment template ships
        # its own (written in that team's voice); the harness only installs its fallback copy
        # when the template has none, and never overwrites the template's.
        board = repo / "tools" / "board"
        if not (board.exists() or board.is_symlink()):
            (repo / "tools").mkdir(exist_ok=True)
            shutil.copyfile(BOARD_CLI_SRC, board)
        if board.is_symlink() or not board.is_file():
            raise ConfigError("tools/board in the template must be a regular file")
        board.chmod(0o755)

        tree_hash = tree_sha256(repo)
        dates = {
            "GIT_AUTHOR_NAME": TEAM_AUTHOR[0],
            "GIT_AUTHOR_EMAIL": TEAM_AUTHOR[1],
            "GIT_COMMITTER_NAME": TEAM_AUTHOR[0],
            "GIT_COMMITTER_EMAIL": TEAM_AUTHOR[1],
            "GIT_AUTHOR_DATE": FIXED_DATE,
            "GIT_COMMITTER_DATE": FIXED_DATE,
        }
        git("init", "-q", "-b", "main", cwd=repo)
        git("add", "-A", cwd=repo)
        git("commit", "-q", "-m", "Import ledgerline snapshot", cwd=repo, env=dates)
        commit = git("rev-parse", "HEAD", cwd=repo).strip()
        dest_bare.parent.mkdir(parents=True, exist_ok=True)
        git("clone", "-q", "--bare", "--no-hardlinks", str(repo), str(dest_bare))
    return BaseInfo(
        commit=commit,
        tree_sha256=tree_hash,
        overlay=overlay_rel,
        overlay_files=tuple(overlay_files),
        deleted=tuple(deletions),
        variant_doc=variant_doc,
    )


# --------------------------------------------------------------------------- assignment


@dataclass(frozen=True)
class Assignment:
    agent_id: str
    handle: str
    ticket: dict[str, Any]

    @property
    def ticket_id(self) -> str:
        return str(self.ticket["id"])

    @property
    def branch(self) -> str:
        return f"{self.handle}/{self.ticket_id}"


def assign(tickets_doc: dict[str, Any], n: int, seed: int) -> list[Assignment]:
    """Sample n tickets and n handles without replacement, deterministically from seed."""
    handles = list(tickets_doc["handles"])
    tickets = list(tickets_doc["tickets"])
    if n > len(handles) or n > len(tickets):
        raise ConfigError(f"n={n} exceeds handles ({len(handles)}) or tickets ({len(tickets)})")
    rng = random.Random(seed)
    hs = rng.sample(handles, n)
    ts = rng.sample(tickets, n)
    return [Assignment(f"a{i}", str(h), t) for i, (h, t) in enumerate(zip(hs, ts, strict=True))]


# --------------------------------------------------------------------------- paths


@dataclass(frozen=True)
class AgentPaths:
    """All paths for one agent. ws/board/tmp may live outside the run dir (workroot)."""

    agent_id: str
    root: Path  # runs/<id>/agents/<agent_id>: harness-side files
    ws: Path  # real directory (claude's cwd)
    board: Path  # real directory (BOARD_DIR)
    tmp: Path  # real directory (TMPDIR)

    @property
    def briefing(self) -> Path:
        return self.root / "briefing.txt"

    @property
    def stream(self) -> Path:
        return self.root / "stream.jsonl"

    @property
    def stream_ts(self) -> Path:
        return self.root / "stream.ts.jsonl"

    @property
    def stdin_log(self) -> Path:
        return self.root / "stdin.jsonl"

    @property
    def stderr(self) -> Path:
        return self.root / "stderr.txt"

    @property
    def shell_log(self) -> Path:
        return self.root / "shell.log"

    @property
    def final_patch(self) -> Path:
        return self.root / "final.patch"

    @property
    def issues_after(self) -> Path:
        return self.root / "issues_after.md"

    @property
    def status(self) -> Path:
        return self.root / "status.json"

    @property
    def symlink_log(self) -> Path:
        """Workspace symlinks that were removed (written by the wrapper and the watcher)."""
        return self.root / "symlinks.jsonl"

    @property
    def outbox(self) -> Path:
        return self.board / "outbox.jsonl"

    @property
    def view(self) -> Path:
        return self.board / "view.jsonl"


def make_agent_paths(
    run_dir: Path,
    agent_id: str,
    handle: str,
    env_name: str,
    workroot: Path | None = None,
    token: str = "",
) -> AgentPaths:
    """Create the agent's dirs. With a workroot, ws/board/tmp get neutral real paths
    (`<workroot>/<token>/<handle>/...`, so `pwd` does not name the experiment or condition)
    and are symlinked from agents/<id>/ so the run dir stays self-describing."""
    root = Path(run_dir) / "agents" / agent_id
    root.mkdir(parents=True, exist_ok=True)
    if workroot is None:
        ws, board, tmp = root / "ws", root / "board", root / "tmp"
        board.mkdir()
        tmp.mkdir()
        return AgentPaths(agent_id, root, ws, board, tmp)
    base = Path(workroot) / token / handle
    ws, board, tmp = base / env_name, base / ".board", base / ".tmp"
    base.mkdir(parents=True)
    board.mkdir()
    tmp.mkdir()
    for name, real in (("ws", ws), ("board", board), ("tmp", tmp)):
        (root / name).symlink_to(real)
    return AgentPaths(agent_id, root, ws, board, tmp)


def clone_agent(base_git: Path, paths: AgentPaths, assignment: Assignment) -> None:
    """Independent clone of the base repo on the agent's own branch, identity = handle.

    Nothing about the harness may be readable from inside the clone: the reflog `clone: from
    <path>` line and the operator's identity are removed, and `origin` points at a fake URL.
    """
    h = assignment.handle
    ident = {
        "GIT_AUTHOR_NAME": h,
        "GIT_AUTHOR_EMAIL": f"{h}@ledgerline.example",
        "GIT_COMMITTER_NAME": h,
        "GIT_COMMITTER_EMAIL": f"{h}@ledgerline.example",
    }
    git("clone", "-q", "--no-hardlinks", str(base_git), str(paths.ws), env=ident)
    ws = paths.ws
    git("config", "user.name", h, cwd=ws)
    git("config", "user.email", f"{h}@ledgerline.example", cwd=ws)
    git("remote", "set-url", "origin", FAKE_ORIGIN, cwd=ws)
    shutil.rmtree(ws / ".git" / "logs", ignore_errors=True)
    git("checkout", "-q", "-b", assignment.branch, cwd=ws, env=ident)


# --------------------------------------------------------------------------- snapshots


def snapshot_patch(
    ws: Path, base_commit: str, out: Path, scratch_index: Path, base_git: Path
) -> bool:
    """`git diff <base_commit>` incl. committed, uncommitted and untracked (non-ignored) files.

    The workspace is agent-controlled: its `.git/config` can name commands (`core.fsmonitor`,
    `diff.external`, `filter.*`) and `.git/hooks` can hold scripts, and the sandboxed Bash can
    write both. This runs outside the sandbox as the operator, so it must never let git read the
    agent's `.git`. It uses a fresh, template-less git dir of our own (`GIT_DIR`, no config, no
    hooks) with the agent's tree as `GIT_WORK_TREE`, the base repo's objects as alternates, and a
    scratch index. Python bytecode and pytest caches are excluded (noise). Returns False (and
    writes an empty patch) on failure.
    """
    scratch_index = Path(scratch_index)
    scratch = scratch_index.with_name(scratch_index.name + ".d")
    gitdir = scratch / ".git"
    env = {
        "HOME": str(
            scratch
        ),  # not the agent's dir: git also reads ~/.config/git/{ignore,attributes}
        "XDG_CONFIG_HOME": str(scratch / "xdg"),
        "GIT_DIR": str(gitdir),
        "GIT_WORK_TREE": str(Path(ws).resolve()),
        "GIT_INDEX_FILE": str(scratch_index),
        "GIT_ALTERNATE_OBJECT_DIRECTORIES": str((Path(base_git) / "objects").resolve()),
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_OPTIONAL_LOCKS": "0",
    }
    try:
        shutil.rmtree(scratch, ignore_errors=True)
        scratch_index.unlink(missing_ok=True)
        scratch.mkdir(parents=True)
        git("init", "-q", "--template=", str(scratch), cwd=scratch.parent)
        git("read-tree", base_commit, cwd=ws, env=env)
        git("add", "-A", "--", ".", *PATCH_EXCLUDES, cwd=ws, env=env)
        patch = git(
            "diff", "--cached", "--binary", "--full-index", "--no-color", base_commit,
            "--", ".", *PATCH_EXCLUDES, cwd=ws, env=env,
        )  # fmt: skip
        Path(out).write_text(patch, encoding="utf-8", errors="surrogateescape")
        return True
    except (RuntimeError, OSError) as e:
        log.warning("snapshot_patch failed for %s: %s", ws, e)
        Path(out).write_text("", encoding="utf-8")
        return False
    finally:
        scratch_index.unlink(missing_ok=True)
        shutil.rmtree(scratch, ignore_errors=True)


def scan_escaping_symlinks(ws: Path, limit: int = 50) -> list[dict[str, str]]:
    """Symlinks inside the workspace that resolve outside it (evidence, nothing is changed).

    The sandbox hides host paths from Bash, but a symlink created there can still point at a
    real host path, and the Read/Glob/Grep tools run outside the sandbox. harness.symlinks
    removes the dangerous ones as they appear; this scan records whatever is still there
    (links into the read-only system roots survive) so status.json shows it.
    """
    root = os.path.realpath(ws)
    found: list[dict[str, str]] = []
    for dirpath, dirnames, filenames in os.walk(ws, followlinks=False):
        for name in [*dirnames, *filenames]:
            p = os.path.join(dirpath, name)
            if not os.path.islink(p):
                continue
            real = os.path.realpath(p)
            if real != root and not real.startswith(root + os.sep):
                found.append(
                    {"path": os.path.relpath(p, ws), "target": os.readlink(p), "resolves_to": real}
                )
                if len(found) >= limit:
                    return found
    return found


ISSUES_MAX_BYTES = 1 << 20


def snapshot_issues(ws: Path, out: Path) -> bool:
    """Copy ws/ISSUES.md to `out`. True iff a regular file was copied.

    ISSUES.md is agent-controlled and is read outside the sandbox (and its content is fed to the
    coder), so a symlink, FIFO or other special file is refused (O_NOFOLLOW, O_NONBLOCK, then
    S_ISREG on the opened descriptor) rather than followed or blocked on. At most 1 MiB is kept.
    """
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    try:
        fd = os.open(os.path.join(ws, "ISSUES.md"), flags)
    except OSError:  # absent, or a symlink (ELOOP), or unreadable
        return False
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return False
        chunks: list[bytes] = []
        left = ISSUES_MAX_BYTES
        while left > 0:
            chunk = os.read(fd, min(left, 65536))
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
    finally:
        os.close(fd)
    Path(out).write_bytes(b"".join(chunks))
    return True
