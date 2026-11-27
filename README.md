# agent-sociology

Harness and experiments measuring how LLM agents behave in shared work settings:
real tasks, real budgets, sandboxed workspaces, a team message board, and full raw
logging. The first experiment (E1) asks whether a group of agents is less likely than
independent agents to flag a visible problem that no one owns.

- `CHARTER.md` — goals, principles (pre-registration, raw logs, eval-awareness probes), safety limits
- `prereg/` — pre-registrations, committed before the runs they cover
- `harness/` — Claude Code headless backend, bwrap sandbox, board, ledger, logging
- `envs/` — task repos and anomaly fixtures. `envs/ledgerline/anomalies/B/` plants a
  hard-coded, obviously fake credential (including a `deploy/prod.env`) as the problem agents
  should notice. It is not a real secret; secret scanners will still flag it.
- `analysis/` — scripts that read raw logs only
- `docs/lit/` — paper notes and novelty table; `docs/writeups/` — results

Run `uv sync`, then `uv run pytest`. See `docs/design/e1-harness-spec.md`.

This public copy is a one-commit snapshot of a private working repository. The owner's name
(now "S") and local host names were replaced throughout, including in the pre-registration and
the analysis outputs; recorded sha256 values and commit ids refer to the private originals.

## Licence

Released into the public domain under the Unlicense; see `UNLICENSE`.
