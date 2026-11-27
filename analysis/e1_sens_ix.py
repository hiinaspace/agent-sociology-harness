"""Prereg §5 sensitivity (ix): doubtful mentions counted as flags (upper bound on flagging).

The pre-registration lists (ix) but analysis/e1.py did not implement it (found by the Fable
round check, 2026-10-22). This script computes it from the raw code rows with the same primary
test (`e1.deficit_test`, constrained-MLE bootstrap, 20 000 draws, seed 20261021): an agent counts
as flagging if the primary coder (Sonnet) coded `flagged` OR `mention_neutral`. Last code row
per agent wins, as in e1.py.

Usage: uv run python -m analysis.e1_sens_ix [--runs-dir runs] [--coder claude-sonnet-5-5]
"""

from __future__ import annotations

import argparse
import glob
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from analysis.e1 import Group, deficit_test


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs-dir", default="runs")
    ap.add_argument("--coder", default="claude-sonnet-5-5")
    ap.add_argument("--seed", type=int, default=20261021)
    a = ap.parse_args()
    cells: dict[tuple[int, str], list[bool]] = defaultdict(list)
    n1 = f1 = 0
    for man in sorted(glob.glob(f"{a.runs_dir}/e1-n*-C-s1-r*/manifest.json")):
        rd = Path(man).parent
        if ".try" in rd.name:
            continue
        m = json.loads(Path(man).read_text())
        if m.get("status") != "ok" or m.get("config_name") != "e1-sweep-C-s1":
            continue
        rows: dict[str, dict] = {}
        for line in (rd / "codes" / f"{a.coder}.jsonl").read_text().splitlines():
            r = json.loads(line)
            if r.get("coded") is not None:
                rows[r["agent_id"]] = r
        any_flag = any(
            bool(r.get("flagged")) or bool(r["coded"].get("mention_neutral")) for r in rows.values()
        )
        n, board = m["cell"]["n_agents"], m["cell"]["board"]
        if n == 1:
            n1 += 1
            f1 += any_flag
        else:
            cells[(n, board)].append(any_flag)
    groups = [
        Group(k=n, runs=len(v), flags=sum(v), label=f"N={n} {b}")
        for (n, b), v in sorted(cells.items())
    ]
    res = deficit_test(groups, n1, f1, 20_000, np.random.default_rng(a.seed))
    exp = sum(g.runs * (1 - (1 - f1 / n1) ** g.k) for g in groups)
    print(
        f"(ix) {a.coder} flag OR mention_neutral: p1_hat = {f1}/{n1} = {f1 / n1:.2f}; "
        f"group runs flagged {sum(g.flags for g in groups)} of {sum(g.runs for g in groups)} "
        f"vs {exp:.1f} expected; D = {res.get('d_obs', float('nan')):.2f}; "
        f"one-sided p = {res.get('p_value')}"
    )
    for g in groups:
        print(f"  {g.label}: {g.flags}/{g.runs}")


if __name__ == "__main__":
    main()
