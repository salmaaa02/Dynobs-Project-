"""Discovery connectors (research aspect 1). Each turns a platform into ``Resource`` objects."""

from __future__ import annotations

import os
from collections.abc import Mapping

from .base import Connector
from .mock import MockConnector
from .proxmox import ProxmoxConnector

__all__ = ["Connector", "MockConnector", "ProxmoxConnector", "build_connector"]


def build_connector(cfg: Mapping) -> Connector:
    kind = cfg.get("type")
    if kind == "mock":
        return MockConnector(cfg["inventory"], name=cfg.get("name", "mock"))
    if kind == "proxmox":
        secret = cfg.get("token_secret")
        env = cfg.get("token_secret_env")
        if env:
            secret = os.environ.get(env)
            if not secret:
                raise ValueError(f"environment variable {env} (Proxmox token secret) is not set")
        if not secret:
            raise ValueError("proxmox connector needs token_secret_env (or token_secret)")
        return ProxmoxConnector(
            url=cfg["url"],
            token_id=cfg["token_id"],
            token_secret=secret,
            name=cfg.get("name", "proxmox"),
            verify_tls=cfg.get("verify_tls", True),
            ca_file=cfg.get("ca_file"),
            timeout=float(cfg.get("timeout_seconds", 10)),
            resolve_addresses=cfg.get("resolve_addresses", True),
        )
    raise ValueError(f"unknown connector type: {kind!r}")
