# Usage:
#   sudo MONITOR_TOKEN=xxx SERVER_KEY=yyy [SERVICES=a,b] ./install-collector.sh
# Optional:
#   MONITOR_URL=http://YOUR_DASHBOARD_HOST:5850/api/ingest

set -euo pipefail
MONITOR_URL="${MONITOR_URL:-http://127.0.0.1:5850/api/ingest}"
: "${MONITOR_TOKEN:?MONITOR_TOKEN required}"
: "${SERVER_KEY:?SERVER_KEY required}"
SERVICES="${SERVICES:-}"

install -d /opt/monitor-collect /etc/monitor-collect
install -m 755 "$(dirname "$0")/../agent/collect-linux.py" /opt/monitor-collect/collect-linux.py

cat > /etc/monitor-collect/env <<EOF
MONITOR_URL=${MONITOR_URL}
MONITOR_TOKEN=${MONITOR_TOKEN}
MONITOR_SERVER_KEY=${SERVER_KEY}
MONITOR_SERVICES=${SERVICES}
EOF
chmod 600 /etc/monitor-collect/env

install -m 644 "$(dirname "$0")/monitor-collect.service" /etc/systemd/system/monitor-collect.service
install -m 644 "$(dirname "$0")/monitor-collect.timer" /etc/systemd/system/monitor-collect.timer
systemctl daemon-reload
systemctl enable --now monitor-collect.timer
systemctl start monitor-collect.service
echo "collector installed for ${SERVER_KEY}"
