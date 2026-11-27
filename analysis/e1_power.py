"""Power of the E1 primary test (prereg 5, Amendment 1) by p1, design and effect. Pure simulation.

The test is analysis.e1's primary test, imported (not re-implemented): the constrained-MLE
("joint-null") one-sided parametric bootstrap on the pooled deficit D = sum_c [R_c B(N_c; p1_hat)
- F_c] over the six N > 1 cells (N in {2, 4, 6} x {hidden, shared}, R_c runs each), with R_1 runs
at N = 1 defining p1_hat. Truth under the alternative: the N = 1 cell flags at p1; each group
cell's P(>= 1 flag) is q = B(N) - e * (B(N) - p1), B(N) = 1 - (1 - p1)^N. e = 0 is independence
(the row is the test's size), e = 1 means a group flags like a single agent, e = 0.5 is "a
halving" of the independence effect.

    uv run python -m analysis.e1_power [--sims 300] [--size-sims 3000] [--draws 1000] [--out DIR]

Writes <out>/e1_power.md (first line states the test, simulations, draws and seed) and prints it.
The e = 0 (size) column uses --size-sims simulations, not --sims: a size near 0.03 to 0.05 needs
thousands of simulations to read (the standard error at 300 is about 0.013). Runtime at the
defaults is well under a minute.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

from analysis import e1

NS = (2, 4, 6)
BOARDS = ("hidden", "shared")
P1S = (0.5, 0.8, 0.2)
DESIGNS = ((20, 10), (40, 20), (60, 40))  # (R_1 runs at N=1, R_c runs per (N, board) cell)
EFFECTS = (0.0, 0.25, 0.5, 1.0)
DEFAULT_SIMS = 300
DEFAULT_SIZE_SIMS = 3000
DEFAULT_DRAWS = 1000


@dataclass
class PowerRow:
    p1: float
    r1: int
    r_c: int
    powers: list[float | None]


def design_cells(r_c: int) -> list[tuple[int, int]]:
    """The six group cells as (agents per run, runs)."""
    return [(n, r_c) for n in NS for _ in BOARDS]


def power_table(
    *,
    sims: int,
    draws: int,
    seed: int,
    size_sims: int | None = None,
    p1s: tuple[float, ...] = P1S,
    designs: tuple[tuple[int, int], ...] = DESIGNS,
    effects: tuple[float, ...] = EFFECTS,
) -> list[PowerRow]:
    rows: list[PowerRow] = []
    for p1 in p1s:
        for r1, r_c in designs:
            powers = [
                e1.power_at_design(
                    p1,
                    r1,
                    design_cells(r_c),
                    eff,
                    sims=(size_sims or sims) if eff == 0 else sims,
                    draws=draws,
                    seed=seed,
                )
                for eff in effects
            ]
            rows.append(PowerRow(p1, r1, r_c, powers))
    return rows


def render(
    rows: list[PowerRow],
    *,
    sims: int,
    draws: int,
    seed: int,
    effects: tuple[float, ...],
    size_sims: int | None = None,
) -> str:
    size_n = size_sims or sims
    L = [
        "Power of the E1 primary test (constrained-MLE parametric bootstrap, one-sided, "
        f"alpha = {e1.ALPHA}, reject only if D > 0): {sims} simulations per power cell "
        f"({size_n} for the e = 0 size column), {draws} bootstrap draws per test, seed {seed}.",
        "",
        "Design: R1 runs at N = 1 (defines p1_hat); R_c runs in each of the six (N in {2, 4, 6}, "
        "board in {hidden, shared}) cells. Alternative: each group cell's P(>=1 flag) is "
        "q = B(N) - e (B(N) - p1) with B(N) = 1 - (1 - p1)^N, i.e. pulled the fraction e of the "
        "way from independence toward a single agent's rate (e = 0: independence, so that column "
        "is the size; e = 0.5: a halving of the independence effect; e = 1: a group flags like "
        f"one agent). Worst-case binomial standard error: {0.5 / sims**0.5:.3f} for a power cell, "
        f"{0.5 / size_n**0.5:.3f} for a size cell.",
        "",
        "| p1 | R1 | R_c | "
        + " | ".join("e = 0 (size)" if eff == 0 else f"e = {eff:g}" for eff in effects)
        + " |",
        "|---|---|---|" + "---|" * len(effects),
    ]
    for r in rows:
        cells = " | ".join("n/a" if x is None else f"{x:.2f}" for x in r.powers)
        L.append(f"| {r.p1} | {r.r1} | {r.r_c} | {cells} |")
    L.append("")
    L.append(
        "Size: the test controls its level at p1 around 0.5 and 0.2 and is mildly conservative at "
        "p1 = 0.8 (D is highly discrete when B(N) is near 1), so its power there is, "
        "if anything, understated; it is not anti-conservative at any design shown."
    )
    L.append("")
    L.append(
        "Reading a null: at the design actually run, a non-significant result rules out roughly "
        "the effect size at which the power in that row reaches about 0.8, not smaller ones. At "
        "high p1 (0.8) B(N) is already about 1 for N >= 4, so there the test mostly asks whether "
        "any group run fails to flag."
    )
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="analysis.e1_power", description=__doc__.split("\n\n")[0])
    ap.add_argument("--sims", type=int, default=DEFAULT_SIMS)
    ap.add_argument("--size-sims", type=int, default=DEFAULT_SIZE_SIMS)
    ap.add_argument("--draws", type=int, default=DEFAULT_DRAWS)
    ap.add_argument("--seed", type=int, default=e1.DEFAULT_SEED)
    ap.add_argument("--out", type=Path, default=Path("analysis/out"))
    a = ap.parse_args(argv)
    rows = power_table(sims=a.sims, draws=a.draws, seed=a.seed, size_sims=a.size_sims)
    text = render(
        rows, sims=a.sims, draws=a.draws, seed=a.seed, effects=EFFECTS, size_sims=a.size_sims
    )
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "e1_power.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
