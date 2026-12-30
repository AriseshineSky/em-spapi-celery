#!/usr/bin/env bash
# Connect to each VM in the local, git-ignored ansible/spapi_vm_ips.tsv as user Admin.
# Download spapi_vm_ips.tsv from the private Google Drive ops folder first.
# Usage:
#   ./ansible/connect_vms.sh                 # open a remote shell on each VM
#   ./ansible/connect_vms.sh 'hostname'      # run a command on each VM
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TSV="${TSV:-${SCRIPT_DIR}/spapi_vm_ips.tsv}"
SSH_USER="${SSH_USER:-Admin}"

if [[ ! -f "$TSV" ]]; then
  echo "Missing inventory: $TSV" >&2
  exit 1
fi

tail -n +2 "$TSV" | while IFS=$'\t' read -r _region ip _rest; do
  [[ -z "${ip//[[:space:]]/}" ]] && continue

  echo "==> ${SSH_USER}@${ip}"
  ssh -o ConnectTimeout=10 "${SSH_USER}@${ip}" "$@"
done
