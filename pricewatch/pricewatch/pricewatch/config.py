from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, fields
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    import tomli as tomllib  # type: ignore

from .models import Item
from .sources import SOURCES


class ConfigError(ValueError):
    pass


@dataclass
class Settings:
    db_path: str = "pricewatch.db"
    interval_seconds: float = 300.0     # default polling interval
    cycle_jitter_pct: float = 20.0      # ± random spread of the interval, so requests don't fire "on the clock"
    retention_days: int = 180           # how long to keep history
    fail_alert_after: int = 5           # service alert after this many consecutive failures
    log_level: str = "INFO"


@dataclass
class HttpSettings:
    timeout: float = 10.0
    max_retries: int = 3
    backoff_base: float = 2.0
    backoff_max: float = 60.0
    min_delay: float = 2.0              # minimum pause between requests to one host
    max_delay: float = 5.0              # upper bound of the pause (random jitter)
    max_retry_after: float = 120.0      # cap for Retry-After
    breaker_threshold: int = 5          # consecutive failed requests before a host is "paused"
    breaker_cooldown: float = 300.0
    max_bytes: int = 3_000_000
    user_agents: list[str] = field(default_factory=list)
    proxies: list[str] = field(default_factory=list)


@dataclass
class AnomalySettings:
    window: int = 100                   # how many latest points to use for statistics
    min_points: int = 8                 # minimum points for z-score and the "average price"
    z_threshold: float = 3.0
    min_dev_pct: float = 2.0            # a deviation from the mean below this is not an anomaly
    jump_pct: float = 10.0              # jump relative to the previous price


@dataclass
class AlertSettings:
    cooldown_minutes: float = 60.0      # don't repeat an alert of the same kind more often than this
    rearm_pct: float = 2.0              # ...unless the price became noticeably better


@dataclass
class Config:
    settings: Settings
    http: HttpSettings
    anomaly: AnomalySettings
    alerts: AlertSettings
    notify: dict[str, Any]
    items: list[Item]


_ITEM_FIELDS = {f.name for f in fields(Item)} - {"params"}
_ID_RX = re.compile(r"^[A-Za-z0-9_.:-]+$")


def _build(cls, data: dict, section: str):
    names = {f.name for f in fields(cls)}
    unknown = set(data) - names
    if unknown:
        raise ConfigError(f"[{section}]: unknown keys {sorted(unknown)}")
    return cls(**data)


def _build_item(raw: dict, idx: int) -> Item:
    d = dict(raw)
    known = {k: d.pop(k) for k in list(d) if k in _ITEM_FIELDS}
    where = f"items[{idx}]"
    for req in ("id", "source"):
        if req not in known:
            raise ConfigError(f"{where}: required key '{req}' is missing")
    if not _ID_RX.match(str(known["id"])):
        raise ConfigError(f"{where}: id '{known['id']}' may only contain letters, digits and _ . : -")
    if known["source"] not in SOURCES:
        raise ConfigError(f"{where}: unknown source '{known['source']}' (available: {', '.join(sorted(SOURCES))})")
    if known.get("target_direction", "below") not in ("below", "above"):
        raise ConfigError(f"{where}: target_direction must be 'below' or 'above'")
    for key in ("include_keywords", "exclude_keywords", "exclude_regex"):
        if key in known and not isinstance(known[key], list):
            raise ConfigError(f"{where}: {key} must be a list")
    for rx in known.get("exclude_regex", []):
        try:
            re.compile(rx)
        except re.error as e:
            raise ConfigError(f"{where}: invalid exclude_regex {rx!r}: {e}") from None
    return Item(**known, params=d)


def parse_config(raw: dict) -> Config:
    items_raw = raw.get("items", [])
    if not items_raw:
        raise ConfigError("the configuration has no [[items]] entries")
    items = [_build_item(r, i) for i, r in enumerate(items_raw)]
    ids = [it.id for it in items]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ConfigError(f"duplicate item ids: {sorted(dupes)}")
    return Config(
        settings=_build(Settings, raw.get("settings", {}), "settings"),
        http=_build(HttpSettings, raw.get("http", {}), "http"),
        anomaly=_build(AnomalySettings, raw.get("anomaly", {}), "anomaly"),
        alerts=_build(AlertSettings, raw.get("alerts", {}), "alerts"),
        notify=raw.get("notify", {}),
        items=items,
    )


def load_dotenv(path: str) -> int:
    """Minimal .env loader (KEY=VALUE, # comments, quotes). Environment variables that are
    already set are NOT overwritten. Returns the number of variables read."""
    if not os.path.isfile(path):
        return 0
    n = 0
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:]
            key, _, val = line.partition("=")
            key, val = key.strip(), val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                val = val[1:-1]
            os.environ.setdefault(key, val)
            n += 1
    return n


_ENV_RX = re.compile(r"\$\{([A-Za-z_]\w*)(?::-([^}]*))?\}")


def expand_env(node):
    """Substitutes ${VAR} and ${VAR:-default} in all configuration strings."""
    if isinstance(node, str):
        def repl(m):
            val = os.environ.get(m.group(1), m.group(2))
            if val is None:
                raise ConfigError(f"environment variable {m.group(1)} is not set "
                                  f"(referenced in the configuration as ${{{m.group(1)}}}; see .env.example)")
            return val
        return _ENV_RX.sub(repl, node)
    if isinstance(node, list):
        return [expand_env(x) for x in node]
    if isinstance(node, dict):
        return {k: expand_env(v) for k, v in node.items()}
    return node


def load_config(path: str) -> Config:
    from pathlib import Path
    for env_path in {Path(path).resolve().parent / ".env", Path.cwd() / ".env"}:
        load_dotenv(str(env_path))
    try:
        with open(path, "rb") as f:
            raw = tomllib.load(f)
    except FileNotFoundError:
        raise ConfigError(f"configuration file not found: {path}") from None
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"TOML syntax error in {path}: {e}") from None
    return parse_config(expand_env(raw))
