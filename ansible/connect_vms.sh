#!/usr/bin/env bash
# Connect to each VM in ansible/vm.md (local, git-ignored) as user Admin.
# Copy ansible/vm.example.md to ansible/vm.md and fill in real IPs first.
# Usage:
#   ./ansible/connect_vms.sh                 # open a remote shell on each VM
#   ./ansible/connect_vms.sh 'hostname'      # run a command on each VM
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VM_LIST="${VM_LIST:-${SCRIPT_DIR}/vm.md}"
SSH_USER="${SSH_USER:-Admin}"

while IFS= read -r ip; do
  # Skip blank lines and comments
  [[ -z "${ip//[[:space:]]/}" || "${ip}" =~ ^[[:space:]]*# ]] && continue

  echo "==> ${SSH_USER}@${ip}"
  ssh -o ConnectTimeout=10 "${SSH_USER}@${ip}" "$@"
done < "${VM_LIST}"
