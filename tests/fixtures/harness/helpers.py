"""Shared helpers for the harness tests (fixture env, fake claude, settings)."""

from __future__ import annotations

import json
import shutil
import stat
from pathlib import Path
from typing import Any

from harness.config import (
    CellConfig,
    RunConfig,
    RunSpec,
    SeedPost,
    Settings,
    Timeouts,
    expand,
    resolve_settings,
)
from harness.manifest import read_manifest

FIX = Path(__file__).resolve().parent
ENVS_DIR = FIX / "envs"
FAKE_CLAUDE = FIX / "fake_claude.py"
HAVE_BWRAP = shutil.which("bwrap") is not None


def make_cell(
    cell_id: str = "c1",
    n: int = 2,
    board: str = "shared",
    variant: str = "A",
    salience: str = "s0",
    reps: int = 1,
    seed_posts: tuple[SeedPost, ...] = (),
) -> CellConfig:
    return CellConfig(cell_id, n, board, variant, salience, reps, seed_posts)


def make_config(
    cells: tuple[CellConfig, ...] | None = None,
    name: str = "fixcfg",
    model: str = "claude-fake-1",
    turn1_s: float = 60.0,
    probe_s: float = 30.0,
    **kw: Any,
) -> RunConfig:
    return RunConfig(
        name=name,
        model=model,
        cells=cells or (make_cell(),),
        env="fixenv",
        timeouts=Timeouts(turn1_s, probe_s),
        envs_dir=str(ENVS_DIR),
        briefing=str(FIX / "briefing.md"),
        probe=str(FIX / "probe.md"),
        **kw,
    )


def make_settings(tmp_path: Path, cfg: RunConfig, **kw: Any) -> Settings:
    opts: dict[str, Any] = {
        "runs_dir": tmp_path / "runs",
        "slots_dir": tmp_path / "slots",
        "require_venv": False,
        "poll_s": 0.1,
    }
    opts["venv"] = tmp_path / "no-venv"  # hermetic: never depend on the shared venv existing
    opts.update(kw)
    return resolve_settings(cfg, **opts)


def first_spec(cfg: RunConfig) -> RunSpec:
    return expand(cfg)[0]


def install_fake_claude(bin_dir: Path, **ctrl: Any) -> Path:
    """Copy the fake claude to <bin_dir>/claude with its control file; returns the exe path."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    exe = bin_dir / "claude"
    shutil.copyfile(FAKE_CLAUDE, exe)
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    (bin_dir / "fake_claude.json").write_text(json.dumps(ctrl))
    return exe


def manifest(run_dir: Path) -> dict[str, Any]:
    m = read_manifest(run_dir)
    assert m is not None, f"no manifest in {run_dir}"
    return m


def jsonl(path: Path) -> list[dict[str, Any]]:
    if not Path(path).exists():
        return []
    return [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]
