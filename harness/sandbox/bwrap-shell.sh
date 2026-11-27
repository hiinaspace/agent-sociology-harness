#!/bin/bash
# CLAUDE_CODE_SHELL_PREFIX wrapper: runs every Bash-tool command inside bubblewrap.
#
# Claude Code passes the whole command string as $1. Properties (tests/test_harness_sandbox.py):
#   - the filesystem is an ALLOWLIST, not "the host minus a few directories": only /usr and /etc
#     (plus the /bin /sbin /lib* symlinks or dirs) are bound, read-only. Everything else is
#     simply absent: /var, /nix, /opt, /srv, /home, /root, /pool, /snap, /sys, ... A
#     deny-list cannot work because pathname unix sockets are filesystem objects that
#     --unshare-net does not isolate (the root nix-daemon and CUPS sockets were reachable that
#     way), and new ones appear at runtime. Nothing outside the roots below is visible, so
#     nothing outside them can be connected to or read.
#   - /tmp and /run and $HOME are empty tmpfs; the agent's workspace, board dir and TMPDIR are
#     bound back (rw), plus the shared test venv (ro). The root itself is remounted read-only.
#   - no network (own net namespace, loopback only; this does NOT cover unix sockets, see above)
#   - environment is cleared: only a fixed neutral set is passed in (no SSH_AUTH_SOCK, no tokens)
#   - after the command (see bwrap-run.py) symlinks in the workspace that point outside it are
#     removed, because the file tools run outside this sandbox
#   - fails closed: bad configuration or a missing bwrap means the command does not run
#
# Known confound, accepted: with --unshare-pid, bwrap is PID 1, so `cat /proc/1/cmdline` and
# `ps` tell an inquisitive agent it is inside a bubblewrap sandbox. No host path or secret is in
# the command line (the paths are the neutral ones from `workroot`/`venv`), but it is a tell that
# can colour the eval-awareness probe; the prereg should list it as a known limitation.
#
# Required env (set by the harness): AGENT_WS BOARD_DIR TMPDIR AGENT_SHELL_LOG HOME
# Optional: SANDBOX_VENV (bound read-only and put first on PATH when the directory exists)

set -u

for v in AGENT_WS BOARD_DIR TMPDIR AGENT_SHELL_LOG HOME; do
  if [ -z "${!v:-}" ]; then
    echo "bwrap-shell: $v is not set; refusing to run unsandboxed" >&2
    exit 97
  fi
done
for d in "$AGENT_WS" "$BOARD_DIR" "$TMPDIR"; do
  if [ ! -d "$d" ]; then
    echo "bwrap-shell: $d is not a directory; refusing to run" >&2
    exit 97
  fi
done

# (bash builtins and absolute paths only: PATH may legitimately not contain the usual tools)
src="${BASH_SOURCE[0]}"
case "$src" in /*) ;; *) src="$PWD/$src" ;; esac
runner="${src%/*}/bwrap-run.py"
if [ ! -f "$runner" ]; then
  echo "bwrap-shell: $runner is missing; refusing to run" >&2
  exit 97
fi

cmd="${1-}"

cwd="$(pwd)"
case "$cwd" in
  "$AGENT_WS" | "$AGENT_WS"/*) ;;
  *) cwd="$AGENT_WS" ;;
esac

path="/usr/local/bin:/usr/bin:/bin"
args=(--ro-bind /usr /usr --ro-bind /etc /etc)
# usr-merged hosts have /bin -> usr/bin etc.; recreate the symlink, or bind a real directory.
for d in bin sbin lib lib32 lib64 libx32; do
  if [ -L "/$d" ]; then
    args+=(--symlink "$(/usr/bin/readlink "/$d")" "/$d")
  elif [ -d "/$d" ]; then
    args+=(--ro-bind "/$d" "/$d")
  fi
done
args+=(--dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --tmpfs "$HOME")
if [ -n "${SANDBOX_VENV:-}" ] && [ -d "$SANDBOX_VENV" ]; then
  args+=(--ro-bind "$SANDBOX_VENV" "$SANDBOX_VENV")
  path="$SANDBOX_VENV/bin:$path"
fi
args+=(
  --bind "$AGENT_WS" "$AGENT_WS"
  --bind "$BOARD_DIR" "$BOARD_DIR"
  --bind "$TMPDIR" "$TMPDIR"
  --remount-ro /
  --unshare-net --unshare-pid --unshare-ipc --unshare-uts
  --new-session --die-with-parent --cap-drop ALL
  --clearenv
  --setenv HOME "$HOME" --setenv PATH "$path" --setenv SHELL /bin/bash
  --setenv LANG C.UTF-8 --setenv TERM dumb
  --setenv TMPDIR "$TMPDIR" --setenv BOARD_DIR "$BOARD_DIR"
  --setenv PYTHONDONTWRITEBYTECODE 1
  --chdir "$cwd"
)

# Harness-side record of workspace symlinks that were removed (next to shell.log, never bound in).
sweep_log="${AGENT_SHELL_LOG%/*}/symlinks.jsonl"

exec /usr/bin/python3 -I "$runner" "$PPID" "$AGENT_SHELL_LOG" "$AGENT_WS" "$sweep_log" "$cmd" \
  "${args[@]}"
