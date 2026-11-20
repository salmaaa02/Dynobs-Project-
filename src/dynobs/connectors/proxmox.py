"""Proxmox VE connector (primary experimental platform).

Uses the REST API with an API token (``Authorization: PVEAPIToken=USER@REALM!ID=SECRET``).
Needs a read-only token. PVEAuditor alone is NOT enough: reading a VM's IP through the guest
agent also needs ``VM.Monitor`` (the community pve-sd tool lists VM.Audit + VM.Monitor as its
minimum; recent Proxmox releases may rename that privilege, check the API viewer for the
endpoint). ``lab/proxmox-setup.sh`` creates a suitable role scoped to one resource pool.
A 401/403 on those optional calls is logged as a warning (once), never silently ignored.

* ``GET /cluster/resources``                    all guests + nodes in ONE call
* ``GET /nodes/{n}/qemu/{id}/agent/network-get-interfaces``   VM IP via the QEMU guest agent
* ``GET /nodes/{n}/lxc/{id}/interfaces``        container IP
* ``GET /nodes/{n}/{qemu|lxc}/{id}/config``     ``ostype``
* ``GET /cluster/status``                       node IPs

Per-guest calls are the main cost of polling; ``api_calls`` is exported as a metric so the
overhead can be measured (research aspect 6).
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import ssl
import urllib.request
from collections.abc import Callable
from typing import Any

from ..model import KIND_CONTAINER, KIND_HOST, KIND_VM, Resource
from .base import Connector

log = logging.getLogger("dynobs.proxmox")


def map_os(guest_type: str, ostype: str | None) -> str:
    if guest_type == "lxc":
        return "linux"
    if not ostype:
        return "unknown"
    if ostype.startswith("w"):  # win7, win10, w2k8, wvista...
        return "windows"
    if ostype in ("l24", "l26"):
        return "linux"
    return "unknown"


def first_ipv4(candidates: list[str]) -> str | None:
    for raw in candidates:
        try:
            ip = ipaddress.ip_address(raw.split("/")[0])
        except ValueError:
            continue
        if ip.version == 4 and not (ip.is_loopback or ip.is_link_local):
            return str(ip)
    return None


def split_tags(raw: str | None) -> tuple[str, ...]:
    return tuple(t.strip().lower() for t in re.split(r"[;,]", raw or "") if t.strip())


class ProxmoxConnector(Connector):
    def __init__(
        self,
        url: str,
        token_id: str,
        token_secret: str,
        name: str = "proxmox",
        verify_tls: bool = True,
        ca_file: str | None = None,
        timeout: float = 10.0,
        resolve_addresses: bool = True,
        http_get: Callable[[str], Any] | None = None,
    ):
        self.url = url.rstrip("/")
        self.token_id = token_id
        self.token_secret = token_secret
        self.name = name
        self.timeout = timeout
        self.resolve_addresses = resolve_addresses
        self.api_calls = 0
        self._http_get = http_get or self._urllib_get
        self._os_cache: dict[str, str] = {}
        self._warned: set[str] = set()
        self._ctx = ssl.create_default_context(cafile=ca_file)
        if not verify_tls:  # lab clusters with self-signed certificates
            self._ctx.check_hostname = False
            self._ctx.verify_mode = ssl.CERT_NONE

    # -- transport ---------------------------------------------------------------------
    def _urllib_get(self, path: str) -> Any:
        req = urllib.request.Request(
            f"{self.url}/api2/json{path}",
            headers={"Authorization": f"PVEAPIToken={self.token_id}={self.token_secret}"},
        )
        with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx) as resp:
            return json.load(resp)["data"]

    def _get(self, path: str) -> Any:
        self.api_calls += 1
        return self._http_get(path)

    def _try_get(self, path: str) -> Any | None:
        try:
            return self._get(path)
        except Exception as exc:  # guest agent not running, ... => unknown
            if getattr(exc, "code", None) in (401, 403):
                self._warn_permission(path, exc)
            else:  # e.g. 500 "guest agent is not running": expected, not an error
                log.debug("optional call %s failed: %s", path, exc)
            return None

    def _warn_permission(self, path: str, exc: Exception) -> None:
        """A permission problem looks exactly like 'no guest agent' (address unknown), so it
        must be reported explicitly, once per kind of call."""
        kind = re.sub(r"/nodes/[^/]+/(qemu|lxc)/\d+", r"/nodes/*/\1/*", path)
        if kind not in self._warned:
            self._warned.add(kind)
            log.warning(
                "permission denied (%s) on %s: the token needs VM.Audit and VM.Monitor "
                "(guest agent calls); affected VMs will show as 'no-address'",
                getattr(exc, "code", "?"),
                kind,
            )

    # -- discovery ---------------------------------------------------------------------
    def list_resources(self) -> list[Resource]:
        items = self._get("/cluster/resources")  # failure propagates: engine keeps last state
        node_ips = self._node_ips()
        out: list[Resource] = []
        for item in items:
            kind = item.get("type")
            if kind in ("qemu", "lxc"):
                if item.get("template"):
                    continue
                out.append(self._guest(item))
            elif kind == "node":
                node = item["node"]
                out.append(
                    Resource(
                        id=f"{self.name}:node/{node}",
                        source=self.name,
                        kind=KIND_HOST,
                        name=node,
                        state="running" if item.get("status") == "online" else "stopped",
                        native_id=node,
                        address=node_ips.get(node, node),  # fall back to DNS name
                        os="linux",
                        node=node,
                    )
                )
        return out

    def _node_ips(self) -> dict[str, str]:
        data = self._try_get("/cluster/status") or []
        return {n["name"]: n["ip"] for n in data if n.get("type") == "node" and n.get("ip")}

    def _guest(self, item: dict) -> Resource:
        gtype, vmid, node = item["type"], str(item["vmid"]), item["node"]
        running = item.get("status") == "running"
        rid = f"{self.name}:{gtype}/{vmid}"
        address, caps, os_name = None, set(), "unknown"
        if running and self.resolve_addresses:
            base = f"/nodes/{node}/{gtype}/{vmid}"
            os_name = self._os_cache.get(rid) or self._lookup_os(rid, base, gtype)
            if gtype == "qemu":
                data = self._try_get(f"{base}/agent/network-get-interfaces")
                if data is not None:
                    caps.add("guest_agent")
                    ifaces = data.get("result", []) if isinstance(data, dict) else data
                    address = first_ipv4(
                        [a["ip-address"] for i in ifaces for a in i.get("ip-addresses", [])]
                    )
            else:
                ifaces = self._try_get(f"{base}/interfaces") or []
                address = first_ipv4(
                    [i["inet"] for i in ifaces if i.get("inet") and i["name"] != "lo"]
                )
        return Resource(
            id=rid,
            source=self.name,
            kind=KIND_VM if gtype == "qemu" else KIND_CONTAINER,
            name=item.get("name", f"{gtype}-{vmid}"),
            state=item.get("status", "unknown"),
            native_id=vmid,
            address=address,
            os=os_name,
            node=node,
            tags=split_tags(item.get("tags")),
            capabilities=frozenset(caps),
        )

    def _lookup_os(self, rid: str, base: str, gtype: str) -> str:
        cfg = self._try_get(f"{base}/config") or {}
        os_name = map_os(gtype, cfg.get("ostype"))
        if os_name != "unknown":
            self._os_cache[rid] = os_name
        return os_name
