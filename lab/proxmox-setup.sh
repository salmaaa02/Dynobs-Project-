#!/usr/bin/env bash
# Creates what the project needs on Proxmox: a resource pool, a read-only identity for dynobs,
# and a write identity for Terraform, both limited to that pool.
#
# Run as root on ONE Proxmox node (cluster configuration is shared), typically by the person
# who administers the cluster. Review it first. UNTESTED: written from the Proxmox docs, not
# yet run against a real cluster. Re-running is safe (existing objects are kept).
#
#   STORAGE=local-lvm NODES="pve1" ./proxmox-setup.sh
#
# Why a pool: on a shared university cluster, dynobs must only see (and monitor) YOUR guests,
# not everybody's. Putting the lab VMs and the template in one pool and granting permissions
# on that pool only gives least privilege and avoids looking at other people's machines.
set -euo pipefail

REALM="${REALM:-pve}"
POOL="${POOL:-dynobs-lab}"
STORAGE="${STORAGE:?set STORAGE to the storage that will hold the lab disks, e.g. local-lvm}"
NODES="${NODES:-}"   # optional, space separated: also expose node-level (host) resources

MON_USER="dynobs@${REALM}"
MON_TOKEN="monitor"
MON_ROLE="DynobsMonitor"
TF_USER="terraform@${REALM}"
TF_TOKEN="tf"

command -v pveum >/dev/null || { echo "run this on a Proxmox node (pveum not found)" >&2; exit 1; }
echo "Proxmox: $(pveversion 2>/dev/null || echo unknown)"

add_role() { # name privileges
  pveum role add "$1" --privs "$2" 2>/dev/null || pveum role modify "$1" --privs "$2"
}

# --- 1. resource pool --------------------------------------------------------------------
pveum pool add "$POOL" --comment "dynobs research lab" 2>/dev/null || echo "pool $POOL exists"

# --- 2. monitoring role -------------------------------------------------------------------
# VM.Audit: list guests/config. VM.Monitor: guest agent calls (VM IP addresses).
# Recent Proxmox releases may have renamed VM.Monitor; if the first attempt fails, try the
# newer name, and otherwise stop with a clear message.
BASE="VM.Audit,Sys.Audit,Datastore.Audit,Pool.Audit"
if add_role "$MON_ROLE" "$BASE,VM.Monitor"; then
  echo "role $MON_ROLE: $BASE,VM.Monitor"
elif add_role "$MON_ROLE" "$BASE,VM.GuestAgent.Audit"; then
  echo "role $MON_ROLE: $BASE,VM.GuestAgent.Audit"
else
  echo "could not create role: check the privilege names with: pveum role list / API viewer" >&2
  exit 1
fi

# --- 3. identities and tokens --------------------------------------------------------------
# --privsep 0: the token has the same permissions as its user (simplest; tokens can be revoked).
make_identity() { # user token comment
  pveum user add "$1" --comment "$3" 2>/dev/null || echo "user $1 exists"
  if pveum user token list "$1" 2>/dev/null | grep -q "│ $2 "; then
    echo "token $1!$2 exists (its secret cannot be shown again; delete and recreate to rotate)"
  else
    echo "=== SECRET for $1!$2 is printed ONCE below; copy it now and keep it out of Git ==="
    pveum user token add "$1" "$2" --privsep 0
  fi
}
make_identity "$MON_USER" "$MON_TOKEN" "dynobs discovery (read-only)"
make_identity "$TF_USER" "$TF_TOKEN" "terraform for the dynobs lab"

# --- 4. permissions ---------------------------------------------------------------------------
# dynobs: read-only, only on the pool (+ optionally node-level views).
pveum acl modify "/pool/$POOL" --roles "$MON_ROLE" --users "$MON_USER"
for n in $NODES; do
  pveum acl modify "/nodes/$n" --roles "$MON_ROLE" --users "$MON_USER"
done

# Terraform: manage VMs inside the pool, use the storage and the network, read the cluster.
# Built-in roles are used on purpose (no privilege names invented here). If Terraform later
# reports "permission check failed", add what it names; that is expected on a first run.
pveum acl modify "/pool/$POOL" --roles PVEVMAdmin --users "$TF_USER"
pveum acl modify "/storage/$STORAGE" --roles PVEDatastoreUser --users "$TF_USER"
pveum acl modify "/sdn/zones/localnetwork" --roles PVESDNUser --users "$TF_USER" 2>/dev/null \
  || echo "note: could not grant network use on /sdn/zones/localnetwork (older Proxmox?): ignore if VMs get a NIC"
pveum acl modify "/" --roles PVEAuditor --users "$TF_USER"

cat <<EOF

Done. Next:
  * dynobs token id : ${MON_USER}!${MON_TOKEN}   (secret printed above -> PVE_TOKEN_SECRET)
  * terraform token : ${TF_USER}!${TF_TOKEN}=<secret>   (-> TF_VAR_pve_api_token)
  * put the VM template and every lab VM in pool "${POOL}"
Check what dynobs can see:  pveum user permissions ${MON_USER}
EOF
