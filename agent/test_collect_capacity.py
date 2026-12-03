"""Self-check for collect-capacity.py. Run: python agent/test_collect_capacity.py

Synthetic fixtures only (placeholders); only system boundaries (subprocess, filesystem
probes) are replaced. Prints ASCII only.
"""

from __future__ import annotations

import ast
import http.server
import importlib.util
import json
import os
import pathlib
import re
import socket
import tempfile
import threading

_DIR = pathlib.Path(__file__).resolve().parent
_PATH = _DIR / "collect-capacity.py"
_spec = importlib.util.spec_from_file_location("collect_capacity", _PATH)
cap = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cap)

SQL = "SELECT datname, pg_database_size(datname) FROM pg_database WHERE NOT datistemplate"


class _Patch:
    """Temporarily replace module attributes (system boundaries only)."""

    def __init__(self, target, **attrs):
        self.target, self.attrs, self.saved = target, attrs, {}

    def __enter__(self):
        for k, v in self.attrs.items():
            self.saved[k] = getattr(self.target, k)
            setattr(self.target, k, v)
        return self

    def __exit__(self, *exc):
        for k, v in self.saved.items():
            setattr(self.target, k, v)


class _FakeRun:
    """Stands in for run_cmd: records (key, extra, env) and answers from a dict."""

    def __init__(self, answers=None):
        self.calls, self.answers = [], answers or {}

    def __call__(self, key, *extra, timeout, env=None):
        self.calls.append((key, list(extra), env))
        return self.answers.get(key, (0, ""))


def test_commands_whitelist_literal():
    assert cap.COMMANDS == {
        "ss": ["ss", "-H", "-tulnp"],
        "ip_addr": ["ip", "-j", "addr", "show"],
        "ipt4": ["iptables-save"],
        "ipt6": ["ip6tables-save"],
        "docker_ps": ["docker", "ps", "-aq", "--no-trunc"],
        "docker_inspect": ["docker", "inspect", "--format", cap.INSPECT_FORMAT],
        "docker_stats": ["docker", "stats", "--no-stream", "--no-trunc", "--format", "{{json .}}"],
        "pg_sizes": ["docker", "exec"],
        "du": ["du", "-sx", "-B1", "--"],
        "du_depth1": ["du", "-x", "-B1", "--max-depth=1", "--"],
        "pm2_jlist": ["pm2", "jlist"],
    }
    assert cap.PG_SIZES_SQL == SQL
    assert cap.build_argv("ss") == ["ss", "-H", "-tulnp"]
    try:
        cap.build_argv("nope")
        raise AssertionError("unknown key accepted")
    except KeyError:
        pass
    assert cap.pg_sizes_extra("Mock-pg", "postgres") == ["Mock-pg", "psql", "-X", "-w", "-U", "postgres", "-Atc", SQL]
    for bad in (("-Mock-pg", "postgres"), ("Mock-pg", "-c x"), ("Mock pg", "postgres")):
        try:
            cap.pg_sizes_extra(*bad)
            raise AssertionError("bad identifier accepted")
        except ValueError:
            pass
    assert "Env" not in cap.INSPECT_FORMAT


def test_source_is_read_only_by_construction():
    src = _PATH.read_text(encoding="utf-8")
    assert src.count("subprocess.run(") == 1
    for word in ("shell=True", "os.system", "os.popen", "Popen", "subprocess.call", "check_output", "check_call"):
        assert word not in src, word
    for line in src.splitlines():
        if "print(" in line:
            assert not re.search(r"token|TOKEN|Authorization", line), line


def test_cert_days():
    assert cap.cert_days_from("Jun  1 12:00:00 2027 GMT", 1810987200) == 10


class _Ok(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


def test_probe_ok_and_refused():
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Ok)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        r = cap.probe("crm.example.com", srv.server_address[1], False)
    finally:
        srv.shutdown()
        srv.server_close()
    assert r["http"] == 200 and r["error"] is None, r
    assert isinstance(r["ms"], int) and r["ms"] >= 0
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    closed = s.getsockname()[1]
    s.close()
    r = cap.probe("crm.example.com", closed, False)
    assert r["error"] in ("refused", "timeout"), r
    assert r["http"] is None


def test_cache_and_tiers():
    with tempfile.TemporaryDirectory() as d:
        bad = os.path.join(d, "bad.json")
        with open(bad, "w", encoding="utf-8") as f:
            f.write("{not json")
        assert cap.load_cache(bad) == {}
        assert cap.load_cache(os.path.join(d, "missing.json")) == {}
        path = os.path.join(d, "sub", "capacity-cache.json")
        data = {"probe_at": 1000, "probes": {"crm.example.com": {"http": 200}}, "pm2": []}
        cap.save_cache(path, data)
        assert cap.load_cache(path) == data
    assert cap.tier_due(last=1000 - 299, interval=300, now=1000, force=False) is False
    assert cap.tier_due(last=1000 - 300, interval=300, now=1000, force=False) is True
    assert cap.tier_due(last=None, interval=300, now=1000, force=False) is True
    assert cap.tier_due(last=1000 - 1, interval=300, now=1000, force=True) is True


def test_format_summary():
    assert cap.format_summary(fast=0.9, probe=False, sizes=False, push=0.03, projects=18, ports=52, errors=0) == (
        "capacity ok: fast=0.9s probe=skip sizes=skip push=0.03s projects=18 ports=52 errors=0")


def test_main_requires_url_in_push_mode():
    saved = {k: os.environ.pop(k) for k in ("MONITOR_URL", "MONITOR_TOKEN", "MONITOR_SERVER_KEY") if k in os.environ}

    def must_not_collect(*a, **k):
        raise AssertionError("collected without push env")

    try:
        with _Patch(cap, collect_fast=must_not_collect):
            assert cap.main([]) == 1
    finally:
        os.environ.update(saved)


def test_python38_syntax():
    for name in ("collect-capacity.py", "capacity_discovery.py", "capacity_firewall.py"):
        ast.parse((_DIR / name).read_text(encoding="utf-8"), feature_version=(3, 8))


def test_child_env_has_no_monitor_keys():
    os.environ["MONITOR_TOKEN"] = "test-only-not-a-real-token"
    os.environ["MONITOR_URL"] = "http://127.0.0.1:9/api/ingest"
    seen = []

    class _Done:
        returncode, stdout = 0, b"ok"

    def fake_run(argv, **kw):
        seen.append((argv, kw))
        return _Done()

    try:
        env = cap.child_env()
        assert set(env) == {"PATH", "HOME", "LC_ALL"} and env["LC_ALL"] == "C", env
        with _Patch(cap.subprocess, run=fake_run):
            assert cap.run_cmd("ss", timeout=5) == (0, "ok")
            pm2_env = {"PM2_HOME": "/root/.pm2", "HOME": "/root", "PATH": "/usr/bin"}
            cap.run_cmd("pm2_jlist", timeout=5, env=pm2_env)
    finally:
        del os.environ["MONITOR_TOKEN"], os.environ["MONITOR_URL"]
    argv, kw = seen[0]
    assert argv == ["ss", "-H", "-tulnp"] and kw["shell"] is False
    assert not [k for k in kw["env"] if k.startswith("MONITOR_")], kw["env"]
    assert seen[1][1]["env"] == pm2_env


def test_probe_targets_host_choice_and_valid_host():
    sites = [
        {"names": ["a.example.com"], "probe": {"addr": None, "port": 443, "tls": True}},
        {"names": ["b.example.com"], "probe": {"addr": "127.0.0.2", "port": 8080, "tls": False}},
        {"names": ["c.example.com"], "probe": {"addr": "203.0.113.10", "port": 443, "tls": True}},
        {"names": ["d.example.com", "-bad.example.com", "x y"], "probe": {"addr": "203.0.113.99", "port": 80,
                                                                           "tls": False}},
        {"names": ["e.example.com"], "probe": {"addr": "mock-host", "port": 80, "tls": False}},
    ]
    got = cap.probe_targets(sites, ["extra.invalid"], ["203.0.113.10", "100.64.0.10"])
    assert got == [
        ("a.example.com", 443, True, "127.0.0.1"),
        ("b.example.com", 8080, False, "127.0.0.2"),
        ("c.example.com", 443, True, "203.0.113.10"),
        ("d.example.com", 80, False, "127.0.0.1"),
        ("e.example.com", 80, False, "127.0.0.1"),
        ("extra.invalid", 443, True, "127.0.0.1"),
    ], got
    for good in ("crm.example.com", "a"):
        assert cap.valid_host(good)
    for bad in ("-x", "a b", "a/b", "", "x" * 254, "a\n"):
        assert not cap.valid_host(bad), bad


def test_du_path_guard_in_sizes_layer():
    ok_dirs = {"/srv/mock-crm", "/var/lib/docker/volumes/v1/_data", "/var/lib/docker/volumes/db/_data"}
    containers = [
        {"name": "Mock-crm-web", "state": "running", "image": "mock/web:1", "workdir": "/srv/mock-crm",
         "mounts": [["/srv/mock-crm", "/app"], ["/etc/nginx", "/n"], ["/srv/mock-gone", "/g"],
                    ["/var/lib/docker/volumes/v1/_data", "/data"]]},
        {"name": "Mock-mysql", "state": "running", "image": "mysql:8",
         "mounts": [["/var/lib/docker/volumes/db/_data", "/var/lib/mysql"]]},
        {"name": "Mock-mysql2", "state": "running", "image": "mysql:8",
         "mounts": [["/etc/mysql-data", "/var/lib/mysql"]]},
    ]
    facts = {"containers": containers, "pm2": [], "sites": [{"root": "/"}]}
    fake = _FakeRun({"du": (0, "4096\t/x\n"), "du_depth1": (0, "8192\t/var/lib/docker/volumes/db/_data/mock_shop\n")})
    errors = []
    with _Patch(cap, run_cmd=fake), _Patch(cap.os.path, isdir=lambda p: p in ok_dirs):
        sizes = cap.collect_sizes(facts, ["Mock-mysql", "Mock-mysql2"], "postgres", {}, errors)
    du_paths = [extra[0] for key, extra, _env in fake.calls if key == "du"]
    assert du_paths == ["/srv/mock-crm", "/var/lib/docker/volumes/db/_data",
                        "/var/lib/docker/volumes/v1/_data"], du_paths
    assert [extra for key, extra, _env in fake.calls if key == "du_depth1"] == [["/var/lib/docker/volumes/db/_data"]]
    assert sizes["paths"] == {"/srv/mock-crm": 4096, "/var/lib/docker/volumes/db/_data": 4096,
                              "/var/lib/docker/volumes/v1/_data": 4096}
    assert sizes["dbs"] == [{"engine": "mysql", "name": "mock_shop", "bytes": 8192}]
    assert errors == [], errors


def test_pm2_cache_holds_only_parse_pm2_output():
    raw = ('banner\n[{"name":"Mock-blog","pid":4242,"pm2_env":{"status":"online","restart_time":3,'
           '"pm_cwd":"/srv/mock-blog","MOCK_SECRET":"CANARY-do-not-leak"},"monit":{"cpu":12,"memory":120000000}}]\n')
    fake = _FakeRun({"pm2_jlist": (0, raw)})
    errors = []
    with _Patch(cap, run_cmd=fake, find_pm2_home=lambda: "/root/.pm2"):
        apps = cap.collect_pm2(errors)
    assert apps == [{"name": "Mock-blog", "pid": 4242, "status": "online", "restarts": 3, "cwd": "/srv/mock-blog",
                     "cpu": 0.12, "mem_bytes": 120000000}], apps
    assert "CANARY" not in json.dumps(apps) and errors == []
    key, extra, env = fake.calls[0]
    assert key == "pm2_jlist" and extra == [] and set(env) == {"PM2_HOME", "HOME", "PATH"}
    assert env["PM2_HOME"] == "/root/.pm2" and env["HOME"] == "/root"
    with _Patch(cap, run_cmd=_FakeRun({"pm2_jlist": (1, "")}), find_pm2_home=lambda: "/root/.pm2"):
        assert cap.collect_pm2(errors) == [] and errors == ["pm2: jlist failed"]
    none_called = _FakeRun()
    with _Patch(cap, run_cmd=none_called, find_pm2_home=lambda: None):
        assert cap.collect_pm2([]) == [] and none_called.calls == []


def test_load_config_validates():
    cfg = cap.load_config({
        "MONITOR_CAPACITY_SHARED": "Mock-pg, -bad ,Mock-mysql",
        "MONITOR_CAPACITY_PG_USER": "x;y",
        "MONITOR_CAPACITY_EXTRA_PROBES": "probe.invalid,a b",
        "MONITOR_CAPACITY_NGINX_VHOSTS": "/www/vhost/*.conf,relative/*.conf",
        "MONITOR_CAPACITY_SIZES_INTERVAL": "abc",
        "MONITOR_CAPACITY_QUOTA_BASIS": "both",
    })
    assert cfg["shared"] == ["Mock-pg", "Mock-mysql"]
    assert cfg["pg_user"] == "postgres"
    assert cfg["extra_probes"] == ["probe.invalid"]
    assert cfg["vhosts"] == ["/www/vhost/*.conf"]
    assert cfg["sizes_interval"] == 3600
    assert cfg["plan"]["quota_basis"] == "both"
    assert cfg["errors"] == ["config: bad MONITOR_CAPACITY_NGINX_VHOSTS", "config: bad MONITOR_CAPACITY_SHARED",
                             "config: bad MONITOR_CAPACITY_PG_USER", "config: bad MONITOR_CAPACITY_EXTRA_PROBES",
                             "config: bad MONITOR_CAPACITY_SIZES_INTERVAL"], cfg["errors"]
    empty = cap.load_config({})
    assert empty["errors"] == [] and empty["pg_user"] == "postgres" and empty["shared"] == []
    assert empty["vhosts"] == ["/etc/nginx/sites-enabled/*", "/etc/nginx/conf.d/*.conf"]


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    assert len(tests) >= 13, "expected >= 13 tests, found %d" % len(tests)
    for name, fn in tests:
        fn()
        print("PASS %s" % name)
    print("all checks passed")
