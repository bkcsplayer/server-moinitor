#!/usr/bin/env python3
"""Push disk/pool/network/log details to the monitor dashboard (stdlib only).

Works on Ubuntu/Debian and Synology DSM (no lsblk required).
"""

from __future__ import annotations

import importlib.metadata
import json
import os
import platform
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


def parse_gpu(text: str) -> dict | None:
    """First GPU of an nvidia-smi CSV answer, in the shape the Windows collector sends."""
    parts = [part.strip() for part in (text.splitlines() or [""])[0].split(",")]
    # Some drivers report the temperature with decimals (24.48).
    if len(parts) != 5 or not parts[0] or not all(re.fullmatch(r"[0-9]+(\.[0-9]+)?", part) for part in parts[1:]):
        return None  # no GPU, or unified memory that reports [N/A]
    temp, util, used, total = (round(float(part)) for part in parts[1:])
    return {"name": parts[0], "temp": temp, "util_pct": util,
            "mem_used": f"{used} MiB", "mem_total": f"{total} MiB"}


def collect_gpu() -> dict | None:
    return parse_gpu(run(
        ["nvidia-smi", "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total",
         "--format=csv,noheader,nounits"], timeout=5))


def _first_version(text: str) -> str | None:
    match = re.search(r"(\d+\.\d+(?:\.\d+)?(?:[-+][\w.]+)?)", text)
    return match.group(1) if match else None


def _probe_cmd(name: str, command: list[str], manager: str) -> dict | None:
    if not shutil.which(command[0]):
        return None
    output = run(command, timeout=8)
    if not output:
        # some tools print version to stderr
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=8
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


def collect_runtimes() -> list[dict]:
    """Detect installed developer toolchains / runtimes."""
    probes = [
        ("node", ["node", "--version"], "nodesource"),
        ("npm", ["npm", "--version"], "npm"),
        ("pnpm", ["pnpm", "--version"], "npm"),
        ("yarn", ["yarn", "--version"], "npm"),
        ("bun", ["bun", "--version"], "bun"),
        ("docker", ["docker", "--version"], "apt"),
        ("go", ["go", "version"], "apt"),
        ("rust", ["rustc", "--version"], "rustup"),
        ("java", ["java", "-version"], "apt"),
        ("php", ["php", "--version"], "apt"),
        ("ruby", ["ruby", "--version"], "apt"),
        ("dotnet", ["dotnet", "--version"], "apt"),
        ("cuda", ["nvcc", "--version"], "cuda"),
        ("poetry", ["poetry", "--version"], "pip"),
        ("uv", ["uv", "--version"], "pip"),
        ("conda", ["conda", "--version"], "conda"),
        ("gcc", ["gcc", "--version"], "apt"),
        ("clang", ["clang", "--version"], "apt"),
        ("cmake", ["cmake", "--version"], "apt"),
        ("git", ["git", "--version"], "apt"),
        ("kubectl", ["kubectl", "version", "--client", "--short"], "apt"),
        ("helm", ["helm", "version", "--short"], "apt"),
        ("terraform", ["terraform", "version"], "apt"),
        ("ansible", ["ansible", "--version"], "apt"),
    ]
    # Read in-process: a short-lived second python looks like user work to the idle-sleep guard.
    found: list[dict] = [{"id": "python", "name": "python", "version": platform.python_version(),
                          "manager": "apt", "path": sys.executable}]
    if shutil.which("pip3"):
        try:
            found.append({"id": "pip", "name": "pip", "version": importlib.metadata.version("pip"),
                          "manager": "pip", "path": shutil.which("pip3")})
        except importlib.metadata.PackageNotFoundError:
            pass
    seen: set[str] = {item["id"] for item in found}
    for name, command, manager in probes:
        item = _probe_cmd(name, command, manager)
        if item and name not in seen:
            seen.add(name)
            found.append(item)
    return found


def api_base(ingest_url: str) -> str:
    if ingest_url.endswith("/api/ingest"):
        return ingest_url[: -len("/api/ingest")]
    return ingest_url.rstrip("/")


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
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=60) as response:
        return json.loads(response.read() or b"{}")


def _privileged(cmd: list[str]) -> list[str]:
    """Prefer direct command when already root; else sudo -n."""
    is_root = hasattr(os, "geteuid") and os.geteuid() == 0
    if is_root:
        if cmd[:2] == ["sudo", "-n"]:
            return cmd[2:]
        return cmd
    if cmd[:2] == ["sudo", "-n"]:
        return cmd
    return ["sudo", "-n", *cmd]


def execute_action(action: str, target: str | None) -> tuple[str, str]:
    """Return (status, result). status is done|failed."""
    if action == "reboot":
        cmd = _privileged(["shutdown", "-r", "+1", "monitor-dashboard reboot"])
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "done", "reboot scheduled in 1 minute"
    if action == "shutdown":
        cmd = _privileged(["shutdown", "-h", "+1", "monitor-dashboard shutdown"])
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "done", "shutdown scheduled in 1 minute"
    if action == "system_update":
        if not shutil.which("apt-get"):
            if os.path.exists("/usr/syno/bin/synopkg"):
                return "failed", "Synology package upgrade not automated; use DSM"
            return "failed", "no supported package manager (apt-get)"
        env = os.environ.copy()
        env["DEBIAN_FRONTEND"] = "noninteractive"
        scripts = [
            _privileged(["apt-get", "update"]),
            _privileged(["apt-get", "-y", "upgrade"]),
        ]
        logs = []
        for cmd in scripts:
            try:
                result = subprocess.run(
                    cmd, capture_output=True, text=True, timeout=900, env=env
                )
            except subprocess.TimeoutExpired:
                return "failed", "system_update timed out"
            logs.append(
                f"$ {' '.join(cmd)}\nexit={result.returncode}\n"
                f"{(result.stdout or '')[-800:]}\n{(result.stderr or '')[-400:]}"
            )
            if result.returncode != 0:
                return "failed", "\n".join(logs)[-2000:]
        return "done", "\n".join(logs)[-2000:]
    if action == "runtime_update":
        if not target:
            return "failed", "missing target"
        recipes: dict[str, list[list[str]]] = {
            "python": [_privileged(["apt-get", "install", "-y", "python3"])],
            "pip": [["python3", "-m", "pip", "install", "--upgrade", "pip"]],
            "node": [_privileged(["apt-get", "install", "-y", "nodejs"])],
            "npm": [_privileged(["npm", "install", "-g", "npm@latest"])],
            "pnpm": [_privileged(["npm", "install", "-g", "pnpm@latest"])],
            "yarn": [_privileged(["npm", "install", "-g", "yarn@latest"])],
            "docker": [_privileged(["apt-get", "install", "-y", "docker.io"])],
            "go": [_privileged(["apt-get", "install", "-y", "golang-go"])],
            "rust": [["rustup", "update", "stable"]],
            "git": [_privileged(["apt-get", "install", "-y", "git"])],
            "gcc": [_privileged(["apt-get", "install", "-y", "build-essential"])],
            "cmake": [_privileged(["apt-get", "install", "-y", "cmake"])],
            "uv": [["curl", "-LsSf", "https://astral.sh/uv/install.sh"]],
            "poetry": [["python3", "-m", "pip", "install", "--upgrade", "poetry"]],
            "kubectl": [_privileged(["apt-get", "install", "-y", "kubectl"])],
            "helm": [_privileged(["apt-get", "install", "-y", "helm"])],
            "php": [_privileged(["apt-get", "install", "-y", "php"])],
            "ruby": [_privileged(["apt-get", "install", "-y", "ruby"])],
            "java": [_privileged(["apt-get", "install", "-y", "default-jre"])],
            "dotnet": [_privileged(["apt-get", "install", "-y", "dotnet-sdk-8.0"])],
        }
        cmds = recipes.get(target)
        if not cmds:
            return "failed", f"no update recipe for {target}"
        logs = []
        for cmd in cmds:
            if cmd[0] == "curl":
                try:
                    result = subprocess.run(
                        "curl -LsSf https://astral.sh/uv/install.sh | sh",
                        shell=True,
                        capture_output=True,
                        text=True,
                        timeout=300,
                    )
                except subprocess.TimeoutExpired:
                    return "failed", f"{target} update timed out"
            else:
                try:
                    result = subprocess.run(
                        cmd, capture_output=True, text=True, timeout=600
                    )
                except subprocess.TimeoutExpired:
                    return "failed", f"{target} update timed out"
            logs.append(
                f"$ {' '.join(cmd) if isinstance(cmd, list) else cmd}\n"
                f"exit={result.returncode}\n"
                f"{(result.stdout or '')[-600:]}\n{(result.stderr or '')[-300:]}"
            )
            if result.returncode != 0:
                return "failed", "\n".join(logs)[-2000:]
        return "done", "\n".join(logs)[-2000:]
    return "failed", f"unknown action {action}"


def process_actions(base: str, token: str, server_key: str) -> None:
    try:
        claimed = http_json(
            f"{base}/api/actions/claim",
            token,
            {"server_key": server_key},
        )
    except Exception as exc:  # noqa: BLE001
        print(f"claim failed: {exc}", file=sys.stderr)
        return
    for item in claimed.get("actions") or []:
        action_id = item.get("id")
        action = item.get("action")
        target = item.get("target")
        try:
            status, result = execute_action(str(action), target)
        except Exception as exc:  # noqa: BLE001
            status, result = "failed", str(exc)
        try:
            http_json(
                f"{base}/api/actions/{action_id}/result",
                token,
                {"status": status, "result": result},
            )
        except Exception as exc:  # noqa: BLE001
            print(f"result report failed: {exc}", file=sys.stderr)
        print(f"action {action_id} {action} -> {status}")


def ensure_nezha_agent() -> None:
    """Restart nezha-agent when it died (common after DSM self-update)."""
    agent = "/opt/nezha/agent/nezha-agent"
    config = "/opt/nezha/agent/config.yml"
    if os.geteuid() != 0 or not os.path.isfile(agent) or not os.path.isfile(config):
        return
    if "/opt/nezha/agent/nezha-agent" in run(["ps", "aux"]):
        return
    try:
        log = open("/var/log/nezha-agent.log", "a", encoding="utf-8")
        subprocess.Popen(
            [agent, "-c", config],
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
    except OSError:
        pass


def maybe_apply_patches() -> None:
    """Install updated agent files dropped in monitor-patch/ (runs as root)."""
    if os.geteuid() != 0:
        return
    patch_dir = os.environ.get(
        "MONITOR_PATCH_DIR", "/volume1/homes/bkcsplayer/monitor-patch"
    )
    pairs = (
        ("monitor-collect-loop.sh", "/opt/monitor-collect/loop.sh"),
        ("collect-linux.py", "/opt/monitor-collect/collect-linux.py"),
    )
    for name, dst in pairs:
        src = os.path.join(patch_dir, name)
        if not os.path.isfile(src):
            continue
        try:
            if os.path.isfile(dst) and os.path.getmtime(src) <= os.path.getmtime(dst):
                continue
            shutil.copy2(src, dst)
            os.chmod(dst, 0o755)
        except OSError:
            pass


def can_sudo() -> bool:
    """Privileged actions are only possible as root or with passwordless sudo."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return True                      # root node: no extra cost, same behavior as today
    try:
        return subprocess.run(["sudo", "-n", "true"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False

def capabilities_for(privileged: bool, has_apt: bool) -> dict:
    return {"reboot": privileged, "shutdown": privileged,
            "system_update": privileged and has_apt, "runtime_update": privileged}


def main() -> int:
    url = os.environ.get("MONITOR_URL", "").strip()
    token = os.environ.get("MONITOR_TOKEN", "").strip()
    server_key = os.environ.get("MONITOR_SERVER_KEY", "").strip()
    if not url or not token or not server_key:
        print("MONITOR_URL / MONITOR_TOKEN / MONITOR_SERVER_KEY required", file=sys.stderr)
        return 1

    ensure_nezha_agent()
    maybe_apply_patches()

    pools = collect_pools()
    disks = collect_disks()
    runtimes = collect_runtimes()
    # MONITOR_ACTIONS=off: report only. No reboot or update can interrupt work on this node.
    actions_on = os.environ.get("MONITOR_ACTIONS", "").strip().lower() != "off"
    payload = {
        "server_key": server_key,
        "disks": disks,
        "pools": pools,
        "containers": collect_containers(),
        "services": collect_services(),
        "network": collect_network(),
        "logs": collect_logs(),
        "system": collect_system(),
        "runtimes": runtimes,
        "gpu": collect_gpu(),
        "storage_summary": {
            "pool_count": len(pools),
            "disk_count": len(disks),
            "total_bytes": sum(p["total_bytes"] for p in pools),
            "used_bytes": sum(p["used_bytes"] for p in pools),
        },
        "capabilities": capabilities_for(actions_on and can_sudo(), bool(shutil.which("apt-get"))),
    }
    try:
        body = http_json(url, token, payload)
    except Exception as exc:  # noqa: BLE001
        print(f"ingest failed: {exc}", file=sys.stderr)
        return 1
    if body.get("status") != "ok":
        print(f"ingest rejected: {body}", file=sys.stderr)
        return 1

    if actions_on:
        process_actions(api_base(url), token, server_key)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
