"""TOML configuration (stdlib ``tomllib``, no dependency)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .onboarding import DEFAULT_RULES, Rule


@dataclass
class Config:
    interval_seconds: float = 15.0
    events_file: str | None = None
    max_removal_ratio: float = 0.5
    file_sd: str = "targets/dynobs.json"
    listen: str = "127.0.0.1:9876"
    prometheus_url: str | None = None
    terraform_state: str | None = None
    probe: str = "tcp"  # tcp | assume
    probe_timeout_seconds: float = 1.0
    exclude_tags: tuple[str, ...] = ("nomonitor",)
    connectors: list[dict] = field(default_factory=list)
    rules: tuple[Rule, ...] = DEFAULT_RULES


def load_config(path: str | Path) -> Config:
    raw = tomllib.loads(Path(path).read_text())
    engine, output = raw.get("engine", {}), raw.get("output", {})
    onboarding = raw.get("onboarding", {})
    cfg = Config(
        interval_seconds=float(engine.get("interval_seconds", 15)),
        events_file=engine.get("events_file"),
        max_removal_ratio=float(engine.get("max_removal_ratio", 0.5)),
        file_sd=output.get("file_sd", "targets/dynobs.json"),
        listen=raw.get("server", {}).get("listen", "127.0.0.1:9876"),
        prometheus_url=raw.get("observability", {}).get("prometheus_url"),
        terraform_state=raw.get("iac", {}).get("terraform_state"),
        probe=onboarding.get("probe", "tcp"),
        probe_timeout_seconds=float(onboarding.get("probe_timeout_seconds", 1.0)),
        exclude_tags=tuple(onboarding.get("exclude_tags", ("nomonitor",))),
        connectors=list(raw.get("connectors", [])),
        rules=tuple(Rule.from_dict(r) for r in raw["rules"]) if raw.get("rules") else DEFAULT_RULES,
    )
    if cfg.probe not in ("tcp", "assume"):
        raise ValueError(f"onboarding.probe must be 'tcp' or 'assume', got {cfg.probe!r}")
    if not cfg.connectors:
        raise ValueError("at least one [[connectors]] entry is required")
    if cfg.interval_seconds <= 0:
        raise ValueError("engine.interval_seconds must be > 0")
    return cfg
