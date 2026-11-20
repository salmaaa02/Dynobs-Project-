"""File-backed fake infrastructure. Lets you demo and test everything without Proxmox:
edit the JSON file (or use ``dynobs sim``) to create, stop, move and delete "VMs"."""

from __future__ import annotations

import json
from pathlib import Path

from ..model import Resource
from .base import Connector


class MockConnector(Connector):
    def __init__(self, inventory: str, name: str = "mock"):
        self.path = Path(inventory)
        self.name = name

    def list_resources(self) -> list[Resource]:
        self.api_calls += 1
        data = json.loads(self.path.read_text())
        out = []
        for item in data.get("resources", []):
            vmid = str(item.get("vmid", item["name"]))
            kind = item.get("kind", "vm")
            out.append(
                Resource(
                    id=f"{self.name}:{kind}/{vmid}",
                    source=self.name,
                    kind=kind,
                    name=item["name"],
                    state=item.get("state", "running"),
                    native_id=vmid,
                    address=item.get("address"),
                    os=item.get("os", "unknown"),
                    node=item.get("node", ""),
                    tags=tuple(item.get("tags", ())),
                    labels={k: str(v) for k, v in item.get("labels", {}).items()},
                )
            )
        return out
