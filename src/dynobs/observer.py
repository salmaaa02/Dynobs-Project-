"""Reads back what Prometheus actually sees, to close the loop: a target in the file is not
the same thing as a target that is being scraped successfully."""

from __future__ import annotations

import json
import logging
import urllib.request
from collections.abc import Callable

from .model import TargetKey

log = logging.getLogger("dynobs.observer")


class PrometheusObserver:
    def __init__(
        self,
        base_url: str,
        timeout: float = 5.0,
        fetch: Callable[[str], dict] | None = None,
    ):
        self.url = f"{base_url.rstrip('/')}/api/v1/targets?state=active"
        self.timeout = timeout
        self._fetch = fetch or self._http

    def _http(self, url: str) -> dict:
        with urllib.request.urlopen(url, timeout=self.timeout) as resp:
            return json.load(resp)

    def health(self) -> dict[TargetKey, str] | None:
        """``{(resource_id, job): up|down|unknown}`` for dynobs-managed targets, or None if
        Prometheus cannot be reached (callers must treat that as 'unknown', not 'down')."""
        try:
            payload = self._fetch(self.url)
            out: dict[TargetKey, str] = {}
            for t in payload["data"]["activeTargets"]:
                labels = t.get("labels", {})
                rid = labels.get("dynobs_resource_id")
                if rid:
                    out[(rid, labels.get("job", ""))] = t.get("health", "unknown")
            return out
        except Exception as exc:
            log.warning("cannot read Prometheus targets: %s", exc)
            return None
