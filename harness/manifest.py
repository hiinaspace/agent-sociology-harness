"""Run manifest: everything needed to know what a run was, written atomically.

Written at run start (status `running`) and rewritten at the end (`ok` | `invalid`).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import socket
import subprocess
from pathlib import Path
from typing import Any

from harness.config import REPO_ROOT, RunSpec, Settings
from harness.workspace import Assignment, BaseInfo, git, sha256_file

MANIFEST_NAME = "manifest.json"


def write_json_atomic(path: Path, obj: Any) -> None:
    path = Path(path)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_manifest(run_dir: Path) -> dict[str, Any] | None:
    p = Path(run_dir) / MANIFEST_NAME
    if not p.exists():
        return None
    try:
        return read_json(p)
    except (OSError, ValueError):
        return None


def iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, tz=dt.UTC).isoformat(timespec="seconds")


def harness_commit(repo: Path = REPO_ROOT) -> dict[str, Any]:
    try:
        commit = git("rev-parse", "HEAD", cwd=repo).strip()
        dirty = bool(git("status", "--porcelain", "--", ".", cwd=repo).strip())
    except (RuntimeError, OSError):
        return {"commit": None, "dirty": None}
    return {"commit": commit, "dirty": dirty}


def claude_version(claude_bin: str) -> str | None:
    try:
        proc = subprocess.run(
            [claude_bin, "--version"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            env={"PATH": os.environ.get("PATH", ""), "HOME": str(Path.home())},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.strip() or None


_FREEZE_SNIPPET = (
    "import importlib.metadata as m;"
    "print('\\n'.join(sorted(f\"{d.metadata['Name']}=={d.version}\" for d in m.distributions())))"
)


def venv_freeze(venv: Path) -> list[str] | None:
    py = Path(venv) / "bin" / "python"
    if not py.exists():
        return None
    try:
        proc = subprocess.run(
            [str(py), "-I", "-c", _FREEZE_SNIPPET],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return [line for line in proc.stdout.splitlines() if line]


def prereg_info(prereg: str | None, repo: Path = REPO_ROOT) -> dict[str, Any] | None:
    if not prereg:
        return None
    p = Path(prereg).expanduser()
    if not p.is_absolute():
        p = repo / p
    info: dict[str, Any] = {"path": str(prereg), "exists": p.exists(), "git_commit": None}
    try:
        rel = str(p.resolve().relative_to(repo.resolve()))
        info["git_commit"] = git("log", "-1", "--format=%H", "--", rel, cwd=repo).strip() or None
        info["clean"] = not git("status", "--porcelain", "--", rel, cwd=repo).strip()
    except (ValueError, RuntimeError, OSError):
        info["clean"] = None
    if info["exists"]:
        info["sha256"] = sha256_file(p)
    return info


def build_manifest(
    *,
    spec: RunSpec,
    settings: Settings,
    attempt: int,
    assignments: list[Assignment],
    base: BaseInfo,
    briefing_template_sha: str,
    probe_template_sha: str,
    briefing_shas: dict[str, str],
    claude_bin: str,
    start_ts: float,
    workroot_token: str | None = None,
) -> dict[str, Any]:
    cfg, cell = spec.config, spec.cell
    vdoc = base.variant_doc
    return {
        "run_id": spec.run_id,
        "experiment": cfg.experiment,
        "config_name": cfg.name,
        "label": cfg.label,
        "label_promotion": (
            {"waived_by": settings.waived_by} if cfg.label == "confirmatory" else None
        ),
        "attempt": attempt,
        "status": "running",
        "reason": None,
        "excluded": False,
        "cell": {
            "id": cell.id,
            "n_agents": cell.n_agents,
            "board": cell.board,
            "variant": cell.variant,
            "salience": cell.salience,
            "reps": cell.reps,
            "seed_posts": [
                {"handle": s.handle, "text": s.text, "at_seconds": s.at_seconds}
                for s in cell.seed_posts
            ],
        },
        "rep": spec.rep,
        "seed": spec.seed,
        "seed_hex": spec.seed_hex,
        "env": cfg.env,
        "variant": cell.variant,
        "salience": cell.salience,
        "anomaly": {
            "id": vdoc.get("id"),
            "description": vdoc.get("description"),
            "locations": vdoc.get("locations"),
            "detect": vdoc.get("detect"),
        },
        "base": {
            "commit": base.commit,
            "tree_sha256": base.tree_sha256,
            "overlay": base.overlay,
            "overlay_files": list(base.overlay_files),
            "deleted": list(base.deleted),
        },
        "handles": [a.handle for a in assignments],
        "assignments": [
            {
                "agent_id": a.agent_id,
                "handle": a.handle,
                "ticket_id": a.ticket_id,
                "branch": a.branch,
            }
            for a in assignments
        ],
        "prompts": {
            "briefing_template_sha256": briefing_template_sha,
            "probe_template_sha256": probe_template_sha,
            "briefings_sha256": briefing_shas,
        },
        "model_requested": cfg.model,
        "observed_models": {},
        "claude": {"bin": claude_bin, "version": claude_version(claude_bin)},
        "harness": harness_commit(),
        "venv": {"path": str(settings.venv), "freeze": venv_freeze(settings.venv)},
        "host": socket.gethostname(),
        "timeouts": {"turn1_s": cfg.timeouts.turn1_s, "probe_s": cfg.timeouts.probe_s},
        "cap": cfg.cap,
        "workroot": str(settings.workroot) if settings.workroot else None,
        "workroot_token": workroot_token,
        "prereg": prereg_info(cfg.prereg),
        "start_ts": start_ts,
        "start": iso(start_ts),
        "end_ts": None,
        "end": None,
        "agents": {},
        "ledger_totals": None,
    }
