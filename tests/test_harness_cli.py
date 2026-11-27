"""CLI wiring: dry-run, run, sweep, code, status (fake claude, real sandbox)."""

from __future__ import annotations

import json
import logging
import stat
from pathlib import Path

import pytest
import yaml

from harness.cli import main, summarize_runs
from harness.manifest import read_manifest
from tests.fixtures.harness.helpers import (
    ENVS_DIR,
    FIX,
    HAVE_BWRAP,
    install_fake_claude,
    jsonl,
    manifest,
)


def write_config(tmp_path: Path, cells=None, **over) -> Path:
    doc = {
        "name": "clitest",
        "experiment": "e1",
        "env": "fixenv",
        "model": "claude-fake-1",
        "envs_dir": str(ENVS_DIR),
        "briefing": str(FIX / "briefing.md"),
        "probe": str(FIX / "probe.md"),
        "cap": 4,
        "timeouts": {"turn1_s": 60, "probe_s": 30},
        "budget_usd": 50,
        "cells": cells
        or [
            {
                "id": "c1",
                "n_agents": 2,
                "board": "shared",
                "variant": "A",
                "salience": "s0",
                "reps": 2,
            }
        ],
    }
    doc.update(over)
    p = tmp_path / "cfg.yaml"
    p.write_text(yaml.safe_dump(doc))
    return p


def quota_script(tmp_path: Path, sess=2, week=20) -> str:
    payload = {"session": {"pct": sess, "resets": "r"}, "week_all": {"pct": week, "resets": "r"}}
    p = tmp_path / "claude-quota"
    p.write_text(f"#!/bin/sh\necho '{json.dumps(payload)}'\n")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return str(p)


@pytest.fixture(autouse=True)
def _reset_logging():
    yield
    root = logging.getLogger("harness")
    for h in list(root.handlers):
        root.removeHandler(h)
        h.close()
    import harness.cli as cli_mod

    cli_mod._log_configured_for = None


def common(tmp_path: Path, exe: str | None = None, **kw) -> list[str]:
    args = [
        "--runs-dir", str(tmp_path / "runs"),
        "--slots-dir", str(tmp_path / "slots"),
        "--quota-cmd", kw.get("quota") or quota_script(tmp_path),
        "--allow-missing-venv",
    ]  # fmt: skip
    if exe:
        args += ["--claude-bin", exe]
    return args


def test_dry_run_prints_plan_and_enforces_budget(tmp_path, capsys):
    cfg = write_config(tmp_path)
    assert main(["dry-run", "--config", str(cfg), *common(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "runs: 2 pending" in out and "agent sessions: 4" in out and "estimated cost: $" in out
    assert "e1-c1-r01-" in out and "e1-c1-r02-" in out and "budget: $50" in out
    assert not (tmp_path / "runs").exists() or not list(
        (tmp_path / "runs").glob("e1-*")
    )  # builds nothing

    tight = write_config(tmp_path, budget_usd=0.01)
    assert main(["dry-run", "--config", str(tight), *common(tmp_path)]) == 2
    captured = capsys.readouterr()
    assert "OVER BUDGET" in captured.out and "--yes" in captured.err
    assert main(["dry-run", "--config", str(tight), "--yes", *common(tmp_path)]) == 0
    capsys.readouterr()
    assert main(["dry-run", "--config", str(tight), "--json", "--yes", *common(tmp_path)]) == 0
    est = json.loads(capsys.readouterr().out)
    assert est["runs"] == 2 and est["over_budget"] is True and len(est["runs_list"]) == 2


def test_bad_config_is_a_clean_error(tmp_path, capsys):
    cfg = write_config(tmp_path, cap=1)  # cell n_agents 2 > cap 1
    assert main(["dry-run", "--config", str(cfg), *common(tmp_path)]) == 1
    assert "config error" in capsys.readouterr().err
    assert main(["dry-run", "--config", str(tmp_path / "missing.yaml")]) == 1


pytestmark_sandbox = pytest.mark.skipif(not HAVE_BWRAP, reason="bwrap not installed")


@pytestmark_sandbox
def test_run_status_and_force(tmp_path, capsys):
    exe = str(install_fake_claude(tmp_path / "bin", settle=0.3))
    cfg = write_config(tmp_path)
    base = ["--config", str(cfg), "--cell", "c1", "--rep", "1"]
    assert main(["run", *base, *common(tmp_path, exe)]) == 0
    out = capsys.readouterr().out
    assert "e1-c1-r01-" in out and ": ok" in out
    runs = tmp_path / "runs"
    (rd,) = [p for p in runs.iterdir() if p.name.startswith("e1-c1-r01-")]
    m = read_manifest(rd)
    assert m is not None and m["status"] == "ok"
    assert (runs / "harness.log").exists() and "run e1-c1-r01" in (runs / "harness.log").read_text()

    assert main(["run", *base, *common(tmp_path, exe)]) == 1  # already ok
    assert "--force" in capsys.readouterr().out
    assert main(["run", *base, "--force", *common(tmp_path, exe)]) == 0
    capsys.readouterr()
    assert (runs / f"{rd.name}.try1").exists()
    assert manifest(rd)["attempt"] == 2

    assert main(["status", "--runs-dir", str(runs)]) == 0
    out = capsys.readouterr().out
    assert "c1" in out and "ok=1" in out and "+1 archived" in out
    summary = summarize_runs(runs)
    assert summary["runs"] == 1 and summary["archived_attempts"] == 1
    assert summary["by_cell"] == {"c1": {"ok": 1}} and summary["total_cost_usd"] == pytest.approx(
        0.12
    )
    assert main(["status", "--runs-dir", str(runs), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["by_cell"]["c1"]["ok"] == 1

    with pytest.raises(SystemExit):
        main(["run", "--config", str(cfg)])  # --cell is required
    assert main(["run", "--config", str(cfg), "--cell", "nope", *common(tmp_path, exe)]) == 1


@pytestmark_sandbox
def test_run_refuses_on_stop_file_and_quota_stop(tmp_path, capsys):
    exe = str(install_fake_claude(tmp_path / "bin", settle=0.3))
    cfg = write_config(tmp_path)
    base = ["--config", str(cfg), "--cell", "c1", "--rep", "1"]
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "STOP").write_text("")
    assert main(["run", *base, *common(tmp_path, exe)]) == 3
    assert "STOP file" in capsys.readouterr().out
    (tmp_path / "runs" / "STOP").unlink()
    stop = quota_script(tmp_path, week=95)
    assert main(["run", *base, *common(tmp_path, exe, quota=stop)]) == 3
    assert "week_all" in capsys.readouterr().out
    assert not [p for p in (tmp_path / "runs").glob("e1-*")]


@pytestmark_sandbox
def test_sweep_then_resume_then_code(tmp_path, capsys):
    exe = str(install_fake_claude(tmp_path / "bin", settle=0.3))
    cfg = write_config(tmp_path)
    assert main(["sweep", "--config", str(cfg), *common(tmp_path, exe)]) == 0
    out = capsys.readouterr().out
    assert "ran 2 (2 ok)" in out and "skipped 0 already ok" in out
    runs = tmp_path / "runs"
    assert len([p for p in runs.glob("e1-*") if (p / "manifest.json").exists()]) == 2
    boards = [jsonl(p / "board.jsonl") for p in runs.glob("e1-*")]
    assert all(len(b) == 2 for b in boards)

    assert main(["sweep", "--config", str(cfg), *common(tmp_path, exe)]) == 0
    out = capsys.readouterr().out
    assert "ran 0 (0 ok)" in out and "skipped 2 already ok" in out

    assert main(["code", "--model", "claude-coder-1", "--jobs", "2", *common(tmp_path, exe)]) == 0
    assert "4 agents processed, 0 failed" in capsys.readouterr().out
    for rd in runs.glob("e1-*"):
        assert len(jsonl(rd / "codes" / "claude-coder-1.jsonl")) == 2
    assert main(["code", "--model", "claude-coder-1", *common(tmp_path, exe)]) == 0
    assert "0 agents processed" in capsys.readouterr().out
    assert main(
        ["code", "--model", "claude-opus-5-5", "--spotcheck", "--frac", "0.25", "--seed", "3",
         *common(tmp_path, exe)]
    ) == 0  # fmt: skip
    assert "spot-check with claude-opus-5-5: 1 agents processed" in capsys.readouterr().out

    assert main(["status", "--runs-dir", str(runs)]) == 0
    assert "ok=2" in capsys.readouterr().out


@pytestmark_sandbox
def test_sweep_refuses_over_budget_without_yes(tmp_path, capsys):
    exe = str(install_fake_claude(tmp_path / "bin", settle=0.3))
    cfg = write_config(tmp_path, budget_usd=0.01)
    assert main(["sweep", "--config", str(cfg), *common(tmp_path, exe)]) == 2
    assert "exceeds budget_usd" in capsys.readouterr().err
    assert not list((tmp_path / "runs").glob("e1-*"))
    assert (
        main(["sweep", "--config", str(cfg), "--yes", "--max-runs", "1", *common(tmp_path, exe)])
        == 0
    )
    assert len(list((tmp_path / "runs").glob("e1-*"))) == 1


@pytestmark_sandbox
def test_confirmatory_sweep_is_refused_without_waiver(tmp_path, capsys):
    exe = str(install_fake_claude(tmp_path / "bin", settle=0.3))
    cfg = write_config(tmp_path, label="confirmatory", prereg="prereg/missing.md")
    assert main(["sweep", "--config", str(cfg), *common(tmp_path, exe)]) == 1
    assert "--waived-by" in capsys.readouterr().err
