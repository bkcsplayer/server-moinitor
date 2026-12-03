"""Self-check for capacity_discovery: parsers, chaining and document assembly.

Run: python agent/test_capacity_discovery.py

Fixtures are synthetic (placeholder addresses and Mock- names only). Expected
values are the literals pinned in STEPS.md Ticket 3 (plus DESIGN.md Amendment A3), never recomputed from the
implementation.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from capacity_discovery import (  # noqa: E402
    attribute_dbs, build_doc, du_targets, is_du_path, parse_mysql_du, parse_pg_sizes, parse_plan, parse_reservations,
    bind_scope, container_id_from_cgroup, default_iface, expand_includes, families, is_public,
    parse_inspect, parse_ip_addr, parse_meminfo, parse_netdev, parse_pm2, parse_sites, parse_ss, parse_stats,
    pm2_home_from_cmdline, ppid_from_stat, tokenize_nginx,
)
from capacity_firewall import parse_save  # noqa: E402
from test_capacity_firewall import V4, V6  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))

NGINX = """upstream mock_api { server 127.0.0.1:5860; }
server { listen 80; listen [::]:80; server_name crm.example.com www.crm.example.com; return 301 https://$host$request_uri; }
server { listen 443 ssl http2; listen [::]:443 ssl http2; server_name crm.example.com www.crm.example.com; root /www/wwwroot/crm.example.com; # proxy_pass http://127.0.0.1:9999;
include /fake/proxy/crm/*.conf; location /api/ { proxy_pass http://mock_api; } }
"""


def reader(p):
    return ["location / { proxy_pass http://127.0.0.1:5861; }"] if p == "/fake/proxy/crm/*.conf" else []


def one_site(body):
    sites, failed = parse_sites(["server { server_name x.example.com; location / { %s } }" % body], [], [])
    assert failed == 0 and len(sites) == 1, (failed, sites)
    return sites[0]


def test_tokenize_nginx():
    assert tokenize_nginx('a "b;c" d; # x') == ["a", "b;c", "d", ";"]


# Lua lines carry no `;` and hold braces/quotes inside strings, comments and long brackets.
LUA_SITE = """server { server_name lua.example.com;
    set_by_lua_block $mock_flag {
        local t = { a = "}", b = '{' }
        local s = [[ } } ]]
        -- a comment with } and "
        if t.a then
            return "1"
        end
    }
    location / {
        content_by_lua_block {
            ngx.say("{")
        }
        proxy_pass http://127.0.0.1:5862;
    }
}
"""


def test_parse_sites_lua_block_is_opaque():
    sites, failed = parse_sites([LUA_SITE], [], [])
    assert failed == 0, failed
    assert [s["names"] for s in sites] == [["lua.example.com"]], sites
    assert sites[0]["local_ports"] == [5862]
    # the same body arriving through an include (well-known snippet shape)
    inc = "server { server_name lua2.example.com; include /fake/well-known/*.conf; location / { proxy_pass http://127.0.0.1:5863; } }"
    snippet = "set_by_lua_block $mock_x {\n    local v = ngx.var.uri\n    return v\n}\n"
    sites, failed = parse_sites([expand_includes(inc, lambda p: [snippet])], [], [])
    assert failed == 0 and sites[0]["local_ports"] == [5863], (failed, sites)


def test_parse_sites_quoted_braces_are_not_structure():
    text = ("log_format mock_total escape=json '{'\n    '\"k\": \"$v\",'\n    '\"n\": $n'\n    '}';\n"
            "server { server_name q.example.com; location / { proxy_pass http://127.0.0.1:5864; } }")
    sites, failed = parse_sites([text], [], [])
    assert failed == 0, failed
    assert [s["local_ports"] for s in sites] == [[5864]], sites


def test_expand_includes():
    out = expand_includes(NGINX, reader)
    assert "proxy_pass http://127.0.0.1:5861;" in out
    assert "include /fake/proxy/crm/*.conf;" not in out
    rel = "server { include proxy/rel.conf; }"
    assert expand_includes(rel, reader) == rel
    loop = expand_includes("include /loop/*.conf;", lambda p: ["include /loop/*.conf;"])
    assert loop.count("include /loop/*.conf;") == 1, loop


def test_parse_sites_merges_by_name():
    sites, failed = parse_sites([expand_includes(NGINX, reader)], [], [])
    assert failed == 0
    assert len(sites) == 1, sites
    s = sites[0]
    assert s["names"] == ["crm.example.com", "www.crm.example.com"]
    assert s["probe"] == {"addr": None, "port": 443, "tls": True}
    assert s["local_ports"] == [5861, 5860]
    assert 9999 not in s["local_ports"]
    assert s["php"] is False
    assert s["root"] == "/www/wwwroot/crm.example.com"

    assert one_site("proxy_pass http://$up;")["unresolved"] is True
    assert one_site("proxy_pass http://203.0.113.50:8080;")["external"] == ["203.0.113.50:8080"]
    php = one_site("fastcgi_pass unix:/x.sock;")
    assert php["php"] is True and php["unresolved"] is False

    sites, failed = parse_sites(["server {"], [], [])
    assert failed == 1 and sites == []


SS = """tcp   LISTEN 0      128          0.0.0.0:22        0.0.0.0:*    users:(("sshd",pid=812,fd=3))
tcp   LISTEN 0      128             [::]:22           [::]:*    users:(("sshd",pid=812,fd=4))
tcp   LISTEN 0      4096               *:5841              *:*    users:(("mock-app",pid=2100,fd=7))
udp   UNCONN 0      0      127.0.0.53%lo:53        0.0.0.0:*    users:(("systemd-resolve",pid=600,fd=13))
tcp   LISTEN 0      511            [::1]:6379           [::]:*    users:(("docker-proxy",pid=3300,fd=4))
tcp   LISTEN 0      128          0.0.0.0:8888        0.0.0.0:*
"""


def test_parse_ss():
    got = [(s["proto"], s["addr"], s["port"], s["comm"], s["pid"]) for s in parse_ss(SS)]
    assert got == [
        ("tcp", "0.0.0.0", 22, "sshd", 812),
        ("tcp", "::", 22, "sshd", 812),
        ("tcp", "*", 5841, "mock-app", 2100),
        ("udp", "127.0.0.53", 53, "systemd-resolve", 600),
        ("tcp", "::1", 6379, "docker-proxy", 3300),
        ("tcp", "0.0.0.0", 8888, None, None),
    ], got
    assert set(parse_ss(SS)[0]) == {"proto", "addr", "port", "comm", "pid"}


def test_scope_and_families():
    assert is_public("203.0.113.10") is True
    assert is_public("2001:db8::1") is True
    for a in ("100.64.0.10", "172.18.0.2", "fe80::1"):
        assert is_public(a) is False, a
    ts = ["100.64.0.10"]
    for a in ("0.0.0.0", "::", "*"):
        assert bind_scope(a, ts) == "any", a
    assert bind_scope("127.0.0.1", ts) == "lo"
    assert bind_scope("::1", ts) == "lo"
    assert bind_scope("100.64.0.10", ts) == "ts"
    assert bind_scope("203.0.113.10", ts) == "addr"
    assert families("*") == {4, 6}
    assert families("0.0.0.0") == {4}
    assert families("::") == {6}
    assert families("203.0.113.10") == {4}
    assert families("2001:db8::1") == {6}


IP_ADDR = json.dumps([
    {"ifname": "lo", "addr_info": [
        {"family": "inet", "local": "127.0.0.1", "prefixlen": 8, "scope": "host"},
        {"family": "inet6", "local": "::1", "prefixlen": 128, "scope": "host"}]},
    {"ifname": "eth0", "addr_info": [
        {"family": "inet", "local": "203.0.113.10", "prefixlen": 32, "scope": "global"},
        {"family": "inet6", "local": "2001:db8:42::1", "prefixlen": 64, "scope": "global"},
        {"family": "inet6", "local": "fe80::1", "prefixlen": 64, "scope": "link"}]},
    {"ifname": "tailscale0", "addr_info": [
        {"family": "inet", "local": "100.64.0.10", "prefixlen": 32, "scope": "global"}]},
])


def test_parse_ip_addr():
    r = parse_ip_addr(IP_ADDR, "eth0")
    assert r["ipv4"] == ["203.0.113.10"]
    assert r["ipv6"] == ["2001:db8:42::/64"]
    assert r["tailscale"] == ["100.64.0.10"]
    assert r["wan4"] == "203.0.113.10"
    assert r["wan6"] == "2001:db8:42::1"


def test_proc_parsers():
    assert default_iface("Iface\tDestination\tGateway\nlo\t0000007F\t00000000\neth0\t00000000\t0100000A\n") == "eth0"
    dev = " eth0: 1000 10 0 0 0 0 0 0 2000 20 0 0 0 0 0 0\n"
    assert parse_netdev(dev, "eth0") == (1000, 2000)
    assert parse_netdev(dev, "eth9") is None
    assert parse_meminfo("MemTotal:  8000 kB\nMemFree:  2000 kB\nMemAvailable:  6000 kB\n") == {
        "mem_total": 8192000, "mem_free": 2048000, "mem_available": 6144000}
    assert container_id_from_cgroup("0::/system.slice/docker-" + "ab" * 32 + ".scope") == "ab" * 32
    assert container_id_from_cgroup("0::/user.slice/session-1.scope") is None
    assert ppid_from_stat("4300 (my app) S 4242 4300 4300 0") == 4242


INSPECT = {
    "id": "1" * 64, "name": "/Mock-crm-web", "state": "running", "exit": 0,
    "started": "2026-11-01T08:00:00.123456789Z", "pid": 4000, "health": None, "restarts": 2,
    "policy": "always", "netmode": "bridge", "project": "Mock-crm", "workdir": "", "image": "mock/web:1",
    "ports": {"80/tcp": [{"HostIp": "127.0.0.1", "HostPort": "5861"}], "443/tcp": None},
    "bindings": {"80/tcp": [{"HostIp": "127.0.0.1", "HostPort": "5861"}]},
    "networks": {"bridge": {"IPAddress": "172.18.0.4"}, "other": {"IPAddress": ""}},
    "mounts": [
        {"Type": "bind", "Source": "/srv/mock-crm", "Destination": "/app"},
        {"Type": "volume", "Source": "/var/lib/docker/volumes/v1/_data", "Destination": "/data"},
        {"Type": "tmpfs", "Source": "", "Destination": "/tmp"},
    ],
}


def test_parse_inspect():
    got = parse_inspect(json.dumps(INSPECT) + "\n{bad line\n")
    assert len(got) == 1, got
    c = got[0]
    assert c["name"] == "Mock-crm-web"
    assert c["project"] == "Mock-crm"
    assert c["workdir"] is None
    assert c["started_at"] == 1793520000
    assert c["health"] is None
    assert c["published"] == [("tcp", "127.0.0.1", 5861, 80)]
    assert c["bindings"] == [("tcp", "127.0.0.1", 5861, 80)]
    assert c["ips"] == ["172.18.0.4"]
    assert c["mounts"] == [("/srv/mock-crm", "/app"), ("/var/lib/docker/volumes/v1/_data", "/data")]
    assert set(c) == set("id name state exit started_at pid health restarts policy netmode project workdir "
                         "image published bindings ips mounts".split())
    zero = dict(INSPECT, started="0001-01-01T00:00:00Z")
    assert parse_inspect(json.dumps(zero))[0]["started_at"] is None


def test_parse_stats():
    text = ('{"Name":"Mock-a","CPUPerc":"12.5%","MemUsage":"910MiB / 7.7GiB"}\n'
            '{"Name":"Mock-b","CPUPerc":"0.00%","MemUsage":"1.5GiB / 7.7GiB"}')
    assert parse_stats(text) == {"Mock-a": {"cpu": 0.125, "mem_bytes": 954204160},
                                 "Mock-b": {"cpu": 0.0, "mem_bytes": 1610612736}}


def _pm2_app(name, pid, status, cpu, mem):
    return {"name": name, "pid": pid, "monit": {"cpu": cpu, "memory": mem},
            "pm2_env": {"status": status, "restart_time": 3, "pm_cwd": "/srv/mock-blog",
                        "MOCK_SECRET": "CANARY-do-not-leak"}}


def test_parse_pm2():
    text = "banner\n" + json.dumps([_pm2_app("Mock-blog", 4242, "online", 12, 120000000)]) + "\ntrailer"
    result = parse_pm2(text)
    assert result == [{"name": "Mock-blog", "pid": 4242, "status": "online", "restarts": 3,
                       "cwd": "/srv/mock-blog", "cpu": 0.12, "mem_bytes": 120000000}], result
    assert "CANARY" not in json.dumps(result)
    two = parse_pm2(json.dumps([_pm2_app("Mock-api", 1, "online", 10, 100),
                                _pm2_app("Mock-api", 2, "errored", 20, 50)]))
    assert len(two) == 1, two
    assert abs(two[0]["cpu"] - 0.3) < 1e-9 and two[0]["mem_bytes"] == 150
    assert two[0]["status"] == "errored"
    assert parse_pm2("not json") is None
    assert parse_pm2("[]") == []


def test_pm2_home():
    assert pm2_home_from_cmdline("PM2 v5.3.0: God Daemon (/root/.pm2)") == "/root/.pm2"
    assert pm2_home_from_cmdline("node /srv/app.js") is None


def test_parse_reservations():
    r = parse_reservations("# c\n5820-5822 Mock-lab\n5890 Mock-x\n70000 bad\nabc\n")
    assert r["entries"] == [{"start": 5820, "end": 5822, "name": "Mock-lab"},
                            {"start": 5890, "end": 5890, "name": "Mock-x"}], r
    assert r["skipped"] == 2


def test_parse_plan():
    plan, errors = parse_plan({"MONITOR_CAPACITY_QUOTA_GB": "5000", "MONITOR_CAPACITY_BANDWIDTH_MBPS": "1000"})
    assert plan == {"quota_bytes": 5000000000000, "bandwidth_bps": 1000000000, "quota_basis": "out"}, plan
    assert errors == []
    plan, errors = parse_plan({})
    assert plan == {"quota_bytes": None, "bandwidth_bps": None, "quota_basis": "out"} and errors == []
    for bad in ("abc", "-1"):
        plan, errors = parse_plan({"MONITOR_CAPACITY_QUOTA_GB": bad})
        assert plan["quota_bytes"] is None, bad
        assert errors == ["config: bad MONITOR_CAPACITY_QUOTA_GB"], errors
    plan, errors = parse_plan({"MONITOR_CAPACITY_QUOTA_BASIS": "both"})
    assert plan["quota_basis"] == "both" and errors == []
    plan, errors = parse_plan({"MONITOR_CAPACITY_QUOTA_BASIS": "x"})
    assert plan["quota_basis"] == "out" and errors == ["config: bad MONITOR_CAPACITY_QUOTA_BASIS"]


def test_du_paths():
    for p in ("/", "/www", "/etc/nginx", "/var/lib/docker/overlay2/x", "/proc/1"):
        assert is_du_path(p) is False, p
    for p in ("/www/wwwroot/a", "/var/lib/docker/volumes/v1/_data", "/root/app"):
        assert is_du_path(p) is True, p
    facts = {
        "containers": [
            {"name": "Mock-crm-web", "workdir": "/srv/mock-crm",
             "mounts": [("/srv/mock-crm", "/app"), ("/var/lib/docker/volumes/v1/_data", "/data"),
                        ("/etc/nginx", "/etc/nginx"), ("/", "/host")]},
        ],
        "pm2": [{"name": "Mock-blog", "cwd": "/srv/mock-blog"}],
        "sites": [{"names": ["docs.example.com"], "root": "/www/wwwroot/docs.example.com"}],
    }
    assert du_targets(facts) == ["/srv/mock-blog", "/srv/mock-crm", "/var/lib/docker/volumes/v1/_data",
                                 "/www/wwwroot/docs.example.com"], du_targets(facts)


def test_db_parsers():
    assert parse_pg_sizes("postgres|8000000\ncrm_prod|1200000000\n") == [
        {"engine": "pg", "name": "crm_prod", "bytes": 1200000000}]
    text = ("4096\t/var/lib/mysql/mock_shop\n12288\t/var/lib/mysql/mysql\n8192\t/var/lib/mysql/@0023innodb_redo\n"
            "20480\t/var/lib/mysql/mock@002dshop2\n999\t/var/lib/mysql\n")
    assert parse_mysql_du(text, "/var/lib/mysql") == [
        {"engine": "mysql", "name": "mock_shop", "bytes": 4096},
        {"engine": "mysql", "name": "mock-shop2", "bytes": 20480}]


def test_attribute_dbs():
    crm, portal, unknown, shared = ({"engine": "pg", "name": n, "bytes": 1}
                                    for n in ("crm_prod", "portal", "zzz_unknown", "mock_shared"))
    projects = [
        {"name": "Mock-crm", "domains": [{"name": "crm.example.com"}], "workloads": [{"name": "Mock-crm-web"}],
         "paths": []},
        {"name": "Mock-portal", "domains": [{"name": "portal.example.com"}],
         "workloads": [{"name": "Mock-portal-web"}], "paths": []},
    ]
    by_project, orphans = attribute_dbs([crm, portal, unknown, shared], projects)
    assert by_project == {"Mock-crm": [crm], "Mock-portal": [portal]}, by_project
    assert orphans == [unknown, shared], orphans


def cid(n):
    return format(n, "x").zfill(64)


def ctr(n, name, project=None, state="running", exit_code=0, policy="always", netmode="bridge",
        image="mock/app:1", published=(), bindings=None):
    running = state == "running"
    return {"id": cid(n), "name": name, "state": state, "exit": exit_code,
            "started_at": 1793520000 + n if running else None, "pid": 4000 + n if running else 0,
            "health": None, "restarts": 0, "policy": policy, "netmode": netmode, "project": project,
            "workdir": None, "image": image, "published": list(published),
            "bindings": list(published if bindings is None else bindings),
            "ips": ["172.18.0.%d" % (n + 1)], "mounts": []}


def sock(addr, port, comm, pid, cid_=None, ancestors=(1,), proto="tcp"):
    return {"proto": proto, "addr": addr, "port": port, "comm": comm, "pid": pid, "cid": cid_,
            "ancestors": list(ancestors)}


def site(name, local_ports=(), root=None):
    return {"names": [name], "probe": {"addr": None, "port": 443, "tls": True}, "local_ports": list(local_ports),
            "container_targets": [], "external": [], "unresolved": False, "root": root, "php": False}


def make_facts():
    probe_ok = {"http": 200, "ms": 40, "cert_days": 60, "error": None}
    names = ["crm.example.com", "blog.example.com", "portal.example.com", "legacy.example.com", "docs.example.com"]
    probes = {n: dict(probe_ok) for n in names}
    probes["legacy.example.com"] = {"http": 502, "ms": 12, "cert_days": 30, "error": None}
    return {
        "host": {"cpus": 3, "load": [0.5, 0.4, 0.3], "mem_total": 8268000000, "mem_available": 6335000000,
                 "mem_free": 2147000000, "disk_total": 240000000000, "disk_used": 101000000000,
                 "disk_free": 139000000000, "wan_iface": "eth0", "ipv4": ["203.0.113.10"],
                 "ipv6": ["2001:db8:42::/64"], "tailscale": ["100.64.0.10"]},
        "plan": {"quota_bytes": None, "bandwidth_bps": None, "quota_basis": "out"},
        "counters": {"iface": "eth0", "rx_bytes": 1000, "tx_bytes": 2000},
        "tiers": {"probe_at": 1796083000, "sizes_at": None},
        "wan4": "203.0.113.10",
        "wan6": "2001:db8:42::1",
        "tailscale": ["100.64.0.10"],
        "sites": [
            site("crm.example.com", [5861, 5860]),
            site("blog.example.com", [5830]),
            site("portal.example.com", [5812]),
            site("legacy.example.com", [5822]),
            site("docs.example.com", root="/www/wwwroot/docs.example.com"),
        ],
        "probes": probes,
        "extra_probes": [],
        "nginx_bak": 0,
        "containers": [
            ctr(1, "Mock-crm-web", "Mock-crm", published=[("tcp", "127.0.0.1", 5861, 80)]),
            ctr(2, "Mock-crm-api", "Mock-crm", netmode="host"),
            ctr(3, "Mock-crm-init", "Mock-crm", state="exited", exit_code=0, policy="no"),
            ctr(4, "Mock-worker", "Mock-bot"),
            ctr(5, "Mock-pg", image="postgres:16", published=[("tcp", "127.0.0.1", 5432, 5432)]),
            ctr(6, "Mock-cache", "Mock-portal",
                published=[("tcp", "0.0.0.0", 6380, 6379), ("tcp", "::", 6380, 6379)]),
            ctr(7, "Mock-portal-web", "Mock-portal", state="exited", exit_code=1, policy="always",
                bindings=[("tcp", "127.0.0.1", 5812, 80)]),
        ],
        "stats": {"Mock-crm-web": {"cpu": 0.05, "mem_bytes": 104857600},
                  "Mock-crm-api": {"cpu": 0.03, "mem_bytes": 52428800}},
        "pm2": [{"name": "Mock-blog", "pid": 4242, "status": "online", "restarts": 0, "cwd": "/srv/mock-blog",
                 "cpu": 0.02, "mem_bytes": 120000000}],
        "sockets": [
            sock("127.0.0.1", 5861, "docker-proxy", 3001),
            sock("127.0.0.1", 5860, "node", 4002, cid_=cid(2)),
            sock("127.0.0.1", 5432, "docker-proxy", 3005),
            sock("0.0.0.0", 6380, "docker-proxy", 3006),
            sock("::", 6380, "docker-proxy", 3007),
            sock("0.0.0.0", 5830, "node", 4300, ancestors=(4242, 1)),
            sock("0.0.0.0", 22, "sshd", 812),
        ],
        "firewall": {"v4": parse_save(V4), "v6": parse_save(V6)},
        "shared_names": ["Mock-pg"],
        "sizes": {"paths": {}, "dbs": []},
        "reservations": None,
        "errors": [],
    }


def test_build_doc_projects_and_orphans():
    doc = build_doc(make_facts(), 1796083080)
    projects = {p["name"]: p for p in doc["projects"]}
    assert set(projects) == {"Mock-crm", "Mock-blog", "Mock-portal", "docs.example.com"}, set(projects)
    crm = projects["Mock-crm"]
    assert crm["kind"] == "compose"
    assert crm["running"] == 2 and crm["expected"] == 2, crm
    assert "127.0.0.1:5861" in crm["ports"] and "127.0.0.1:5860" in crm["ports"], crm["ports"]
    assert abs(crm["cpu"] - 0.08) < 1e-9
    assert crm["mem_bytes"] == 157286400
    assert projects["Mock-blog"]["kind"] == "pm2"
    portal = projects["Mock-portal"]
    assert portal["running"] == 1 and portal["expected"] == 2, portal
    docs = projects["docs.example.com"]
    assert docs["kind"] == "static" and docs["note"] == "static" and docs["workloads"] == [], docs
    assert [w["name"] for w in doc["orphans"]["workloads"]] == ["Mock-bot"], doc["orphans"]["workloads"]
    od = doc["orphans"]["domains"]
    assert [d["name"] for d in od] == ["legacy.example.com"], od
    assert od[0]["reason"] == "dead_upstream" and od[0]["target"] == ":5822", od[0]
    assert [(x["name"], x["role"]) for x in doc["shared"]] == [("Mock-pg", "pg")], doc["shared"]
    assert doc["sites"] == 5


def test_build_doc_ports():
    doc = build_doc(make_facts(), 1796083080)
    rows = {(r["port"], r["proto"]): r for r in doc["ports"]}
    r = rows[(6380, "tcp")]
    assert (r["scope"], r["v4"], r["v6"], r["project"], r["owner"], r["owner_type"]) == (
        "any", "open", "blocked", "Mock-portal", "Mock-cache", "container"), r
    r = rows[(5432, "tcp")]
    assert (r["scope"], r["v4"], r["v6"], r["tag"]) == ("lo", "na", "na", "shared"), r
    r = rows[(5830, "tcp")]
    assert (r["owner_type"], r["owner"], r["v4"], r["v6"]) == ("pm2", "Mock-blog", "blocked", "na"), r
    r = rows[(22, "tcp")]
    assert (r["v4"], r["owner_type"]) == ("open", "process"), r
    assert [(x["port"], x["proto"]) for x in doc["ports"]] == sorted(rows), doc["ports"]


def test_build_doc_keysets_match_mock():
    with open(os.path.join(HERE, "..", "backend", "capacity_mock.json"), encoding="utf-8") as f:
        mock = json.load(f)
    doc = build_doc(make_facts(), 1796083080)
    assert set(doc) == set(mock), set(doc) ^ set(mock)
    assert set(doc["projects"][0]) == set(mock["projects"][0]), set(doc["projects"][0]) ^ set(mock["projects"][0])
    assert set(doc["ports"][0]) == set(mock["ports"][0]), set(doc["ports"][0]) ^ set(mock["ports"][0])
    assert set(doc["orphans"]) == set(mock["orphans"])
    assert set(doc["plan"]) == set(mock["plan"])


def test_parse_ss_scoped_v6_and_unparsable_row():
    line = "tcp   LISTEN 0      128   [2001:db8::5]%eth0:8443      [::]:*    users:((\"mock-app\",pid=2100,fd=9))\n"
    got = [(s["addr"], s["port"]) for s in parse_ss(line)]
    assert got == [("2001:db8::5", 8443)], got
    facts = make_facts()
    facts["sockets"] = facts["sockets"] + [sock("0.0.0.0", 7777, "mock-app", 2100), sock("bogus", 7777, "mock-app", 2100)]
    rows = {(r["port"], r["proto"]): r for r in build_doc(facts, 1796083080)["ports"]}
    assert (rows[(7777, "tcp")]["v4"], rows[(7777, "tcp")]["v6"]) == ("unknown", "unknown"), rows[(7777, "tcp")]


def test_build_doc_host_nginx_upstream_is_shared():
    facts = make_facts()
    facts["sites"] = facts["sites"] + [site("internal.example.com", [8081])]
    facts["sockets"] = facts["sockets"] + [sock("127.0.0.1", 8081, "nginx", 900)]
    doc = build_doc(facts, 1796083080)
    projects = {p["name"]: p for p in doc["projects"]}
    internal = projects.get("internal.example.com")
    assert internal is not None, set(projects)
    assert (internal["kind"], internal["note"]) == ("external", "shared:nginx"), internal
    assert "nginx" not in projects, set(projects)
    assert all(w["name"] != "nginx" for w in doc["orphans"]["workloads"]), doc["orphans"]["workloads"]
    assert all(d["name"] != "internal.example.com" for d in doc["orphans"]["domains"]), doc["orphans"]["domains"]

if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    assert len(tests) >= 21, len(tests)
    for name, fn in tests:
        fn()
        print("PASS " + name)
    print("all checks passed")
