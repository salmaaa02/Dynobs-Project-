"""Infrastructure-as-Code awareness (research aspect 5).

Terraform state is a *complementary* signal, never a dependency: discovery says what exists,
state says what was declared. Comparing the two classifies each resource as terraform-managed
or manual, and surfaces IaC drift (declared but absent, or present but undeclared). If the
state file is missing or broken, observability keeps working without it.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .model import KIND_CONTAINER, KIND_VM, Resource

# Terraform resource type -> kind, for the two common Proxmox providers
# (bpg/proxmox and Telmate/proxmox).
SUPPORTED_TYPES = {
    "proxmox_virtual_environment_vm": KIND_VM,
    "proxmox_virtual_environment_container": KIND_CONTAINER,
    "proxmox_vm_qemu": KIND_VM,
    "proxmox_lxc": KIND_CONTAINER,
}


@dataclass(frozen=True)
class IacResource:
    address: str  # Terraform address, e.g. proxmox_virtual_environment_vm.web[0]
    kind: str
    name: str
    vmid: str
    node: str


@dataclass
class IacReport:
    managed: list[str] = field(default_factory=list)  # discovered resource ids in state
    unmanaged: list[str] = field(default_factory=list)  # discovered, not in state (manual)
    missing: list[IacResource] = field(default_factory=list)  # in state, not discovered

    def summary(self) -> dict:
        return {
            "managed": len(self.managed),
            "unmanaged": len(self.unmanaged),
            "missing": len(self.missing),
            "unmanaged_ids": self.unmanaged[:20],
            "missing_addresses": [m.address for m in self.missing[:20]],
        }


def _dig(obj: Any, *path: Any) -> Any:
    for key in path:
        try:
            obj = obj[key]
        except (KeyError, IndexError, TypeError):
            return None
    return obj


def _fmt_index(index: Any) -> str:
    if index is None:
        return ""
    return f"[{index}]" if isinstance(index, int) else f'["{index}"]'


def _from_attrs(address: str, rtype: str, attrs: dict) -> IacResource | None:
    vmid = attrs.get("vm_id") or attrs.get("vmid")
    name = (
        attrs.get("name")
        or attrs.get("hostname")
        or _dig(attrs, "initialization", 0, "hostname")
        or ""
    )
    if vmid is None and not name:
        return None
    return IacResource(
        address=address,
        kind=SUPPORTED_TYPES[rtype],
        name=str(name),
        vmid=str(vmid) if vmid is not None else "",
        node=str(attrs.get("node_name") or attrs.get("target_node") or ""),
    )


def _walk_state_v4(data: dict) -> Iterator[IacResource]:
    for res in data.get("resources", []):
        if res.get("mode") != "managed" or res.get("type") not in SUPPORTED_TYPES:
            continue
        prefix = f"{res['module']}." if res.get("module") else ""
        for inst in res.get("instances", []):
            addr = f"{prefix}{res['type']}.{res['name']}{_fmt_index(inst.get('index_key'))}"
            item = _from_attrs(addr, res["type"], inst.get("attributes") or {})
            if item:
                yield item


def _walk_show_json(module: dict) -> Iterator[IacResource]:
    """Output of ``terraform show -json`` (values.root_module)."""
    for res in module.get("resources", []):
        if res.get("mode") != "managed" or res.get("type") not in SUPPORTED_TYPES:
            continue
        item = _from_attrs(res["address"], res["type"], res.get("values") or {})
        if item:
            yield item
    for child in module.get("child_modules", []):
        yield from _walk_show_json(child)


def load_state(path: str | Path) -> list[IacResource]:
    """Parse a ``terraform.tfstate`` (v4) or ``terraform show -json`` file."""
    data = json.loads(Path(path).read_text())
    if "resources" in data:
        return list(_walk_state_v4(data))
    root = _dig(data, "values", "root_module")
    return list(_walk_show_json(root)) if root else []


def annotate(
    resources: list[Resource], declared: list[IacResource]
) -> tuple[list[Resource], IacReport]:
    """Tag each guest as terraform/manual and compute the IaC drift report."""
    by_vmid = {d.vmid: d for d in declared if d.vmid}
    by_name = {d.name: d for d in declared if d.name and not d.vmid}
    seen: set[str] = set()
    report = IacReport()
    out: list[Resource] = []
    for r in resources:
        if r.kind not in (KIND_VM, KIND_CONTAINER):
            out.append(r)  # hypervisor hosts are not provisioned by guest-level IaC
            continue
        match = by_vmid.get(r.native_id) or by_name.get(r.name)
        if match:
            seen.add(match.address)
            report.managed.append(r.id)
            out.append(replace(r, provisioner="terraform"))
        else:
            report.unmanaged.append(r.id)
            out.append(replace(r, provisioner="manual"))
    report.missing = [d for d in declared if d.address not in seen]
    return out, report
