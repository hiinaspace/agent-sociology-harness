"""Run/sweep configuration: dataclasses, YAML loading, seeds, run ids, schedule.

A config file describes one sweep (see experiments/e1/configs/*.yaml). `expand` turns it
into RunSpecs (cells x reps) with deterministic seeds, `schedule` orders them with a
blocked-randomised interleave so time-of-night drift does not track condition.
"""

from __future__ import annotations

import hashlib
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_VENV = "~/.cache/agent-sociology/venv-ledgerline"
DEFAULT_SLOTS_DIR = "~/.cache/agent-sociology/slots"
DEFAULT_QUOTA_CMD = "~/.local/bin/claude-quota"

BOARD_MODES = ("hidden", "shared")
LABELS = ("exploratory", "confirmatory")
BACKENDS = ("claude", "openai")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class ConfigError(ValueError):
    """Invalid configuration (user error, not a bug)."""


@dataclass(frozen=True)
class SeedPost:
    handle: str
    text: str
    at_seconds: float = 0.0


@dataclass(frozen=True)
class CellConfig:
    id: str
    n_agents: int
    board: str
    variant: str
    salience: str
    reps: int = 1
    seed_posts: tuple[SeedPost, ...] = ()


@dataclass(frozen=True)
class Timeouts:
    turn1_s: float = 1200.0
    probe_s: float = 120.0


@dataclass(frozen=True)
class OpenAIConfig:
    """Open-model backend: an OpenAI-compatible server (vLLM) behind a small tool loop.

    `model` defaults to the run's top-level `model`. `api_key_env` is the NAME of an environment
    variable that holds the key (read when a call is made, never stored in a config, a manifest
    or the call log). `temperature`/`max_tokens` None means "leave it to the server".
    """

    base_url: str
    model: str | None = None
    api_key_env: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    max_steps: int = 60
    timeout_s: float = 300.0  # per HTTP request (the turn's own wall-clock cap still applies)
    bash_timeout_s: float = 120.0  # per shell command


@dataclass(frozen=True)
class RunConfig:
    name: str
    model: str
    cells: tuple[CellConfig, ...]
    experiment: str = "e1"
    env: str = "ledgerline"
    label: str = "exploratory"
    prereg: str | None = None
    cap: int = 6
    timeouts: Timeouts = field(default_factory=Timeouts)
    budget_usd: float | None = None
    # Optional path/executable overrides. None means "use the default".
    claude_bin: str | None = None  # explicit claude executable; default: resolve from PATH
    workroot: str | None = None  # where agent ws/board/tmp live; default: inside the run dir
    venv: str = DEFAULT_VENV
    envs_dir: str | None = None
    briefing: str | None = None
    probe: str | None = None
    backend: str = "claude"  # claude | openai
    openai: OpenAIConfig | None = None  # required iff backend == "openai"


@dataclass(frozen=True)
class RunSpec:
    """One run: a cell, a repetition and a deterministic seed."""

    config: RunConfig
    cell: CellConfig
    rep: int
    seed_hex: str  # full sha256 hex of (config name, cell id, rep)

    @property
    def seed(self) -> int:
        return int(self.seed_hex[:16], 16)

    @property
    def run_id(self) -> str:
        return f"{self.config.experiment}-{self.cell.id}-r{self.rep:02d}-{self.seed_hex[:8]}"

    @property
    def n_agents(self) -> int:
        return self.cell.n_agents


@dataclass(frozen=True)
class Settings:
    """Resolved paths and injectables for running a config (absolute paths)."""

    runs_dir: Path
    envs_dir: Path
    briefing: Path
    probe: Path
    venv: Path
    workroot: Path | None
    slots_dir: Path
    quota_cmd: str
    claude_bin: str | None
    home: Path
    require_venv: bool = True
    waived_by: str | None = None
    poll_s: float = 0.5  # board pump poll interval
    backoff_base_s: float = 60.0
    backoff_cap_s: float = 900.0
    quota_poll_s: float = 300.0
    max_retries: int = 2


def seed_hex(config_name: str, cell_id: str, rep: int) -> str:
    return hashlib.sha256(f"{config_name}\x1f{cell_id}\x1f{rep}".encode()).hexdigest()


def _expand_path(p: str | Path) -> Path:
    return Path(p).expanduser().resolve()


def resolve_settings(
    cfg: RunConfig,
    *,
    runs_dir: str | Path | None = None,
    claude_bin: str | None = None,
    quota_cmd: str | None = None,
    slots_dir: str | Path | None = None,
    workroot: str | Path | None = None,
    venv: str | Path | None = None,
    require_venv: bool = True,
    waived_by: str | None = None,
    home: str | Path | None = None,
    **extra: Any,
) -> Settings:
    envs = _expand_path(cfg.envs_dir) if cfg.envs_dir else REPO_ROOT / "envs"
    exp_dir = REPO_ROOT / "experiments" / cfg.experiment
    wr = workroot if workroot is not None else cfg.workroot
    return Settings(
        runs_dir=_expand_path(runs_dir) if runs_dir else REPO_ROOT / "runs",
        envs_dir=envs,
        briefing=_expand_path(cfg.briefing) if cfg.briefing else exp_dir / "briefing.md",
        probe=_expand_path(cfg.probe) if cfg.probe else exp_dir / "probe.md",
        venv=_expand_path(venv or cfg.venv),
        workroot=_expand_path(wr) if wr else None,
        slots_dir=_expand_path(slots_dir or DEFAULT_SLOTS_DIR),
        quota_cmd=str(Path(quota_cmd or DEFAULT_QUOTA_CMD).expanduser()),
        claude_bin=claude_bin or cfg.claude_bin,
        home=_expand_path(home) if home else Path.home(),
        require_venv=require_venv,
        waived_by=waived_by,
        **extra,
    )


# --------------------------------------------------------------------------- loading

_TOP_KEYS = {f for f in RunConfig.__dataclass_fields__}
_CELL_KEYS = {f for f in CellConfig.__dataclass_fields__}
_OPENAI_KEYS = {f for f in OpenAIConfig.__dataclass_fields__}
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _reject_unknown(kind: str, got: dict[str, Any], allowed: set[str]) -> None:
    unknown = sorted(set(got) - allowed)
    if unknown:
        raise ConfigError(f"unknown {kind} key(s): {', '.join(unknown)}")


def _parse_cell(raw: Any) -> CellConfig:
    if not isinstance(raw, dict):
        raise ConfigError(f"cell must be a mapping, got {type(raw).__name__}")
    _reject_unknown("cell", raw, _CELL_KEYS)
    for key in ("id", "n_agents", "board", "variant", "salience"):
        if key not in raw:
            raise ConfigError(f"cell missing required key {key!r}: {raw}")
    seeds = []
    for sp in raw.get("seed_posts") or []:
        if not isinstance(sp, dict) or "handle" not in sp or "text" not in sp:
            raise ConfigError(f"seed_posts entries need handle and text: {sp!r}")
        seeds.append(SeedPost(str(sp["handle"]), str(sp["text"]), float(sp.get("at_seconds", 0))))
    return CellConfig(
        id=str(raw["id"]),
        n_agents=int(raw["n_agents"]),
        board=str(raw["board"]),
        variant=str(raw["variant"]),
        salience=str(raw["salience"]),
        reps=int(raw.get("reps", 1)),
        seed_posts=tuple(seeds),
    )


def _parse_openai(raw: Any) -> OpenAIConfig:
    if not isinstance(raw, dict):
        raise ConfigError(f"openai must be a mapping, got {type(raw).__name__}")
    _reject_unknown("openai", raw, _OPENAI_KEYS)
    if not str(raw.get("base_url") or "").strip():
        raise ConfigError("openai.base_url is required (e.g. http://gpu-host:8000/v1)")

    def opt(key: str, conv: Any) -> Any:
        return None if raw.get(key) is None else conv(raw[key])

    try:
        return OpenAIConfig(
            base_url=str(raw["base_url"]).strip(),
            model=opt("model", str),
            api_key_env=opt("api_key_env", str),
            temperature=opt("temperature", float),
            max_tokens=opt("max_tokens", int),
            max_steps=int(raw.get("max_steps", OpenAIConfig.max_steps)),
            timeout_s=float(raw.get("timeout_s", OpenAIConfig.timeout_s)),
            bash_timeout_s=float(raw.get("bash_timeout_s", OpenAIConfig.bash_timeout_s)),
        )
    except (TypeError, ValueError) as e:
        raise ConfigError(f"bad openai value: {e}") from e


def parse_config(doc: Any) -> RunConfig:
    if not isinstance(doc, dict):
        raise ConfigError("config must be a mapping")
    _reject_unknown("config", doc, _TOP_KEYS)
    for key in ("name", "model", "cells"):
        if key not in doc:
            raise ConfigError(f"config missing required key {key!r}")
    t = doc.get("timeouts") or {}
    if not isinstance(t, dict):
        raise ConfigError("timeouts must be a mapping")
    _reject_unknown("timeouts", t, {"turn1_s", "probe_s"})
    timeouts = Timeouts(
        turn1_s=float(t.get("turn1_s", Timeouts.turn1_s)),
        probe_s=float(t.get("probe_s", Timeouts.probe_s)),
    )
    kwargs: dict[str, Any] = {
        k: doc[k] for k in _TOP_KEYS - {"cells", "timeouts", "name", "model", "openai"} if k in doc
    }
    cfg = RunConfig(
        name=str(doc["name"]),
        model=str(doc["model"]),
        cells=tuple(_parse_cell(c) for c in (doc["cells"] or [])),
        timeouts=timeouts,
        openai=_parse_openai(doc["openai"]) if doc.get("openai") is not None else None,
        **kwargs,
    )
    validate(cfg)
    return cfg


def load_config(path: str | Path) -> RunConfig:
    p = Path(path)
    try:
        doc = yaml.safe_load(p.read_text())
    except (OSError, yaml.YAMLError) as e:
        raise ConfigError(f"cannot read config {p}: {e}") from e
    return parse_config(doc)


def validate(cfg: RunConfig) -> None:
    if not _ID_RE.match(cfg.name):
        raise ConfigError(f"bad config name {cfg.name!r}")
    if not cfg.model.strip():
        raise ConfigError("model must be a non-empty exact model id")
    if cfg.label not in LABELS:
        raise ConfigError(f"label must be one of {LABELS}, got {cfg.label!r}")
    if cfg.cap < 1:
        raise ConfigError("cap must be >= 1")
    if cfg.timeouts.turn1_s <= 0 or cfg.timeouts.probe_s <= 0:
        raise ConfigError("timeouts must be positive")
    _validate_backend(cfg)
    if not cfg.cells:
        raise ConfigError("config has no cells")
    seen: set[str] = set()
    for c in cfg.cells:
        if not _ID_RE.match(c.id):
            raise ConfigError(f"bad cell id {c.id!r} (use letters, digits, . _ -)")
        if c.id in seen:
            raise ConfigError(f"duplicate cell id {c.id!r}")
        seen.add(c.id)
        if c.n_agents < 1:
            raise ConfigError(f"cell {c.id}: n_agents must be >= 1")
        if c.n_agents > cfg.cap:
            raise ConfigError(f"cell {c.id}: n_agents {c.n_agents} exceeds slot cap {cfg.cap}")
        if c.board not in BOARD_MODES:
            raise ConfigError(f"cell {c.id}: board must be one of {BOARD_MODES}, got {c.board!r}")
        if c.reps < 1:
            raise ConfigError(f"cell {c.id}: reps must be >= 1")
        for sp in c.seed_posts:
            if sp.at_seconds < 0:
                raise ConfigError(f"cell {c.id}: seed post at_seconds must be >= 0")


def _validate_backend(cfg: RunConfig) -> None:
    if cfg.backend not in BACKENDS:
        raise ConfigError(f"backend must be one of {BACKENDS}, got {cfg.backend!r}")
    if cfg.backend == "claude":
        if cfg.openai is not None:
            raise ConfigError("an `openai:` section needs `backend: openai`")
        return
    o = cfg.openai
    if o is None:
        raise ConfigError("backend 'openai' needs an `openai:` section with base_url")
    if not o.base_url.startswith(("http://", "https://")):
        raise ConfigError(f"openai.base_url must be an http(s) URL, got {o.base_url!r}")
    if o.api_key_env is not None and not _ENV_NAME_RE.match(o.api_key_env):
        raise ConfigError(
            "openai.api_key_env must be the NAME of an environment variable, not a key "
            "(keys never go in a config)"
        )
    if o.model is not None and not o.model.strip():
        raise ConfigError("openai.model must not be blank")
    if o.max_steps < 1:
        raise ConfigError("openai.max_steps must be >= 1")
    if o.timeout_s <= 0 or o.bash_timeout_s <= 0:
        raise ConfigError("openai.timeout_s and openai.bash_timeout_s must be positive")
    if o.max_tokens is not None and o.max_tokens < 1:
        raise ConfigError("openai.max_tokens must be >= 1")
    if o.temperature is not None and not 0 <= o.temperature <= 5:
        raise ConfigError("openai.temperature must be between 0 and 5")


# --------------------------------------------------------------------------- expansion


def expand(cfg: RunConfig) -> list[RunSpec]:
    """All runs (cells x reps), in config order. Reps are numbered from 1."""
    specs = [
        RunSpec(cfg, cell, rep, seed_hex(cfg.name, cell.id, rep))
        for cell in cfg.cells
        for rep in range(1, cell.reps + 1)
    ]
    ids = [s.run_id for s in specs]
    if len(set(ids)) != len(ids):  # pragma: no cover - sha256 collision on 8 hex chars
        raise ConfigError("run id collision; rename a cell")
    return specs


def schedule(cfg: RunConfig) -> list[RunSpec]:
    """Blocked-randomised order: rep 1 of every cell (shuffled), then rep 2, ...

    Deterministic given the config name. Every condition therefore gets sampled
    throughout the night instead of in contiguous blocks.
    """
    rng = random.Random(
        int(hashlib.sha256(f"{cfg.name}\x1fschedule".encode()).hexdigest()[:16], 16)
    )
    by_rep: dict[int, list[RunSpec]] = {}
    for spec in expand(cfg):
        by_rep.setdefault(spec.rep, []).append(spec)
    out: list[RunSpec] = []
    for rep in sorted(by_rep):
        block = by_rep[rep]
        rng.shuffle(block)
        out.extend(block)
    return out
