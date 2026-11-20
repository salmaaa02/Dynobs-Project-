#!/usr/bin/env bash
# Imports the golden image as a Proxmox VM template (cloud-init ready, guest agent enabled) and
# puts it in the lab pool. Run as root on the Proxmox node that will hold the template.
# UNTESTED against a real cluster; read it before running.
#
#   STORAGE=local-lvm ./build-template.sh /var/tmp/debian-exporter.qcow2
set -euo pipefail

IMG="${1:?usage: STORAGE=<storage> $0 path/to/image.qcow2}"
STORAGE="${STORAGE:?set STORAGE, e.g. local-lvm}"
VMID="${VMID:-9000}"
NAME="${NAME:-tpl-debian-exporter}"
BRIDGE="${BRIDGE:-vmbr0}"
POOL="${POOL:-dynobs-lab}"

command -v qm >/dev/null || { echo "run this on a Proxmox node (qm not found)" >&2; exit 1; }
[ -f "$IMG" ] || { echo "image not found: $IMG" >&2; exit 1; }
if qm status "$VMID" >/dev/null 2>&1; then
  echo "VMID $VMID already exists; choose another with VMID=..." >&2
  exit 1
fi

# --agent enabled=1 is required: without it the guest agent calls fail and dynobs cannot learn
# the VM's IP address.
qm create "$VMID" --name "$NAME" --memory 512 --cores 1 --ostype l26 \
  --scsihw virtio-scsi-pci --net0 "virtio,bridge=${BRIDGE}" \
  --agent enabled=1 --serial0 socket --vga serial0

qm importdisk "$VMID" "$IMG" "$STORAGE"
DISK="$(qm config "$VMID" | awk -F': ' '/^unused0:/ {print $2}')"
[ -n "$DISK" ] || { echo "disk import failed (no unused0 in qm config $VMID)" >&2; exit 1; }

qm set "$VMID" --scsi0 "${DISK},discard=on" --boot order=scsi0
qm set "$VMID" --ide2 "${STORAGE}:cloudinit" --ipconfig0 ip=dhcp

pvesh set "/pools/${POOL}" --vms "$VMID" \
  || echo "warning: add VM $VMID to pool ${POOL} in the web UI (Datacenter > Pools)" >&2

qm template "$VMID"
echo "template $VMID ($NAME) ready. Use template_vm_id = $VMID in terraform/terraform.tfvars,"
echo "or clone it by hand:  qm clone $VMID 201 --name manual-1 --pool ${POOL} && qm start 201"
