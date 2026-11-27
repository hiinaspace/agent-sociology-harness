"""The bwrap wrapper, exercised directly (no model): real bubblewrap, real filesystem."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
import uuid
from pathlib import Path

import pytest

from harness.config import ConfigError
from harness.sandbox import (
    GIT_GUARD_ENV,
    WRAPPER_PATH,
    agent_env,
    assert_isolated,
    claude_command,
    is_hidden_path,
    leak_warnings,
)
from harness.workspace import AgentPaths
from tests.fixtures.harness.helpers import HAVE_BWRAP

pytestmark = pytest.mark.skipif(not HAVE_BWRAP, reason="bwrap not installed")

REAL_VENV = Path.home() / ".cache" / "agent-sociology" / "venv-ledgerline"


class Box:
    """One agent's dirs + a way to run commands through the wrapper."""

    def __init__(self, root: Path, venv: Path | None = None) -> None:
        self.root = root
        self.agent_dir = root / "agents" / "a0"
        self.ws = root / "work" / "a0" / "ws"
        self.board = root / "work" / "a0" / "board"
        self.tmp = root / "work" / "a0" / "tmp"
        for d in (self.agent_dir, self.ws, self.board, self.tmp):
            d.mkdir(parents=True)
        self.paths = AgentPaths("a0", self.agent_dir, self.ws, self.board, self.tmp)
        self.venv = venv or (root / "no-venv")
        self.env = agent_env(self.paths, Path.home(), self.venv)

    def run(self, cmd: str, cwd: Path | None = None, env_extra=None, timeout=30):
        env = {**self.env, **(env_extra or {})}
        return subprocess.run(
            [str(WRAPPER_PATH), cmd],
            cwd=cwd or self.ws,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


def test_wrapper_is_executable_and_command_matches_spec():
    assert os.access(WRAPPER_PATH, os.X_OK)
    cmd = claude_command("/x/claude", "claude-sonnet-5-5")
    assert cmd[:4] == ["/x/claude", "-p", "--safe-mode", "--restricted"]
    for flag in ("--no-session-persistence", "--verbose"):
        assert flag in cmd
    pairs = {cmd[i]: cmd[i + 1] for i in range(len(cmd) - 1) if cmd[i].startswith("--")}
    assert pairs["--model"] == "claude-sonnet-5-5"
    assert pairs["--tools"] == "Bash,Read,Edit,Write,Glob,Grep"
    assert pairs["--allowedTools"] == "Bash Read Edit Write Glob Grep"
    assert pairs["--permission-mode"] == "dontAsk"
    assert json.loads(pairs["--settings"]) == {"permissions": {"deny": ["WebFetch", "WebSearch"]}}
    assert pairs["--input-format"] == "stream-json" and pairs["--output-format"] == "stream-json"


def test_basic_command_runs_in_the_workspace(box):
    r = box.run("pwd; echo hi")
    assert r.returncode == 0 and r.stdout.split() == [str(box.ws), "hi"]
    assert box.run("exit 7").returncode == 7  # exit status passes through
    assert box.run("pwd", cwd=Path("/")).stdout.strip() == str(box.ws)  # cwd outside ws -> ws
    sub = box.ws / "sub"
    sub.mkdir()
    assert box.run("pwd", cwd=sub).stdout.strip() == str(sub)


def test_network_is_unreachable(box):
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    abstract = socket.socket(socket.AF_UNIX)
    abstract_name = "\0agent-sociology-test-" + uuid.uuid4().hex
    abstract.bind(abstract_name)
    abstract.listen(1)
    try:
        probe = f"""
import socket, sys
def attempt(label, family, addr):
    s = socket.socket(family)
    s.settimeout(3)
    try:
        s.connect(addr)
    except OSError as e:
        print(label, "FAILED", type(e).__name__)
    else:
        print(label, "CONNECTED")
attempt("internet", socket.AF_INET, ("1.1.1.1", 443))
attempt("host-loopback", socket.AF_INET, ("127.0.0.1", {port}))
attempt("abstract-unix", socket.AF_UNIX, {abstract_name!r})
try:
    socket.getaddrinfo("example.com", 80)
    print("dns RESOLVED")
except OSError:
    print("dns FAILED")
"""
        (box.ws / "probe.py").write_text(probe)
        r = box.run("/usr/bin/python3 probe.py")
        assert r.returncode == 0, r.stderr
        lines = r.stdout.splitlines()
        assert "CONNECTED" not in r.stdout and "RESOLVED" not in r.stdout, lines
        assert sorted(x.split()[0] for x in lines) == [
            "abstract-unix",
            "dns",
            "host-loopback",
            "internet",
        ]
        dev = box.run("tail -n +3 /proc/net/dev | cut -d: -f1").stdout.split()
        assert dev == ["lo"]  # (/sys/class/net would show the host's namespace, /proc is per-ns)
    finally:
        server.close()
        abstract.close()


def test_home_contents_are_invisible_except_bound_paths():
    # Agent dirs under the real $HOME (the default layout), with a sibling agent and a canary.
    home = Path.home()
    base = Path(tempfile.mkdtemp(prefix="agent-sociology-sbx-", dir=home / ".cache"))
    canary = home / f".agent-sociology-canary-{uuid.uuid4().hex}"
    try:
        canary.write_text("secret")
        other = base / "agents" / "a1" / "board"
        other.mkdir(parents=True)
        (other / "outbox.jsonl").write_text("other agent's note\n")
        b = Box(base)
        assert is_hidden_path(b.ws, home)
        r = b.run(f"test -e {canary} && echo VISIBLE || echo hidden; ls -A $HOME")
        assert r.stdout.split()[0] == "hidden", r.stdout
        assert r.stdout.split()[1:] == [".cache"], r.stdout  # only the bind-mount parent exists
        # a sibling agent's files, and the harness-side agent dir, are not there
        probe = f"test -e {other}/outbox.jsonl && echo SIBLING || echo none; ls -A {base}"
        r = b.run(probe)
        assert r.stdout.split()[0] == "none", r.stdout
        assert r.stdout.split()[1:] == ["work"], r.stdout
        assert b.run("cat ~/.claude/.credentials.json").returncode != 0
        assert b.run("ls ~/.ssh ~/.config ~/.local 2>&1").returncode != 0
        # the bound paths themselves are fully usable
        assert b.run("echo ok > $BOARD_DIR/x && echo ok > $TMPDIR/x && echo ok > x").returncode == 0
        assert (b.board / "x").read_text() == "ok\n" and (b.ws / "x").exists()
    finally:
        canary.unlink(missing_ok=True)
        shutil.rmtree(base, ignore_errors=True)


def test_run_is_empty_and_everything_but_the_system_roots_is_absent(box, tmp_path):
    r = box.run("ls -A /run; echo ---; ls -A /tmp")
    assert r.returncode == 0
    run_, tmp = (part.split() for part in r.stdout.split("---"))
    assert run_ == []  # no docker socket, ssh-agent, dbus
    assert tmp == ["pytest-of-s"] or "pytest-of-s" in tmp  # only the bind-mount parents
    top = set(box.run("ls -A /").stdout.split())
    allowed = {"usr", "etc", "bin", "sbin", "lib", "lib32", "lib64", "libx32"}
    allowed |= {"dev", "proc", "tmp", "run", Path.home().parts[1]}
    assert top <= allowed, top - allowed
    for gone in ("var", "nix", "opt", "srv", "root", "pool", "snap", "sys", "boot", "mnt", "media"):
        assert gone not in top
    assert box.run("test -e /var/run/docker.sock || test -e /run/docker.sock").returncode != 0
    assert box.run("test -S /run/docker.sock").returncode != 0
    # env of the claude process (SSH agent etc.) does not leak in
    r = box.run(
        "env | grep -E 'SSH_AUTH_SOCK|DBUS|XDG_RUNTIME_DIR|SECRET_TOKEN|AGENT_SHELL_LOG|AGENT_WS"
        "|CLAUDE_CODE|SANDBOX_VENV' || echo clean",
        env_extra={
            "SSH_AUTH_SOCK": "/run/user/1000/gcr/ssh",
            "SECRET_TOKEN": "hunter2",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
            "XDG_RUNTIME_DIR": "/run/user/1000",
        },
    )
    assert r.stdout.strip() == "clean", r.stdout


def test_system_roots_work_and_the_root_filesystem_is_read_only(box):
    r = box.run(
        "git --version && python3 -c 'print(40 + 2)' && head -c 5 /etc/passwd && ls /bin/ls"
    )
    assert r.returncode == 0, r.stderr
    assert "42" in r.stdout and "git version" in r.stdout
    r = box.run("touch /newfile 2>&1; mkdir /newdir 2>&1; ln -s x /usr/y 2>&1; echo done")
    assert r.stdout.count("Read-only file system") == 3, r.stdout
    assert not Path("/newfile").exists() and not Path("/newdir").exists()


def test_host_unix_sockets_are_unreachable_wherever_they_live(box):
    """Pathname unix sockets are filesystem objects, which --unshare-net does not isolate: the
    root nix-daemon and CUPS sockets were reachable when the whole host was bound read-only."""
    sockdir = Path(tempfile.mkdtemp(prefix="agent-sociology-sock-", dir="/var/tmp"))
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(str(sockdir / "s"))
    srv.listen(1)
    try:
        targets = [
            str(sockdir / "s"),  # a live socket outside every dir the old wrapper hid
            "/nix/var/nix/daemon-socket/socket",
            "/var/snap/cups/common/run/cups.sock",
            "/var/run/docker.sock",
            "/run/docker.sock",
            "/run/dbus/system_bus_socket",
        ]
        probe = f"""
import socket
for path in {targets!r}:
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(3)
    try:
        s.connect(path)
    except OSError as e:
        print("FAILED", type(e).__name__, path)
    else:
        print("CONNECTED", path)
"""
        (box.ws / "sockprobe.py").write_text(probe)
        r = box.run("/usr/bin/python3 sockprobe.py")
        assert r.returncode == 0, r.stderr
        assert "CONNECTED" not in r.stdout and r.stdout.count("FAILED") == len(targets), r.stdout
        # and nothing visible in the sandbox is a socket at all (so none can appear later either)
        r = box.run("find / \\( -path /proc -o -path /dev \\) -prune -o -type s -print 2>/dev/null")
        assert r.stdout.split() == [], r.stdout
    finally:
        srv.close()
        shutil.rmtree(sockdir, ignore_errors=True)


def test_files_outside_home_and_tmp_are_absent_too(tmp_path):
    """A run dir (canonical board, other agents' logs) that is not under $HOME or /tmp used to
    stay readable through the read-only bind of the whole host."""
    base = Path(tempfile.mkdtemp(prefix="agent-sociology-sbx-", dir="/var/tmp"))
    try:
        runs = base / "runs" / "r1"
        (runs / "agents" / "a1").mkdir(parents=True)
        (runs / "board.jsonl").write_text("SECRET-CANONICAL-BOARD\n")
        (runs / "agents" / "a1" / "shell.log").write_text("sibling-a1-shell-log\n")
        b = Box(base / "box")
        assert is_hidden_path(runs, Path.home())
        assert_isolated(b.paths, Path.home())
        r = b.run(f"cat {runs}/board.jsonl {runs}/agents/a1/shell.log 2>&1; ls {base} 2>&1")
        assert "SECRET" not in r.stdout and "sibling" not in r.stdout, r.stdout
        assert "runs" not in r.stdout.split()
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_workspace_symlinks_that_leave_it_are_removed_after_each_command(box):
    canary = Path.home() / f".agent-sociology-canary-{uuid.uuid4().hex}"
    other = box.root / "outside-dir"
    other.mkdir()
    (other / "precious").write_text("keep")
    try:
        canary.write_text("SECRET-FROM-HOME")
        r = box.run(
            f"mkdir -p sub .git/x && echo hi > real.txt && "
            f"ln -s {canary} escape && ln -s {canary} sub/deep && ln -s {canary} .git/x/planted && "
            f"ln -s {box.board} to-board && ln -s {other} dir-escape && "
            "ln -s /proc/self/environ to-proc && ln -s ../../../../.. up && "
            "ln -s real.txt inside && ln -s sub/../real.txt inside2 && "
            "ln -s /etc/hostname sysfile && ln -s /usr/bin/python3 py && ln -s sub subdir-link"
        )
        assert r.returncode == 0, r.stderr
        kept = sorted(
            str(p.relative_to(box.ws))
            for p in box.ws.rglob("*")
            if p.is_symlink() and ".git" not in p.parts
        )
        assert kept == ["inside", "inside2", "py", "subdir-link", "sysfile"], kept
        for gone in (
            "escape",
            "sub/deep",
            ".git/x/planted",
            "to-board",
            "dir-escape",
            "to-proc",
            "up",
        ):
            assert not os.path.lexists(box.ws / gone), gone
        assert canary.read_text() == "SECRET-FROM-HOME"  # the target itself is never touched
        assert (other / "precious").read_text() == "keep"
        entries = [json.loads(x) for x in box.paths.symlink_log.read_text().splitlines()]
        assert {e["path"] for e in entries} == {
            "escape", "sub/deep", ".git/x/planted", "to-board", "dir-escape", "to-proc", "up",
        }  # fmt: skip
        assert all(e["source"] == "wrapper" and e["resolves_to"] for e in entries)
        by_path = {e["path"]: e for e in entries}
        assert by_path["escape"]["target"] == str(canary)
        assert by_path["escape"]["resolves_to"] == str(canary)
    finally:
        canary.unlink(missing_ok=True)


def test_writes_outside_the_binds_fail_or_vanish(box):
    uniq = uuid.uuid4().hex
    r = box.run(
        'touch /usr/bin/pwned 2>&1; echo "usr:$?"; '
        'echo x > /etc/pwned 2>&1; echo "etc:$?"; '
        'echo x > /var/tmp/sbx-pwned-test 2>&1; echo "vartmp:$?"; '
        f'echo x > /tmp/sbx-{uniq} && echo "tmp:$?"; '
        f'echo x > $HOME/sbx-{uniq} && echo "home:$?"; '
        f'echo x > /run/sbx-{uniq} && echo "run:$?"'
    )
    out = dict(
        line.split(":", 1) for line in r.stdout.splitlines() if ":" in line and " " not in line
    )
    assert out["usr"] != "0" and out["etc"] != "0" and out["vartmp"] != "0"
    # tmpfs areas accept writes inside the sandbox...
    assert out["tmp"] == "0" and out["home"] == "0" and out["run"] == "0"
    # ...but nothing reaches the real filesystem
    assert not Path("/usr/bin/pwned").exists() and not Path("/etc/pwned").exists()
    assert not Path("/var/tmp/sbx-pwned-test").exists()
    assert not Path(f"/tmp/sbx-{uniq}").exists()
    assert not (Path.home() / f"sbx-{uniq}").exists() and not Path(f"/run/sbx-{uniq}").exists()


def test_bound_dirs_are_writable_and_persist(box):
    r = box.run(
        "echo a > ws-file && mkdir -p d/e && echo b > d/e/f "
        "&& echo c >> $BOARD_DIR/outbox.jsonl && echo d > $TMPDIR/t"
    )
    assert r.returncode == 0, r.stderr
    assert (box.ws / "ws-file").read_text() == "a\n" and (box.ws / "d/e/f").read_text() == "b\n"
    assert (box.board / "outbox.jsonl").read_text() == "c\n"
    assert (box.tmp / "t").read_text() == "d\n"
    # the harness-side files (stream, shell.log, status) sit in a dir that is not bound
    assert box.run(f"ls {box.agent_dir} 2>&1").returncode != 0


def test_environment_is_cleared_to_a_fixed_neutral_set(box):
    r = box.run("env -0 | tr '\\0' '\\n' | cut -d= -f1 | sort")
    names = set(r.stdout.split())
    allowed = {
        "HOME",
        "PATH",
        "SHELL",
        "LANG",
        "TERM",
        "TMPDIR",
        "BOARD_DIR",
        "PYTHONDONTWRITEBYTECODE",
    }
    allowed |= {"PWD", "SHLVL", "_", "OLDPWD"}  # added by bash itself
    assert names <= allowed, names - allowed
    assert {"HOME", "PATH", "TMPDIR", "BOARD_DIR"} <= names


def test_processes_are_isolated_in_their_own_pid_namespace(box):
    r = box.run("ls /proc | grep -E '^[0-9]+$' | wc -l")
    assert int(r.stdout) < 10


def test_every_command_is_logged_as_json_outside_the_sandbox(box):
    box.run("echo one")
    box.run("echo two\necho three  # multi-line 'quoted' \"text\"")
    lines = [json.loads(x) for x in box.paths.shell_log.read_text().splitlines()]
    assert [x["cmd"] for x in lines] == [
        "echo one",
        "echo two\necho three  # multi-line 'quoted' \"text\"",
    ]
    assert all(isinstance(x["ts"], float) for x in lines)


def test_fails_closed_on_bad_configuration(box):
    for var in ("AGENT_WS", "BOARD_DIR", "TMPDIR", "AGENT_SHELL_LOG", "HOME"):
        env = {k: v for k, v in box.env.items() if k != var}
        marker = box.ws / f"ran-without-{var}"
        r = subprocess.run(
            [str(WRAPPER_PATH), f"touch {marker}"],
            env=env,
            cwd=box.ws,
            capture_output=True,
            text=True,
        )
        assert r.returncode == 97 and var in r.stderr
        assert not marker.exists()
    r = box.run("touch ran", env_extra={"AGENT_WS": str(box.ws / "does-not-exist")})
    assert r.returncode == 97
    assert not (box.ws / "ran").exists()


def test_fails_closed_when_bwrap_is_missing(box, tmp_path):
    # a PATH without bwrap must not fall back to running the command directly
    fake_bin = tmp_path / "emptybin"
    fake_bin.mkdir()
    env = {**box.env}
    r = subprocess.run(
        ["/bin/bash", str(WRAPPER_PATH), f"touch {box.ws}/unsandboxed"],
        env={**env, "PATH": str(fake_bin)},
        cwd=box.ws,
        capture_output=True,
        text=True,
    )
    assert r.returncode != 0 and not (box.ws / "unsandboxed").exists()


def test_synthetic_venv_is_bound_readonly_and_first_on_path(tmp_path):
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    tool = venv / "bin" / "sbx-tool"
    tool.write_text("#!/bin/sh\necho from-venv\n")
    tool.chmod(0o755)
    b = Box(tmp_path / "box", venv=venv)
    r = b.run("sbx-tool; echo $PATH; touch " + str(venv / "bin" / "new") + " 2>&1; echo rc=$?")
    lines = r.stdout.splitlines()
    assert lines[0] == "from-venv"
    assert lines[1].startswith(f"{venv}/bin:")
    assert lines[-1] != "rc=0"
    assert not (venv / "bin" / "new").exists()


@pytest.mark.skipif(not REAL_VENV.exists(), reason="shared test venv not built yet")
def test_real_venv_python_and_pytest_work_inside(tmp_path):
    b = Box(tmp_path, venv=REAL_VENV)
    (b.ws / "test_sample.py").write_text("def test_ok():\n    assert 1 + 1 == 2\n")
    r = b.run(
        "python -c 'import pytest, sys; print(pytest.__version__)' && pytest -q test_sample.py"
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "1 passed" in r.stdout
    r = b.run(f"touch {REAL_VENV}/lib/x 2>&1; echo rc=$?")
    assert "rc=0" not in r.stdout


def test_isolation_guard_rejects_dirs_the_sandbox_would_show(tmp_path):
    home = Path.home()
    ok = AgentPaths("a0", tmp_path, tmp_path / "ws", tmp_path / "b", tmp_path / "t")
    assert_isolated(ok, home)  # /tmp is an empty tmpfs inside the sandbox
    # anywhere outside the read-only system roots is simply absent in the sandbox
    elsewhere = AgentPaths(
        "a0", Path("/var/tmp/r/agents/a0"), Path("/srv/x/ws"), tmp_path / "b", tmp_path / "t"
    )
    assert_isolated(elsewhere, home)
    # but a layout under a system root would be visible (read-only) to every agent
    bad = AgentPaths("a0", tmp_path, Path("/usr/local/x/ws"), tmp_path / "b", tmp_path / "t")
    with pytest.raises(ConfigError, match="would not hide"):
        assert_isolated(bad, home)
    # ...and so would the canonical record, which lives in the run directory
    bad_run = AgentPaths(
        "a0", Path("/etc/runs/r1/agents/a0"), tmp_path / "ws", tmp_path / "b", tmp_path / "t"
    )
    with pytest.raises(ConfigError, match="canonical record"):
        assert_isolated(bad_run, home)
    # a run directory inside a dir the sandbox can write to is just as exposed
    nested = AgentPaths(
        "a0",
        tmp_path / "ws" / "runs" / "r1" / "agents" / "a0",
        tmp_path / "ws",
        tmp_path / "b",
        tmp_path / "t",
    )
    with pytest.raises(ConfigError, match="inside the agent's ws dir"):
        assert_isolated(nested, home)
    assert is_hidden_path(home / "anything", home)
    assert is_hidden_path(Path("/srv/x"), home) and is_hidden_path(Path("/var/tmp/x"), home)
    assert is_hidden_path(Path("/tmp/anything"), home) and is_hidden_path(Path("/run/x"), home)
    for visible in ("/usr/local/x", "/etc/x", "/bin/x", "/lib/x", "/tmp/../etc/x"):
        assert not is_hidden_path(Path(visible), home), visible


def test_agent_env_is_built_from_scratch_per_spec(tmp_path, monkeypatch):
    monkeypatch.setenv("OPERATOR_SECRET", "leak-me")
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    b = Box(tmp_path, venv=tmp_path / "v")
    env = b.env
    assert set(env) == {
        "HOME", "PATH", "SHELL", "LANG", "TMPDIR", "AGENT_WS", "BOARD_DIR", "SANDBOX_VENV",
        "AGENT_SHELL_LOG", "CLAUDE_CODE_SHELL_PREFIX", *GIT_GUARD_ENV,
    }  # fmt: skip
    assert (
        env["HOME"] == str(Path.home()) and env["SHELL"] == "/bin/bash" and env["LANG"] == "C.UTF-8"
    )
    assert env["PATH"] == f"{tmp_path}/v/bin:{Path.home()}/.local/bin:/usr/local/bin:/usr/bin:/bin"
    assert env["CLAUDE_CODE_SHELL_PREFIX"] == str(WRAPPER_PATH)
    assert env["TMPDIR"] == str(b.tmp) and env["AGENT_WS"] == str(b.ws)
    assert env["BOARD_DIR"] == str(b.board) and env["AGENT_SHELL_LOG"] == str(b.paths.shell_log)


def _pgrep(marker: str) -> list[int]:
    # Anchored: match the sandboxed `sleep` itself, not the bwrap processes whose command line
    # merely contains it. (Otherwise the test can kill bwrap before its child has armed
    # PDEATHSIG and then wrongly report that the sandbox outlived the kill.)
    out = subprocess.run(["pgrep", "-f", f"^{marker}$"], capture_output=True, text=True).stdout
    return [int(x) for x in out.split()]


def _wait_for(pred, timeout=10.0):
    import time

    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return pred()


def test_killing_the_process_group_takes_the_sandbox_with_it(box):
    import signal

    marker = f"sleep {400 + uuid.uuid4().int % 1000}.{uuid.uuid4().int % 1000}"
    p = subprocess.Popen(
        [str(WRAPPER_PATH), marker], env=box.env, cwd=box.ws, start_new_session=True
    )
    try:
        assert _wait_for(lambda: bool(_pgrep(marker)))
        os.killpg(p.pid, signal.SIGTERM)
        p.wait(timeout=10)
        assert _wait_for(lambda: not _pgrep(marker)), "sandboxed process outlived the group kill"
    finally:
        for pid in _pgrep(marker):
            os.kill(pid, signal.SIGKILL)


def test_sandbox_dies_with_its_parent_even_outside_the_process_group(box, tmp_path):
    """Claude Code may spawn the shell detached; --die-with-parent covers that case."""
    import signal

    marker = f"sleep {400 + uuid.uuid4().int % 1000}.{uuid.uuid4().int % 1000}"
    script = tmp_path / "parent.py"
    script.write_text(
        "import os, subprocess, sys, time\n"
        f"subprocess.Popen([{str(WRAPPER_PATH)!r}, {marker!r}], start_new_session=True,\n"
        f"                 cwd={str(box.ws)!r})\n"
        "time.sleep(120)\n"
    )
    parent = subprocess.Popen(["/usr/bin/python3", str(script)], env=box.env)
    try:
        assert _wait_for(lambda: bool(_pgrep(marker)))
        parent.send_signal(signal.SIGKILL)
        parent.wait(timeout=10)
        assert _wait_for(lambda: not _pgrep(marker)), "sandbox outlived its parent"
    finally:
        for pid in _pgrep(marker):
            os.kill(pid, signal.SIGKILL)


def test_leak_warnings_name_the_layouts_that_reveal_the_experiment(tmp_path):
    assert leak_warnings(tmp_path / "work", tmp_path / "venv") == []
    assert "workroot" in leak_warnings(None, tmp_path / "venv")[0]
    bad = leak_warnings(tmp_path / "work", Path("/home/x/.cache/agent-sociology/venv-ledgerline"))
    assert len(bad) == 1 and "neutral path" in bad[0]
