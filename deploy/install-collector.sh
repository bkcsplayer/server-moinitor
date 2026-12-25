#!/usr/bin/env bash
# Install the monitor collector on a Linux node (systemd).
# Usage: sudo MONITOR_TOKEN=xxx SERVER_KEY=yyy [SERVICES=a,b] [MONITOR_ACTIONS=off] ./install-collector.sh
set -euo pipefail

MONITOR_URL="${MONITOR_URL:-http://127.0.0.1:5850/api/ingest}"
: "${MONITOR_TOKEN:?MONITOR_TOKEN required}"
: "${SERVER_KEY:?SERVER_KEY required (raw Nezha server name)}"
SERVICES="${SERVICES:-}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

install -d -m 755 /opt/monitor-collect
install -m 755 "${SCRIPT_DIR}/../agent/collect-linux.py" /opt/monitor-collect/collect-linux.py

install -d -m 700 /etc/monitor-collect
cat > /etc/monitor-collect/env <<EOF
MONITOR_URL=${MONITOR_URL}
MONITOR_TOKEN=${MONITOR_TOKEN}
MONITOR_SERVER_KEY=${SERVER_KEY}
MONITOR_SERVICES=${SERVICES}
MONITOR_ACTIONS=${MONITOR_ACTIONS:-on}
EOF
chmod 600 /etc/monitor-collect/env

install -m 644 "${SCRIPT_DIR}/monitor-collect.service" /etc/systemd/system/
install -m 644 "${SCRIPT_DIR}/monitor-collect.timer" /etc/systemd/system/

# Allow passwordless reboot/update when collector is not root (optional).
if [ "$(id -u)" -eq 0 ]; then
  cat > /etc/sudoers.d/monitor-collect <<'SUDO'
# monitor-dashboard remote actions (whitelist)
Defaults!/usr/sbin/shutdown !requiretty
Defaults!/usr/bin/apt-get !requiretty
Cmnd_Alias MONITOR_ACTIONS = /usr/sbin/shutdown, /usr/bin/apt-get, /bin/systemctl
root ALL=(root) NOPASSWD: MONITOR_ACTIONS
SUDO
  chmod 440 /etc/sudoers.d/monitor-collect || true
fi

systemctl daemon-reload
systemctl enable --now monitor-collect.timer
systemctl start monitor-collect.service
echo "collector installed; last push status:"
systemctl status monitor-collect.service --no-pager -l | tail -5
