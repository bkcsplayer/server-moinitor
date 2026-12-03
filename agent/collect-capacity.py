#!/usr/bin/env python3
"""Read-only capacity collector for the monitor dashboard (stdlib only, Python 3.8+).

One run = fast layer (every run) + probe layer (every PROBE_INTERVAL) + sizes layer
(every MONITOR_CAPACITY_SIZES_INTERVAL), then one push of the capacity document to
POST /api/ingest as {"kind": "capacity", ...}.

Read-only by construction: run_cmd() is the single child-process entry point and only
accepts keys of COMMANDS; every argument appended to a whitelisted argv is validated
first (container names / ids, db user, du paths). Command output is untrusted text and
never leaves this process except through the parsed, whitelisted document.

CLI: --print (document to stdout, no push, no URL needed; cache still used),
     --force (run all three layers now).
"""

from __future__ import annotations

import argparse
import glob
import ipaddress
import json
import math
import os
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import capacity_discovery as disc  # noqa: E402
import capacity_firewall as fw  # noqa: E402

# ---------------------------------------------------------------- command whitelist

PG_SIZES_SQL = "SELECT datname, pg_database_size(datname) FROM pg_database WHERE NOT datistemplate"
# Only these fields leave dockerd; container env is never requested.
INSPECT_FORMAT = (
    '{"id":{{json .Id}},"name":{{json .Name}},"state":{{json .State.Status}},'
    '"exit":{{json .State.ExitCode}},"started":{{json .State.StartedAt}},"pid":{{json .State.Pid}},'
    '"health":{{with index .State "Health"}}{{json .Status}}{{else}}null{{end}},'
    '"restarts":{{json .RestartCount}},"policy":{{json .HostConfig.RestartPolicy.Name}},'
    '"netmode":{{json .HostConfig.NetworkMode}},'
    '"project":{{json (index .Config.Labels "com.docker.compose.project")}},'
    '"workdir":{{json (index .Config.Labels "com.docker.compose.project.working_dir")}},'
    '"image":{{json .Config.Image}},"ports":{{json .NetworkSettings.Ports}},'
    '"bindings":{{json .HostConfig.PortBindings}},"networks":{{json .NetworkSettings.Networks}},'
    '"mounts":{{json .Mounts}}}'
)
COMMANDS = {
    "ss": ["ss", "-H", "-tulnp"],
    "ip_addr": ["ip", "-j", "addr", "show"],
    "ipt4": ["iptables-save"],
    "ipt6": ["ip6tables-save"],
    "docker_ps": ["docker", "ps", "-aq", "--no-trunc"],
    "docker_inspect": ["docker", "inspect", "--format", INSPECT_FORMAT],  # + container ids
    "docker_stats": ["docker", "stats", "--no-stream", "--no-trunc", "--format", "{{json .}}"],
    "pg_sizes": ["docker", "exec"],  # + pg_sizes_extra(name, user)
    "du": ["du", "-sx", "-B1", "--"],  # + one path
    "du_depth1": ["du", "-x", "-B1", "--max-depth=1", "--"],  # + mysql datadir
    "pm2_jlist": ["pm2", "jlist"],
}

PROBE_INTERVAL = 300
SIZES_INTERVAL = 3600
CMD_TIMEOUT = 60
DU_TIMEOUT = 120
DU_BUDGET = 600
PROBE_TIMEOUT = 5.0
PROBE_WORKERS = 4
MAX_VHOST_BYTES = 512 * 1024
MAX_VHOST_FILES = 200
MAX_RESERVATION_BYTES = 64 * 1024
MAX_ANCESTORS = 8
DEFAULT_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
DEFAULT_VHOSTS = "/etc/nginx/sites-enabled/*,/etc/nginx/conf.d/*.conf"
DEFAULT_RESERVATIONS = "/etc/monitor-collect/port-reservations"
DEFAULT_STATE_DIR = "/var/lib/monitor-collect"

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_CID = re.compile(r"[0-9a-f]{64}")
_HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}")


def valid_name(s) -> bool:
    return isinstance(s, str) and bool(_NAME.fullmatch(s))


def valid_cid(s) -> bool:
    return isinstance(s, str) and bool(_CID.fullmatch(s))


def valid_host(s) -> bool:
    return isinstance(s, str) and bool(_HOST.fullmatch(s))


def build_argv(key: str, *extra) -> list:
    """Whitelisted argv for `key` plus extra arguments; KeyError for an unknown key."""
    return list(COMMANDS[key]) + [str(x) for x in extra]


def pg_sizes_extra(name: str, user: str) -> list:
    """`docker exec` tail for the constant pg size query; identifiers are validated (P4)."""
    if not (valid_name(name) and valid_name(user)):
        raise ValueError("bad pg identifier")
    return [name, "psql", "-X", "-w", "-U", user, "-Atc", PG_SIZES_SQL]


def child_env() -> dict:
    """Minimal child env: the ingest token and the rest of our env are never inherited."""
    return {"PATH": os.environ.get("PATH") or DEFAULT_PATH, "HOME": os.environ.get("HOME") or "/root", "LC_ALL": "C"}


def run_cmd(key: str, *extra, timeout: float, env: dict | None = None) -> tuple:
    """The only child-process entry point. -> (returncode, stdout text); timeout 124, OS error 127."""
    argv = build_argv(key, *extra)
    try:
        r = subprocess.run(argv, capture_output=True, timeout=timeout, shell=False,
                           env=child_env() if env is None else env)
    except subprocess.TimeoutExpired:
        return 124, ""
    except OSError:
        return 127, ""
    return r.returncode, (r.stdout or b"").decode("utf-8", "replace")


# ---------------------------------------------------------------- domain probes

_STATUS = re.compile(rb"HTTP/\d\.\d (\d{3})")


def cert_days_from(not_after: str, now: float) -> int:
    return int(math.floor((ssl.cert_time_to_seconds(not_after) - now) / 86400))


def _status_line(sock) -> bytes:
    buf = b""
    while b"\n" not in buf and len(buf) < 1024:
        chunk = sock.recv(1024 - len(buf))
        if not chunk:
            break
        buf += chunk
    return buf.split(b"\n", 1)[0]


def probe(domain: str, port: int, tls: bool, connect_host: str = "127.0.0.1", timeout: float = PROBE_TIMEOUT,
          now: float | None = None) -> dict:
    """Loopback HTTP(S) probe with SNI and certificate validation ON; reads only the status line."""
    out = {"http": None, "ms": None, "cert_days": None, "error": None}
    start = time.monotonic()
    try:
        sock = socket.create_connection((connect_host, port), timeout)
        try:
            if tls:
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=domain)
                not_after = (sock.getpeercert() or {}).get("notAfter")
                if not_after:
                    try:
                        out["cert_days"] = cert_days_from(not_after, time.time() if now is None else now)
                    except ValueError:
                        pass
            sock.sendall(("GET / HTTP/1.1\r\nHost: %s\r\nUser-Agent: monitor-capacity-probe/1\r\n"
                          "Connection: close\r\n\r\n" % domain).encode("ascii"))
            line = _status_line(sock)
        finally:
            sock.close()
    except (socket.timeout, TimeoutError):
        out["error"] = "timeout"
        return out
    except ConnectionRefusedError:
        out["error"] = "refused"
        return out
    except ssl.SSLCertVerificationError as e:
        out["error"] = "tls: " + str(e.verify_message or "verification failed")[:60]
        return out
    except ssl.SSLError:
        out["error"] = "tls: handshake failed"
        return out
    except OSError:
        out["error"] = "connect failed"
        return out
    out["ms"] = int((time.monotonic() - start) * 1000)
    m = _STATUS.match(line)
    if m:
        out["http"] = int(m.group(1))
    else:
        out["error"] = "bad response"
    return out


def probe_all(targets: list) -> dict:
    """[(domain, port, tls, connect_host)] -> {domain: probe result}, 4 threads."""
    with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as ex:
        results = list(ex.map(lambda t: probe(t[0], t[1], t[2], t[3]), targets))
    return {t[0]: r for t, r in zip(targets, results)}


def _connect_host(addr, own_addrs: list) -> str:
    """Connect to the listen address only when it is loopback or one of our own addresses."""
    if addr:
        try:
            if ipaddress.ip_address(addr).is_loopback or addr in own_addrs:
                return addr
        except ValueError:
            pass
    return "127.0.0.1"


def probe_targets(sites: list, extra_probes: list, own_addrs: list) -> list:
    """Sites + extra hostnames -> [(domain, port, tls, connect_host)]; invalid hostnames are skipped."""
    out, seen = [], set()
    for site in sites:
        p = site.get("probe") or {}
        host = _connect_host(p.get("addr"), own_addrs)
        for name in site.get("names") or ():
            if valid_host(name) and name not in seen and isinstance(p.get("port"), int):
                seen.add(name)
                out.append((name, p["port"], bool(p.get("tls")), host))
    for name in extra_probes:
        if valid_host(name) and name not in seen:
            seen.add(name)
            out.append((name, 443, True, "127.0.0.1"))
    return out


# ---------------------------------------------------------------- cache / summary


def cache_path() -> str:
    return os.path.join(os.environ.get("STATE_DIRECTORY") or DEFAULT_STATE_DIR, "capacity-cache.json")


def load_cache(path: str) -> dict:
    """Corrupt or missing cache = empty cache."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_cache(path: str, data: dict) -> None:
    """Atomic replace (temp file in the same directory + os.replace)."""
    d = os.path.dirname(path)
    os.makedirs(d, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".capacity-cache.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def tier_due(last, interval: float, now: float, force: bool = False) -> bool:
    """Due when forced, never run, `interval` elapsed, or the clock went backwards."""
    if force or not isinstance(last, (int, float)):
        return True
    return not 0 <= now - last < interval


def format_summary(fast: float, probe, sizes, push: float, projects: int, ports: int, errors: int) -> str:
    def secs(v):
        return "skip" if v is False or v is None else "%.1fs" % v

    return "capacity ok: fast=%.1fs probe=%s sizes=%s push=%.2fs projects=%d ports=%d errors=%d" % (
        fast, secs(probe), secs(sizes), push, projects, ports, errors)


# ---------------------------------------------------------------- push
# copied from collect-macos.py -- keep in sync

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


def push(url: str, token: str, key: str, doc: dict) -> int:
    """POST the capacity document; 0 on success, 1 otherwise (stderr gets a fixed phrase only)."""
    try:
        body = http_json(url, token, {"kind": "capacity", "capacity_key": key, "capacity": doc})
    except urllib.error.HTTPError as e:
        detail = e.read(4096).decode("utf-8", "replace")
        if e.code == 400 and "server_key required" in detail:
            print("capacity push rejected: backend does not support capacity yet", file=sys.stderr)
        else:
            print("capacity push failed: HTTP %d" % e.code, file=sys.stderr)
        return 1
    except (urllib.error.URLError, OSError, ValueError) as e:
        print("capacity push failed: %s" % type(e).__name__, file=sys.stderr)
        return 1
    if not isinstance(body, dict) or body.get("status") != "ok":
        print("capacity push failed: unexpected response", file=sys.stderr)
        return 1
    return 0


# ---------------------------------------------------------------- fast layer


def _read(path: str, limit: int = -1):
    """File text or None; /proc and config reads only happen inside function bodies."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(limit)
    except OSError:
        return None


def _host_numbers() -> dict:
    mem = disc.parse_meminfo(_read("/proc/meminfo") or "")
    try:
        load = [float(x) for x in (_read("/proc/loadavg") or "").split()[:3]]
    except ValueError:
        load = []
    host = {"cpus": os.cpu_count(), "load": load if len(load) == 3 else None,
            "mem_total": mem["mem_total"], "mem_available": mem["mem_available"], "mem_free": mem["mem_free"],
            "disk_total": None, "disk_used": None, "disk_free": None}
    try:
        st = os.statvfs("/")
        total = st.f_blocks * st.f_frsize
        host.update(disk_total=total, disk_free=st.f_bavail * st.f_frsize, disk_used=total - st.f_bfree * st.f_frsize)
    except (OSError, AttributeError):
        pass
    return host


def _run_text(key: str, errors: list, phrase: str, *extra) -> str:
    """Run a whitelisted command; failure -> "" plus a fixed phrase (never command output)."""
    rc, out = run_cmd(key, *extra, timeout=CMD_TIMEOUT)
    if rc != 0:
        errors.append(phrase)
        return ""
    return out


def _firewall(key: str, errors: list, phrase: str):
    rc, out = run_cmd(key, timeout=CMD_TIMEOUT)
    if rc != 0:
        errors.append(phrase)
        return None
    try:
        return fw.parse_save(out)
    except ValueError:
        errors.append(phrase)
        return None


def _containers(errors: list) -> list:
    ids = [x.strip() for x in _run_text("docker_ps", errors, "docker: ps failed").splitlines()]
    ids = [x for x in ids if valid_cid(x)]
    if not ids:
        return []
    return disc.parse_inspect(_run_text("docker_inspect", errors, "docker: inspect failed", *ids))


def _attribute(pid, memo: dict):
    """pid -> (container id from its cgroup, ancestor pids nearest first, <= 8)."""
    if not isinstance(pid, int) or pid <= 0:
        return None, []
    if pid not in memo:
        cid = disc.container_id_from_cgroup(_read("/proc/%d/cgroup" % pid) or "")
        ancestors, cur = [], pid
        while len(ancestors) < MAX_ANCESTORS:
            ppid = disc.ppid_from_stat(_read("/proc/%d/stat" % cur) or "")
            if not ppid or ppid <= 0 or ppid in ancestors:
                break
            ancestors.append(ppid)
            cur = ppid
        memo[pid] = (cid, ancestors)
    return memo[pid]


def collect_fast() -> dict:
    """Every-run facts: host numbers, WAN counters, addresses, sockets, containers, firewall."""
    errors = []
    host = _host_numbers()
    wan = disc.default_iface(_read("/proc/net/route") or "")
    nd = disc.parse_netdev(_read("/proc/net/dev") or "", wan) if wan else None
    counters = {"iface": wan, "rx_bytes": nd[0], "tx_bytes": nd[1]} if nd else None
    ip = disc.parse_ip_addr(_run_text("ip_addr", errors, "ip: addr failed"), wan)
    host.update(wan_iface=wan, ipv4=ip["ipv4"], ipv6=ip["ipv6"], tailscale=ip["tailscale"])
    sockets = disc.parse_ss(_run_text("ss", errors, "ss: failed"))
    containers = _containers(errors)
    stats = disc.parse_stats(_run_text("docker_stats", errors, "docker: stats failed")) if containers else {}
    firewall = {"v4": _firewall("ipt4", errors, "firewall: iptables-save failed"),
                "v6": _firewall("ipt6", errors, "firewall: ip6tables-save failed")}
    memo = {}
    for s in sockets:
        s["cid"], s["ancestors"] = _attribute(s.get("pid"), memo)
    return {"host": host, "counters": counters, "wan4": ip["wan4"], "wan6": ip["wan6"], "tailscale": ip["tailscale"],
            "local_addrs": ip["all"], "containers": containers, "stats": stats, "sockets": sockets,
            "firewall": firewall, "errors": errors}


# ---------------------------------------------------------------- pm2


def find_pm2_home():
    """PM2_HOME of a live God Daemon owned by our own uid; None -> pm2 is never invoked."""
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return None
    for pid in pids:
        try:
            if os.stat("/proc/" + pid).st_uid != os.geteuid():
                continue
        except OSError:
            continue
        home = disc.pm2_home_from_cmdline((_read("/proc/%s/cmdline" % pid, 4096) or "").replace("\0", " "))
        if home and home.startswith("/") and "\n" not in home:
            return home
    return None


def collect_pm2(errors: list) -> list:
    """Whitelisted parse_pm2 output only; the raw jlist text (app env included) is dropped here."""
    home = find_pm2_home()
    if home is None:
        return []
    env = {"PM2_HOME": home, "HOME": os.path.dirname(home), "PATH": os.environ.get("PATH") or DEFAULT_PATH}
    rc, out = run_cmd("pm2_jlist", timeout=CMD_TIMEOUT, env=env)
    apps = disc.parse_pm2(out) if rc == 0 else None
    if apps is None:
        errors.append("pm2: jlist failed")
        return []
    return apps


# ---------------------------------------------------------------- config


def _checked(raw, key: str, ok, errors: list) -> list:
    """Comma list -> the items passing `ok`; any rejected item adds `config: bad <key>`."""
    items = [x.strip() for x in (raw or "").split(",") if x.strip()]
    good = [x for x in items if ok(x)]
    if len(good) != len(items):
        errors.append("config: bad " + key)
    return good


def load_config(env) -> dict:
    """Capacity env (DESIGN 3.5 table + P1 basis) -> cfg; bad values become fixed `config:` errors."""
    errors = []
    vhosts = _checked(env.get("MONITOR_CAPACITY_NGINX_VHOSTS") or DEFAULT_VHOSTS, "MONITOR_CAPACITY_NGINX_VHOSTS",
                      lambda p: p.startswith("/"), errors)
    shared = _checked(env.get("MONITOR_CAPACITY_SHARED"), "MONITOR_CAPACITY_SHARED", valid_name, errors)
    pg_user = (env.get("MONITOR_CAPACITY_PG_USER") or "").strip() or "postgres"
    if not valid_name(pg_user):
        errors.append("config: bad MONITOR_CAPACITY_PG_USER")
        pg_user = "postgres"
    extra = _checked(env.get("MONITOR_CAPACITY_EXTRA_PROBES"), "MONITOR_CAPACITY_EXTRA_PROBES", valid_host, errors)
    raw = (env.get("MONITOR_CAPACITY_SIZES_INTERVAL") or "").strip()
    sizes_interval = SIZES_INTERVAL
    if raw:
        if raw.isdigit() and int(raw) > 0:
            sizes_interval = int(raw)
        else:
            errors.append("config: bad MONITOR_CAPACITY_SIZES_INTERVAL")
    plan, plan_errors = disc.parse_plan(env)
    return {"vhosts": vhosts, "shared": shared, "pg_user": pg_user, "extra_probes": extra,
            "sizes_interval": sizes_interval, "plan": plan,
            "reservations": (env.get("MONITOR_CAPACITY_RESERVATIONS") or "").strip() or DEFAULT_RESERVATIONS,
            "errors": errors + plan_errors}


def load_reservations(path: str):
    """Owner's port-block file; missing = None (the page says "not configured")."""
    if not os.path.isfile(path):
        return None
    text = _read(path, MAX_RESERVATION_BYTES)
    return None if text is None else disc.parse_reservations(text)


# ---------------------------------------------------------------- probe layer


def _vhost_reader(budget: list):
    """Glob reader for expand_includes: regular files <= 512 KB, at most 200 files in total."""
    def read(pattern: str) -> list:
        out = []
        for path in sorted(glob.glob(pattern)):
            if budget[0] <= 0:
                break
            try:
                if not os.path.isfile(path) or os.path.getsize(path) > MAX_VHOST_BYTES:
                    continue
            except OSError:
                continue
            text = _read(path, MAX_VHOST_BYTES)
            if text is not None:
                budget[0] -= 1
                out.append(text)
        return out
    return read


def collect_probe(cfg: dict, fast: dict) -> dict:
    """vhosts -> sites, .bak count, PM2 apps, domain probes. Returns the probe part of the cache."""
    errors = []
    read = _vhost_reader([MAX_VHOST_FILES])
    texts = [disc.expand_includes(t, read) for pattern in cfg["vhosts"] for t in read(pattern)]
    cips = [x for c in fast["containers"] for x in c.get("ips") or ()]
    sites, failed = disc.parse_sites(texts, fast["local_addrs"], cips)
    if failed:
        errors.append("nginx: parse failed (%d files)" % failed)
    dirs = sorted({os.path.dirname(p) for p in cfg["vhosts"]})
    bak = len({p for d in dirs for p in glob.glob(os.path.join(d, "*.bak*"))})
    pm2 = collect_pm2(errors)
    probes = probe_all(probe_targets(sites, cfg["extra_probes"], fast["local_addrs"]))
    return {"sites": sites, "nginx_bak": bak, "pm2": pm2, "probes": probes, "probe_errors": errors}


# ---------------------------------------------------------------- sizes layer


def du_ok(path) -> bool:
    """Gate for every du / du_depth1 argument: is_du_path AND an existing directory."""
    return disc.is_du_path(path) and os.path.isdir(path)


def _du_bytes(text: str):
    try:
        return int(text.split()[0])
    except (IndexError, ValueError):
        return None


def _shared_dbs(containers: list, shared: list, pg_user: str, errors: list) -> list:
    dbs = []
    for c in containers:
        if c.get("name") not in shared:
            continue
        role = disc._role(c.get("image"))  # same image -> role rule as the document's `shared` list
        if role == "pg" and c.get("state") == "running":
            rc, out = run_cmd("pg_sizes", *pg_sizes_extra(c["name"], pg_user), timeout=CMD_TIMEOUT)
            if rc == 0:
                dbs.extend(disc.parse_pg_sizes(out))
            else:
                errors.append("sizes: pg failed")
        elif role == "mysql":
            for src, dst in c.get("mounts") or ():
                if dst != "/var/lib/mysql" or not du_ok(src):
                    continue
                rc, out = run_cmd("du_depth1", src, timeout=DU_TIMEOUT)
                if rc == 0:
                    dbs.extend(disc.parse_mysql_du(out, src))
                else:
                    errors.append("sizes: mysql du failed")
    return dbs


def collect_sizes(facts: dict, shared: list, pg_user: str, prev, errors: list) -> dict:
    """du per target path (120 s each, 600 s budget; over-budget paths keep their old value) + db sizes."""
    old = (prev if isinstance(prev, dict) else {}).get("paths") or {}
    paths, over, failed = {}, 0, 0
    start = time.monotonic()
    for p in [p for p in disc.du_targets(facts) if du_ok(p)]:
        left = DU_BUDGET - (time.monotonic() - start)
        size = None
        if left <= 0:
            over += 1
        else:
            rc, out = run_cmd("du", p, timeout=min(DU_TIMEOUT, left))
            size = _du_bytes(out) if rc == 0 else None
            failed += size is None
        if size is None and isinstance(old.get(p), int):
            size = old[p]
        if size is not None:
            paths[p] = size
    if over:
        errors.append("sizes: budget exceeded (%d paths)" % over)
    if failed:
        errors.append("sizes: du failed (%d paths)" % failed)
    return {"paths": paths, "dbs": _shared_dbs(facts.get("containers") or [], shared, pg_user, errors)}


# ---------------------------------------------------------------- main


def _facts(cfg: dict, fast: dict, cache: dict) -> dict:
    """build_doc facts (STEPS 3.9 schema) from this run's fast layer and the cached slow layers."""
    sizes = cache.get("sizes") if isinstance(cache.get("sizes"), dict) else {"paths": {}, "dbs": []}
    errors = (cfg["errors"] + fast["errors"] + list(cache.get("probe_errors") or ())
              + list(cache.get("sizes_errors") or ()))
    return {
        "host": fast["host"], "plan": cfg["plan"], "counters": fast["counters"],
        "tiers": {"probe_at": cache.get("probe_at"), "sizes_at": cache.get("sizes_at")},
        "wan4": fast["wan4"], "wan6": fast["wan6"], "tailscale": fast["tailscale"],
        "sites": cache.get("sites") or [], "probes": cache.get("probes") or {},
        "extra_probes": cfg["extra_probes"], "nginx_bak": cache.get("nginx_bak") or 0,
        "containers": fast["containers"], "stats": fast["stats"], "pm2": cache.get("pm2") or [],
        "sockets": fast["sockets"], "firewall": fast["firewall"], "shared_names": cfg["shared"],
        "sizes": sizes, "reservations": load_reservations(cfg["reservations"]), "errors": errors,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Read-only capacity collector")
    ap.add_argument("--print", dest="print_doc", action="store_true", help="print the document, do not push")
    ap.add_argument("--force", action="store_true", help="run the probe and sizes layers now")
    args = ap.parse_args(argv)
    env = os.environ
    url, auth, key = (env.get(k, "").strip() for k in ("MONITOR_URL", "MONITOR_TOKEN", "MONITOR_SERVER_KEY"))
    if not args.print_doc and not (url and auth and key):
        print("capacity: base collector env incomplete (see /etc/monitor-collect/env)", file=sys.stderr)
        return 1
    cfg = load_config(env)
    now = time.time()
    t0 = time.monotonic()
    fast = collect_fast()
    t_fast = time.monotonic() - t0
    path = cache_path()
    cache = load_cache(path)
    t_probe = t_sizes = False
    if tier_due(cache.get("probe_at"), PROBE_INTERVAL, now, args.force):
        t1 = time.monotonic()
        cache.update(collect_probe(cfg, fast), probe_at=int(now))
        t_probe = time.monotonic() - t1
    if tier_due(cache.get("sizes_at"), cfg["sizes_interval"], now, args.force):
        t1 = time.monotonic()
        sizes_errors = []
        facts = {"containers": fast["containers"], "pm2": cache.get("pm2") or [], "sites": cache.get("sites") or []}
        cache.update(sizes=collect_sizes(facts, cfg["shared"], cfg["pg_user"], cache.get("sizes"), sizes_errors),
                     sizes_errors=sizes_errors, sizes_at=int(now))
        t_sizes = time.monotonic() - t1
    if t_probe is not False or t_sizes is not False:
        try:
            save_cache(path, cache)
        except OSError:
            fast["errors"].append("cache: write failed")
    doc = disc.build_doc(_facts(cfg, fast, cache), int(now))
    if args.print_doc:
        print(json.dumps(doc, indent=2))
        return 0
    t1 = time.monotonic()
    rc = push(url, auth, key, doc)
    if rc != 0:
        return rc
    print(format_summary(fast=t_fast, probe=t_probe, sizes=t_sizes, push=time.monotonic() - t1,
                         projects=len(doc["projects"]), ports=len(doc["ports"]), errors=len(doc["errors"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
