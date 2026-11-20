# dynobs: dynamic observability for heterogeneous infrastructure

Research prototype for *"Towards Dynamic Observability for Heterogeneous Infrastructures:
Automated Resource Discovery, Onboarding, and Reconciliation"*.

dynobs keeps a Prometheus/Grafana stack in sync with the infrastructure automatically,
whether resources are created by hand, by Terraform, or by anything else. It runs a control
loop, like a Kubernetes controller, for observability configuration:

```
 connectors ──► common model ──► onboarding ──► desired targets ──► reconciler ──► Prometheus file_sd / http_sd
 (Proxmox,       Resource        (rules +        (what SHOULD be     (diff vs the     (+ Grafana, self-metrics,
  mock, ...)                      capability      monitored)          LIVE config,     JSONL event log)
 + Terraform state                probes)                             repair drift)
   (annotation only)
```

## Quick start (no Docker, no Proxmox)

```bash
pip install -e ".[dev]"        # no runtime dependencies, stdlib only
make test                      # 42 tests
make local-init
make local-plan                # dry run: what would change, and why resources are skipped
make local-once                # apply
make local-run                 # daemon on http://127.0.0.1:9876 (/metrics /targets /status /healthz)
```

In another terminal, change the "infrastructure" while the daemon runs:

```bash
python -m dynobs.cli sim --inventory .local/inventory.json add --name app-1 --address host9
python -m dynobs.cli sim --inventory .local/inventory.json stop --name web-1
echo '[]' > .local/targets/dynobs.json     # sabotage the live config: it is repaired next cycle
```

## Full stack (Docker)

```bash
make up            # dynobs + Prometheus + Grafana + 3 node-exporters
make demo-add      # "create a VM": a new target is UP in Prometheus within one interval
make demo-drift    # wipe the live config: dynobs restores it
make demo-report   # latency statistics from the event log
make down
```

Grafana: <http://localhost:3000> (admin/admin, demo only) · Prometheus: <http://localhost:9090/targets>

## Against a real Proxmox VE

Follow `lab/README.md` (runbook: permissions, VM template, first real run). The token needs
`VM.Audit` + `VM.Monitor`; PVEAuditor alone is not enough to read VM IPs.

```bash
export PVE_TOKEN_SECRET=...
dynobs once -c config/dynobs.proxmox.toml --dry-run
```

## Design principles

| Principle | Implementation |
|---|---|
| Fail static | Discovery error ⇒ last good configuration is kept; an API outage never looks like "all VMs deleted" |
| Removal guard | A cycle that would drop > `max_removal_ratio` of targets is blocked (`--force` to override) |
| Idempotent | A second cycle with unchanged infrastructure changes nothing |
| IaC is optional | Terraform state only annotates (`provisioner="terraform"/"manual"`) and reports drift; a missing state file is a warning |
| Explainable | Every resource that is *not* monitored has a reason: `state=stopped`, `no-address`, `probe-failed:9100`, `excluded-tag`, `no-matching-rule` |
| Measurable | Prometheus metrics for itself, per-phase timings, JSONL event log, `dynobs report` |
| Opt-out | Tag a VM `nomonitor` to exclude it |
| Atomic writes | temp file + rename: Prometheus never reads a half-written file |

## Layout

```
src/dynobs/model.py        Resource / Target (infrastructure-agnostic model)
src/dynobs/connectors/     base interface, mock, Proxmox VE
src/dynobs/iac.py          Terraform state reader + managed/manual/missing classification
src/dynobs/onboarding.py   rules, capability probes, skip reasons
src/dynobs/reconcile.py    diff() + atomic file_sd sink
src/dynobs/engine.py       the loop, fail-static, guard, drift classification, events
src/dynobs/observer.py     reads back what Prometheus actually scrapes (up/down)
src/dynobs/server.py       /metrics /targets(http_sd) /status /healthz
deploy/                    Prometheus + Grafana provisioning and dashboard
terraform/                 example IaC scenario for the experiments
docs/MEETING_BRIEF.md      problem, related work, evaluation plan, roadmap
```

## Metrics exported

`dynobs_targets_desired`, `dynobs_targets_actual`, `dynobs_targets_observed{health}`,
`dynobs_plan_items{kind}`, `dynobs_drift_events_total`, `dynobs_coverage_ratio`,
`dynobs_resources{state}`, `dynobs_resources_skipped{reason}`, `dynobs_iac_resources{status}`,
`dynobs_cycle_duration_seconds`, `dynobs_phase_duration_seconds{phase}`,
`dynobs_connector_api_calls_total{connector}`, `dynobs_apply_blocked`, and more.

## Known limitations (also research questions)

* Polling only; event-driven discovery is future work.
* A VM's address comes from the QEMU guest agent (or LXC interfaces). Without it, the VM is
  reported as `no-address` rather than guessed.
* Capability probing is a TCP connect with no hysteresis; a transient failure removes a target
  for one cycle.
* The Proxmox connector is covered by tests against recorded API shapes, not yet by a real cluster.
