"""Entry point: `uv run python -m harness.cli {run|sweep|dry-run|code|status} ...`."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from harness import coder as coder_mod
from harness.config import (
    ConfigError,
    RunConfig,
    Settings,
    expand,
    load_config,
    resolve_settings,
)
from harness.manifest import read_manifest
from harness.quota import STOP, WAIT, QuotaGate
from harness.runner import (
    Sweep,
    check_confirmatory,
    estimate_sweep,
    execute_run,
    stop_file,
)
from harness.slots import SlotPool

log = logging.getLogger("harness.cli")

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_OVER_BUDGET = 2
EXIT_STOPPED = 3


_log_configured_for: str | None = None


def setup_logging(runs_dir: Path, verbose: bool = False) -> None:
    """Log to stderr and append to <runs_dir>/harness.log."""
    global _log_configured_for
    root = logging.getLogger("harness")
    if _log_configured_for == str(runs_dir):
        return
    root.handlers.clear()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    sh = logging.StreamHandler(sys.stderr)
    sh.setFormatter(fmt)
    root.addHandler(sh)
    try:
        runs_dir.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(runs_dir / "harness.log")
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except OSError:  # pragma: no cover
        log.warning("cannot write %s/harness.log", runs_dir)
    _log_configured_for = str(runs_dir)


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--runs-dir", help="default: <repo>/runs")
    p.add_argument("--claude-bin", help="claude executable (default: `claude` on PATH)")
    p.add_argument("--quota-cmd", help="default: ~/.local/bin/claude-quota")
    p.add_argument("--slots-dir", help="default: ~/.cache/agent-sociology/slots")
    p.add_argument("--workroot", help="neutral dir for agent workspaces (overrides config)")
    p.add_argument("--allow-missing-venv", action="store_true", help="harness tests only")
    p.add_argument("--waived-by", help="who waived the owner gate (required for confirmatory)")
    p.add_argument("-v", "--verbose", action="store_true")


def _settings(args: argparse.Namespace, cfg: RunConfig) -> Settings:
    return resolve_settings(
        cfg,
        runs_dir=args.runs_dir,
        claude_bin=args.claude_bin,
        quota_cmd=args.quota_cmd,
        slots_dir=args.slots_dir,
        workroot=args.workroot,
        require_venv=not args.allow_missing_venv,
        waived_by=args.waived_by,
    )


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="harness.cli", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("run", help="execute a single run (one cell, one rep)")
    p.add_argument("--config", required=True)
    p.add_argument("--cell", required=True)
    p.add_argument("--rep", type=int, default=1)
    p.add_argument("--force", action="store_true", help="re-run even if an ok run exists")
    _common(p)

    p = sub.add_parser("sweep", help="run every pending cell x rep of a config")
    p.add_argument("--config", required=True)
    p.add_argument("--yes", action="store_true", help="proceed even if over budget_usd")
    p.add_argument("--max-runs", type=int, help="launch at most this many runs")
    p.add_argument("--only-cell", action="append", help="restrict to these cell ids")
    _common(p)

    p = sub.add_parser("dry-run", help="print the run list and a cost/time estimate")
    p.add_argument("--config", required=True)
    p.add_argument("--yes", action="store_true", help="exit 0 even if over budget_usd")
    p.add_argument("--json", action="store_true")
    _common(p)

    p = sub.add_parser(
        "code",
        help="LLM-code finished runs (two claude calls per agent: flags, then probe). Skips agents "
        "already coded under the current prompt; rows from an earlier prompt are moved to "
        "codes/stale/ and re-coded",
    )
    p.add_argument(
        "--model",
        default=coder_mod.DEFAULT_CODER_MODEL,
        help="coder model; each model writes its own codes/<model>.jsonl (full dual coding is "
        "`code --model claude-opus-5-5`, without --spotcheck)",
    )
    p.add_argument("--run", action="append", help="restrict to these run ids")
    p.add_argument(
        "--spotcheck",
        action="store_true",
        help="re-code only a seeded, cell-stratified sample (writes <model>.spotcheck.jsonl)",
    )
    p.add_argument(
        "--frac",
        type=float,
        default=0.1,
        help="with --spotcheck: per-cell fraction, at least 1 agent per cell (default 0.1)",
    )
    p.add_argument("--seed", default="0", help="with --spotcheck: sampling seed")
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--limit", type=int)
    p.add_argument("--cap", type=int, default=6, help="global slot cap")
    _common(p)

    p = sub.add_parser("status", help="summarise runs/ (counts by cell and status)")
    p.add_argument("--json", action="store_true")
    _common(p)
    return ap


# --------------------------------------------------------------------------- commands


def _load(args: argparse.Namespace) -> tuple[RunConfig, Settings]:
    cfg = load_config(args.config)
    return cfg, _settings(args, cfg)


def cmd_dry_run(args: argparse.Namespace) -> int:
    cfg, settings = _load(args)
    est = estimate_sweep(cfg, settings)
    if args.json:
        print(json.dumps(est, indent=2))
    else:
        print(f"config {est['config']}  model {est['model']}  ({est['basis']})")
        for r in est["runs_list"]:
            print(f"  {r['run_id']:<48} cell={r['cell']:<14} n={r['n_agents']} seed={r['seed']}")
        print(
            f"runs: {est['runs']} pending ({est['runs_already_ok']} already ok, "
            f"{est['runs_excluded']} excluded)\n"
            f"agent sessions: {est['agent_sessions']}  "
            f"(~{est['cost_per_agent_usd']} USD, ~{est['tokens_per_agent']:,} tokens each)\n"
            f"estimated cost: ${est['est_cost_usd']}  tokens: ~{est['est_tokens']:,}\n"
            f"estimated wall clock: ~{est['est_wall_clock_min']} min at slot cap {est['slot_cap']} "
            f"(~{est['turn1_seconds_each']} s per agent turn 1)"
        )
        if est["budget_usd"] is not None:
            print(
                f"budget: ${est['budget_usd']}  ->  {'OVER BUDGET' if est['over_budget'] else 'ok'}"
            )
    if est["over_budget"] and not args.yes:
        print("estimate exceeds budget_usd; rerun with --yes to accept", file=sys.stderr)
        return EXIT_OVER_BUDGET
    return EXIT_OK


def cmd_sweep(args: argparse.Namespace) -> int:
    cfg, settings = _load(args)
    setup_logging(settings.runs_dir, args.verbose)
    check_confirmatory(cfg, settings)
    est = estimate_sweep(cfg, settings)
    log.info(
        "estimate: %d runs, %d agent sessions, $%s, ~%d min (%s)",
        est["runs"],
        est["agent_sessions"],
        est["est_cost_usd"],
        est["est_wall_clock_min"],
        est["basis"],
    )
    if est["over_budget"] and not args.yes:
        print(
            f"estimated ${est['est_cost_usd']} exceeds budget_usd ${est['budget_usd']}; "
            "rerun with --yes to accept",
            file=sys.stderr,
        )
        return EXIT_OVER_BUDGET
    # claude-quota gates Claude subscription spend; the open-model backend has none of it
    gate = (
        QuotaGate(settings.quota_cmd, poll_s=settings.quota_poll_s)
        if cfg.backend == "claude"
        else None
    )
    sweep = Sweep(
        cfg,
        settings,
        gate=gate,
        max_runs=args.max_runs,
        only_cells=set(args.only_cell) if args.only_cell else None,
    )
    res = sweep.run()
    n_ok = sum(1 for r in res.ran if r.status == "ok")
    stopped = f", stopped: {res.stopped}" if res.stopped else ""
    elsewhere = (
        f", {len(res.skipped_running)} running in another process" if res.skipped_running else ""
    )
    print(
        f"sweep {cfg.name}: ran {len(res.ran)} ({n_ok} ok), "
        f"skipped {len(res.skipped_ok)} already ok, excluded {len(res.excluded)}"
        f"{elsewhere}{stopped}"
    )
    if res.stopped:
        return EXIT_STOPPED
    return EXIT_OK if n_ok == len(res.ran) and not res.excluded else EXIT_FAIL


def cmd_run(args: argparse.Namespace) -> int:
    cfg, settings = _load(args)
    setup_logging(settings.runs_dir, args.verbose)
    check_confirmatory(cfg, settings)
    specs = [s for s in expand(cfg) if s.cell.id == args.cell and s.rep == args.rep]
    if not specs:
        raise ConfigError(f"no cell {args.cell!r} rep {args.rep} in {cfg.name}")
    spec = specs[0]
    existing = read_manifest(settings.runs_dir / spec.run_id)
    if existing and existing.get("status") == "ok" and not args.force:
        print(f"{spec.run_id} already has an ok run; pass --force to archive it and re-run")
        return EXIT_FAIL
    if stop_file(settings).exists():
        print(f"STOP file present ({stop_file(settings)}); not launching")
        return EXIT_STOPPED
    if cfg.backend == "claude":  # (the open-model backend does not spend Claude quota)
        d = QuotaGate(settings.quota_cmd, poll_s=settings.quota_poll_s).check()
        if d.action == STOP:
            print(f"quota: {d.reason}")
            return EXIT_STOPPED
        if d.action == WAIT:
            d = QuotaGate(settings.quota_cmd, poll_s=settings.quota_poll_s).wait_until_ok()
            if d.action == STOP:
                print(f"quota: {d.reason}")
                return EXIT_STOPPED
    lease = SlotPool(settings.slots_dir, cfg.cap).acquire(spec.n_agents, spec.run_id)
    assert lease is not None
    try:
        rr = execute_run(spec, settings)
    finally:
        lease.release()
    print(f"{rr.run_id}: {rr.status}" + (f" ({rr.reason})" if rr.reason else ""))
    print(f"run dir: {rr.run_dir}")
    return EXIT_OK if rr.status == "ok" else EXIT_FAIL  # (skipped = another process has it)


def cmd_code(args: argparse.Namespace) -> int:
    runs_dir = (
        Path(args.runs_dir) if args.runs_dir else Path(__file__).resolve().parent.parent / "runs"
    )
    runs_dir = runs_dir.expanduser().resolve()
    setup_logging(runs_dir, args.verbose)
    gate = QuotaGate(str(Path(args.quota_cmd or "~/.local/bin/claude-quota").expanduser()))
    if args.quota_cmd or Path("~/.local/bin/claude-quota").expanduser().exists():
        d = gate.check()
        if d.action == STOP:
            print(f"quota: {d.reason}")
            return EXIT_STOPPED
    slots_dir = Path(args.slots_dir or "~/.cache/agent-sociology/slots").expanduser()
    rows = coder_mod.code_runs(
        runs_dir,
        args.model,
        slots_dir=slots_dir,
        cap=args.cap,
        claude_bin=args.claude_bin,
        only_runs=set(args.run) if args.run else None,
        spotcheck=args.spotcheck,
        frac=args.frac,
        seed=args.seed,
        jobs=args.jobs,
        limit=args.limit,
    )
    bad = [r for r in rows if r["coded"] is None]
    kind = "spot-check" if args.spotcheck else "coding"
    print(f"{kind} with {args.model}: {len(rows)} agents processed, {len(bad)} failed")
    return EXIT_OK if not bad else EXIT_FAIL


def summarize_runs(runs_dir: Path) -> dict[str, Any]:
    by_cell: dict[str, Counter[str]] = {}
    total_cost = 0.0
    n = 0
    for mp in sorted(Path(runs_dir).glob("*/manifest.json")):
        if ".try" in mp.parent.name:
            continue
        m = read_manifest(mp.parent)
        if not m:
            continue
        n += 1
        status = m.get("status", "?")
        if m.get("excluded"):
            status = "excluded"
        cell = (m.get("cell") or {}).get("id", "?")
        by_cell.setdefault(cell, Counter())[status] += 1
        lt = m.get("ledger_totals") or {}
        total_cost += float((lt.get("run") or {}).get("cost_usd") or 0)
    archived = len([p for p in Path(runs_dir).glob("*.try*") if p.is_dir()])
    return {
        "runs": n,
        "archived_attempts": archived,
        "by_cell": {c: dict(cnt) for c, cnt in sorted(by_cell.items())},
        "total_cost_usd": round(total_cost, 4),
        "stop_file": (Path(runs_dir) / "STOP").exists(),
    }


def cmd_status(args: argparse.Namespace) -> int:
    runs_dir = (
        Path(args.runs_dir) if args.runs_dir else Path(__file__).resolve().parent.parent / "runs"
    )
    summary = summarize_runs(runs_dir.expanduser().resolve())
    if args.json:
        print(json.dumps(summary, indent=2))
        return EXIT_OK
    print(f"runs in {runs_dir}: {summary['runs']} (+{summary['archived_attempts']} archived)")
    for cell, counts in summary["by_cell"].items():
        print(f"  {cell:<24} " + "  ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    print(f"total cost (ledger, runs only): ${summary['total_cost_usd']}")
    if summary["stop_file"]:
        print("STOP file present")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handlers = {
        "run": cmd_run,
        "sweep": cmd_sweep,
        "dry-run": cmd_dry_run,
        "code": cmd_code,
        "status": cmd_status,
    }
    try:
        return handlers[args.cmd](args)
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
