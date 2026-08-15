#!/bin/bash
# Keep wlan0 associated: disable power save and reconnect if the gateway is dead.
set -eu

IFACE="${WIFI_IFACE:-wlan0}"
CONN="${WIFI_CONN:-BEP7200}"
LOG_TAG="wifi-watchdog"

log() { logger -t "$LOG_TAG" "$*"; }

if ! ip link show "$IFACE" >/dev/null 2>&1; then
  exit 0
fi

# Driver-level power save is the usual Pi/brcmfmac culprit; NM "powersave 0" is not enough.
if command -v iw >/dev/null 2>&1; then
  iw dev "$IFACE" set power_save off 2>/dev/null || true
fi

GW="$(ip route show default dev "$IFACE" 2>/dev/null | awk '{print $3; exit}')"
if [ -z "$GW" ]; then
  log "no default route on $IFACE, reconnecting"
  nmcli dev disconnect "$IFACE" 2>/dev/null || true
  sleep 2
  nmcli dev connect "$IFACE" 2>/dev/null || nmcli connection up "$CONN" 2>/dev/null || true
  exit 0
fi

if ping -I "$IFACE" -c1 -W3 "$GW" >/dev/null 2>&1; then
  exit 0
fi

log "gateway $GW unreachable on $IFACE, reconnecting wifi"
nmcli dev disconnect "$IFACE" 2>/dev/null || true
sleep 2
nmcli dev connect "$IFACE" 2>/dev/null || nmcli connection up "$CONN" 2>/dev/null || true
iw dev "$IFACE" set power_save off 2>/dev/null || true
