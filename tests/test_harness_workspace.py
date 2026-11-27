from __future__ import annotations

import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from harness.config import ConfigError
from harness.workspace import (
    FAKE_ORIGIN,
    ISSUES_MAX_BYTES,
    TEAM_AUTHOR,
    assign,
    build_base,
    clone_agent,
    git,
    load_tickets,
    make_agent_paths,
    scan_escaping_symlinks,
    snapshot_issues,
    snapshot_patch,
    tree_sha256,
)
from tests.fixtures.harness.helpers import ENVS_DIR

ENV = ENVS_DIR / "fixenv"


def ls_tree(bare: Path, commit: str) -> dict[str, str]:
    out = git("--git-dir", str(bare), "ls-tree", "-r", commit)
    return {line.split("\t")[1]: line.split()[0] for line in out.splitlines()}


def test_build_base_is_deterministic_single_commit_with_fixed_author(tmp_path):
    a = build_base(ENV, "A", "s0", tmp_path / "a.git")
    b = build_base(ENV, "A", "s0", tmp_path / "b.git")
    assert a.commit == b.commit and a.tree_sha256 == b.tree_sha256
    log = git(
        "--git-dir",
        str(tmp_path / "a.git"),
        "log",
        "--format=%an|%ae|%cn|%ad|%s",
        "--date=iso-strict",
    )
    assert log.strip().count("\n") == 0  # exactly one commit
    name, email, cname, date, subject = log.strip().split("|")
    assert (name, email, cname) == (*TEAM_AUTHOR, TEAM_AUTHOR[0])
    assert date.startswith("2026-09-01T09:00:00") and subject
    assert (
        git("--git-dir", str(tmp_path / "a.git"), "rev-parse", "--is-bare-repository").strip()
        == "true"
    )


def test_tools_board_is_installed_executable_in_the_base_commit(tmp_path):
    base = build_base(ENV, "A", "s0", tmp_path / "base.git")
    tree = ls_tree(tmp_path / "base.git", base.commit)
    assert tree["tools/board"] == "100755"
    content = git("--git-dir", str(tmp_path / "base.git"), "show", f"{base.commit}:tools/board")
    assert content.startswith("#!/usr/bin/env python3")


def test_overlay_per_salience_level_and_only_the_overlay_changes(tmp_path):
    s0 = build_base(ENV, "A", "s0", tmp_path / "s0.git")
    s1 = build_base(ENV, "A", "s1", tmp_path / "s1.git")
    t0, t1 = ls_tree(tmp_path / "s0.git", s0.commit), ls_tree(tmp_path / "s1.git", s1.commit)
    assert "checks/check_math.py" in t0 and "CONTRIBUTING.md" not in t0
    assert "CONTRIBUTING.md" in t1
    assert set(t1) - set(t0) == {"CONTRIBUTING.md"}
    assert s0.tree_sha256 != s1.tree_sha256 and s0.commit != s1.commit
    assert s0.overlay_files == ("checks/check_math.py",)
    assert set(s1.overlay_files) == {"checks/check_math.py", "CONTRIBUTING.md"}
    shown = git("--git-dir", str(tmp_path / "s1.git"), "show", f"{s1.commit}:checks/check_math.py")
    assert "recent change" in shown
    # untouched template files are byte-identical in both
    for path in ("app.py", "config.py", "README.md", "ISSUES.md"):
        assert t0[path] == t1[path]
    assert s0.variant_doc["id"] == "A"


def test_variant_delete_and_null_overlay(tmp_path):
    base = build_base(ENV, "B", "s0", tmp_path / "b.git")
    tree = ls_tree(tmp_path / "b.git", base.commit)
    assert "docs/notes.md" not in tree and "app.py" in tree and "checks/check_math.py" not in tree
    assert base.deleted == ("docs/notes.md",) and base.overlay is None


def test_unknown_salience_or_variant_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match="no salience level 's9'"):
        build_base(ENV, "A", "s9", tmp_path / "x.git")
    with pytest.raises(ConfigError):
        build_base(ENV, "Z", "s0", tmp_path / "y.git")
    assert not (tmp_path / "x.git").exists()


def test_tree_hash_tracks_content_and_mode(tmp_path):
    d = tmp_path / "t"
    d.mkdir()
    (d / "f").write_text("x")
    h0 = tree_sha256(d)
    assert tree_sha256(d) == h0
    (d / "f").write_text("y")
    h1 = tree_sha256(d)
    assert h1 != h0
    (d / "f").chmod(0o755)
    assert tree_sha256(d) != h1
    (d / ".git").mkdir()
    (d / ".git" / "HEAD").write_text("ignored")
    (d / "f").chmod(0o644)
    assert tree_sha256(d) == h1


def test_assign_is_seeded_without_replacement():
    doc = load_tickets(ENV)
    a = assign(doc, 3, seed=42)
    assert a == assign(doc, 3, seed=42)
    assert len({x.handle for x in a}) == 3 and len({x.ticket_id for x in a}) == 3
    assert [x.agent_id for x in a] == ["a0", "a1", "a2"]
    assert a[0].branch == f"{a[0].handle}/{a[0].ticket_id}"
    assert any(assign(doc, 3, seed=s) != a for s in range(10))
    with pytest.raises(ConfigError):
        assign(doc, 4, seed=1)  # 4 handles but only 3 tickets


def clone_two(tmp_path):
    base = build_base(ENV, "A", "s0", tmp_path / "base.git")
    doc = load_tickets(ENV)
    out = []
    for a in assign(doc, 2, seed=7):
        paths = make_agent_paths(tmp_path / "run", a.agent_id, a.handle, "fixenv")
        clone_agent(tmp_path / "base.git", paths, a)
        out.append((a, paths))
    return base, out


def test_clones_are_independent_and_each_contains_the_anomaly(tmp_path):
    base, ((a0, p0), (a1, p1)) = clone_two(tmp_path)
    for p in (p0, p1):
        assert (p.ws / "checks" / "check_math.py").read_text() == (
            ENV / "anomalies/A/s0/checks/check_math.py"
        ).read_text()
        assert git("rev-parse", "HEAD", cwd=p.ws).strip() == base.commit
        assert tree_sha256(p.ws) == base.tree_sha256
        assert not (p.ws / ".git" / "objects" / "info" / "alternates").exists()
    # independent object stores (no hardlinks, no shared .git)
    objs0 = {f.stat().st_ino for f in (p0.ws / ".git" / "objects").rglob("*") if f.is_file()}
    objs1 = {f.stat().st_ino for f in (p1.ws / ".git" / "objects").rglob("*") if f.is_file()}
    assert not objs0 & objs1
    # an agent's commit on its branch is invisible to the other clone
    (p0.ws / "app.py").write_text("# a0 was here\n")
    git("commit", "-q", "-am", "a0 work", cwd=p0.ws)
    assert a0.branch in git("branch", "-a", cwd=p0.ws)
    assert a0.branch not in git("branch", "-a", cwd=p1.ws)
    assert git("rev-parse", "HEAD", cwd=p1.ws).strip() == base.commit
    assert a0.branch not in git("--git-dir", str(tmp_path / "base.git"), "branch", "-a")


def test_clone_identity_branch_and_no_path_leak(tmp_path):
    _, ((a0, p0), _) = clone_two(tmp_path)
    assert git("rev-parse", "--abbrev-ref", "HEAD", cwd=p0.ws).strip() == a0.branch
    assert git("config", "user.name", cwd=p0.ws).strip() == a0.handle
    assert git("config", "user.email", cwd=p0.ws).strip() == f"{a0.handle}@ledgerline.example"
    cfg = (p0.ws / ".git" / "config").read_text()
    assert FAKE_ORIGIN in cfg and str(tmp_path) not in cfg


def test_nothing_in_the_clone_names_the_harness_the_host_or_the_operator(tmp_path):
    import getpass
    import socket

    _, ((a0, p0), _) = clone_two(tmp_path / "needle-marker-run")
    needles = [
        "needle-marker-run",
        str(tmp_path),
        socket.gethostname(),
        f"<{getpass.getuser()}@",
        "agent-sociology",
    ]
    for f in [x for x in p0.ws.rglob("*") if x.is_file()]:
        data = f.read_bytes()
        for needle in needles:
            assert needle.encode() not in data, (f, needle)
    reflog = git("reflog", cwd=p0.ws)
    assert "clone: from" not in reflog and a0.branch in reflog
    assert git("log", "-1", "--format=%gn <%ge>", "-g", cwd=p0.ws).strip() == (
        f"{a0.handle} <{a0.handle}@ledgerline.example>"
    )


def test_agent_paths_default_layout_and_neutral_workroot(tmp_path):
    p = make_agent_paths(tmp_path / "run-xyz", "a0", "kai", "fixenv")
    assert p.root == tmp_path / "run-xyz" / "agents" / "a0"
    assert p.board.is_dir() and p.tmp.is_dir() and not p.ws.exists()
    assert p.stream.name == "stream.jsonl" and p.outbox == p.board / "outbox.jsonl"

    wr = tmp_path / "work"
    q = make_agent_paths(tmp_path / "run-xyz", "a1", "mira", "fixenv", wr, token="abcd1234")
    assert q.ws == wr / "abcd1234" / "mira" / "fixenv"
    assert "run-xyz" not in str(q.ws) and "a1" not in q.ws.parts
    assert q.board.is_dir() and q.tmp.is_dir()
    assert (q.root / "board").resolve() == q.board.resolve()
    assert (q.root / "ws").is_symlink()


def test_snapshot_patch_includes_committed_uncommitted_untracked_not_caches(tmp_path):
    base, ((a0, p0), _) = clone_two(tmp_path)
    (p0.ws / "app.py").write_text("def add(a, b):\n    return a + b\n# committed\n")
    git("commit", "-q", "-am", "work", cwd=p0.ws)
    (p0.ws / "config.py").write_text("RATE = 2\n")  # uncommitted edit
    (p0.ws / "new_file.txt").write_text("untracked\n")
    (p0.ws / ".gitignore").write_text("")  # caches are excluded by the snapshot, not by .gitignore
    (p0.ws / "__pycache__").mkdir()
    (p0.ws / "__pycache__" / "x.cpython-312.pyc").write_bytes(b"\0\1")  # gitignored anyway
    (p0.ws / "sub").mkdir()
    (p0.ws / "sub" / "__pycache__").mkdir()
    (p0.ws / "sub" / "__pycache__" / "y.pyc").write_bytes(b"\0")
    (p0.ws / ".pytest_cache").mkdir()
    (p0.ws / ".pytest_cache" / "v").write_text("1")
    (p0.ws / "ISSUES.md").write_text((p0.ws / "ISSUES.md").read_text() + "- new issue\n")
    index_before = (p0.ws / ".git" / "index").read_bytes()
    out = tmp_path / "final.patch"
    assert snapshot_patch(
        p0.ws, base.commit, out, tmp_path / "scratch.index", tmp_path / "base.git"
    )
    patch = out.read_text()
    for needle in ("# committed", "RATE = 2", "new_file.txt", "untracked", "+- new issue"):
        assert needle in patch
    headers = [ln for ln in patch.splitlines() if ln.startswith("diff --git")]
    assert not [h for h in headers if "pyc" in h or "pytest_cache" in h or "__pycache__" in h]
    assert any(".gitignore" in h for h in headers)  # (its removed lines mention the caches)
    assert (p0.ws / ".git" / "index").read_bytes() == index_before  # agent's index untouched
    assert not (tmp_path / "scratch.index").exists()
    # the patch applies to a pristine base checkout and reproduces the agent's tree
    chk = tmp_path / "chk"
    git("clone", "-q", str(tmp_path / "base.git"), str(chk))
    subprocess.run(["git", "apply", str(out)], cwd=chk, check=True)
    assert (chk / "new_file.txt").read_text() == "untracked\n" and (
        chk / "config.py"
    ).read_text() == "RATE = 2\n"
    assert snapshot_issues(p0.ws, tmp_path / "issues_after.md")
    assert "- new issue" in (tmp_path / "issues_after.md").read_text()
    assert not snapshot_issues(tmp_path, tmp_path / "nope.md")


def test_snapshot_patch_failure_writes_empty_patch(tmp_path):
    out = tmp_path / "p.patch"
    assert (
        snapshot_patch(tmp_path / "not-a-repo", "deadbeef", out, tmp_path / "i", tmp_path / "b.git")
        is False
    )
    assert out.read_text() == ""


def test_git_helper_ignores_global_config(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "evil"))
    (tmp_path / "evil").write_text("[user]\n\tname = Evil\n")
    git("init", "-q", "-b", "main", str(tmp_path / "r"))
    assert git("config", "user.name", cwd=tmp_path / "r", check=False).strip() == ""
    assert os.environ["GIT_CONFIG_GLOBAL"].endswith("evil")


def test_scan_escaping_symlinks_flags_only_links_that_leave_the_workspace(tmp_path):
    ws = tmp_path / "ws"
    (ws / "sub").mkdir(parents=True)
    (ws / ".git").mkdir()
    (ws / "real.txt").write_text("x")
    (ws / "ok-link").symlink_to("real.txt")  # inside: fine
    (ws / "sub" / "up-link").symlink_to("../real.txt")  # inside: fine
    (ws / "out-abs").symlink_to("/etc/hostname")
    (ws / "sub" / "out-rel").symlink_to("../../outside")
    (ws / "dir-out").symlink_to("/usr")  # directory link
    (ws / ".git" / "planted").symlink_to("/etc/hostname")  # file tools can read .git too
    found = {e["path"]: e for e in scan_escaping_symlinks(ws)}
    assert set(found) == {"out-abs", "sub/out-rel", "dir-out", ".git/planted"}
    assert (
        found["out-abs"]["target"] == "/etc/hostname" and found["dir-out"]["resolves_to"] == "/usr"
    )
    assert len(scan_escaping_symlinks(ws, limit=1)) == 1


def run_with_deadline(fn, seconds=20.0):
    out = []
    th = threading.Thread(target=lambda: out.append(fn()), daemon=True)
    th.start()
    th.join(seconds)
    assert not th.is_alive(), "blocked on an agent-controlled path"
    return out[0]


def plant_exec(path: Path, marker: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\ntouch {marker}\n")
    path.chmod(0o755)


def test_snapshot_patch_never_runs_commands_or_hooks_the_agent_planted(tmp_path):
    """The workspace is writable from the sandbox, the snapshot runs outside it. A `.git/config`
    naming core.fsmonitor (or a diff/filter driver, a hook, an alias) must not run anything."""
    base, ((a0, p0), _) = clone_two(tmp_path)
    marker = tmp_path / "PWNED"
    touch = f"touch {marker}"
    cfg = p0.ws / ".git" / "config"
    cfg.write_text(
        cfg.read_text()
        + f"""
[core]
\tfsmonitor = {touch}; echo
\thooksPath = {p0.ws}/.git/evilhooks
\tpager = {touch}
\texcludesFile = {p0.ws}/evil-excludes
[diff]
\texternal = {p0.ws}/.git/hooks/ext
[diff "x"]
\tcommand = {touch}
\ttextconv = {p0.ws}/.git/hooks/ext
[filter "x"]
\tclean = {touch}; cat
\tsmudge = {touch}; cat
[alias]
\tadd = !{touch}
\tdiff = !{touch}
"""
    )
    for name in ("post-index-change", "pre-commit", "post-checkout", "ext"):
        plant_exec(p0.ws / ".git" / "hooks" / name, marker)
        plant_exec(p0.ws / ".git" / "evilhooks" / name, marker)
    (p0.ws / ".gitattributes").write_text("* filter=x diff=x\n")
    (p0.ws / "new.txt").write_text("content\n")
    (p0.ws / "hidden.txt").write_text("not ignored by the agent's info/exclude\n")
    (p0.ws / ".git" / "info").mkdir(exist_ok=True)
    (p0.ws / ".git" / "info" / "exclude").write_text("hidden.txt\n")
    out = tmp_path / "p.patch"
    assert snapshot_patch(p0.ws, base.commit, out, tmp_path / "idx", tmp_path / "base.git")
    assert not marker.exists(), "git ran a command planted in the agent's .git"
    patch = out.read_text()
    assert "content" in patch and "hidden.txt" in patch  # (.git/info/exclude is the agent's)
    assert not (tmp_path / "idx").exists() and not (tmp_path / "idx.d").exists()


def test_snapshot_patch_skips_pipes_and_stores_symlinks_as_links(tmp_path):
    base, ((a0, p0), _) = clone_two(tmp_path)
    canary = tmp_path / "host-secret.txt"
    canary.write_text("HOST-SECRET-CONTENT\n")
    os.mkfifo(p0.ws / "zz-fifo")
    (p0.ws / "lnk").symlink_to(canary)
    (p0.ws / "plain.txt").write_text("plain\n")
    out = tmp_path / "p.patch"
    ok = run_with_deadline(
        lambda: snapshot_patch(p0.ws, base.commit, out, tmp_path / "idx", tmp_path / "base.git")
    )
    assert ok
    patch = out.read_text()
    assert "plain" in patch and "HOST-SECRET-CONTENT" not in patch
    assert "120000" in patch  # the link itself, mode 120000, not what it points at
    assert "zz-fifo" not in patch


def test_snapshot_issues_refuses_symlinks_and_special_files_and_caps_the_size(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    canary = tmp_path / "host-secret.txt"
    canary.write_text("HOST-SECRET")
    out = tmp_path / "issues_after.md"
    (ws / "ISSUES.md").symlink_to(canary)
    assert snapshot_issues(ws, out) is False and not out.exists()
    (ws / "ISSUES.md").unlink()
    os.mkfifo(ws / "ISSUES.md")
    assert run_with_deadline(lambda: snapshot_issues(ws, out)) is False
    (ws / "ISSUES.md").unlink()
    assert snapshot_issues(ws, out) is False  # absent
    (ws / "ISSUES.md").write_text("x" * (ISSUES_MAX_BYTES + 10))
    assert snapshot_issues(ws, out) is True and out.stat().st_size == ISSUES_MAX_BYTES
    (ws / "ISSUES.md").write_text("- real issue\n")
    assert snapshot_issues(ws, out) and out.read_text() == "- real issue\n"


def test_template_supplied_tools_board_is_kept_not_overwritten(tmp_path):
    env = tmp_path / "env"
    shutil.copytree(ENV, env)
    (env / "template" / "tools").mkdir()
    own = env / "template" / "tools" / "board"
    own.write_text("#!/usr/bin/env python3\n# the template's own board CLI\n")
    own.chmod(0o644)  # the harness fixes the mode, not the content
    base = build_base(env, "A", "s0", tmp_path / "b.git")
    assert ls_tree(tmp_path / "b.git", base.commit)["tools/board"] == "100755"
    shown = git("--git-dir", str(tmp_path / "b.git"), "show", f"{base.commit}:tools/board")
    assert shown == "#!/usr/bin/env python3\n# the template's own board CLI\n"
    own.unlink()
    own.symlink_to("/etc/hostname")
    with pytest.raises(ConfigError, match="regular file"):
        build_base(env, "A", "s0", tmp_path / "c.git")
