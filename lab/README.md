# Lab runbook: from zero to a first real run

Goal of this step: dynobs running against the **real** Proxmox, discovering real VMs.
Status of everything in this folder: **written from the documentation, not yet run on a real
cluster.** Expect small fixes; each script is short and commented.

## 0. Ask for access
Send `ADMIN_REQUEST.md` (English and French versions inside). Key needs: a resource pool,
two scoped API tokens, quota for ~15 small guests + 1 monitoring VM, and network paths
monitoring VM -> API:8006 and monitoring VM -> guests:9100.

## 1. Permissions (administrator, once)
```bash
STORAGE=local-lvm NODES="pve1" ./proxmox-setup.sh      # on a Proxmox node, as root
```
Creates pool `dynobs-lab`, role `DynobsMonitor` (VM.Audit + VM.Monitor + audit rights),
user `dynobs@pve` (read-only, scoped to the pool) and `terraform@pve` (manages the pool).
Copy the two token secrets when printed: they are shown only once. Never commit them.

Why **not** just PVEAuditor: reading a VM's IP through the guest agent needs `VM.Monitor`.
Without it every VM shows as `no-address`, which looks like a missing agent but is a
permission problem (dynobs now logs a warning for that).

## 2. Golden VM template
```bash
# on any Linux machine with libguestfs-tools (apt install libguestfs-tools)
./customize-image.sh                     # -> debian-exporter.qcow2 (guest agent + node exporter)
scp debian-exporter.qcow2 root@pve1:/var/tmp/
# on the Proxmox node
STORAGE=local-lvm ./build-template.sh /var/tmp/debian-exporter.qcow2   # -> template 9000
```
Test it by hand: `qm clone 9000 201 --name manual-1 --pool dynobs-lab && qm start 201`,
wait a minute, then in the VM console check `ss -ltn | grep 9100` and that
`qm agent 201 network-get-interfaces` returns addresses.

## 3. Monitoring VM
A Debian VM in the pool (2 vCPU, 4 GB). Install Docker, clone this repository, then:
```bash
cp config/dynobs.proxmox.example.toml config/dynobs.proxmox.toml   # edit url, ca_file
export PVE_TOKEN_SECRET='...'
```

## 4. First real run (read-only, safe)
```bash
pip install -e .
dynobs once -c config/dynobs.proxmox.toml --dry-run
```
Expected: your lab VMs listed, `+ proxmox:qemu/201 [node] -> <ip>:9100` in the plan.

| Symptom | Likely cause | Check |
|---|---|---|
| HTTP 401 | token id/secret wrong; format must be `user@realm!tokenid` | `token_id` in the config |
| TLS error | self-signed certificate | set `ca_file`, or `verify_tls = false` for the lab only |
| Every VM `no-address` + warning "permission denied" | role lacks `VM.Monitor` | `pveum user permissions dynobs@pve` |
| Every VM `no-address`, no warning | agent not enabled or not installed | `qm config <id>` has `agent: 1`; template built with the script |
| `probe-failed:9100` | exporter missing, or firewall between monitoring VM and guest | `curl http://<ip>:9100/metrics` from the monitoring VM |
| No resources at all | pool ACL not applied, or VMs not in the pool | `pveum acl list` |

## 5. Close the loop
```bash
docker compose up -d --build          # use the Proxmox config instead of the demo one
```
Then create one VM by hand (`qm clone ...`) and one with Terraform
(`terraform/`), and watch both appear at `http://<monitoring-vm>:9090/targets`, labelled
`provisioner="manual"` and `provisioner="terraform"`. That is the first real result.

## Record while you work
Timestamps, errors and fixes. They become the "Experimental setup" and "Threats to validity"
sections of the report.
