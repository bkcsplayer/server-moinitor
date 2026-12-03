#!/usr/bin/env bash
# Install the read-only capacity collector (root, systemd). Requires the base collector
# (/etc/monitor-collect/env). Run from a directory holding collect-capacity.py,
# capacity_discovery.py, capacity_firewall.py, monitor-capacity.service,
# monitor-capacity.timer and capacity.env.example.
# Never prints the token or any env value.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE=/etc/monitor-collect/env
CAP_ENV=/etc/monitor-collect/capacity.env
DEST=/opt/monitor-collect

# 1) base collector must already be installed
if [ ! -f "$ENV_FILE" ]; then
  echo "base collector env missing: install the base collector first" >&2
  exit 1
fi

# 2) program files and state directory
install -d -m 755 "$DEST"
install -m 755 "$SCRIPT_DIR/collect-capacity.py" "$DEST/collect-capacity.py"
install -m 644 "$SCRIPT_DIR/capacity_discovery.py" "$DEST/capacity_discovery.py"
install -m 644 "$SCRIPT_DIR/capacity_firewall.py" "$DEST/capacity_firewall.py"
install -d -m 700 /var/lib/monitor-collect

# 3) capacity.env: never overwrite an existing one
if [ -e "$CAP_ENV" ]; then
  echo "capacity.env already exists: kept unchanged"
else
  install -m 600 "$SCRIPT_DIR/capacity.env.example" "$CAP_ENV"
  echo "capacity.env created from the example (defaults, no host values)"
fi

# 4) dry run under the unit's own sandbox before wiring anything; the document is discarded
echo "dry run under the unit sandbox..."
if ! systemd-run --quiet --wait --pipe --collect \
    -p ProtectSystem=strict -p ProtectHome=read-only -p PrivateTmp=true -p NoNewPrivileges=true \
    -p Nice=10 -p IOSchedulingClass=idle -p CPUWeight=20 \
    -p StateDirectory=monitor-collect -p StateDirectoryMode=0700 \
    -p EnvironmentFile="$ENV_FILE" -p EnvironmentFile="-$CAP_ENV" \
    /usr/bin/python3 "$DEST/collect-capacity.py" --print > /dev/null; then
  echo "dry run failed: units not installed" >&2
  exit 1
fi

# 5) units + timer
install -m 644 "$SCRIPT_DIR/monitor-capacity.service" /etc/systemd/system/monitor-capacity.service
install -m 644 "$SCRIPT_DIR/monitor-capacity.timer" /etc/systemd/system/monitor-capacity.timer
systemctl daemon-reload
systemctl enable --now monitor-capacity.timer
systemctl status monitor-capacity.timer --no-pager | tail -5 || true
