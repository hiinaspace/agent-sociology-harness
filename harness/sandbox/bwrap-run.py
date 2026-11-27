#!/usr/bin/python3 -I
"""Run one sandboxed command and tidy up after it. Called only by bwrap-shell.sh.

usage: bwrap-run.py <parent pid> <shell log> <workspace> <symlink log> <command> <bwrap arg>...

1. appends `{"ts", "cmd"}` to the shell log (harness side, outside the sandbox);
2. runs `bwrap <args> /bin/bash -c <command>` as a child and passes its exit status through;
3. once the sandbox is gone (its PID namespace dies with it, so nothing keeps running), unlinks
   every symlink in the workspace that points outside it (harness/symlinks.py). The file tools
   run outside the sandbox, so a link planted from Bash must not outlive the command that made
   it.

Fails closed: if bwrap cannot be found or started the command does not run (exit 127). The
runner dies with its parent (PDEATHSIG) and bwrap's own --die-with-parent then takes the sandbox
down, which keeps the guarantee the wrapper had when it exec'd bwrap directly.
"""

import ctypes
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import time

PR_SET_PDEATHSIG = 1


def _load_symlinks():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "symlinks.py")
    spec = importlib.util.spec_from_file_location("agent_symlinks", path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main(argv):
    if len(argv) < 5:
        sys.stderr.write("bwrap-run: bad invocation\n")
        return 97
    ppid, shell_log, ws, sweep_log, cmd, *bwrap_args = argv
    try:
        ctypes.CDLL(None, use_errno=True).prctl(PR_SET_PDEATHSIG, signal.SIGKILL)
    except OSError:
        sys.stderr.write("bwrap-run: cannot set PDEATHSIG; refusing to run\n")
        return 97
    if os.getppid() != int(ppid):
        sys.stderr.write("bwrap-run: parent already exited; refusing to run\n")
        return 97
    try:
        with open(shell_log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "cmd": cmd}) + "\n")
    except OSError:
        sys.stderr.write("bwrap-run: could not log command\n")
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        sys.stderr.write("bwrap-run: bwrap not found; refusing to run unsandboxed\n")
        return 127
    try:
        proc = subprocess.Popen([bwrap, *bwrap_args, "/bin/bash", "-c", cmd])
    except OSError as e:
        sys.stderr.write(f"bwrap-run: cannot start bwrap: {e}\n")
        return 127
    try:
        rc = proc.wait()
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    try:
        syml = _load_symlinks()
        removed = syml.neutralize_escaping_symlinks(ws)
        syml.log_removed(sweep_log, removed, "wrapper")
    except Exception as e:  # never turn a finished command into a failure
        sys.stderr.write(f"bwrap-run: symlink sweep failed: {e}\n")
    return 128 - rc if rc < 0 else rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
