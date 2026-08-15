#!/usr/bin/env bash
# Install the monitor collector on a Synology DSM node.
#
# DSM has no systemd, so install-collector.sh (timer + oneshot service) does not
# apply here. This variant uses a minute loop plus a DSM rc.d boot script.
#
# Usage:
#   sudo MONITOR_URL=http://DASHBOARD_IP:5850/api/ingest \
#        MONITOR_TOKEN=xxx \
#        SERVER_KEY=loc-x86-syno-... \
#        [SERVICES=a,b] ./install-collector-synology.sh
set -euo pipefail

MONITOR_URL="${MONITOR_URL:?MONITOR_URL required (dashboard ingest endpoint)}"
: "${MONITOR_TOKEN:?MONITOR_TOKEN required}"
: "${SERVER_KEY:?SERVER_KEY required (raw Nezha server name)}"
SERVICES="${SERVICES:-}"

[ "$(id -u)" -eq 0 ] || { echo "must run as root (sudo)"; exit 1; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RCD=/usr/local/etc/rc.d/S99monitor-collect.sh

install -d -m 755 /opt/monitor-collect
install -m 755 "${SCRIPT_DIR}/../agent/collect-linux.py" /opt/monitor-collect/collect-linux.py
install -m 755 "${SCRIPT_DIR}/monitor-collect-loop.sh" /opt/monitor-collect/loop.sh

install -d -m 700 /etc/monitor-collect
cat > /etc/monitor-collect/env <<EOF
MONITOR_URL=${MONITOR_URL}
MONITOR_TOKEN=${MONITOR_TOKEN}
MONITOR_SERVER_KEY=${SERVER_KEY}
MONITOR_SERVICES=${SERVICES}
EOF
chmod 600 /etc/monitor-collect/env

# Verify one real push BEFORE wiring the loop -- a broken env must fail loudly
# here, not silently once a minute in a background loop.
echo "verifying one push..."
( set -a; . /etc/monitor-collect/env; set +a
  /usr/bin/python3 /opt/monitor-collect/collect-linux.py )
echo "push OK"

cat > "$RCD" <<'BOOT'
#!/bin/bash
# Keep monitor-collect running across DSM boots (no systemd on DSM).
case "$1" in
  start)
    if [ -x /opt/monitor-collect/loop.sh ]; then
      if ! ps w | grep -v grep | grep -q '/opt/monitor-collect/loop.sh'; then
        nohup /opt/monitor-collect/loop.sh >/dev/null 2>&1 &
      fi
    fi
    ;;
  stop)
    pkill -f '/opt/monitor-collect/loop.sh' 2>/dev/null || true
    ;;
esac
exit 0
BOOT
chmod 755 "$RCD"

# Keep this in a script file. Run inline via `sh -c '...'` and `pkill -f` matches
# the caller's own command line (it contains this path) and kills itself, so the
# nohup below never runs.
pkill -f '/opt/monitor-collect/loop.sh' 2>/dev/null || true
sleep 1
nohup /opt/monitor-collect/loop.sh >/dev/null 2>&1 &

cat <<EOF

collector installed.

Verify from the dashboard, not from ps -- DSM's busybox ps does not reliably
list background root processes:

  curl -s http://DASHBOARD_IP:5850/api/servers/<id> | grep _received_at

_received_at should stay within ~120s of now.

If DSM ever wipes /etc/monitor-collect/env (package or system update), the loop
keeps running but every push fails with
"MONITOR_URL / MONITOR_TOKEN / MONITOR_SERVER_KEY required" in
/var/log/monitor-collect.log. Re-run this installer to restore it.

If another rc.d boot script already starts /opt/monitor-collect/loop.sh, remove
one of them. Both use a 'ps | grep' guard, and busybox ps on DSM does not list
background root processes -- so both guards pass and you get two loops pushing
every 60s.
EOF
