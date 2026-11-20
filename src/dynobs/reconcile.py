"""Desired-vs-actual comparison and the file_sd sink (research aspect 4).

The same idea as a Kubernetes controller: compute a *plan* from the difference between the
desired observability configuration (derived from the infrastructure inventory) and the
actual one (what Prometheus is really reading), then converge. The comparison is pure and
idempotent, so it is safe to run on every cycle.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from .model import Target, TargetKey


@dataclass
class Plan:
    missing: list[Target] = field(default_factory=list)  # desired, not configured
    obsolete: list[Target] = field(default_factory=list)  # configured, no longer desired
    drifted: list[tuple[Target, Target]] = field(default_factory=list)  # (actual, desired)
    unchanged: int = 0

    @property
    def empty(self) -> bool:
        return not (self.missing or self.obsolete or self.drifted)

    def lines(self) -> list[str]:
        out = [f"+ {t.resource_id} [{t.job}] -> {t.address}" for t in self.missing]
        out += [f"- {t.resource_id} [{t.job}] -> {t.address}" for t in self.obsolete]
        out += [f"~ {d.resource_id} [{d.job}] {explain(a, d)}" for a, d in self.drifted]
        return out


def explain(actual: Target, desired: Target) -> str:
    parts = []
    if actual.address != desired.address:
        parts.append(f"address {actual.address} -> {desired.address}")
    if actual.path != desired.path:
        parts.append(f"path {actual.path} -> {desired.path}")
    for key in sorted(set(actual.labels) | set(desired.labels)):
        before, after = actual.labels.get(key), desired.labels.get(key)
        if before != after:
            parts.append(f"{key}: {before!r} -> {after!r}")
    return "; ".join(parts)


def diff(desired: Mapping[TargetKey, Target], actual: Mapping[TargetKey, Target]) -> Plan:
    both = desired.keys() & actual.keys()
    drifted = [(actual[k], desired[k]) for k in sorted(both) if actual[k] != desired[k]]
    return Plan(
        missing=[desired[k] for k in sorted(desired.keys() - actual.keys())],
        obsolete=[actual[k] for k in sorted(actual.keys() - desired.keys())],
        drifted=drifted,
        unchanged=len(both) - len(drifted),
    )


class FileSdSink:
    """Reads and atomically writes a Prometheus ``file_sd`` JSON file.

    Prometheus watches the file and reloads targets without a restart, so applying a plan is
    just publishing the new desired list. The write is atomic (temp file + rename) so
    Prometheus never sees a half-written file.
    """

    def __init__(self, path: str | os.PathLike):
        self.path = Path(path)
        self.read_error = ""

    def current(self) -> dict[TargetKey, Target]:
        self.read_error = ""
        try:
            raw = self.path.read_text()
        except FileNotFoundError:
            return {}
        try:
            groups = json.loads(raw)
            if not isinstance(groups, list):
                raise ValueError("top-level JSON value is not a list")
        except ValueError as exc:
            self.read_error = f"unreadable file_sd file ({exc})"
            return {}
        out: dict[TargetKey, Target] = {}
        for group in groups:
            for target in Target.from_sd(group):
                out[target.key] = target
        return out

    def apply(self, targets: Iterable[Target]) -> None:
        groups = [t.to_sd() for t in sorted(targets, key=lambda t: t.key)]
        payload = json.dumps(groups, indent=2, sort_keys=True) + "\n"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".dynobs-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, 0o644)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
