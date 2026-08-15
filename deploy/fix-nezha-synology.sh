#!/bin/bash
# One-shot root fix for Synology: restart nezha-agent + install watchdog loop.
# Run via DSM Task Scheduler as root, or: sudo bash fix-nezha-synology.sh
set -eu

LOG=/var/log/monitor-fix.log
[ -w /var/log ] || LOG=/tmp/monitor-fix.log
exec >>"$LOG" 2>&1
echo "=== $(date -Iseconds) fix-nezha-synology ==="

if [ "$(id -u)" -ne 0 ]; then
  echo "must run as root"
  exit 1
fi

# 1. Start nezha-agent if missing
if [ -x /opt/nezha/agent/nezha-agent ]; then
  if ! ps aux | grep -v grep | grep -q '/opt/nezha/agent/nezha-agent'; then
    nohup /opt/nezha/agent/nezha-agent -c /opt/nezha/agent/config.yml >>/var/log/nezha-agent.log 2>&1 &
    echo "started nezha-agent pid=$!"
  else
    echo "nezha-agent already running"
  fi
fi

# 2. Install watchdog loop.sh if a patch dir was uploaded next to this script
PATCH_DIR="${1:-/volume1/homes/bkcsplayer/monitor-patch}"
if [ -f "$PATCH_DIR/monitor-collect-loop.sh" ]; then
  install -m 755 "$PATCH_DIR/monitor-collect-loop.sh" /opt/monitor-collect/loop.sh
  echo "loop.sh updated"
fi
if [ -f "$PATCH_DIR/collect-linux.py" ]; then
  install -m 755 "$PATCH_DIR/collect-linux.py" /opt/monitor-collect/collect-linux.py
  echo "collect-linux.py updated"
fi

# 3. Fix ps guard in boot script (busybox ps misses background root procs)
RCD=/usr/local/etc/rc.d/S99cool-nas-stack.sh
if [ -f "$RCD" ] && grep -q 'ps | grep' "$RCD"; then
  sed -i 's/ps | grep/ps aux | grep/g' "$RCD"
  echo "S99cool-nas-stack.sh ps guard fixed"
fi

echo "=== done ==="
