#!/usr/bin/env python3
"""Push disk/pool/network/log details to the monitor dashboard (stdlib only).

Works on Ubuntu/Debian and Synology DSM (no lsblk required).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request


SKIP_BLOCK = {
    "loop", "ram", "zram", "md", "dm-", "synoboot", "iscsi",
}


def run(command: list[str], timeout: int = 20) -> str:
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout
        )
        return result.stdout if result.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def human_size(size: float) -> str:
    size = float(size or 0)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if size < 1000 or unit == "PB":
            if unit in ("B", "KB"):
                return f"{size:.0f} {unit}"
            return f"{size:.1f} {unit}"
        size /= 1000
    return "?"


def disk_temperature(device: str) -> int | None:
    if not shutil.which("smartctl"):
        return None
    output = run(["sudo", "-n", "smartctl", "-A", "-j", device], timeout=15)
    if not output:
        output = run(["smartctl", "-A", "-j", device], timeout=15)
    if not output:
        return None
    try:
        data = json.loads(output)
    except json.JSONDecodeError:
        return None
    temp = data.get("temperature", {}).get("current")
    return int(temp) if isinstance(temp, (int, float)) else None


def collect_disks_lsblk() -> list[dict]:
    output = run(
        ["lsblk", "-J", "-b", "-o", "NAME,TYPE,SIZE,MODEL,MOUNTPOINT,FSUSE%"]
    )
    if not output:
        return []
    try:
        tree = json.loads(output).get("blockdevices", [])
    except json.JSONDecodeError:
        return []
    disks = []
    for device in tree:
        if device.get("type") != "disk":
            continue
        name = device.get("name", "")
        if any(name.startswith(p) for p in ("loop", "zram", "ram")):
            continue
        used_pct = None
        for part in device.get("children") or []:
            raw = str(part.get("fsuse%") or "").rstrip("%")
            if raw.isdigit():
                used_pct = max(used_pct or 0, int(raw))
        size_bytes = int(device.get("size") or 0)
        disks.append(
            {
                "device": f"/dev/{name}",
                "model": (device.get("model") or "").strip() or None,
                "size": human_size(size_bytes),
                "size_bytes": size_bytes,
                "used_pct": used_pct,
                "temp": disk_temperature(f"/dev/{name}"),
            }
        )
    return disks


def collect_disks_sysfs() -> list[dict]:
    """Fallback for Synology DSM where lsblk is missing."""
    root = "/sys/block"
    if not os.path.isdir(root):
        return []
    disks = []
    for name in sorted(os.listdir(root)):
        if any(name.startswith(p) for p in SKIP_BLOCK):
            continue
        size_path = os.path.join(root, name, "size")
        model_path = os.path.join(root, name, "device", "model")
        try:
            sectors = int(open(size_path, encoding="utf-8").read().strip())
        except (OSError, ValueError):
            continue
        size_bytes = sectors * 512
        if size_bytes < 8 * 1024 * 1024 * 1024:  # skip tiny boot sticks
            continue
        model = None
        try:
            model = open(model_path, encoding="utf-8", errors="ignore").read().strip()
            model = re.sub(r"\s+", " ", model) or None
        except OSError:
            pass
        device = f"/dev/{name}"
        disks.append(
            {
                "device": device,
                "model": model,
                "size": human_size(size_bytes),
                "size_bytes": size_bytes,
                "used_pct": None,
                "temp": disk_temperature(device),
            }
        )
    return disks


def collect_disks() -> list[dict]:
    disks = collect_disks_lsblk()
    return disks if disks else collect_disks_sysfs()


def collect_pools() -> list[dict]:
    """Filesystem mounts that represent storage pools / volumes."""
    output = run(["df", "-B1", "-T", "-P"])
    if not output:
        return []
    pools: list[dict] = []
    seen_mounts: set[str] = set()
    for line in output.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 7:
            continue
        fstype, total_s, used_s, _avail, pct_s = parts[1:6]
        mount = parts[6]
        if fstype in {"tmpfs", "devtmpfs", "squashfs", "overlay", "aufs", "proc", "sysfs"}:
            continue
        # Keep real volumes / root / common data mounts; skip docker bind noise.
        keep = (
            mount in {"/"}
            or mount.startswith("/volume")
            or mount.startswith("/mnt/")
            or mount.startswith("/data")
            or mount.startswith("/home")
            or re.fullmatch(r"/[a-zA-Z0-9_-]+", mount) is not None
        )
        if not keep:
            continue
        # Synology docker share bind mounts under volume — only keep top /volumeN
        if "/@appdata/" in mount or "/@docker/" in mount:
            continue
        if mount.count("/") > 2 and mount.startswith("/volume"):
            # e.g. /volume3/@something — skip deep paths
            if mount.count("/") >= 2 and not re.fullmatch(r"/volume\d+", mount):
                continue
        if mount in seen_mounts:
            continue
        try:
            total = int(total_s)
            used = int(used_s)
        except ValueError:
            continue
        if total < 1 * 1024 * 1024 * 1024:  # skip <1GB
            continue
        seen_mounts.add(mount)
        pct = int(str(pct_s).rstrip("%") or 0)
        pools.append(
            {
                "name": mount,
                "fstype": fstype,
                "total_bytes": total,
                "used_bytes": used,
                "free_bytes": max(total - used, 0),
                "used_pct": pct,
                "size": human_size(total),
                "used": human_size(used),
                "free": human_size(max(total - used, 0)),
            }
        )
    # Prefer Synology volume* first, then others
    pools.sort(
        key=lambda p: (
            0 if re.fullmatch(r"/volume\d+", p["name"]) else 1,
            p["name"],
        )
    )
    return pools


def collect_containers() -> list[dict]:
    output = run(
        ["docker", "ps", "-a", "--format", "{{.Names}}\t{{.State}}\t{{.Status}}"]
    )
    containers = []
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            containers.append(
                {
                    "name": parts[0],
                    "state": parts[1],
                    "status": parts[2] if len(parts) > 2 else "",
                }
            )
    return containers


def collect_services() -> list[dict]:
    wanted = [
        unit.strip()
        for unit in os.environ.get("MONITOR_SERVICES", "").split(",")
        if unit.strip()
    ]
    services = []
    for unit in wanted:
        if not re.fullmatch(r"[\w.@-]+", unit):
            continue
        state = run(["systemctl", "is-active", unit], timeout=10).strip()
        if not state:
            # Synology may lack systemd unit names; skip quietly
            continue
        services.append({"name": unit, "active": state == "active", "state": state})
    return services


def collect_network() -> list[dict]:
    path = "/proc/net/dev"
    if not os.path.exists(path):
        return []
    ifaces = []
    with open(path, encoding="utf-8") as handle:
        lines = handle.readlines()[2:]
    for line in lines:
        if ":" not in line:
            continue
        name, rest = line.split(":", 1)
        name = name.strip()
        if name in {"lo"} or name.startswith(("veth", "br-", "docker", "virbr")):
            continue
        cols = rest.split()
        if len(cols) < 16:
            continue
        rx, tx = int(cols[0]), int(cols[8])
        ifaces.append(
            {
                "name": name,
                "rx_bytes": rx,
                "tx_bytes": tx,
                "rx": human_size(rx),
                "tx": human_size(tx),
            }
        )
    return ifaces


def collect_logs() -> list[dict]:
    entries: list[dict] = []
    # journalctl first
    out = run(
        ["journalctl", "-n", "25", "-p", "warning", "--no-pager", "-o", "short-iso"],
        timeout=10,
    )
    if out:
        for line in out.splitlines()[-25:]:
            entries.append({"source": "journal", "line": line[:240]})
        return entries
    for path in ("/var/log/messages", "/var/log/syslog", "/var/log/system.log"):
        if not os.path.exists(path):
            continue
        try:
            with open(path, encoding="utf-8", errors="ignore") as handle:
                lines = handle.readlines()[-25:]
            for line in lines:
                entries.append({"source": os.path.basename(path), "line": line.strip()[:240]})
            if entries:
                return entries
        except OSError:
            continue
    return entries


def collect_system() -> dict:
    uname = os.uname() if hasattr(os, "uname") else None
    mem_total = mem_avail = 0
    try:
        with open("/proc/meminfo", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("MemTotal:"):
                    mem_total = int(line.split()[1]) * 1024
                elif line.startswith("MemAvailable:"):
                    mem_avail = int(line.split()[1]) * 1024
    except OSError:
        pass
    load1 = load5 = load15 = 0.0
    try:
        with open("/proc/loadavg", encoding="utf-8") as handle:
            parts = handle.read().split()
            load1, load5, load15 = map(float, parts[:3])
    except OSError:
        pass
    cpus = 0
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as handle:
            cpus = sum(1 for line in handle if line.startswith("processor"))
    except OSError:
        pass
    ips = []
    host_out = run(["hostname", "-I"])
    if host_out:
        ips = [ip for ip in host_out.split() if ":" not in ip][:6]
    return {
        "hostname": socket.gethostname(),
        "kernel": uname.release if uname else "",
        "os": f"{uname.sysname} {uname.release}" if uname else "",
        "cpus": cpus,
        "load1": load1,
        "load5": load5,
        "load15": load15,
        "mem_total": mem_total,
        "mem_available": mem_avail,
        "ips": ips,
        "collected_at": int(time.time()),
    }


def main() -> int:
    url = os.environ.get("MONITOR_URL", "").strip()
    token = os.environ.get("MONITOR_TOKEN", "").strip()
    server_key = os.environ.get("MONITOR_SERVER_KEY", "").strip()
    if not url or not token or not server_key:
        print("MONITOR_URL / MONITOR_TOKEN / MONITOR_SERVER_KEY required", file=sys.stderr)
        return 1

    pools = collect_pools()
    disks = collect_disks()
    payload = {
        "server_key": server_key,
        "disks": disks,
        "pools": pools,
        "containers": collect_containers(),
        "services": collect_services(),
        "network": collect_network(),
        "logs": collect_logs(),
        "system": collect_system(),
        "storage_summary": {
            "pool_count": len(pools),
            "disk_count": len(disks),
            "total_bytes": sum(p["total_bytes"] for p in pools),
            "used_bytes": sum(p["used_bytes"] for p in pools),
        },
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=20) as response:
        body = json.loads(response.read())
    if body.get("status") != "ok":
        print(f"ingest rejected: {body}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
