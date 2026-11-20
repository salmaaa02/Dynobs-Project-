"""Infrastructure-agnostic resource model (research aspect 2).

Every connector (Proxmox, mock, future cloud/Kubernetes ones) translates its native objects
into ``Resource``. Everything downstream (onboarding, reconciliation) only sees this model,
which is what keeps the framework independent of any one platform.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

TargetKey = tuple[str, str]  # (resource_id, job)

KIND_VM = "vm"
KIND_CONTAINER = "container"
KIND_HOST = "host"


@dataclass(frozen=True)
class Resource:
    """A thing that may need monitoring, described without platform-specific detail."""

    id: str  # globally unique and stable, e.g. "proxmox:qemu/105"
    source: str  # name of the connector that discovered it
    kind: str  # vm | container | host
    name: str
    state: str = "unknown"  # running | stopped | ...
    native_id: str = ""  # platform id (Proxmox VMID); used to match IaC state
    address: str | None = None  # host/IP where exporters can be reached
    os: str = "unknown"  # linux | windows | unknown
    node: str = ""  # hypervisor / placement
    tags: tuple[str, ...] = ()
    provisioner: str = "unknown"  # terraform | manual | unknown (filled from IaC state)
    capabilities: frozenset[str] = frozenset()  # e.g. guest_agent, node-exporter-linux
    labels: Mapping[str, str] = field(default_factory=dict)  # connector extras, not exported

    @property
    def running(self) -> bool:
        return self.state == "running"


@dataclass(frozen=True)
class Target:
    """One scrape target in the desired (or actual) observability configuration."""

    resource_id: str
    job: str
    address: str  # host:port
    path: str = "/metrics"
    labels: Mapping[str, str] = field(default_factory=dict)

    @property
    def key(self) -> TargetKey:
        return (self.resource_id, self.job)

    def to_sd(self) -> dict:
        """Render as a Prometheus file_sd / http_sd group."""
        labels = dict(self.labels)
        labels["job"] = self.job
        labels["dynobs_resource_id"] = self.resource_id
        if self.path != "/metrics":
            labels["__metrics_path__"] = self.path
        return {"targets": [self.address], "labels": dict(sorted(labels.items()))}

    @classmethod
    def from_sd(cls, group: Mapping) -> list[Target]:
        """Parse an SD group back. Groups we did not write get a ``foreign:`` resource id so the
        reconciler sees them as obsolete instead of silently ignoring them."""
        labels = {str(k): str(v) for k, v in dict(group.get("labels") or {}).items()}
        rid = labels.pop("dynobs_resource_id", None)
        job = labels.pop("job", "unknown")
        path = labels.pop("__metrics_path__", "/metrics")
        return [
            cls(
                resource_id=rid or f"foreign:{addr}",
                job=job,
                address=str(addr),
                path=path,
                labels=labels,
            )
            for addr in (group.get("targets") or [])
        ]
