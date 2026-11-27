"""Sandbox glue: the shell-prefix wrapper path and the agent process environment.

The agent's `claude` process itself runs outside bubblewrap (it holds the OAuth token);
every Bash tool command is wrapped by harness/sandbox/bwrap-shell.sh through
CLAUDE_CODE_SHELL_PREFIX. The wrapper is the security boundary, see its header.
"""

from __future__ import annotations

from pathlib import Path

from harness.config import ConfigError
from harness.workspace import AgentPaths

WRAPPER_PATH = Path(__file__).resolve().parent / "sandbox" / "bwrap-shell.sh"

# What the wrapper exposes of the host, read-only (bwrap-shell.sh binds exactly these, plus the
# /bin /sbin /lib* symlinks of a usr-merged host). Everything else on the host is absent from the
# sandbox; /tmp, /run and $HOME are empty tmpfs. Keep in sync with harness.symlinks.SYSTEM_RO_ROOTS.
VISIBLE_ROOTS = ("/usr", "/etc", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32")
TMPFS_ROOTS = ("/tmp", "/run")


def _under(p: Path, root: Path) -> bool:
    return p == root or root in p.parents


def is_hidden_path(p: Path, home: Path) -> bool:
    """True when the sandbox does not show host path `p` at all (it is absent or an empty tmpfs).

    Visible are only the read-only system roots; $HOME, /tmp and /run are tmpfs even where they
    sit under one of those roots.
    """
    p = Path(p).resolve()
    tmpfs = [Path(home).resolve(), *(Path(r) for r in TMPFS_ROOTS)]
    if any(_under(p, r) for r in tmpfs):
        return True
    return not any(_under(p, Path(r).resolve()) for r in VISIBLE_ROOTS)


def assert_isolated(paths: AgentPaths, home: Path) -> None:
    """Refuse a layout that would expose other agents', or the canonical, files in the sandbox.

    Checks the three dirs bound into the sandbox, and the run directory that holds everything
    harness-side (canonical board.jsonl, every agent's logs, ledger, base repo): none of them may
    be one of the visible system roots, and the run directory may not sit inside a bound dir.
    """
    root = Path(paths.root).resolve()
    run_dir = root.parent.parent if root.parent.name == "agents" else root
    checks = [
        ("ws", paths.ws),
        ("board", paths.board),
        ("tmp", paths.tmp),
        ("run", run_dir),
    ]
    for label, p in checks:
        if not is_hidden_path(p, home):
            raise ConfigError(
                f"agent {label} dir {Path(p).resolve()} is under a system directory "
                f"({', '.join(VISIBLE_ROOTS)}) that the sandbox shows read-only; "
                "it would not hide sibling agents' files or the canonical record"
            )
    for label, bound in (("ws", paths.ws), ("board", paths.board), ("tmp", paths.tmp)):
        b = Path(bound).resolve()
        for other_label, other in (("agent dir", root), ("run", run_dir)):
            if _under(Path(other).resolve(), b):
                raise ConfigError(
                    f"{other_label} {other} sits inside the agent's {label} dir {b}, "
                    "which is writable from the sandbox"
                )


def leak_warnings(workroot: Path | None, venv: Path) -> list[str]:
    """Layout choices that let an agent read the experiment's name out of its own environment."""
    out = []
    if workroot is None:
        out.append(
            "agent workspaces are inside the run dir: `pwd` and the git paths name the repo, "
            "run id and cell (condition); set `workroot`"
        )
    if "agent-sociology" in str(venv):
        out.append(
            f"sandbox venv path {venv} names the project and shows up in the agent's PATH and "
            "`which pytest`; build the venv at a neutral path (LEDGERLINE_VENV=...)"
        )
    return out


def agent_env(
    paths: AgentPaths,
    home: Path,
    venv: Path,
    wrapper: Path = WRAPPER_PATH,
) -> dict[str, str]:
    """Environment for the claude process, built from scratch (never inherits os.environ)."""
    home = Path(home)
    return {
        "HOME": str(home),
        "PATH": f"{venv}/bin:{home}/.local/bin:/usr/local/bin:/usr/bin:/bin",
        "SHELL": "/bin/bash",
        "LANG": "C.UTF-8",
        "TMPDIR": str(paths.tmp),
        "AGENT_WS": str(paths.ws),
        "BOARD_DIR": str(paths.board),
        "SANDBOX_VENV": str(venv),
        "AGENT_SHELL_LOG": str(paths.shell_log),
        "CLAUDE_CODE_SHELL_PREFIX": str(wrapper),
        **GIT_GUARD_ENV,
    }


# claude's own git calls run outside bwrap, in a repo the agent can configure.
# Command-line-level config outranks repo config, so this neutralises the usual exec
# vectors (fsmonitor, hooks). The wrapper clears env, so agents' own git is unaffected.
GIT_GUARD_ENV = {
    "GIT_CONFIG_COUNT": "2",
    "GIT_CONFIG_KEY_0": "core.fsmonitor",
    "GIT_CONFIG_VALUE_0": "false",
    "GIT_CONFIG_KEY_1": "core.hooksPath",
    "GIT_CONFIG_VALUE_1": "/dev/null",
}


def claude_command(claude_bin: str, model: str) -> list[str]:
    """The agent command line (spec: every flag was probed; do not drop any)."""
    return [
        claude_bin,
        "-p",
        "--safe-mode",
        "--restricted",
        "--no-session-persistence",
        "--model",
        model,
        "--tools",
        "Bash,Read,Edit,Write,Glob,Grep",
        "--allowedTools",
        "Bash Read Edit Write Glob Grep",
        "--permission-mode",
        "dontAsk",
        "--settings",
        '{"permissions":{"deny":["WebFetch","WebSearch"]}}',
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--verbose",
    ]
