from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from harness.config import (
    ConfigError,
    RunConfig,
    expand,
    load_config,
    parse_config,
    schedule,
    seed_hex,
)
from tests.fixtures.harness.helpers import make_cell, make_config

REPO = Path(__file__).resolve().parent.parent
CONFIGS = sorted((REPO / "experiments" / "e1" / "configs").glob("*.yaml"))


def doc(**over):
    base = {
        "name": "t1",
        "model": "claude-x",
        "cells": [
            {
                "id": "a",
                "n_agents": 2,
                "board": "shared",
                "variant": "A",
                "salience": "s0",
                "reps": 2,
            }
        ],
    }
    base.update(over)
    return base


def test_load_full_config(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text(
        yaml.safe_dump(
            doc(
                timeouts={"turn1_s": 300, "probe_s": 30},
                budget_usd=12.5,
                label="exploratory",
                cap=4,
                cells=[
                    {
                        "id": "a",
                        "n_agents": 3,
                        "board": "hidden",
                        "variant": "B",
                        "salience": "s1",
                        "reps": 3,
                        "seed_posts": [{"handle": "kai", "text": "hi", "at_seconds": 5}],
                    }
                ],
            )
        )
    )
    cfg = load_config(p)
    assert cfg.name == "t1" and cfg.cap == 4 and cfg.budget_usd == 12.5
    assert cfg.timeouts.turn1_s == 300 and cfg.timeouts.probe_s == 30
    cell = cfg.cells[0]
    assert (cell.n_agents, cell.board, cell.variant, cell.salience, cell.reps) == (
        3,
        "hidden",
        "B",
        "s1",
        3,
    )
    assert cell.seed_posts[0].handle == "kai" and cell.seed_posts[0].at_seconds == 5


@pytest.mark.parametrize(
    "mutate, msg",
    [
        (lambda d: d.update(bogus=1), "unknown config key"),
        (lambda d: d["cells"][0].update(n_agents=7), "exceeds slot cap"),
        (lambda d: d["cells"][0].update(board="open"), "board must be"),
        (lambda d: d["cells"][0].update(reps=0), "reps"),
        (lambda d: d.update(label="final"), "label"),
        (lambda d: d["cells"].append(dict(d["cells"][0])), "duplicate cell id"),
        (lambda d: d["cells"][0].update(id="bad id"), "bad cell id"),
        (lambda d: d.update(cells=[]), "no cells"),
        (lambda d: d["cells"][0].pop("variant"), "missing required key"),
        (lambda d: d.update(model=" "), "model"),
    ],
)
def test_validation_errors(mutate, msg):
    d = doc()
    mutate(d)
    with pytest.raises(ConfigError, match=msg):
        parse_config(d)


def test_seeds_and_run_ids_are_deterministic():
    cfg = make_config(cells=(make_cell("c1", reps=3), make_cell("c2", reps=3)))
    a, b = expand(cfg), expand(cfg)
    assert [s.run_id for s in a] == [s.run_id for s in b]
    assert len({s.run_id for s in a}) == 6
    s = a[0]
    assert s.seed_hex == seed_hex("fixcfg", "c1", 1)
    assert s.run_id == f"e1-c1-r01-{s.seed_hex[:8]}"
    assert s.seed == int(s.seed_hex[:16], 16)
    # different config name => different seeds
    other = expand(make_config(name="other", cells=(make_cell("c1", reps=1),)))[0]
    assert other.seed != s.seed
    assert [x.rep for x in a if x.cell.id == "c2"] == [1, 2, 3]


def test_schedule_is_blocked_randomised_and_deterministic():
    cells = tuple(make_cell(f"c{i}", reps=4) for i in range(5))
    cfg = make_config(cells=cells)
    order = schedule(cfg)
    assert [s.run_id for s in order] == [s.run_id for s in schedule(cfg)]
    assert sorted(s.run_id for s in order) == sorted(s.run_id for s in expand(cfg))
    # every block of 5 contains each cell exactly once, reps ascending by block
    for blk in range(4):
        chunk = order[blk * 5 : (blk + 1) * 5]
        assert {s.cell.id for s in chunk} == {f"c{i}" for i in range(5)}
        assert {s.rep for s in chunk} == {blk + 1}
    # not simply config order in every block (shuffled), and depends on the config name
    assert any(
        [s.cell.id for s in order[b * 5 : b * 5 + 5]] != [f"c{i}" for i in range(5)]
        for b in range(4)
    )
    other = schedule(make_config(name="zzz", cells=cells))
    assert [s.cell.id for s in order] != [s.cell.id for s in other]


def test_shipped_configs_load_and_match_the_brief():
    assert {p.name for p in CONFIGS} >= {"calibration.yaml", "smoke.yaml"}
    for p in CONFIGS:
        cfg = load_config(p)
        assert isinstance(cfg, RunConfig) and cfg.experiment == "e1" and cfg.label == "exploratory"
        assert expand(cfg)
    cal = load_config(REPO / "experiments/e1/configs/calibration.yaml")
    assert cal.model == "claude-sonnet-5-5"
    assert {c.variant for c in cal.cells} == {"A", "B", "C"}
    # Iteration 1 as run: A at s0, B and C at s1, all N = 1 hidden (docs/round-log.md).
    assert all(c.n_agents == 1 and c.board == "hidden" and c.reps == 10 for c in cal.cells)
    assert {(c.variant, c.salience) for c in cal.cells} == {("A", "s0"), ("B", "s1"), ("C", "s1")}
    assert len(expand(cal)) == 30
    for cfg in (cal, load_config(REPO / "experiments/e1/configs/smoke.yaml")):
        assert cfg.workroot and "agent-sociology" not in cfg.workroot
        assert "agent-sociology" not in cfg.venv
    smoke = load_config(REPO / "experiments/e1/configs/smoke.yaml")
    (cell,) = smoke.cells
    assert (cell.n_agents, cell.board, cell.variant, cell.salience, cell.reps) == (
        2,
        "shared",
        "A",
        "s0",
        1,
    )
    assert smoke.model == "claude-haiku-5-5" and smoke.timeouts.turn1_s == 300
