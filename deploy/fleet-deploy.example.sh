#!/usr/bin/env bash
# EXAMPLE ONLY — never commit real passwords or private IPs.
# Copy to fleet-deploy.local.sh (gitignored) and fill your own inventory.
#
# Usage:
#   TOKEN=<ingest-token> URL=http://127.0.0.1:5850/api/ingest \
#     bash fleet-deploy.example.sh node-key-1 [node-key-2 ...]

set -u
: "${TOKEN:?TOKEN required}"
URL="${URL:-http://127.0.0.1:5850/api/ingest}"

AGENT="$(dirname "$0")/../agent/collect-linux.py"
UNIT="$(dirname "$0")/monitor-collect.service"
TIMER="$(dirname "$0")/monitor-collect.timer"

# Format: "user host password_or_placeholder server_key services"
# Prefer SSH keys. Password auth is shown only as a template.
NODES=(
  "root 127.0.0.1 CHANGE_ME cloud-primary nginx,docker,nezha-agent,tailscaled"
  "ubuntu 127.0.0.1 CHANGE_ME lab-nuc-01 docker,nezha-agent,tailscaled"
)

FILTER=("$@")
want() {
  [ ${#FILTER[@]} -eq 0 ] && return 0
  local key=$1
  for f in "${FILTER[@]}"; do [ "$f" = "$key" ] && return 0; done
  return 1
}

for node in "${NODES[@]}"; do
  read -r user host pw key services <<<"$node"
  want "$key" || continue
  echo "=== $key ($host) ==="
  echo "Customize this script with your own hosts before running."
done
