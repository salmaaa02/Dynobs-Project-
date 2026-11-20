# Meeting brief: Dynamic Observability for Heterogeneous Infrastructures

*Status as of 5 Nov 2026: design + working prototype skeleton, tested on simulated
infrastructure. Not yet validated against a real Proxmox cluster. No evaluation results yet.*

## 1. The idea in 30 seconds

Infrastructure changes constantly (manual VMs, Terraform, containers, cloud). Monitoring
configuration does not follow: new machines go unmonitored, deleted ones leave dead targets,
changed ones leave stale labels. Prometheus can *consume* a dynamic target list (`file_sd`,
`http_sd`), but **something has to produce and maintain that list**. This project builds that
something as a **control loop**: discover → normalise → onboard → reconcile, continuously,
independent of how resources were provisioned.

## 2. Related work and the gap

| Approach | What it gives | What it does not |
|---|---|---|
| Static `prometheus.yml` | Simple, predictable | Manual edits; stale; no coverage guarantee |
| `file_sd` / `http_sd` (Prometheus docs) | The *integration mechanism* | Does not produce targets, no policy |
| Built-in cloud/orchestrator SD (EC2, Kubernetes, Consul, ...) | Native discovery for those platforms | **No built-in Proxmox SD**: checked in the official configuration reference |
| `prometheus-pve-sd` (community, MIT) | Proxmox API → `file_sd` JSON; exposes `__meta_pve_*` labels (IP via guest agent/cloud-init, tags, status); decisions left to Prometheus relabeling | The pages I read do not describe exporter probing, comparison against the live config, IaC awareness, or other platforms. *Verify in the source before claiming it lacks them.* |
| `prometheus-pve-exporter` (ref. 4) | Metrics **about** Proxmox | Not about which targets get monitored |
| Terraform drift management (ref. 5) | Detects state vs. real infrastructure | Says nothing about observability |
| Kubernetes controllers (ref. 6) | The reconciliation pattern | Specific to Kubernetes |
| Aceto et al., *Cloud Monitoring: A Survey* (ref. 1) | Taxonomy and open issues in cloud monitoring | Pre-dates this tooling landscape |

**Gap this project targets:** a *platform-agnostic* loop that also **decides how to monitor** each
resource (capability detection), **verifies** the live configuration against reality
(reconciliation / drift), and **uses IaC state as a complementary signal**, with a quantitative
evaluation against the baselines above.

## 3. Research questions → where they live in the prototype

| # | Aspect (from the project description) | Question | Code |
|---|---|---|---|
| 1 | Dynamic discovery | How fast and accurately are create/modify/delete detected by polling? | `connectors/` |
| 2 | Common model | What minimal model covers heterogeneous resources? | `model.py` |
| 3 | Onboarding | How are monitoring capabilities detected and targets chosen? | `onboarding.py` |
| 4 | Reconciliation | How to detect missing / obsolete / drifted targets safely? | `reconcile.py`, `engine.py` |
| 5 | IaC awareness | What does Terraform state add without becoming a dependency? | `iac.py` |
| 6 | Evaluation | Accuracy, latency, coverage, convergence, overhead vs. baselines | `report.py`, metrics, event log |

## 4. Architecture

```
Proxmox API ─┐                                                    ┌─► Prometheus (file_sd or http_sd)
mock / future ┼─► Connectors ─► Resource model ─► Onboarding ─► desired ─► Reconciler ─┤
 connectors   ┘  (poll)         (agnostic)        rules+probes   targets   diff vs LIVE └─► Grafana (via Prometheus)
Terraform state ──► annotate (terraform | manual) + IaC drift report        ▲
                                                                  Prometheus API (up/down) ─┘ feedback
```

**Key design decisions** (each is defensible in a discussion):
1. **Fail static**: a failed discovery never deletes targets.
2. **Removal guard**: mass deletion in one cycle needs an explicit override.
3. **Drift = difference not explained by an inventory change.** Implemented by comparing the diff
   with what dynobs itself last applied (hand edit, crash, stale file ⇒ drift).
4. **Every skipped resource has a reason**, so coverage gaps are visible, not silent.
5. **IaC is optional**: works for purely manual infrastructure.
6. **Zero runtime dependencies** (Python stdlib), non-root container, read-only filesystem.

## 5. What exists today (honest status)

| Component | Status |
|---|---|
| Core loop, model, onboarding, reconciler, drift detection, guard, fail-static | Implemented; **42 automated tests pass** |
| Mock connector + simulator (`dynobs sim`) | Implemented; used for all tests/demos |
| Terraform state reader (state v4 and `show -json`, bpg + Telmate providers) | Implemented; tested on synthetic state files |
| Proxmox connector | Implemented from the API docs; tested against **recorded response shapes**, **not yet a real cluster** |
| Prometheus feedback (up/down, first-scrape event) | Implemented; unit-tested with a stub |
| Docker Compose stack, Grafana dashboard, CI workflow, Terraform example | Written and syntax-checked; **not executed end to end** in the authoring environment: run `make up` once before the meeting |
| Evaluation | **Not started**: protocol defined below |

## 6. Live demo (5 minutes)

```bash
make local-init && make local-plan      # shows plan + WHY resources are skipped
make local-once                         # apply: file_sd JSON written
make local-run                          # daemon
# second terminal
python -m dynobs.cli sim --inventory .local/inventory.json add --name app-1 --address h9
echo '[]' > .local/targets/dynobs.json  # sabotage; repaired next cycle (drift counted)
curl -s localhost:9876/metrics | grep dynobs_
```
Docker version with Grafana: `make up`, then `make demo-add`, `make demo-drift`.

## 7. Evaluation plan

**Baselines:** (B0) static `prometheus.yml` maintained by hand; (B1) generic discovery,
i.e. `prometheus-pve-sd` + relabeling (or a minimal script → `file_sd`); (P) dynobs.

| Metric | Definition | Measured by |
|---|---|---|
| Discovery accuracy | Precision/recall of the discovered set vs. ground truth (known from what the experiment creates) | Compare inventory to the scripted ground truth |
| Onboarding latency | Resource created → target in file → first successful scrape | `dynobs report` (event log + Prometheus feedback) |
| Monitoring coverage | Running resources with an UP target / running resources | `dynobs_coverage_ratio`, Prometheus `up` |
| Reconciliation time | Injected inconsistency → corrected | Inject at known time; `drift_corrected` events |
| Configuration consistency | Missing + obsolete + drifted targets over time | `dynobs_plan_items`, Grafana panel |
| Operational overhead | CPU/RAM of dynobs, API calls per minute | container stats, `dynobs_connector_api_calls_total` |

**Scenarios:** manual create/delete; Terraform apply/destroy; mixed (manual + IaC); bulk (10, 50, 200
resources; `dynobs sim add --count N`); IP change; stop/start; exporter missing; API outage;
tampered configuration. Repeat each ≥ 10×; report median and p95; vary the polling interval
(5, 15, 60 s) to expose the latency/overhead trade-off.

**Threats to validity:** latency is bounded by the polling interval; simulated scenarios may hide
Proxmox quirks (guest agent delays); single platform; probe-based detection can flap.

## 8. Roadmap

| Weeks | Output |
|---|---|
| 1-2 | Literature + related work (read `prometheus-pve-sd` source; Consul, K8s operators, Terraform drift) |
| 3 | Validate Proxmox connector on the real/nested cluster; fix API quirks |
| 4-6 | Baselines B0/B1 running; Terraform scenarios; event-driven vs. polling discussion |
| 7-9 | Probe hysteresis, second connector (e.g. libvirt or a cloud API) to test the abstraction |
| 10-12 | Experiments, statistics, plots |
| 13+ | Writing |

## 9. Questions for the professor

1. Is there a Proxmox cluster I can use, or should I build a nested lab?
2. Should the contribution lean towards the **framework design** or the **quantitative evaluation**?
3. Is `prometheus-pve-sd` an acceptable B1 baseline? Which other existing mechanisms should I include?
4. Is a second connector required to support the "generic" claim, or is a clean interface enough?
5. Any preferred reporting format (thesis chapters, paper, both)?
