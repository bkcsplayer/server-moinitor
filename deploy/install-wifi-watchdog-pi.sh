#!/bin/bash
# Install persistent WiFi stability fixes on Raspberry Pi (Pi 5 / Pi OS / Debian).
# Run as root on the Pi: sudo bash install-wifi-watchdog-pi.sh [connection_name]
set -eu

CONN="${1:-BEP7200}"
IFACE="${WIFI_IFACE:-wlan0}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)"; exit 1; }

install -d -m 755 /usr/local/bin
install -m 755 "${SCRIPT_DIR}/wifi-watchdog.sh" /usr/local/bin/wifi-watchdog.sh

cat >/etc/systemd/system/wifi-watchdog.service <<EOF
[Unit]
Description=WiFi stability watchdog (power save off + reconnect)
After=NetworkManager.service
Wants=NetworkManager.service

[Service]
Type=oneshot
Environment=WIFI_IFACE=${IFACE}
Environment=WIFI_CONN=${CONN}
ExecStart=/usr/local/bin/wifi-watchdog.sh
EOF

cat >/etc/systemd/system/wifi-watchdog.timer <<'EOF'
[Unit]
Description=Run WiFi watchdog every 3 minutes

[Timer]
OnBootSec=90sec
OnUnitActiveSec=3min
AccuracySec=30sec
Persistent=true

[Install]
WantedBy=timers.target
EOF

cat >/etc/NetworkManager/dispatcher.d/99-wifi-powersave-off <<'DISPATCH'
#!/bin/bash
# Disable brcmfmac power save whenever wlan0 comes up.
IFACE="${1:-}"
STATUS="${2:-}"
[ "$IFACE" = "wlan0" ] || exit 0
[ "$STATUS" = "up" ] || exit 0
/sbin/iw dev wlan0 set power_save off 2>/dev/null || true
DISPATCH
chmod 755 /etc/NetworkManager/dispatcher.d/99-wifi-powersave-off

# NetworkManager: powersave 2 = disable
if nmcli connection show "$CONN" >/dev/null 2>&1; then
  nmcli connection modify "$CONN" 802-11-wireless.powersave 2
  nmcli connection modify "$CONN" connection.autoconnect yes
  nmcli connection modify "$CONN" connection.autoconnect-priority 100
fi

# Firmware hint (Pi 5 / Bookworm+)
for CFG in /boot/firmware/config.txt /boot/config.txt; do
  [ -f "$CFG" ] || continue
  if ! grep -q '^dtparam=disable_wifi_powersave=1' "$CFG"; then
    printf '\n# Keep WiFi awake (monitor-console wifi-watchdog install)\ndtparam=disable_wifi_powersave=1\n' >>"$CFG"
    echo "added disable_wifi_powersave to $CFG (reboot once to apply firmware hint)"
  fi
done

# Immediate effect
iw dev "$IFACE" set power_save off 2>/dev/null || true
systemctl daemon-reload
systemctl enable --now wifi-watchdog.timer
systemctl start wifi-watchdog.service

echo "OK: wifi-watchdog installed (conn=$CONN iface=$IFACE)"
iw dev "$IFACE" get power_save 2>/dev/null || true
systemctl is-active wifi-watchdog.timer
