#!/usr/bin/env bash
# Builds the "golden" guest image: a Debian cloud image with qemu-guest-agent and the Prometheus
# node exporter already installed. Why preinstalled: experiments must measure discovery and
# onboarding latency, not package installation time; and the guest agent is what lets dynobs
# read each VM's IP address.
#
# Run on any Linux machine with libguestfs (NOT necessarily the Proxmox node, where you may not
# be allowed to install packages):   sudo apt install libguestfs-tools
# Then copy the result to the Proxmox node and run build-template.sh.
# UNTESTED against a real Proxmox. Debian 12 (bookworm) is used by default; check whether a
# newer Debian cloud image is preferable and override IMG_URL if so.
set -euo pipefail

IMG_URL="${IMG_URL:-https://cloud.debian.org/images/cloud/bookworm/latest/debian-12-genericcloud-amd64.qcow2}"
BASE="${BASE:-base.qcow2}"
OUT="${OUT:-debian-exporter.qcow2}"

command -v virt-customize >/dev/null || {
  echo "virt-customize not found: sudo apt install libguestfs-tools" >&2
  exit 1
}

[ -f "$BASE" ] || curl -fL -o "$BASE" "$IMG_URL"
cp "$BASE" "$OUT"

virt-customize -a "$OUT" \
  --install qemu-guest-agent,prometheus-node-exporter \
  --run-command 'systemctl enable prometheus-node-exporter || true' \
  --run-command 'systemctl enable qemu-guest-agent || true' \
  --truncate /etc/machine-id

echo "image ready: $OUT  (node exporter listens on :9100 after boot)"
echo "next: scp $OUT root@<proxmox-node>:/var/tmp/ && ssh root@<proxmox-node> ./build-template.sh /var/tmp/$OUT"
