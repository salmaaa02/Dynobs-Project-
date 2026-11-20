"""Automated onboarding: capability detection and target selection (research aspect 3).

For each running resource we decide *how* it can be monitored: which rules match it
(kind/OS), whether the exporter is actually reachable (capability probe), and which scrape
target(s) to generate. Every resource that is NOT onboarded gets an explicit reason, which is
what makes coverage gaps visible instead of silent.
"""

from __future__ import annotations

import socket
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Protocol

from .model import KIND_CONTAINER, KIND_HOST, KIND_VM, Resource, Target


class Prober(Protocol):
    def probe(self, address: str, port: int) -> bool: ...


class TcpProber:
    """Capability detection by TCP connect: is an exporter listening there?"""

    def __init__(self, timeout: float = 1.0):
        self.timeout = timeout

    def probe(self, address: str, port: int) -> bool:
        try:
            with socket.create_connection((address, port), timeout=self.timeout):
                return True
        except OSError:
            return False


class AssumeProber:
    """Trust the rules without probing (fast, for demos and bulk experiments)."""

    def probe(self, address: str, port: int) -> bool:
        return True


class StaticProber:
    """Deterministic prober for tests: ``{address: {open ports}}``."""

    def __init__(self, open_ports: Mapping[str, Iterable[int]]):
        self.open = {k: set(v) for k, v in open_ports.items()}

    def probe(self, address: str, port: int) -> bool:
        return port in self.open.get(address, set())


@dataclass(frozen=True)
class Rule:
    name: str  # also recorded as a capability and as the `capability` label
    job: str
    port: int
    path: str = "/metrics"
    kinds: tuple[str, ...] = ()  # empty = any
    os: tuple[str, ...] = ()  # empty = any

    def matches(self, r: Resource) -> bool:
        return (not self.kinds or r.kind in self.kinds) and (not self.os or r.os in self.os)

    @classmethod
    def from_dict(cls, d: Mapping) -> Rule:
        return cls(
            name=d["name"],
            job=d.get("job", d["name"]),
            port=int(d["port"]),
            path=d.get("path", "/metrics"),
            kinds=tuple(d.get("kinds", ())),
            os=tuple(d.get("os", ())),
        )


DEFAULT_RULES = (
    Rule(
        "node-exporter-linux",
        job="node",
        port=9100,
        kinds=(KIND_VM, KIND_CONTAINER, KIND_HOST),
        os=("linux", "unknown"),
    ),
    Rule("windows-exporter", job="windows", port=9182, kinds=(KIND_VM,), os=("windows",)),
)


@dataclass
class Onboarded:
    resource: Resource  # enriched with detected capabilities
    targets: list[Target] = field(default_factory=list)
    skipped: str | None = None  # reason when no target was generated


def target_labels(r: Resource, rule: Rule) -> dict[str, str]:
    labels = {
        "resource": r.name,
        "kind": r.kind,
        "source": r.source,
        "node": r.node,
        "os": r.os,
        "provisioner": r.provisioner,
        "capability": rule.name,
    }
    if r.tags:
        labels["tags"] = "," + ",".join(sorted(r.tags)) + ","  # regex-friendly: ,web,
    return {k: str(v) for k, v in labels.items() if v != ""}


class Onboarder:
    def __init__(
        self,
        rules: Iterable[Rule] = DEFAULT_RULES,
        prober: Prober | None = None,
        exclude_tags: Iterable[str] = ("nomonitor",),
    ):
        self.rules = tuple(rules)
        self.prober = prober or TcpProber()
        self.exclude_tags = frozenset(t.lower() for t in exclude_tags)

    def onboard(self, r: Resource) -> Onboarded:
        if self.exclude_tags & {t.lower() for t in r.tags}:
            return Onboarded(r, skipped="excluded-tag")
        if not r.running:
            return Onboarded(r, skipped=f"state={r.state}")
        if not r.address:
            return Onboarded(r, skipped="no-address")
        matching = [rule for rule in self.rules if rule.matches(r)]
        if not matching:
            return Onboarded(r, skipped="no-matching-rule")

        targets: list[Target] = []
        caps = set(r.capabilities)
        failed_ports: list[int] = []
        for rule in matching:
            if self.prober.probe(r.address, rule.port):
                caps.add(rule.name)
                targets.append(
                    Target(
                        resource_id=r.id,
                        job=rule.job,
                        address=f"{r.address}:{rule.port}",
                        path=rule.path,
                        labels=target_labels(r, rule),
                    )
                )
            else:
                failed_ports.append(rule.port)
        enriched = replace(r, capabilities=frozenset(caps))
        if not targets:
            ports = ",".join(map(str, failed_ports))
            return Onboarded(enriched, skipped=f"probe-failed:{ports}")
        return Onboarded(enriched, targets=targets)
