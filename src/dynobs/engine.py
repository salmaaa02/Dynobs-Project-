"""The reconciliation engine: discover -> (IaC annotate) -> onboard -> diff -> apply -> observe.

Design rules (the DevOps part of the design):
* Fail static. If discovery fails we keep the last good configuration; a flaky API must never
  look like 'every VM was deleted'.
* Removal guard. A cycle that would drop most targets at once is blocked unless forced.
* Idempotent. Running a cycle twice in a row changes nothing the second time.
* IaC optional. A missing or broken Terraform state only produces a warning.
* Everything measurable: per-phase timings, Prometheus metrics, and a JSONL event log used
  by the evaluation (`dynobs report`).
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import iac
from .connectors.base import Connector
from .metrics import Metrics, standard_metrics
from .model import Resource, Target, TargetKey
from .observer import PrometheusObserver
from .onboarding import Onboarder
from .reconcile import FileSdSink, diff

log = logging.getLogger("dynobs.engine")

GUARD_MIN_TARGETS = 4  # the removal guard only applies when there is enough to protect


@dataclass
class CycleResult:
    ts: float
    ok: bool = True
    error: str = ""
    dry_run: bool = False
    resources_total: int = 0
    resources_by_state: dict[str, int] = field(default_factory=dict)
    targets_desired: int = 0
    targets_actual: int = 0
    missing: int = 0
    obsolete: int = 0
    drifted: int = 0
    drift_events: int = 0
    applied: bool = False
    blocked: str = ""
    coverage: float = 1.0
    skipped: dict[str, int] = field(default_factory=dict)
    skipped_detail: dict[str, str] = field(default_factory=dict)
    plan_lines: list[str] = field(default_factory=list)
    iac: dict = field(default_factory=dict)
    observed: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


class EventLog:
    """Append-only JSONL log of what the engine saw and did, with timestamps."""

    def __init__(self, path: str | None, clock: Callable[[], float] = time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self._lock = threading.Lock()

    def emit(self, event: str, **fields: object) -> None:
        if not self.path:
            return
        line = json.dumps({"ts": self.clock(), "event": event, **fields}, sort_keys=True)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a") as fh:
                fh.write(line + "\n")


class Engine:
    def __init__(
        self,
        connectors: Iterable[Connector],
        sink: FileSdSink,
        onboarder: Onboarder,
        *,
        iac_state_path: str | None = None,
        observer: PrometheusObserver | None = None,
        events: EventLog | None = None,
        max_removal_ratio: float = 0.5,
        metrics: Metrics | None = None,
        clock: Callable[[], float] = time.time,
        workers: int = 8,
    ):
        self.connectors = list(connectors)
        self.sink = sink
        self.onboarder = onboarder
        self.iac_state_path = iac_state_path
        self.observer = observer
        self.events = events or EventLog(None)
        self.max_removal_ratio = max_removal_ratio
        self.metrics = metrics or standard_metrics()
        self.clock = clock
        self.workers = workers
        self.last_result: CycleResult | None = None
        self._known_ids: set[str] | None = None
        self._last_desired: dict[TargetKey, Target] | None = None
        self._up: set[TargetKey] = set()
        self._sd: list[dict] = []
        self._lock = threading.Lock()

    # -- public ------------------------------------------------------------------------
    def snapshot_sd(self) -> list[dict]:
        """Current desired targets in http_sd format (served at /targets)."""
        with self._lock:
            return list(self._sd)

    def cycle(self, *, dry_run: bool = False, force: bool = False) -> CycleResult:
        start = time.perf_counter()
        res = CycleResult(ts=self.clock(), dry_run=dry_run)

        with self._timed(res, "discovery"):
            try:
                resources = self._discover()
            except Exception as exc:
                log.error("discovery failed, keeping last known configuration: %s", exc)
                res.ok, res.error = False, f"discovery failed: {exc}"
                return self._finish(res, start)

        with self._timed(res, "iac"):
            resources = self._apply_iac(resources, res)

        with self._timed(res, "onboarding"):
            with ThreadPoolExecutor(max_workers=self.workers) as pool:
                outcomes = list(pool.map(self.onboarder.onboard, resources))
        desired: dict[TargetKey, Target] = {}
        for o in outcomes:
            for t in o.targets:
                desired[t.key] = t
            if o.skipped:
                res.skipped_detail[o.resource.id] = o.skipped
                reason = o.skipped.split(":")[0].split("=")[0]
                res.skipped[reason] = res.skipped.get(reason, 0) + 1
        resources = [o.resource for o in outcomes]

        res.resources_total = len(resources)
        for r in resources:
            res.resources_by_state[r.state] = res.resources_by_state.get(r.state, 0) + 1
        running = [r for r in resources if r.running]
        covered = {t.resource_id for t in desired.values()}
        res.coverage = sum(r.id in covered for r in running) / len(running) if running else 1.0
        res.targets_desired = len(desired)

        with self._timed(res, "reconcile"):
            actual = self.sink.current()
            if getattr(self.sink, "read_error", ""):
                res.warnings.append(self.sink.read_error)
            plan = diff(desired, actual)
        res.targets_actual = len(actual)
        res.missing, res.obsolete, res.drifted = (
            len(plan.missing),
            len(plan.obsolete),
            len(plan.drifted),
        )
        res.plan_lines = plan.lines()
        drift = self._classify_drift(plan, desired)
        res.drift_events = len(drift)

        if (
            plan.obsolete
            and not force
            and len(actual) >= GUARD_MIN_TARGETS
            and len(plan.obsolete) / len(actual) > self.max_removal_ratio
        ):
            res.blocked = (
                f"refusing to remove {len(plan.obsolete)} of {len(actual)} targets in one cycle "
                f"(max_removal_ratio={self.max_removal_ratio}); re-run with --force if intended"
            )
            log.error(res.blocked)

        if not dry_run:
            self._emit_resource_events(resources)
            if not res.blocked:
                if not plan.empty:
                    with self._timed(res, "apply"):
                        self.sink.apply(desired.values())
                    res.applied = True
                    self._emit_plan_events(plan, drift)
                self._last_desired = dict(desired)
                with self._lock:
                    self._sd = [t.to_sd() for t in sorted(desired.values(), key=lambda t: t.key)]
            self._observe(res, desired)
        return self._finish(res, start)

    # -- phases ------------------------------------------------------------------------
    def _discover(self) -> list[Resource]:
        found: dict[str, Resource] = {}
        for conn in self.connectors:
            try:
                for r in conn.list_resources():
                    found[r.id] = r
            except Exception as exc:
                raise RuntimeError(f"connector '{conn.name}': {exc}") from exc
        return list(found.values())

    def _apply_iac(self, resources: list[Resource], res: CycleResult) -> list[Resource]:
        if not self.iac_state_path:
            return resources
        try:
            declared = iac.load_state(self.iac_state_path)
        except Exception as exc:  # IaC is complementary: never fatal
            res.warnings.append(f"terraform state unavailable ({exc}); continuing without it")
            return resources
        annotated, report = iac.annotate(resources, declared)
        res.iac = report.summary()
        return annotated

    def _classify_drift(self, plan, desired) -> list[tuple[str, Target]]:
        """Differences NOT explained by an inventory change = configuration drift: something
        changed the live config behind our back (hand edit, crash, stale file)."""
        last = self._last_desired
        if last is None:
            return []
        out: list[tuple[str, Target]] = []
        out += [("missing", t) for t in plan.missing if last.get(t.key) == t]
        out += [("obsolete", t) for t in plan.obsolete if t.key not in last]
        out += [("drifted", d) for _, d in plan.drifted if last.get(d.key) == d]
        return out

    def _observe(self, res: CycleResult, desired: dict[TargetKey, Target]) -> None:
        if not self.observer:
            return
        health = self.observer.health()
        if health is None:
            res.observed = {"error": "prometheus unreachable"}
            return
        counts = {"up": 0, "down": 0, "unknown": 0}
        now_up: set[TargetKey] = set()
        for key in desired:
            h = health.get(key, "unknown")
            counts[h if h in counts else "unknown"] += 1
            if h == "up":
                now_up.add(key)
        for key in sorted(now_up - self._up):
            self.events.emit("target_up", resource_id=key[0], job=key[1])
        self._up = now_up
        res.observed = counts

    # -- events & metrics --------------------------------------------------------------
    def _emit_resource_events(self, resources: list[Resource]) -> None:
        ids = {r.id for r in resources}
        initial = self._known_ids is None
        previous = self._known_ids or set()
        for r in resources:
            if r.id not in previous:
                self.events.emit(
                    "resource_discovered",
                    resource_id=r.id,
                    name=r.name,
                    kind=r.kind,
                    state=r.state,
                    initial=initial,
                    created_at=r.labels.get("sim_created_at"),
                )
        for rid in sorted(previous - ids):
            self.events.emit("resource_removed", resource_id=rid)
        self._known_ids = ids

    def _emit_plan_events(self, plan, drift) -> None:
        for t in plan.missing:
            self.events.emit(
                "target_added", resource_id=t.resource_id, job=t.job, address=t.address
            )
        for t in plan.obsolete:
            self.events.emit("target_removed", resource_id=t.resource_id, job=t.job)
        for _, d in plan.drifted:
            self.events.emit("target_updated", resource_id=d.resource_id, job=d.job)
        for kind, t in drift:
            self.events.emit("drift_corrected", kind=kind, resource_id=t.resource_id, job=t.job)

    @contextmanager
    def _timed(self, res: CycleResult, phase: str):
        t0 = time.perf_counter()
        try:
            yield
        finally:
            res.timings[phase] = time.perf_counter() - t0

    def _finish(self, res: CycleResult, start: float) -> CycleResult:
        res.timings["total"] = time.perf_counter() - start
        self.last_result = res
        self._publish(res)
        return res

    def _publish(self, res: CycleResult) -> None:
        m = self.metrics
        m.inc("dynobs_cycles_total", result="ok" if res.ok else "error")
        m.set("dynobs_cycle_duration_seconds", res.timings.get("total", 0.0))
        m.replace(
            "dynobs_phase_duration_seconds", [({"phase": k}, v) for k, v in res.timings.items()]
        )
        m.set("dynobs_last_cycle_timestamp_seconds", res.ts)
        m.replace(
            "dynobs_connector_api_calls_total",
            [({"connector": c.name}, c.api_calls) for c in self.connectors],
        )
        if not res.ok:
            return  # keep the previous gauges: fail static also applies to our own numbers
        m.replace(
            "dynobs_resources", [({"state": s}, n) for s, n in res.resources_by_state.items()]
        )
        m.replace("dynobs_resources_skipped", [({"reason": r}, n) for r, n in res.skipped.items()])
        m.set("dynobs_targets_desired", res.targets_desired)
        m.set("dynobs_targets_actual", res.targets_actual)
        m.replace(
            "dynobs_plan_items",
            [
                ({"kind": "missing"}, res.missing),
                ({"kind": "obsolete"}, res.obsolete),
                ({"kind": "drifted"}, res.drifted),
            ],
        )
        m.set("dynobs_coverage_ratio", res.coverage)
        m.set("dynobs_apply_blocked", 1 if res.blocked else 0)
        if res.applied:
            m.inc("dynobs_changes_applied_total", res.missing, kind="added")
            m.inc("dynobs_changes_applied_total", res.obsolete, kind="removed")
            m.inc("dynobs_changes_applied_total", res.drifted, kind="updated")
        if res.drift_events:
            m.inc("dynobs_drift_events_total", res.drift_events)
        if res.iac:
            m.replace(
                "dynobs_iac_resources",
                [({"status": s}, res.iac[s]) for s in ("managed", "unmanaged", "missing")],
            )
        if res.observed and "error" not in res.observed:
            m.replace(
                "dynobs_targets_observed", [({"health": h}, n) for h, n in res.observed.items()]
            )
