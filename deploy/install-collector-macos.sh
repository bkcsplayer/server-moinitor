#!/usr/bin/env bash
# Install the read-only macOS collector as a user-level LaunchAgent.
#
# Usage (run on the Mac as the login user, never as root):
#   MONITOR_URL=http://YOUR_DASHBOARD_TAILSCALE_IP:5850/api/ingest MONITOR_TOKEN=... SERVER_KEY=... [SERVICES=a,b] bash deploy/install-collector-macos.sh
#
# User-level install: writes only ~/monitor-collect and one plist in
# ~/Library/LaunchAgents. The collector only pushes metadata; it never runs
# remote commands. The token lives only in ~/monitor-collect/env (mode 600).
set -euo pipefail

MONITOR_URL="${MONITOR_URL:?MONITOR_URL required (dashboard ingest endpoint)}"
: "${MONITOR_TOKEN:?MONITOR_TOKEN required}"
: "${SERVER_KEY:?SERVER_KEY required (raw Nezha server name)}"
SERVICES="${SERVICES:-}"

[ "$(id -u)" -ne 0 ] || { echo "run as the login user, not root" >&2; exit 1; }

# The env file is later sourced by sh. The token comes from the MONITOR_TOKEN env var
# (deploy fills it from a pipe on the remote side so it never hits shell history):
# reject anything outside a safe character set before writing any file.
# Error messages name the variable, never its value.
check_chars() {
  case "$2" in
    *[!A-Za-z0-9._:/,@+=-]*) echo "$1 contains characters outside [A-Za-z0-9._:/,@+=-]" >&2; exit 1 ;;
  esac
}
check_chars MONITOR_URL "$MONITOR_URL"
check_chars MONITOR_TOKEN "$MONITOR_TOKEN"
check_chars SERVER_KEY "$SERVER_KEY"
check_chars SERVICES "$SERVICES"
case "$MONITOR_URL" in http://*|https://*) ;; *) echo "MONITOR_URL must be http(s)" >&2; exit 1;; esac
# HOME is written into the plist XML and the sh -c command line.
case "$HOME" in *[!A-Za-z0-9._/-]*) echo "HOME has unsafe characters" >&2; exit 1;; esac

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="$HOME/monitor-collect"
ENV_FILE="$INSTALL_DIR/env"
PLIST="$HOME/Library/LaunchAgents/com.monitor-dashboard.collect.plist"
AGENT_PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

install -d -m 700 "$INSTALL_DIR"
chmod 700 "$INSTALL_DIR"
install -m 755 "$SCRIPT_DIR/../agent/collect-macos.py" "$INSTALL_DIR/collect-macos.py"

# Never silently overwrite an existing env file: keep a timestamped env.bak-<date> backup.
if [ -f "$ENV_FILE" ]; then
  ( umask 077; cp "$ENV_FILE" "$ENV_FILE.bak-$(date +%Y%m%d%H%M%S)" )
fi
rm -f "$ENV_FILE"
(
  umask 077
  cat > "$ENV_FILE" <<EOF
MONITOR_URL=${MONITOR_URL}
MONITOR_TOKEN=${MONITOR_TOKEN}
MONITOR_SERVER_KEY=${SERVER_KEY}
MONITOR_SERVICES=${SERVICES}
EOF
)
chmod 600 "$ENV_FILE"

# Verify one real push before wiring anything (same pattern as the Synology installer).
echo "verifying one push..."
( set -a; . "$ENV_FILE"; set +a; PATH="$AGENT_PATH" /usr/bin/python3 "$INSTALL_DIR/collect-macos.py" )
echo "push OK"

mkdir -p "$HOME/Library/LaunchAgents"
# set -a is REQUIRED in the command below: bare KEY=value lines must be exported to the python child (same bug as the Synology loop).
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.monitor-dashboard.collect</string>
  <key>ProgramArguments</key><array>
    <string>/bin/sh</string><string>-c</string>
    <string>set -a; . "$ENV_FILE"; set +a; exec /usr/bin/python3 "$INSTALL_DIR/collect-macos.py"</string>
  </array>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>$AGENT_PATH</string>
  </dict>
  <key>StartInterval</key><integer>60</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$INSTALL_DIR/collect.log</string>
  <key>StandardErrorPath</key><string>$INSTALL_DIR/collect.log</string>
</dict></plist>
EOF
chmod 644 "$PLIST"

DOMAIN="gui/$(id -u)"
launchctl bootout "$DOMAIN/com.monitor-dashboard.collect" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$PLIST"
launchctl print "$DOMAIN/com.monitor-dashboard.collect" > /dev/null
echo "LaunchAgent loaded: com.monitor-dashboard.collect"

cat <<EOF
Installed:
  install dir: $INSTALL_DIR
  plist:       $PLIST
Verify on the dashboard host:
  curl -s http://DASHBOARD_IP:5850/api/servers/<id>   # ingest_stale must be false
EOF
