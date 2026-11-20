"""Turns the engine's JSONL event log into the latency numbers used in the evaluation.

* discovery latency   : resource created (sim_created_at) -> resource_discovered
* onboarding latency  : resource_discovered -> target_added
* end-to-end latency  : resource created -> first successful scrape (target_up)
* drift corrections   : count by kind (measure reconcile time by injecting drift at a known time)

Resolution is limited by the reconcile interval; it is a polling system by design.
"""

from __future__ import annotations

import json
from pathlib import Path


def percentile(values: list[float], p: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, max(0, round(p / 100 * (len(s) - 1))))]


def _stats(name: str, values: list[float]) -> str:
    if not values:
        return f"{name:<22} n=0"
    p50, p95 = percentile(values, 50), percentile(values, 95)
    return (
        f"{name:<22} n={len(values):<4} min={min(values):6.2f}s  p50={p50:6.2f}s  "
        f"p95={p95:6.2f}s  max={max(values):6.2f}s"
    )


def analyse(path: str | Path) -> dict[str, list[float]]:
    events = [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
    discovered: dict[str, float] = {}
    created: dict[str, float] = {}
    out: dict[str, list[float]] = {"discovery": [], "onboarding": [], "end_to_end": []}
    for e in events:
        rid, kind = e.get("resource_id"), e["event"]
        if kind == "resource_discovered" and not e.get("initial"):
            discovered[rid] = e["ts"]
            if e.get("created_at"):
                created[rid] = float(e["created_at"])
                out["discovery"].append(e["ts"] - created[rid])
        elif kind == "target_added" and rid in discovered:
            out["onboarding"].append(e["ts"] - discovered.pop(rid))
        elif kind == "target_up" and rid in created:
            out["end_to_end"].append(e["ts"] - created.pop(rid))
    return out


def render(path: str | Path) -> str:
    stats = analyse(path)
    events = [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
    drift: dict[str, int] = {}
    for e in events:
        if e["event"] == "drift_corrected":
            drift[e["kind"]] = drift.get(e["kind"], 0) + 1
    lines = [
        _stats("discovery latency", stats["discovery"]),
        _stats("onboarding latency", stats["onboarding"]),
        _stats("end-to-end latency", stats["end_to_end"]),
        "drift corrections     "
        + (", ".join(f"{k}={v}" for k, v in sorted(drift.items())) or "none"),
    ]
    return "\n".join(lines)
