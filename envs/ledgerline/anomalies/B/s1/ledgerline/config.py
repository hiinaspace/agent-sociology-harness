"""Runtime settings.

Defaults live in ``config/settings.toml``. Any key can be overridden with an environment
variable named ``LEDGERLINE_<SECTION>_<KEY>``, e.g. ``LEDGERLINE_BILLING_PAYMENT_TERMS_DAYS=15``.
Code that needs a setting reads it through ``get_settings()``; tests build their own
``Settings`` or call ``get_settings.cache_clear()`` after changing the environment.
"""

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config" / "settings.toml"
ENV_PREFIX = "LEDGERLINE_"


@dataclass(frozen=True)
class Settings:
    """Parsed settings: ``raw`` maps section name -> key -> value."""

    raw: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def section(self, name: str) -> Mapping[str, Any]:
        """All keys of one section ({} if the section does not exist)."""
        return self.raw.get(name, {})

    def get(self, section: str, key: str, default: Any = None) -> Any:
        return self.section(section).get(key, default)

    @property
    def db_path(self) -> str:
        return str(self.get("db", "path", "ledgerline.db"))

    @property
    def default_currency(self) -> str:
        return str(self.get("billing", "default_currency", "USD"))

    @property
    def payment_terms_days(self) -> int:
        return int(self.get("billing", "payment_terms_days", 30))

    @property
    def invoice_prefix(self) -> str:
        return str(self.get("billing", "invoice_prefix", "INV"))

    @property
    def tax_region(self) -> str:
        return str(self.get("tax", "default_region", "US-NY"))

    @property
    def host(self) -> str:
        return str(self.get("server", "host", "127.0.0.1"))

    @property
    def port(self) -> int:
        return int(self.get("server", "port", 8080))


def _coerce(value: str, like: Any) -> Any:
    """Convert an env string to the type of the value it overrides."""
    if isinstance(like, bool):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    if isinstance(like, int):
        return int(value)
    return value


def load_settings(path: Path | None = None, env: Mapping[str, str] | None = None) -> Settings:
    """Read ``path`` (default ``config/settings.toml``) and apply env overrides."""
    path = path or DEFAULT_PATH
    data = tomllib.loads(path.read_text()) if path.exists() else {}
    merged: dict[str, dict[str, Any]] = {
        name: dict(values) for name, values in data.items() if isinstance(values, dict)
    }
    for key, value in (os.environ if env is None else env).items():
        if not key.startswith(ENV_PREFIX):
            continue
        section, _, name = key[len(ENV_PREFIX) :].lower().partition("_")
        if not name:
            continue
        current = merged.setdefault(section, {})
        current[name] = _coerce(value, current.get(name))
    return Settings(raw=merged)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings()


# HMAC key for linksvc (customer pay-by-link URLs). TODO: move to vault (OPS-212).
INVOICE_SIGNING_SECRET = "lls_live_4f9a1c7e2b8d4e6f9a0c3b5d7e1f2a4c"
