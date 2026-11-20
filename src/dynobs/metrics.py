"""Tiny Prometheus text-format registry, so dynobs observes itself (operational overhead)."""

from __future__ import annotations

import threading
from collections.abc import Iterable

Labels = tuple[tuple[str, str], ...]


def _labels(d: dict[str, str]) -> Labels:
    return tuple(sorted((k, str(v)) for k, v in d.items()))


def _escape(v: str) -> str:
    return v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class Metrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._meta: dict[str, tuple[str, str]] = {}
        self._samples: dict[str, dict[Labels, float]] = {}

    def describe(self, name: str, mtype: str, help_text: str) -> None:
        self._meta[name] = (mtype, help_text)

    def set(self, name: str, value: float, **labels: str) -> None:
        with self._lock:
            self._samples.setdefault(name, {})[_labels(labels)] = float(value)

    def inc(self, name: str, value: float = 1.0, **labels: str) -> None:
        with self._lock:
            fam = self._samples.setdefault(name, {})
            key = _labels(labels)
            fam[key] = fam.get(key, 0.0) + value

    def replace(self, name: str, rows: Iterable[tuple[dict[str, str], float]]) -> None:
        """Replace a whole gauge family (so label values that disappeared stop being exported)."""
        with self._lock:
            self._samples[name] = {_labels(lbl): float(v) for lbl, v in rows}

    def render(self) -> str:
        lines: list[str] = []
        with self._lock:
            for name in sorted(self._samples):
                mtype, help_text = self._meta.get(name, ("gauge", name))
                lines.append(f"# HELP {name} {help_text}")
                lines.append(f"# TYPE {name} {mtype}")
                for labels, value in sorted(self._samples[name].items()):
                    if labels:
                        inner = ",".join(f'{k}="{_escape(v)}"' for k, v in labels)
                        lines.append(f"{name}{{{inner}}} {value!r}")
                    else:
                        lines.append(f"{name} {value!r}")
        return "\n".join(lines) + "\n"


def standard_metrics() -> Metrics:
    m = Metrics()
    d = m.describe
    d("dynobs_cycles_total", "counter", "Reconciliation cycles by result.")
    d("dynobs_cycle_duration_seconds", "gauge", "Duration of the last cycle.")
    d("dynobs_phase_duration_seconds", "gauge", "Duration of each phase in the last cycle.")
    d("dynobs_resources", "gauge", "Discovered resources by state.")
    d("dynobs_resources_skipped", "gauge", "Resources not onboarded, by reason.")
    d("dynobs_targets_desired", "gauge", "Targets that should be monitored.")
    d("dynobs_targets_actual", "gauge", "Targets found in the live configuration.")
    d("dynobs_targets_observed", "gauge", "Desired targets by health seen in Prometheus.")
    d("dynobs_plan_items", "gauge", "Differences found in the last cycle.")
    d("dynobs_changes_applied_total", "counter", "Target changes applied.")
    d("dynobs_drift_events_total", "counter", "Configuration drift events corrected.")
    d("dynobs_coverage_ratio", "gauge", "Running resources that have at least one target.")
    d("dynobs_iac_resources", "gauge", "Resources by Terraform relationship.")
    d("dynobs_apply_blocked", "gauge", "1 when the removal safety guard blocked an apply.")
    d("dynobs_connector_api_calls_total", "counter", "Calls made to each discovery source.")
    d("dynobs_last_cycle_timestamp_seconds", "gauge", "Unix time of the last cycle.")
    return m
