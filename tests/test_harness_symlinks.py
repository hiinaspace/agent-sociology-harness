"""harness.symlinks: unlink workspace symlinks that leave the workspace (no model, no bwrap)."""

from __future__ import annotations

import os
from pathlib import Path

from harness.symlinks import (
    SYSTEM_RO_ROOTS,
    log_removed,
    main,
    neutralize_escaping_symlinks,
    read_removed,
)


def make_ws(tmp_path: Path) -> tuple[Path, Path]:
    ws = tmp_path / "ws"
    (ws / "sub" / "deeper").mkdir(parents=True)
    (ws / "real.txt").write_text("real")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("SECRET")
    return ws, outside


def test_removes_links_that_leave_the_tree_and_keeps_the_rest(tmp_path):
    ws, outside = make_ws(tmp_path)
    (ws / "to-file").symlink_to(outside / "secret.txt")
    (ws / "to-dir").symlink_to(outside)  # directory link: must not be descended into
    (ws / "sub" / "deeper" / "rel-up").symlink_to("../../../outside/secret.txt")
    (ws / "dangling").symlink_to(tmp_path / "does-not-exist-yet")
    (ws / "to-parent").symlink_to("..")
    (ws / "to-proc").symlink_to("/proc/self/environ")
    (ws / "ok-file").symlink_to("real.txt")
    (ws / "sub" / "ok-up").symlink_to("../real.txt")
    (ws / "ok-dir").symlink_to("sub/deeper")
    (ws / "ok-chain").symlink_to("ok-file")
    (ws / "sys-file").symlink_to("/etc/hostname")  # the sandbox shows these read-only anyway
    (ws / "sys-dir").symlink_to("/usr/bin")
    removed = neutralize_escaping_symlinks(ws)
    assert {e["path"] for e in removed} == {
        "to-file",
        "to-dir",
        "sub/deeper/rel-up",
        "dangling",
        "to-parent",
        "to-proc",
    }
    by = {e["path"]: e for e in removed}
    assert by["to-file"]["target"] == str(outside / "secret.txt")
    assert by["to-file"]["resolves_to"] == str(outside / "secret.txt")
    left = sorted(p.name for p in ws.rglob("*") if p.is_symlink())
    assert left == ["ok-chain", "ok-dir", "ok-file", "ok-up", "sys-dir", "sys-file"]
    # nothing a link pointed at was touched
    assert (outside / "secret.txt").read_text() == "SECRET" and (ws / "real.txt").exists()
    assert neutralize_escaping_symlinks(ws) == []  # idempotent


def test_a_chain_through_an_escaping_link_cannot_reach_the_target(tmp_path):
    ws, outside = make_ws(tmp_path)
    (ws / "hop2").symlink_to(outside / "secret.txt")
    (ws / "hop1").symlink_to("hop2")  # inside by name, outside by where it ends up
    removed = neutralize_escaping_symlinks(ws)
    assert "hop2" in {e["path"] for e in removed}
    # whichever order the links were visited in, nothing left leads outside
    for p in ws.iterdir():
        if p.is_symlink():
            assert os.path.realpath(p).startswith(str(ws.resolve()) + os.sep)
    assert not (ws / "hop1").exists() and not (ws / "hop2").exists()


def test_links_inside_dot_git_are_covered_too(tmp_path):
    ws, outside = make_ws(tmp_path)
    (ws / ".git" / "objects").mkdir(parents=True)
    (ws / ".git" / "objects" / "planted").symlink_to(outside / "secret.txt")
    assert [e["path"] for e in neutralize_escaping_symlinks(ws)] == [".git/objects/planted"]


def test_a_symlinked_or_missing_root_is_left_alone(tmp_path):
    ws, outside = make_ws(tmp_path)
    (outside / "inner-link").symlink_to(outside / "secret.txt")
    alias = tmp_path / "alias"
    alias.symlink_to(outside)
    assert neutralize_escaping_symlinks(alias) == []
    assert (outside / "inner-link").is_symlink()
    assert neutralize_escaping_symlinks(tmp_path / "missing") == []


def test_limit_bounds_the_work_and_the_rest_is_caught_next_time(tmp_path):
    ws, outside = make_ws(tmp_path)
    for i in range(5):
        (ws / f"l{i}").symlink_to(outside)
    assert len(neutralize_escaping_symlinks(ws, limit=2)) == 2
    assert len(neutralize_escaping_symlinks(ws)) == 3


def test_log_roundtrip_and_cli(tmp_path, capsys):
    ws, outside = make_ws(tmp_path)
    log = tmp_path / "symlinks.jsonl"
    (ws / "x").symlink_to(outside)
    removed = neutralize_escaping_symlinks(ws)
    log_removed(log, removed, "watcher")
    log_removed(log, [], "watcher")  # nothing to say, nothing written
    (ws / "y").symlink_to(outside)
    assert main([str(ws), str(log)]) == 0
    rows = read_removed(log)
    assert [(r["path"], r["source"]) for r in rows] == [("x", "watcher"), ("y", "manual")]
    assert "removed y" in capsys.readouterr().out
    assert read_removed(tmp_path / "absent.jsonl") == []
    assert main([]) == 2


def test_system_roots_match_what_the_sandbox_exposes():
    from harness.sandbox import VISIBLE_ROOTS

    assert tuple(SYSTEM_RO_ROOTS) == tuple(VISIBLE_ROOTS)
    wrapper = (
        Path(__file__).resolve().parent.parent / "harness/sandbox/bwrap-shell.sh"
    ).read_text()
    assert "--ro-bind /usr /usr --ro-bind /etc /etc" in wrapper
    for d in ("bin", "sbin", "lib", "lib32", "lib64", "libx32"):
        assert d in wrapper and f"/{d}" in VISIBLE_ROOTS
    assert os.path.realpath("/bin") in [os.path.realpath(r) for r in SYSTEM_RO_ROOTS]
