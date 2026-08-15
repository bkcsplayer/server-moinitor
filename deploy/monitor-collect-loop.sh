#!/bin/bash
# Minute loop for monitor-collect on Synology DSM (no systemd, no crontab in PATH).
#
# `set -a` is REQUIRED: the env file holds bare KEY=value lines, and
# collect-linux.py reads them via os.environ. Sourcing without -a leaves them
# as shell-local variables the python child never sees -- the collector then
# exits with "MONITOR_URL / MONITOR_TOKEN / MONITOR_SERVER_KEY required" every
# minute, silently, forever.
set -eu

ENV_FILE=/etc/monitor-collect/env
LOG=/var/log/monitor-collect.log

ensure_nezha() {
  if [ -x /opt/nezha/agent/nezha-agent ] \
    && ! ps aux | grep -v grep | grep -q '/opt/nezha/agent/nezha-agent'; then
    nohup /opt/nezha/agent/nezha-agent -c /opt/nezha/agent/config.yml >>/var/log/nezha-agent.log 2>&1 &
  fi
}

while true; do
  set +e
  ensure_nezha
  # shellcheck disable=SC1090
  set -a; . "$ENV_FILE"; set +a
  /usr/bin/python3 /opt/monitor-collect/collect-linux.py >>"$LOG" 2>&1
  set -e
  sleep 60
done
