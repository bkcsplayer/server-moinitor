#!/usr/bin/env python3
"""Read-only macOS collector: pushes system, storage, network, container, service and runtime metadata to the monitor dashboard (stdlib only, Python 3.9+). It only sends data; it never receives or runs remote commands."""

from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from xml.parsers.expat import ExpatError

# Helpers below are copied verbatim from agent/collect-linux.py -- keep in sync.
# macOS hardening deltas: run(env=), _probe_cmd uses PROBE_ENV, http_json refuses
# redirects and caps the response size.


def run(command: list[str], timeout: int = 20, env: dict | None = None) -> str:
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, env=env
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


# Version probes must never download anything (corepack shims for pnpm/yarn).
PROBE_ENV = {**os.environ, "COREPACK_ENABLE_NETWORK": "0", "COREPACK_ENABLE_DOWNLOAD_PROMPT": "0"}


def _first_version(text: str) -> str | None:
    match = re.search(r"(\d+\.\d+(?:\.\d+)?(?:[-+][\w.]+)?)", text)
    return match.group(1) if match else None


def _probe_cmd(name: str, command: list[str], manager: str) -> dict | None:
    if not shutil.which(command[0]):
        return None
    output = run(command, timeout=8, env=PROBE_ENV)
    if not output:
        # some tools print version to stderr
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=8, env=PROBE_ENV
            )
            output = (result.stdout or "") + "\n" + (result.stderr or "")
        except (OSError, subprocess.TimeoutExpired):
            return None
    version = _first_version(output)
    if not version:
        return None
    return {
        "id": name,
        "name": name,
        "version": version,
        "manager": manager,
        "path": shutil.which(command[0]),
    }


MAX_RESPONSE_BYTES = 1 << 20


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects, so the Authorization header is not re-sent elsewhere."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_json(
    url: str, token: str, payload: dict | None = None, method: str = "POST"
) -> dict:
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method=method,
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    with opener.open(request, timeout=60) as response:
        return json.loads(response.read(MAX_RESPONSE_BYTES) or b"{}")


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


# Read-only collector: no remote operation is ever offered.
CAPABILITIES = {"reboot": False, "shutdown": False, "system_update": False, "runtime_update": False}


def _load_plist(text: str) -> dict:
    try:
        data = plistlib.loads(text.encode("utf-8"))
    except (ValueError, ExpatError):
        return {}
    return data if isinstance(data, dict) else {}


def _to_int(text: str) -> int:
    try:
        return int(text.strip())
    except ValueError:
        return 0


def mem_available_bytes(text: str, page_size_fallback: int = 0) -> int:
    """(free + speculative + inactive) pages x page size, parsed from vm_stat."""
    match = re.search(r"page size of (\d+) bytes", text)
    page_size = int(match.group(1)) if match else page_size_fallback
    if not page_size:
        return 0
    pages = {}
    for label, value in re.findall(r"^(.+?):\s+(\d+)\.?$", text, re.M):
        if label.startswith("Pages "):
            label = label[len("Pages "):]
        pages[label.lower()] = int(value)
    total = sum(pages.get(key, 0) for key in ("free", "speculative", "inactive"))
    return total * page_size


def parse_mount(text: str) -> list:
    """(device, mount point, fstype) for every /dev/ entry of `mount`, in input order."""
    return [
        (dev, mount, fstype)
        for dev, mount, fstype in re.findall(r"^(\S+) on (.+?) \((\w+)[,)]", text, re.M)
        if dev.startswith("/dev/")
    ]


def pools_from_mounts(mounts, statvfs=None) -> list:
    """One pool per APFS container: its volumes share the container's space."""
    if statvfs is None:
        statvfs = os.statvfs
    groups = {}
    for dev, mount, fstype in mounts:
        match = re.match(r"/dev/(disk\d+)", dev)
        if match:
            groups.setdefault(match.group(1), []).append((mount, fstype))
    pools = []
    for entries in groups.values():
        root = [entry for entry in entries if entry[0] == "/"]
        name, fstype = root[0] if root else min(entries, key=lambda entry: len(entry[0]))
        # Containers seen only under /System/Volumes/ are macOS system/update stores, not user storage.
        if name.startswith("/System/Volumes/"):
            continue
        try:
            stat = statvfs(name)
        except OSError:
            continue
        total = stat.f_blocks * stat.f_frsize
        # f_bavail is the container's real free space; APFS f_bfree is per volume.
        free = stat.f_bavail * stat.f_frsize
        used = total - free
        if total < 1024**3:
            continue
        pools.append(
            {
                "name": name,
                "fstype": fstype,
                "total_bytes": total,
                "used_bytes": used,
                "free_bytes": free,
                "used_pct": round(used * 100 / total),
                "size": human_size(total),
                "used": human_size(used),
                "free": human_size(free),
            }
        )
    return sorted(pools, key=lambda pool: pool["name"])


NOISE_INTERFACES = ("lo", "awdl", "llw", "anpi", "ap", "bridge", "gif", "stf")


def parse_netstat_ib(text: str) -> list:
    """Per-interface byte counters from `netstat -ibn` <Link#> rows (right-anchored columns)."""
    interfaces = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 10 or not parts[2].startswith("<Link#"):
            continue
        name = parts[0]
        if name.startswith(NOISE_INTERFACES):
            continue
        # Interfaces without a MAC have one column less, so index from the right.
        try:
            rx = int(parts[-5])
            tx = int(parts[-2])
        except ValueError:
            continue
        if rx == 0 and tx == 0:
            continue
        interfaces.append(
            {"name": name, "rx_bytes": rx, "tx_bytes": tx, "rx": human_size(rx), "tx": human_size(tx)}
        )
    return interfaces


def _is_physical(info: dict) -> bool:
    kind = info.get("VirtualOrPhysical")
    if kind == "Physical":
        return True
    # Apple-internal SSDs report "Unknown"; APFS containers carry APFSPhysicalStores.
    return kind == "Unknown" and info.get("WholeDisk") is True and not info.get("APFSPhysicalStores")


def disk_from_info(info: dict):
    """Disk row from `diskutil info -plist diskN`, or None for virtual disks/partitions."""
    if not _is_physical(info):
        return None
    device = info.get("DeviceNode")
    if not device:
        return None
    media = info.get("MediaName")
    smart = info.get("SMARTStatus")
    if smart == "Verified":
        health = "healthy"
    elif smart in (None, "Not Supported"):
        health = None
    else:
        health = smart
    size_bytes = int(info.get("TotalSize") or info.get("Size") or 0)
    return {
        "device": device,
        "model": media.removesuffix(" Media") if media else None,
        "size": human_size(size_bytes),
        "size_bytes": size_bytes,
        "used_pct": None,
        "temp": None,
        "health": health,
    }


def parse_launchctl_list(text: str) -> dict:
    """label -> (pid, last exit status) as raw strings from `launchctl list`."""
    rows = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 3 and (parts[0] == "-" or parts[0].isdigit()):
            rows[parts[2]] = (parts[0], parts[1])
    return rows


def parse_ifconfig_ips(text: str) -> list:
    """Up to six non-loopback IPv4 addresses from `ifconfig`, in input order."""
    ips = [ip for ip in re.findall(r"^\s+inet (\d+\.\d+\.\d+\.\d+)", text, re.M) if not ip.startswith("127.")]
    return ips[:6]


def collect_system() -> dict:
    ver = run(["sw_vers", "-productVersion"]).strip()
    load1, load5, load15 = os.getloadavg()
    return {
        "hostname": socket.gethostname(),
        "kernel": os.uname().release,
        "os": f"macOS {ver}".strip(),
        "cpus": os.cpu_count() or 0,
        "load1": load1,
        "load5": load5,
        "load15": load15,
        "mem_total": _to_int(run(["sysctl", "-n", "hw.memsize"])),
        "mem_available": mem_available_bytes(run(["vm_stat"]), _to_int(run(["sysctl", "-n", "hw.pagesize"]))),
        "ips": parse_ifconfig_ips(run(["ifconfig"])),
        "collected_at": int(time.time()),
    }


def collect_pools() -> list:
    return pools_from_mounts(parse_mount(run(["mount"])))


def collect_disks() -> list:
    listing = _load_plist(run(["diskutil", "list", "-plist"]))
    ids = listing.get("WholeDisks") or [d for d in listing.get("AllDisks", []) if re.fullmatch(r"disk\d+", d)]
    disks = []
    for ident in ids:
        disk = disk_from_info(_load_plist(run(["diskutil", "info", "-plist", ident])))
        if disk is not None:
            disks.append(disk)
    return disks


def collect_network() -> list:
    return parse_netstat_ib(run(["netstat", "-ibn"]))


def collect_services() -> list:
    wanted = [name.strip() for name in os.environ.get("MONITOR_SERVICES", "").split(",") if name.strip()]
    if not wanted:
        return []
    loaded = parse_launchctl_list(run(["launchctl", "list"]))
    services = []
    for name in wanted:
        if name not in loaded:
            continue  # not loaded in this launchd domain: skip silently
        pid, status = loaded[name]
        active = pid != "-"
        services.append({"name": name, "active": active, "state": "running" if active else f"exit {status}"})
    return services


def collect_runtimes() -> list:
    """Detect installed developer toolchains / runtimes (no java: its stub opens a GUI dialog)."""
    probes = [
        ("python", ["python3", "--version"], "brew"),
        ("pip", ["pip3", "--version"], "pip"),
        ("node", ["node", "--version"], "brew"),
        ("npm", ["npm", "--version"], "npm"),
        ("pnpm", ["pnpm", "--version"], "npm"),
        ("yarn", ["yarn", "--version"], "npm"),
        ("bun", ["bun", "--version"], "bun"),
        ("docker", ["docker", "--version"], "brew"),
        ("colima", ["colima", "version"], "brew"),
        ("go", ["go", "version"], "brew"),
        ("rust", ["rustc", "--version"], "rustup"),
        ("php", ["php", "--version"], "brew"),
        ("ruby", ["ruby", "--version"], "brew"),
        ("dotnet", ["dotnet", "--version"], "brew"),
        ("poetry", ["poetry", "--version"], "pip"),
        ("uv", ["uv", "--version"], "pip"),
        ("conda", ["conda", "--version"], "conda"),
        ("gcc", ["gcc", "--version"], "brew"),
        ("clang", ["clang", "--version"], "brew"),
        ("cmake", ["cmake", "--version"], "brew"),
        ("git", ["git", "--version"], "brew"),
        ("kubectl", ["kubectl", "version", "--client", "--short"], "brew"),
        ("helm", ["helm", "version", "--short"], "brew"),
        ("terraform", ["terraform", "version"], "brew"),
        ("ansible", ["ansible", "--version"], "brew"),
    ]
    found = []
    seen = set()
    for name, command, manager in probes:
        item = _probe_cmd(name, command, manager)
        if item and name not in seen:
            seen.add(name)
            found.append(item)
    return found


def main() -> int:
    url = os.environ.get("MONITOR_URL", "").strip()
    token = os.environ.get("MONITOR_TOKEN", "").strip()
    server_key = os.environ.get("MONITOR_SERVER_KEY", "").strip()
    if not url or not token or not server_key:
        print("MONITOR_URL / MONITOR_TOKEN / MONITOR_SERVER_KEY required", file=sys.stderr)
        return 1
    if not url.startswith(("http://", "https://")):
        print("MONITOR_URL must be http(s)", file=sys.stderr)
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
        "logs": [],
        "system": collect_system(),
        "runtimes": collect_runtimes(),
        "storage_summary": {
            "pool_count": len(pools),
            "disk_count": len(disks),
            "total_bytes": sum(p["total_bytes"] for p in pools),
            "used_bytes": sum(p["used_bytes"] for p in pools),
        },
        "capabilities": dict(CAPABILITIES),
    }
    try:
        body = http_json(url, token, payload)
    except Exception as exc:  # noqa: BLE001
        print(f"ingest failed: {exc}", file=sys.stderr)
        return 1
    status = body.get("status") if isinstance(body, dict) else None
    if status != "ok":
        print(f"ingest rejected: status={status!r}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
