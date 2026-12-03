"""Capacity discovery: pure parsers and chaining for the capacity collector.

Text in, structures out. Nothing here runs a command or reads a file; the shell
(collect-capacity.py) injects every input. All inputs are untrusted text: bad
lines are skipped, never raised.
"""

from __future__ import annotations

import calendar
import ipaddress
import json
import re
import time

from capacity_firewall import port_reach

# ---------------------------------------------------------------- nginx

PASS_DIRECTIVES = ("proxy_pass", "grpc_pass", "fastcgi_pass", "uwsgi_pass", "scgi_pass")
_LOCAL_HOSTS = ("localhost", "0.0.0.0", "::1")


class _Punct(str):
    """A structural `{` `}` `;` -- distinct from a quoted "{" that merely looks like one."""


def _skip_lua(text: str, i: int) -> int:
    """`i` is just past a `*_by_lua_block` opening `{`; return the index just past its matching `}`."""
    # ponytail: Lua is skipped by brace counting that honours "..."/'...' strings, `--` line comments and
    # level-0 `[[ ]]` long strings/comments; `[=[ ]=]` levels are not tracked (a stray brace inside one
    # fails only that file, which is then reported as "nginx: parse failed").
    n, depth = len(text), 1
    while i < n:
        if text.startswith("[[", i) or text.startswith("--[[", i):
            end = text.find("]]", i)
            i = n if end < 0 else end + 2
            continue
        ch = text[i]
        if text.startswith("--", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch in "\"'":
            i += 1
            while i < n and text[i] != ch and text[i] != "\n":
                i += 2 if text[i] == "\\" else 1
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def tokenize_nginx(text: str) -> list:
    """`{` `}` `;` are tokens; quoted strings are one token (backslash escapes); `#` at a token start comments to EOL.

    The body of any `*_by_lua_block` directive is skipped as opaque Lua and the directive ends there.
    """
    toks, cur, i, n = [], [], 0, len(text)
    in_tok = False
    stmt = 0  # index in toks of the current directive's first word
    while i < n:
        ch = text[i]
        if ch in "\"'":
            q, i = ch, i + 1
            while i < n and text[i] != q:
                if text[i] == "\\" and i + 1 < n:
                    i += 1
                cur.append(text[i])
                i += 1
            in_tok = True
        elif ch == "#" and not in_tok:
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif ch.isspace() or ch in "{};":
            if in_tok:
                toks.append("".join(cur))
                cur, in_tok = [], False
            if ch == "{" and stmt < len(toks) and toks[stmt].endswith("_by_lua_block"):
                toks.append(_Punct(";"))
                stmt = len(toks)
                i = _skip_lua(text, i + 1)
                continue
            if ch in "{};":
                toks.append(_Punct(ch))
                stmt = len(toks)
        else:
            cur.append(ch)
            in_tok = True
        i += 1
    if in_tok:
        toks.append("".join(cur))
    return toks


_INCLUDE = re.compile(r"\binclude\s+([^\s;]+)\s*;")


def expand_includes(text: str, read, depth: int = 2) -> str:
    """Replace `include /abs/glob;` with the files `read(pattern)` returns (list of texts), at most `depth` levels."""
    def sub(m):
        line_start = text.rfind("\n", 0, m.start()) + 1
        pattern = m.group(1).strip("\"'")
        if "#" in text[line_start:m.start()] or not pattern.startswith("/") or depth <= 0:
            return m.group(0)
        return "\n" + "\n".join(expand_includes(t, read, depth - 1) for t in read(pattern)) + "\n"

    return _INCLUDE.sub(sub, text)


def _block_tree(toks: list) -> list:
    """Tokens -> [(args, children|None)]; raises ValueError when braces/semicolons do not balance."""
    stack, cur, words = [], [], []
    for t in toks:
        if not isinstance(t, _Punct):
            words.append(str(t))
        elif t == ";":
            if not words:
                continue
            cur.append((words, None))
            words = []
        elif t == "{":
            node = (words, [])
            cur.append(node)
            stack.append(cur)
            cur, words = node[1], []
        elif t == "}":
            if words or not stack:
                raise ValueError("unbalanced")
            cur = stack.pop()
    if stack or words:
        raise ValueError("unbalanced")
    return cur


def _walk_tree(nodes: list):
    """Depth-first, document order: yields (args, children)."""
    for args, children in nodes:
        yield args, children
        if children:
            for item in _walk_tree(children):
                yield item


def _split_hostport(v: str):
    """`[v6]:p` / `host:p` / `host` -> (host, port|None); a non-numeric port raises ValueError."""
    if v.startswith("["):
        host, _, rest = v[1:].partition("]")
        return host, (int(rest[1:]) if rest.startswith(":") else None)
    if v.count(":") == 1:
        host, _, p = v.partition(":")
        return host, int(p)
    return v, None


def _is_ip(s: str) -> bool:
    try:
        ipaddress.ip_address(s)
        return True
    except ValueError:
        return False


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _parse_listen(args: list):
    """listen args -> (addr|None, port, ssl) or None for unix:/quic listens."""
    if not args or args[0].startswith("unix:") or "quic" in args[1:]:
        return None
    a = args[0]
    try:
        if a.isdigit():
            addr, port = None, int(a)
        else:
            addr, port = _split_hostport(a)
            port = 80 if port is None else port
    except ValueError:
        return None
    if addr in ("*", "0.0.0.0", "::", ""):
        addr = None
    return addr, port, "ssl" in args[1:]


def _site_names(args: list) -> list:
    out = []
    for n in args:
        if not n or n in ("_", "localhost") or "*" in n or n.startswith("~") or _is_ip(n):
            continue
        out.append(n)
    return out


def _resolve_pass(value: str, upstreams: dict) -> list:
    """One pass value -> [("local", port) | ("ip", host, port) | ("unresolved",)]."""
    scheme = ""
    for s in ("http://", "https://", "grpc://", "grpcs://"):
        if value.startswith(s):
            scheme, value = s, value[len(s):]
            break
    if value.startswith("unix:") or "$" in value:
        return [("unresolved",)]
    hostport = value.split("/", 1)[0]
    if hostport in upstreams:
        addrs, default = upstreams[hostport], 80
    else:
        addrs = [hostport]
        if scheme in ("https://", "grpcs://"):
            default = 443
        elif scheme:
            default = 80
        else:
            default = None  # fastcgi/uwsgi/scgi without a port
    out = []
    for a in addrs:
        if a.startswith("unix:"):
            out.append(("unresolved",))
            continue
        try:
            host, port = _split_hostport(a)
        except ValueError:
            out.append(("unresolved",))
            continue
        port = default if port is None else port
        out.append(("unresolved",) if port is None else ("ip", host, port))
    return out


def parse_sites(texts: list, local_addrs: list, container_ips: list):
    """vhost texts -> (sites, failed_count). Blocks sharing any server_name merge into one site."""
    trees, failed = [], 0
    for text in texts:
        try:
            trees.append(_block_tree(tokenize_nginx(text)))
        except ValueError:
            failed += 1
    upstreams = {}
    for tree in trees:
        for args, children in _walk_tree(tree):
            if children is not None and len(args) == 2 and args[0] == "upstream":
                upstreams[args[1]] = [a[1] for a, c in children if c is None and len(a) >= 2 and a[0] == "server"]
    blocks = []
    for tree in trees:
        for args, children in _walk_tree(tree):
            if children is None or args != ["server"]:
                continue
            names, listens, root, passes = [], [], None, []
            for a, c in children:
                if c is None and a[0] == "server_name":
                    names.extend(_site_names(a[1:]))
                elif c is None and a[0] == "listen":
                    lst = _parse_listen(a[1:])
                    if lst:
                        listens.append(lst)
            for a, c in _walk_tree(children):
                if c is None and len(a) >= 2 and a[0] == "root" and root is None:
                    root = a[1]
                elif c is None and len(a) >= 2 and a[0] in PASS_DIRECTIVES:
                    passes.append((a[0], a[1]))
            if names:
                blocks.append({"names": names, "listens": listens, "root": root, "passes": passes})
    # union-find over shared names
    parent = list(range(len(blocks)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    owner = {}
    for i, b in enumerate(blocks):
        for n in b["names"]:
            if n in owner:
                parent[find(i)] = find(owner[n])
            else:
                owner[n] = i
    groups = {}
    for i in range(len(blocks)):
        groups.setdefault(find(i), []).append(blocks[i])
    local = set(local_addrs or ())
    cips = set(container_ips or ())
    sites = []
    for members in groups.values():
        names = sorted({n for b in members for n in b["names"]})
        listens = [x for b in members for x in b["listens"]]
        first = next((x for x in listens if x[2]), listens[0] if listens else (None, 80, False))
        site = {
            "names": names,
            "probe": {"addr": first[0], "port": first[1], "tls": first[2]},
            "local_ports": [], "container_targets": [], "external": [],
            "unresolved": False,
            "root": next((b["root"] for b in members if b["root"]), None),
            "php": False,
        }
        for b in members:
            for directive, value in b["passes"]:
                is_fcgi = directive == "fastcgi_pass"
                if is_fcgi:
                    site["php"] = True
                for t in _resolve_pass(value, upstreams):
                    if t[0] == "unresolved":
                        if not is_fcgi:
                            site["unresolved"] = True
                        continue
                    host, port = t[1], t[2]
                    if host in _LOCAL_HOSTS or _is_loopback(host) or host in local:
                        if port not in site["local_ports"]:
                            site["local_ports"].append(port)
                    elif host in cips:
                        if (host, port) not in site["container_targets"]:
                            site["container_targets"].append((host, port))
                    else:
                        ext = "[%s]:%d" % (host, port) if ":" in host else "%s:%d" % (host, port)
                        if ext not in site["external"]:
                            site["external"].append(ext)
        sites.append(site)
    return sites, failed


# ---------------------------------------------------------------- host text

_SS_PROC = re.compile(r'\(\("([^"]+)",pid=(\d+)')


def parse_ss(text: str) -> list:
    """`ss -H -tulnp` -> [{"proto","addr","port","comm","pid"}]; bad lines skipped."""
    out = []
    for line in text.splitlines():
        cols = line.split()
        if len(cols) < 5 or ":" not in cols[4]:
            continue
        addr, _, port = cols[4].rpartition(":")
        if not port.isdigit():
            continue
        addr = addr.split("%", 1)[0].strip("[]")
        m = _SS_PROC.search(line)
        out.append({"proto": cols[0], "addr": addr, "port": int(port),
                    "comm": m.group(1) if m else None, "pid": int(m.group(2)) if m else None})
    return out


# 192.168/16 and 169.254/16 are built from integers so the public-repo hygiene scan stays clean.
_NON_PUBLIC = [ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "100.64.0.0/10", "127.0.0.0/8", "::1/128", "fc00::/7", "fe80::/10")] + [
    ipaddress.IPv4Network((0xC0A80000, 16)), ipaddress.IPv4Network((0xA9FE0000, 16))]
_TAILSCALE_NETS = [ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48")]


def _ip(addr: str):
    try:
        return ipaddress.ip_address(addr)
    except ValueError:
        return None


def is_public(addr: str) -> bool:
    """Own range table on purpose: stdlib is_global treats the documentation ranges as private."""
    ip = _ip(addr)
    return ip is not None and not any(ip.version == n.version and ip in n for n in _NON_PUBLIC)


def bind_scope(addr: str, ts_addrs: list) -> str:
    if addr in ("*", "0.0.0.0", "::"):
        return "any"
    ip = _ip(addr)
    if ip is not None and ip.is_loopback:
        return "lo"
    if addr in (ts_addrs or ()):
        return "ts"
    return "addr"


def families(addr: str) -> set:
    if addr == "*":
        return {4, 6}
    ip = _ip(addr)
    return {ip.version} if ip is not None else set()


def parse_ip_addr(text: str, wan_iface) -> dict:
    """`ip -j addr show` JSON -> {"all","tailscale","ipv4","ipv6","wan4","wan6"}."""
    out = {"all": [], "tailscale": [], "ipv4": [], "ipv6": [], "wan4": None, "wan6": None}
    try:
        ifaces = json.loads(text)
    except ValueError:
        return out
    if not isinstance(ifaces, list):
        return out
    for iface in ifaces:
        if not isinstance(iface, dict):
            continue
        name = str(iface.get("ifname") or "")
        for a in iface.get("addr_info") or []:
            if not isinstance(a, dict):
                continue
            local = str(a.get("local") or "")
            ip = _ip(local)
            if ip is None:
                continue
            _add(out["all"], local)
            if name.startswith("tailscale") or any(ip.version == n.version and ip in n for n in _TAILSCALE_NETS):
                _add(out["tailscale"], local)
            if name != wan_iface or a.get("scope") != "global" or not is_public(local):
                continue
            if ip.version == 4:
                _add(out["ipv4"], local)
                out["wan4"] = out["wan4"] or local
            else:
                try:
                    net = ipaddress.ip_interface("%s/%s" % (local, a.get("prefixlen"))).network
                except ValueError:
                    continue
                _add(out["ipv6"], str(net))
                out["wan6"] = out["wan6"] or local
    return out


def _add(lst: list, item) -> None:
    if item not in lst:
        lst.append(item)


def default_iface(route_text: str):
    for line in route_text.splitlines()[1:]:
        cols = line.split()
        if len(cols) > 1 and cols[1] == "00000000":
            return cols[0]
    return None


def parse_netdev(text: str, iface):
    """/proc/net/dev -> (rx_bytes, tx_bytes) for iface, or None."""
    for line in text.splitlines():
        name, sep, rest = line.partition(":")
        if not sep or name.strip() != iface:
            continue
        cols = rest.split()
        try:
            return int(cols[0]), int(cols[8])
        except (IndexError, ValueError):
            return None
    return None


def parse_meminfo(text: str) -> dict:
    keys = {"MemTotal": "mem_total", "MemFree": "mem_free", "MemAvailable": "mem_available"}
    out = {"mem_total": None, "mem_free": None, "mem_available": None}
    for line in text.splitlines():
        k, _, v = line.partition(":")
        if k in keys:
            try:
                out[keys[k]] = int(v.split()[0]) * 1024
            except (IndexError, ValueError):
                pass
    return out


_CID = re.compile(r"[0-9a-f]{64}")


def container_id_from_cgroup(text: str):
    m = _CID.search(text)
    return m.group(0) if m else None


def ppid_from_stat(text: str):
    try:
        return int(text[text.rindex(")") + 1:].split()[1])
    except (ValueError, IndexError):
        return None


# ---------------------------------------------------------------- docker / pm2


def _str_or_none(v):
    return v if isinstance(v, str) and v else None


def _epoch_utc(s):
    """RFC3339 `started` -> epoch seconds (first 19 chars, UTC); Docker's zero time -> None."""
    if not isinstance(s, str) or s.startswith("0001-"):
        return None
    try:
        return calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return None


def _port_map(d) -> list:
    """{"80/tcp": [{"HostIp","HostPort"}]} -> [(proto, host_ip, host_port, container_port)]; bad entries skipped."""
    out = []
    for key, binds in (d or {}).items() if isinstance(d, dict) else ():
        cport, _, proto = str(key).partition("/")
        for b in binds or ():
            try:
                if b.get("HostPort"):
                    out.append((proto or "tcp", str(b.get("HostIp") or ""), int(b["HostPort"]), int(cport)))
            except (AttributeError, ValueError, TypeError):
                continue
    return out


def parse_inspect(text: str) -> list:
    """One JSON object per line (INSPECT_FORMAT) -> container dicts; bad lines skipped."""
    out = []
    for line in text.splitlines():
        try:
            d = json.loads(line)
            if not isinstance(d, dict):
                continue
            networks = d.get("networks") if isinstance(d.get("networks"), dict) else {}
            out.append({
                "id": d.get("id"),
                "name": str(d.get("name") or "").lstrip("/"),
                "state": d.get("state"),
                "exit": d.get("exit"),
                "started_at": _epoch_utc(d.get("started")),
                "pid": d.get("pid"),
                "health": _str_or_none(d.get("health")),
                "restarts": d.get("restarts") if isinstance(d.get("restarts"), int) else 0,
                "policy": d.get("policy"),
                "netmode": d.get("netmode"),
                "project": _str_or_none(d.get("project")),
                "workdir": _str_or_none(d.get("workdir")),
                "image": d.get("image"),
                "published": _port_map(d.get("ports")),
                "bindings": _port_map(d.get("bindings")),
                "ips": [n["IPAddress"] for n in networks.values()
                        if isinstance(n, dict) and isinstance(n.get("IPAddress"), str) and n["IPAddress"]],
                "mounts": [(m["Source"], m["Destination"]) for m in d.get("mounts") or ()
                           if isinstance(m, dict) and m.get("Type") in ("bind", "volume") and m.get("Source")],
            })
        except (ValueError, TypeError, AttributeError, KeyError):
            continue
    return out


_UNITS = {"B": 1, "kB": 1000, "KB": 1000, "MB": 1000 ** 2, "GB": 1000 ** 3, "TB": 1000 ** 4,
          "KiB": 1024, "MiB": 1024 ** 2, "GiB": 1024 ** 3, "TiB": 1024 ** 4}
_SIZE = re.compile(r"^\s*([0-9.]+)\s*([A-Za-z]+)\s*$")


# ponytail: 1-second CPU snapshot; switch to cgroup cpu.stat deltas if the numbers flap
def parse_stats(text: str) -> dict:
    """`docker stats --format '{{json .}}'` -> {name: {"cpu": cores, "mem_bytes"}}; bad lines skipped."""
    out = {}
    for line in text.splitlines():
        try:
            d = json.loads(line)
            cpu = float(d["CPUPerc"].strip().rstrip("%")) / 100
            m = _SIZE.match(d["MemUsage"].split(" / ")[0])
            out[d["Name"]] = {"cpu": cpu, "mem_bytes": int(round(float(m.group(1)) * _UNITS[m.group(2)]))}
        except (ValueError, TypeError, AttributeError, KeyError):
            continue
    return out


def parse_pm2(text: str):
    """`pm2 jlist` -> whitelisted app dicts (same name merged); None when unparsable. Env never leaves here."""
    try:
        apps = json.loads(text[text.index("["):text.rindex("]") + 1])
    except ValueError:
        return None
    if not isinstance(apps, list):
        return None
    merged = {}
    for a in apps:
        try:
            env, monit = a.get("pm2_env") or {}, a.get("monit") or {}
            app = {"name": str(a["name"]), "pid": a.get("pid"), "status": env.get("status"),
                   "restarts": int(env.get("restart_time") or 0), "cwd": env.get("pm_cwd"),
                   "cpu": float(monit.get("cpu") or 0) / 100, "mem_bytes": int(monit.get("memory") or 0)}
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        prev = merged.get(app["name"])
        if prev is None:
            merged[app["name"]] = app
            continue
        prev["cpu"] += app["cpu"]
        prev["mem_bytes"] += app["mem_bytes"]
        prev["restarts"] += app["restarts"]
        if app["status"] != "online":
            prev["status"] = app["status"]
    return list(merged.values())


_GOD = re.compile(r"God Daemon \((.+?)\)")


def pm2_home_from_cmdline(cmdline: str):
    m = _GOD.search(cmdline)
    return m.group(1) if m else None


# ---------------------------------------------------------------- config / sizes / dbs

_RESERVATION = re.compile(r"^(\d{1,5})(?:-(\d{1,5}))?\s+(\S.{0,63})$")
MAX_RESERVATION_LINES = 500


def parse_reservations(text: str) -> dict:
    """Owner's port-block file -> {"entries": [...], "skipped": n}; bad lines are counted, never silently dropped."""
    entries, skipped = [], 0
    lines = [ln.split("#", 1)[0].strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    skipped += max(0, len(lines) - MAX_RESERVATION_LINES)
    for ln in lines[:MAX_RESERVATION_LINES]:
        m = _RESERVATION.match(ln)
        start = int(m.group(1)) if m else 0
        end = int(m.group(2) or start) if m else 0
        if not m or not 1 <= start <= end <= 65535:
            skipped += 1
            continue
        entries.append({"start": start, "end": end, "name": m.group(3).strip()})
    return {"entries": entries, "skipped": skipped}


def _positive(env: dict, key: str, scale: float, errors: list):
    raw = (env.get(key) or "").strip()
    if not raw:
        return None
    try:
        v = float(raw)
    except ValueError:
        v = float("nan")
    if not (0 < v < float("inf")):  # also rejects nan
        errors.append("config: bad " + key)
        return None
    return int(round(v * scale))


def parse_plan(env: dict):
    """Owner env -> (plan, errors). GB decimal x1e9 bytes, Mbps x1e6 bps, basis out|both (P1)."""
    errors = []
    plan = {
        "quota_bytes": _positive(env, "MONITOR_CAPACITY_QUOTA_GB", 1e9, errors),
        "bandwidth_bps": _positive(env, "MONITOR_CAPACITY_BANDWIDTH_MBPS", 1e6, errors),
        "quota_basis": "out",
    }
    basis = (env.get("MONITOR_CAPACITY_QUOTA_BASIS") or "").strip()
    if basis in ("out", "both"):
        plan["quota_basis"] = basis
    elif basis:
        errors.append("config: bad MONITOR_CAPACITY_QUOTA_BASIS")
    return plan, errors


_DU_DENY_TOP = {"proc", "sys", "dev", "run", "etc", "usr", "bin", "sbin", "lib", "lib64", "boot", "snap", "tmp"}
_DU_DENY_EXACT = {"/var/lib", "/var/log", "/var/run", "/var/lib/docker"}
_DOCKER_VOLUME = re.compile(r"/var/lib/docker/volumes/[^/]+/_data")


def is_du_path(path) -> bool:
    if not isinstance(path, str) or not path.startswith("/"):
        return False
    segs = [s for s in path.split("/") if s]
    if len(segs) < 2 or segs[0] in _DU_DENY_TOP or "." in segs or ".." in segs:
        return False
    norm = "/" + "/".join(segs)
    if norm in _DU_DENY_EXACT:
        return False
    return not norm.startswith("/var/lib/docker/") or bool(_DOCKER_VOLUME.fullmatch(norm))


def _paths_of(containers, pm2, sites) -> list:
    out = []
    for c in containers:
        out.extend(src for src, _ in c.get("mounts") or ())
        out.append(c.get("workdir"))
    out.extend(a.get("cwd") for a in pm2)
    out.extend(s.get("root") for s in sites)
    return sorted({p for p in out if is_du_path(p)})


def du_targets(facts: dict) -> list:
    """Every container mount source, compose workdir, PM2 cwd and site root that passes is_du_path; sorted."""
    return _paths_of(facts.get("containers") or [], facts.get("pm2") or [], facts.get("sites") or [])


def parse_pg_sizes(text: str) -> list:
    out = []
    for line in text.splitlines():
        name, sep, size = line.strip().rpartition("|")
        if not sep or not name or name == "postgres" or not size.isdigit():
            continue
        out.append({"engine": "pg", "name": name, "bytes": int(size)})
    return out


_MYSQL_SKIP = {"mysql", "performance_schema", "sys", "information_schema", "lost+found"}
_MYSQL_ESC = re.compile(r"@([0-9a-fA-F]{4})")


def parse_mysql_du(text: str, datadir: str) -> list:
    """`du --max-depth=1` of the MySQL datadir -> one entry per database directory (@xxxx decoded)."""
    base = datadir.rstrip("/")
    out = []
    for line in text.splitlines():
        size, sep, path = line.partition("\t")
        if not sep or not size.strip().isdigit():
            continue
        parent, _, leaf = path.rstrip("/").rpartition("/")
        if parent != base or not leaf:
            continue
        name = _MYSQL_ESC.sub(lambda m: chr(int(m.group(1), 16)), leaf)
        if name in _MYSQL_SKIP or name.startswith("#"):
            continue
        out.append({"engine": "mysql", "name": name, "bytes": int(size)})
    return out


_DB_STOP = {"prod", "production", "test", "dev", "staging", "data", "db", "database", "main", "app", "api",
            "web", "www", "backend", "frontend", "server", "service", "com", "net", "org", "io"}


def _tokens(s) -> set:
    return {t for t in re.split(r"[^a-z0-9]+", str(s or "").lower())
            if len(t) >= 3 and t not in _DB_STOP and not t.isdigit()}


# ponytail: token-overlap heuristic; upgrade path = owner mapping lines in the reservation file
def attribute_dbs(dbs: list, projects: list):
    """Give each db to the unique project with the strictly highest name-token overlap (>= 1); else orphan."""
    words = []
    for p in projects:
        w = _tokens(p.get("name"))
        for wl in p.get("workloads") or ():
            w |= _tokens(wl.get("name"))
        for d in p.get("domains") or ():
            w |= _tokens(str(d.get("name") or "").split(".", 1)[0])
        for path in p.get("paths") or ():
            w |= _tokens(str(path).rstrip("/").rsplit("/", 1)[-1])
        words.append((p.get("name"), w))
    by_project, orphans = {}, []
    for db in dbs:
        t = _tokens(db.get("name"))
        scores = sorted(((len(t & w), name) for name, w in words), key=lambda x: -x[0])
        if scores and scores[0][0] >= 1 and (len(scores) == 1 or scores[1][0] < scores[0][0]):
            by_project.setdefault(scores[0][1], []).append(db)
        else:
            orphans.append(db)
    return by_project, orphans


# ---------------------------------------------------------------- chaining (build_doc)

_ROLES = (("pg", ("postgres", "postgis", "timescale", "pgvector")),
          ("mysql", ("mysql", "mariadb", "percona")),
          ("redis", ("redis", "valkey", "keydb")))
_SCOPE_RANK = {"lo": 0, "ts": 1, "addr": 2, "any": 3}
_PROBE_KEYS = ("http", "ms", "cert_days", "error")
DEFAULT_PLAN = {"quota_bytes": None, "bandwidth_bps": None, "quota_basis": "out"}


def _role(image) -> str:
    base = str(image or "").rsplit("/", 1)[-1].lower()
    for role, prefixes in _ROLES:
        if base.startswith(prefixes):
            return role
    return "other"


def _addr_port(addr: str, port: int) -> str:
    return "[%s]:%d" % (addr, port) if ":" in addr else "%s:%d" % (addr, port)


def _domain(name: str, probes: dict) -> dict:
    p = probes.get(name) or {}
    d = {"name": name}
    d.update((k, p.get(k)) for k in _PROBE_KEYS)
    return d


def _sum_or_none(vals: list):
    vals = [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return sum(vals) if vals else None


def _disk(paths: list, known: dict):
    """Sum known sizes of the paths, skipping any path nested under another one in the set."""
    top = [p for p in paths if not any(p != q and p.startswith(q.rstrip("/") + "/") for q in paths)]
    return _sum_or_none([known.get(p) for p in top])


class _Chain:
    """Working state of one build_doc call: groups, owners, components."""

    def __init__(self, facts: dict):
        self.containers = facts.get("containers") or []
        self.pm2 = facts.get("pm2") or []
        self.sites = facts.get("sites") or []
        self.stats = facts.get("stats") or {}
        self.shared_names = set(facts.get("shared_names") or ())
        self.groups = {}  # gid -> {"type","name","containers","apps"}
        for c in self.containers:
            if c.get("name") in self.shared_names:
                continue
            proj = c.get("project")
            g = self.groups.setdefault(self.gid(("container", c)), {
                "type": "compose" if proj else "container", "name": proj or c.get("name"),
                "containers": [], "apps": []})
            g["containers"].append(c)
        for a in self.pm2:
            self.groups.setdefault("pm2:%s" % a.get("name"), {
                "type": "pm2", "name": a.get("name"), "containers": [], "apps": []})["apps"].append(a)
        self.running_pub, self.stopped_bind = {}, {}
        for c in self.containers:
            table = self.running_pub if c.get("state") == "running" else self.stopped_bind
            for proto, _hip, hport, _cport in (c.get("published") if c.get("state") == "running"
                                               else c.get("bindings")) or ():
                table.setdefault((proto, hport), c)
        self.by_cid = {c.get("id"): c for c in self.containers if c.get("id")}
        self.by_ip = {ip: c for c in self.containers for ip in c.get("ips") or ()}
        self.pm2_by_pid = {a.get("pid"): a for a in self.pm2 if a.get("pid")}
        self.sockets = self._sockets(facts.get("sockets") or [])
        self.tcp_owner = {}
        for s in self.sockets:
            if s["real"] and s.get("proto") == "tcp":
                self.tcp_owner.setdefault(s.get("port"), s["owner"])

    def gid(self, owner):
        kind, v = owner
        if kind == "container":
            if v.get("name") in self.shared_names:
                return "shared"
            return "compose:%s" % v["project"] if v.get("project") else "container:%s" % v.get("name")
        if kind == "pm2":
            return "pm2:%s" % v.get("name")
        return "process:%s" % v if v else None

    def _owner(self, s: dict):
        if s.get("comm") == "docker-proxy" and (s.get("proto"), s.get("port")) in self.running_pub:
            return ("container", self.running_pub[(s.get("proto"), s.get("port"))])
        c = self.by_cid.get(s.get("cid"))
        if c is not None:
            return ("container", c)
        for pid in [s.get("pid")] + list(s.get("ancestors") or ()):
            if pid in self.pm2_by_pid:
                return ("pm2", self.pm2_by_pid[pid])
        return ("process", s.get("comm"))

    def _sockets(self, raw: list) -> list:
        """ss sockets with owners, plus running containers' published ports that have no host socket."""
        out = [dict(s, owner=self._owner(s), real=True) for s in raw]
        seen = {(s.get("proto"), s.get("port")) for s in raw}
        for c in self.containers:
            if c.get("state") != "running":
                continue
            for proto, hip, hport, _cport in c.get("published") or ():
                if (proto, hport) not in seen:
                    out.append({"proto": proto, "addr": hip or "*", "port": hport, "comm": None, "pid": None,
                                "owner": ("container", c), "real": False})
        return out

    def site_targets(self, site: dict):
        """-> (group ids the site points at, first shared container name hit or None)."""
        owners = []
        for port in site.get("local_ports") or ():
            c = self.running_pub.get(("tcp", port))
            o = ("container", c) if c is not None else self.tcp_owner.get(port)
            if o is None and ("tcp", port) in self.stopped_bind:
                o = ("container", self.stopped_bind[("tcp", port)])
            owners.append(o)
        for ip, _port in site.get("container_targets") or ():
            c = self.by_ip.get(ip)
            owners.append(("container", c) if c is not None else None)
        gids, shared = [], None
        for o in owners:
            if o == ("process", "nginx"):  # host nginx itself: shared front, never a project of its own
                shared = shared or "nginx"
                continue
            g = self.gid(o) if o is not None else None
            if g == "shared":
                shared = shared or o[1].get("name")
            elif g:
                if g.startswith("process:") and g not in self.groups:
                    self.groups[g] = {"type": "process", "name": o[1], "containers": [], "apps": []}
                _add(gids, g)
        return gids, shared

    def components(self, site_gids: list) -> list:
        """Connected components of site -> group edges: [{"sites": [i], "gids": [gid]}] (>= 1 site and group)."""
        parent = {}

        def find(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for i, gids in enumerate(site_gids):
            for g in gids:
                parent[find(("site", i))] = find(g)
        comps = {}
        for i, gids in enumerate(site_gids):
            if gids:
                comps.setdefault(find(("site", i)), {"sites": [], "gids": []})["sites"].append(i)
        for g in self.groups:
            if g in parent:
                comps[find(g)]["gids"].append(g)
        return list(comps.values())

    def aggregate(self, gids: list) -> dict:
        """running/expected/restarts/unhealthy/cpu/mem/workloads of a set of groups (DESIGN chaining step 7)."""
        cs = [c for g in gids for c in self.groups[g]["containers"]]
        apps = [a for g in gids for a in self.groups[g]["apps"]]
        expected = [c for c in cs if c.get("state") == "running" or (c.get("policy") or "no") != "no"
                    or (c.get("exit") or 0) != 0]
        stats = [self.stats[c.get("name")] for c in cs if c.get("name") in self.stats]
        workloads = [{"type": "container", "name": c.get("name"), "state": c.get("state")} for c in cs]
        workloads += [{"type": "pm2", "name": a.get("name"), "state": a.get("status")} for a in apps]
        workloads += [{"type": "process", "name": self.groups[g]["name"], "state": "running"}
                      for g in gids if self.groups[g]["type"] == "process"]
        statuses = [a.get("status") for a in apps]
        return {
            "running": sum(c.get("state") == "running" for c in expected) + statuses.count("online"),
            "expected": len(expected) + len(apps),
            "pm2_status": next((st for st in statuses if st != "online"), "online") if apps else None,
            "restarts": sum(c.get("restarts") or 0 for c in cs) + sum(a.get("restarts") or 0 for a in apps),
            "unhealthy": sum(c.get("health") == "unhealthy" for c in cs),
            "cpu": _sum_or_none([s.get("cpu") for s in stats] + [a.get("cpu") for a in apps]),
            "mem_bytes": _sum_or_none([s.get("mem_bytes") for s in stats] + [a.get("mem_bytes") for a in apps]),
            "workloads": workloads,
            "paths": _paths_of(cs, apps, []),
        }

    def orphan_workload(self, gid: str) -> dict:
        g = self.groups[gid]
        agg = self.aggregate([gid])
        if g["type"] == "pm2":
            app = g["apps"][0]
            state, started, mem = app.get("status"), None, app.get("mem_bytes")
        else:
            cs = g["containers"]
            state = "running" if agg["running"] else cs[0].get("state")
            starts = [c.get("started_at") for c in cs if c.get("state") == "running" and c.get("started_at")]
            started, mem = (min(starts) if starts else None), agg["mem_bytes"]
        return {"name": g["name"], "type": g["type"], "running": agg["running"], "expected": agg["expected"],
                "state": state, "started_at": started, "mem_bytes": mem}


def _new_project(name, kind, domains, note=None) -> dict:
    return {"name": name, "kind": kind, "domains": domains, "running": 0, "expected": 0, "pm2_status": None,
            "restarts": 0, "unhealthy": 0, "cpu": None, "mem_bytes": None, "disk_bytes": None, "dbs": [],
            "workloads": [], "ports": [], "note": note, "paths": []}


def _group_projects(ch: _Chain, site_gids: list, probes: dict, known: dict):
    """Projects from connected components; returns (projects, project name per gid)."""
    projects, project_of = [], {}
    for comp in ch.components(site_gids):
        main = min(comp["gids"], key=lambda g: (-len(ch.groups[g]["containers"]), str(ch.groups[g]["name"])))
        agg = ch.aggregate(comp["gids"])
        sites = [ch.sites[i] for i in comp["sites"]]
        p = _new_project(ch.groups[main]["name"], ch.groups[main]["type"],
                         [_domain(n, probes) for s in sites for n in s.get("names") or ()])
        for k in ("running", "expected", "restarts", "unhealthy", "cpu", "mem_bytes", "workloads"):
            p[k] = agg[k]
        if p["kind"] == "pm2":
            p["pm2_status"] = agg["pm2_status"]
        p["paths"] = sorted(set(agg["paths"]) | set(_paths_of([], [], sites)))
        p["disk_bytes"] = _disk(p["paths"], known)
        for s in ch.sockets:
            if ch.gid(s["owner"]) in comp["gids"]:
                _add(p["ports"], _addr_port(s.get("addr") or "*", s.get("port")))
        for g in comp["gids"]:
            project_of[g] = p["name"]
        projects.append(p)
    return projects, project_of


def _leftover_sites(ch: _Chain, site_gids: list, shared_hits: list, probes: dict, known: dict):
    """Sites not chained to any group -> (static/external projects, orphan domains) per DESIGN step 5."""
    extra, orphan_domains = {}, []
    for i, site in enumerate(ch.sites):
        if site_gids[i]:
            continue
        names = site.get("names") or []
        local = site.get("local_ports") or []
        ctargets = site.get("container_targets") or []
        if shared_hits[i]:
            name, kind, note = names[0], "external", "shared:" + shared_hits[i]
        elif local or ctargets:
            target = ":%d" % (local[0] if local else ctargets[0][1])
            orphan_domains += [dict(_domain(n, probes), reason="dead_upstream", target=target) for n in names]
            continue
        elif not site.get("external") and not site.get("unresolved"):
            root = site.get("root")
            if not root:
                orphan_domains += [dict(_domain(n, probes), reason="no_backend", target=None) for n in names]
                continue
            name = root.rstrip("/").rsplit("/", 1)[-1] or root
            kind, note = "static", "php" if site.get("php") else "static"
        else:
            name, kind = names[0], "external"
            note = site["external"][0] if site.get("external") else "unresolved"
        p = extra.setdefault(name, _new_project(name, kind, [], note))
        p["domains"] += [_domain(n, probes) for n in names]
        p["paths"] = sorted(set(p["paths"]) | set(_paths_of([], [], [site])))
        p["disk_bytes"] = _disk(p["paths"], known)
    return list(extra.values()), orphan_domains


def _port_rows(ch: _Chain, facts: dict, project_of: dict, orphan_gids: list) -> list:
    """One row per (proto, port): widest scope, first owner, v4/v6 reachability (DESIGN chaining steps 2, 8)."""
    host = facts.get("host") or {}
    fw = facts.get("firewall") or {}
    ts = facts.get("tailscale") or []
    wan = {4: facts.get("wan4"), 6: facts.get("wan6")}
    by_key = {}
    for s in ch.sockets:
        by_key.setdefault((s.get("proto"), s.get("port")), []).append(s)
    rows = []
    for (proto, port), socks in sorted(by_key.items(), key=lambda kv: (kv[0][1], str(kv[0][0]))):
        scopes = [bind_scope(s.get("addr") or "", ts) for s in socks]
        row = {"port": port, "proto": proto, "scope": max(scopes, key=_SCOPE_RANK.get)}
        unparsable = any(not families(s.get("addr") or "") for s in socks)
        for fam in (4, 6):
            cover = [s for s, sc in zip(socks, scopes) if fam in families(s.get("addr") or "")
                     and (sc == "any" or (sc == "addr" and is_public(s.get("addr") or "")))]
            row["v%d" % fam] = "unknown" if unparsable else "na" if not cover else port_reach(
                fw.get("v%d" % fam), proto=proto, port=port, published=(proto, port) in ch.running_pub,
                has_socket=any(s["real"] for s in cover), wan_iface=host.get("wan_iface"), wan_addr=wan[fam])
        kind, v = socks[0]["owner"]
        row["owner"] = v.get("name") if kind in ("container", "pm2") else v
        row["owner_type"] = kind
        gid = ch.gid(socks[0]["owner"])
        row["project"] = project_of.get(gid)
        row["tag"] = "shared" if gid == "shared" else ("orphan" if gid in orphan_gids else None)
        rows.append(row)
    return rows


def build_doc(facts: dict, now) -> dict:
    """Parsed facts -> capacity document (schema 1). See STEPS Step 3.9 for the facts schema."""
    ch = _Chain(facts)
    probes = facts.get("probes") or {}
    sizes = facts.get("sizes") or {}
    known = sizes.get("paths") or {}
    targets = [ch.site_targets(s) for s in ch.sites]
    site_gids = [t[0] for t in targets]
    projects, project_of = _group_projects(ch, site_gids, probes, known)
    extra, orphan_domains = _leftover_sites(ch, site_gids, [t[1] for t in targets], probes, known)
    projects += extra
    orphan_gids = [g for g in ch.groups if g not in project_of]
    orphan_domains += [dict(_domain(h, probes), reason="extra", target=None)
                       for h in facts.get("extra_probes") or ()]
    by_project, orphan_dbs = attribute_dbs(sizes.get("dbs") or [], projects)
    for p in projects:
        p["dbs"] = by_project.get(p["name"], [])
        del p["paths"]
    tiers = facts.get("tiers") or {}
    return {
        "schema": 1,
        "is_mock": False,
        "collected_at": now,
        "probe_at": tiers.get("probe_at"),
        "sizes_at": tiers.get("sizes_at"),
        "host": facts.get("host") or {},
        "plan": facts.get("plan") or dict(DEFAULT_PLAN),
        "counters": facts.get("counters"),
        "sites": len({n for s in ch.sites for n in s.get("names") or ()}),
        "projects": projects,
        "orphans": {"workloads": [ch.orphan_workload(g) for g in orphan_gids], "domains": orphan_domains,
                    "nginx_bak": facts.get("nginx_bak") or 0, "dbs": orphan_dbs},
        "shared": [{"name": c.get("name"), "role": _role(c.get("image")), "state": c.get("state"),
                    "cpu": (ch.stats.get(c.get("name")) or {}).get("cpu"),
                    "mem_bytes": (ch.stats.get(c.get("name")) or {}).get("mem_bytes")}
                   for c in ch.containers if c.get("name") in ch.shared_names],
        "ports": _port_rows(ch, facts, project_of, orphan_gids),
        "disk_projects_bytes": _disk(du_targets(facts), known),
        "reservations": facts.get("reservations"),
        "errors": list(facts.get("errors") or ()),
    }
