from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from harness.manifest import (
    claude_version,
    harness_commit,
    prereg_info,
    read_manifest,
    venv_freeze,
    write_json_atomic,
)
from harness.runner import check_confirmatory
from harness.workspace import git
from tests.fixtures.harness.helpers import (
    install_fake_claude,
    make_cell,
    make_config,
    make_settings,
)


def init_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    git("init", "-q", "-b", "main", cwd=path)
    git("config", "user.name", "t", cwd=path)
    git("config", "user.email", "t@t", cwd=path)


def test_write_json_atomic_leaves_no_temp_file_and_round_trips(tmp_path):
    p = tmp_path / "manifest.json"
    write_json_atomic(p, {"a": 1, "b": [1, 2]})
    write_json_atomic(p, {"a": 2})
    assert json.loads(p.read_text()) == {"a": 2}
    assert sorted(x.name for x in tmp_path.iterdir()) == ["manifest.json"]
    assert read_manifest(tmp_path) == {"a": 2}
    assert read_manifest(tmp_path / "missing") is None
    (tmp_path / "manifest.json").write_text("{broken")
    assert read_manifest(tmp_path) is None


def test_harness_commit_and_dirty_flag(tmp_path):
    repo = tmp_path / "r"
    init_repo(repo)
    (repo / "f").write_text("1")
    git("add", "f", cwd=repo)
    git("commit", "-q", "-m", "x", cwd=repo)
    info = harness_commit(repo)
    assert len(info["commit"]) == 40 and info["dirty"] is False
    (repo / "f").write_text("2")
    assert harness_commit(repo)["dirty"] is True
    assert harness_commit(tmp_path / "nope") == {"commit": None, "dirty": None}


def test_prereg_info_records_the_commit_that_last_touched_it(tmp_path):
    repo = tmp_path / "r"
    init_repo(repo)
    (repo / "prereg").mkdir()
    pr = repo / "prereg" / "e1-2026-10-22.md"
    pr.write_text("# prereg\n")
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "prereg", cwd=repo)
    expect = git("rev-parse", "HEAD", cwd=repo).strip()
    info = prereg_info("prereg/e1-2026-10-22.md", repo)
    assert info is not None
    assert info["git_commit"] == expect and info["clean"] is True and info["exists"]
    assert len(info["sha256"]) == 64
    pr.write_text("# prereg edited\n")
    edited = prereg_info("prereg/e1-2026-10-22.md", repo)
    assert edited is not None and edited["clean"] is False
    missing = prereg_info("prereg/nope.md", repo)
    assert missing is not None and missing["exists"] is False and missing["git_commit"] is None
    assert prereg_info(None) is None


def test_venv_freeze_lists_installed_distributions():
    freeze = venv_freeze(Path(sys.prefix))
    assert freeze is not None and any(x.lower().startswith("pyyaml==") for x in freeze)
    assert venv_freeze(Path("/definitely/not/a/venv")) is None


def test_claude_version_from_the_executable(tmp_path):
    exe = install_fake_claude(tmp_path / "bin")
    assert claude_version(str(exe)) == "9.9.9 (Fake Claude)"
    assert claude_version(str(tmp_path / "missing")) is None


def test_confirmatory_requires_waiver_and_committed_prereg(tmp_path):
    import pytest

    from harness.config import ConfigError

    exploratory = make_config()
    check_confirmatory(exploratory, make_settings(tmp_path, exploratory))  # no-op
    conf = make_config(label="confirmatory", prereg="prereg/not-there.md", cells=(make_cell(),))
    with pytest.raises(ConfigError, match="--waived-by"):
        check_confirmatory(conf, make_settings(tmp_path, conf))
    with pytest.raises(ConfigError, match="committed, clean"):
        check_confirmatory(conf, make_settings(tmp_path, conf, waived_by="s"))
    assert subprocess.run(["git", "--version"], capture_output=True).returncode == 0
