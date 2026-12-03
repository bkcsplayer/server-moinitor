"""Self-check for capacity_firewall: iptables-save parsing and public reachability inference.

Run: python agent/test_capacity_firewall.py

Fixtures are synthetic (placeholder addresses only). Expected values are the
literals pinned in STEPS.md Step 2.3 (plus DESIGN.md Amendment A3), never recomputed from the implementation.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import capacity_firewall as fw  # noqa: E402

V4 = """*filter
:INPUT DROP [0:0]
:FORWARD DROP [0:0]
:OUTPUT ACCEPT [0:0]
:DOCKER-USER - [0:0]
:ts-input - [0:0]
:ufw-before-input - [0:0]
:ufw-after-input - [0:0]
:ufw-not-local - [0:0]
:ufw-skip-to-policy-input - [0:0]
:ufw-user-input - [0:0]
:ufw-user-limit - [0:0]
:ufw-user-limit-accept - [0:0]
-A INPUT -j ts-input
-A INPUT -j ufw-before-input
-A INPUT -j ufw-after-input
-A FORWARD -j DOCKER-USER
-A DOCKER-USER -i eth0 -p tcp -m conntrack --ctorigdstport 3000 --ctdir ORIGINAL -j DROP
-A DOCKER-USER ! -s 100.64.0.0/10 -i eth0 -p tcp -m tcp --dport 9000 -j DROP
-A DOCKER-USER -j RETURN
-A ts-input -s 100.64.0.10/32 -i lo -j ACCEPT
-A ts-input -s 100.64.0.0/10 ! -i tailscale0 -j DROP
-A ts-input -i tailscale0 -j ACCEPT
-A ts-input -p udp -m udp --dport 41641 -j ACCEPT
-A ufw-before-input -i lo -j ACCEPT
-A ufw-before-input -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
-A ufw-before-input -m conntrack --ctstate INVALID -j DROP
-A ufw-before-input -j ufw-not-local
-A ufw-before-input -j ufw-user-input
-A ufw-after-input -m addrtype --dst-type BROADCAST -j ufw-skip-to-policy-input
-A ufw-not-local -m addrtype --dst-type LOCAL -j RETURN
-A ufw-not-local -m addrtype --dst-type MULTICAST -j RETURN
-A ufw-not-local -m limit --limit 3/min --limit-burst 10 -j LOG --log-prefix "[UFW BLOCK] "
-A ufw-not-local -j DROP
-A ufw-skip-to-policy-input -j DROP
-A ufw-user-input -p tcp -m tcp --dport 22 -m conntrack --ctstate NEW -m recent --set --name DEFAULT --mask 255.255.255.255 --rsource
-A ufw-user-input -p tcp -m tcp --dport 22 -m conntrack --ctstate NEW -m recent --update --seconds 30 --hitcount 6 --name DEFAULT --mask 255.255.255.255 --rsource -j ufw-user-limit
-A ufw-user-input -p tcp -m tcp --dport 22 -j ufw-user-limit-accept
-A ufw-user-input -p tcp -m multiport --dports 80,443 -j ACCEPT
-A ufw-user-input -s 100.64.0.0/10 -p tcp -m tcp --dport 5850 -j ACCEPT
-A ufw-user-input -p tcp -m multiport --dports 6000:6007 -j ACCEPT
-A ufw-user-limit -m limit --limit 3/min -j LOG --log-prefix "[UFW LIMIT BLOCK] "
-A ufw-user-limit -j REJECT --reject-with icmp-port-unreachable
-A ufw-user-limit-accept -j ACCEPT
COMMIT
*nat
:PREROUTING ACCEPT [0:0]
:DOCKER - [0:0]
-A PREROUTING -m addrtype --dst-type LOCAL -j DOCKER
-A DOCKER ! -i br-mock -p tcp -m tcp --dport 3000 -j DNAT --to-destination 172.18.0.2:3000
-A DOCKER ! -i br-mock -p tcp -m tcp --dport 6380 -j DNAT --to-destination 172.18.0.3:6379
-A DOCKER ! -i br-mock -p tcp -m tcp --dport 9000 -j DNAT --to-destination 172.19.0.2:9000
-A DOCKER -d 127.0.0.1/32 ! -i br-mock -p tcp -m tcp --dport 5861 -j DNAT --to-destination 172.18.0.4:80
COMMIT
"""

V6 = """*filter
:INPUT DROP [0:0]
:FORWARD DROP [0:0]
:OUTPUT ACCEPT [0:0]
:ufw6-before-input - [0:0]
:ufw6-user-input - [0:0]
-A INPUT -j ufw6-before-input
-A ufw6-before-input -i lo -j ACCEPT
-A ufw6-before-input -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
-A ufw6-before-input -j ufw6-user-input
-A ufw6-user-input -p tcp -m multiport --dports 80,443 -j ACCEPT
COMMIT
"""

PKT = {"iface": "eth0", "proto": "tcp", "dport": 443, "orig_dport": 443, "dst": "203.0.113.10", "local": True}


def reach(text, proto, port, published=False, has_socket=True, wan_addr="203.0.113.10"):
    return fw.port_reach(
        fw.parse_save(text),
        proto=proto,
        port=port,
        published=published,
        has_socket=has_socket,
        wan_iface="eth0",
        wan_addr=wan_addr,
    )


def walk(text):
    return fw.evaluate(fw.parse_save(text)["filter"], "INPUT", PKT)


def test_parse_save():
    r = fw.parse_save(V4)
    f = r["filter"]
    assert f["policies"]["INPUT"] == "DROP", f["policies"]
    assert f["policies"]["ts-input"] is None, f["policies"]
    du = f["chains"]["DOCKER-USER"]
    assert len(du) == 3, du
    assert du[1]["matches"][0] == (True, "-s", ["100.64.0.0/10"]), du[1]
    assert du[1]["target"] == "DROP", du[1]
    first = r["nat"]["chains"]["DOCKER"][0]
    assert first["target"] == "DNAT", first
    assert first["target_args"] == ["--to-destination", "172.18.0.2:3000"], first
    g = fw.parse_save("*filter\n:INPUT ACCEPT [0:0]\n:SUB - [0:0]\n-A INPUT -g SUB\nCOMMIT\n")
    assert g["filter"]["chains"]["INPUT"][0]["goto"] is True, g
    c = fw.parse_save('*filter\n:INPUT ACCEPT [0:0]\n-A INPUT -m comment --comment "a b" -j ACCEPT\nCOMMIT\n')
    assert c["filter"]["chains"]["INPUT"][0]["target"] == "ACCEPT", c


def test_host_ports_v4():
    for port, want in ((22, "open"), (80, "open"), (443, "open"), (6003, "open"), (5850, "blocked"), (8888, "blocked")):
        got = reach(V4, "tcp", port)
        assert got == want, (port, got, want)
    assert reach(V4, "udp", 41641) == "open"


def test_docker_published_v4():
    for port, want in ((3000, "blocked"), (6380, "open"), (9000, "blocked")):
        got = reach(V4, "tcp", port, published=True, has_socket=True)
        assert got == want, (port, got, want)
    nat = fw.parse_save(V4)["nat"]
    assert fw.find_dnat(nat, "tcp", 5861, "203.0.113.10") is None
    assert fw.find_dnat(nat, "tcp", 6380, "203.0.113.10") == ("172.18.0.3", 6379)


def test_unknown_match_degrades_only_to_unknown():
    geo = V4.replace("-A INPUT -j ts-input", "-A INPUT -m geoip --src-cc XX -j DROP\n-A INPUT -j ts-input", 1)
    assert reach(geo, "tcp", 443) == "unknown"
    ipset = V4.replace(
        "-A INPUT -j ts-input", "-A INPUT -m set --match-set mock-blocklist src -j DROP\n-A INPUT -j ts-input", 1
    )
    assert reach(ipset, "tcp", 443) == "open"


def test_v6_and_degenerate_inputs():
    assert reach(V6, "tcp", 3000, published=True, wan_addr="2001:db8::1") == "blocked"
    assert reach(V6, "tcp", 3000, published=True, has_socket=False, wan_addr="2001:db8::1") == "na"
    kw = {"proto": "tcp", "port": 443, "published": False, "has_socket": True}
    assert fw.port_reach(None, wan_iface="eth0", wan_addr="203.0.113.10", **kw) == "unknown"
    assert fw.port_reach(fw.parse_save(V4), wan_iface=None, wan_addr="203.0.113.10", **kw) == "unknown"
    assert reach(V4, "tcp", 443, wan_addr=None) == "na"
    no_du = "\n".join(l for l in V4.splitlines() if "DOCKER-USER" not in l)
    assert reach(no_du, "tcp", 3000, published=True) == "unknown"


def test_rt_type_routing_header_rule():
    rt = (
        "*filter\n:INPUT DROP [0:0]\n:X - [0:0]\n-A INPUT -j X\n"
        "-A X -m rt RT -j DROP\n-A X -p tcp -m tcp --dport 443 -j ACCEPT\nCOMMIT\n"
    )
    plain = rt.replace("RT", "--rt-type 0")
    assert reach(plain, "tcp", 443, wan_addr="2001:db8::1") == "open"
    assert reach(plain, "tcp", 80, wan_addr="2001:db8::1") == "blocked"
    assert reach(rt.replace("RT", "! --rt-type 0"), "tcp", 443, wan_addr="2001:db8::1") == "unknown"


def test_walker_limits_and_goto():
    loop = "*filter\n:INPUT DROP [0:0]\n:A - [0:0]\n-A INPUT -j A\n-A A -j A\nCOMMIT\n"
    assert walk(loop) == "UNKNOWN"
    big = "\n".join(
        ["*filter", ":INPUT DROP [0:0]", ":A - [0:0]", ":B - [0:0]", "-A INPUT -j A"]
        + ["-A A -j B"] * 200
        + ["-A B -p udp"] * 200
        + ["COMMIT"]
    )
    assert walk(big) == "UNKNOWN"
    head = "*filter\n:INPUT DROP [0:0]\n:SUB - [0:0]\n"
    assert walk(head + "-A INPUT -g SUB\n-A INPUT -j ACCEPT\nCOMMIT\n") == "RETURN"
    assert walk(head + "-A INPUT -j SUB\n-A INPUT -j ACCEPT\nCOMMIT\n") == "ACCEPT"


def _fwd(extra_filter_lines):
    """V4 with rules inserted at the top of INPUT."""
    return V4.replace("-A INPUT -j ts-input", extra_filter_lines + "\n-A INPUT -j ts-input", 1)


TS_FORWARD = (
    "-A FORWARD -j ts-forward\n-A FORWARD -j DOCKER-USER\n"
    "BRIDGE"
    "-A ts-forward -i tailscale0 -j MARK --set-xmark 0x40000/0xff0000\n"
    "-A ts-forward -m mark --mark 0x40000/0xff0000 -j ACCEPT\n"
    "-A ts-forward -s 100.64.0.0/10 -o tailscale0 -j DROP\n"
    "-A ts-forward -o tailscale0 -j ACCEPT"
)
BRIDGE = "-A DOCKER -d 172.18.0.2/32 ! -i br-mock -o br-mock -p tcp -m tcp --dport 3000 -j ACCEPT\n"


def _ts(bridge):
    head = V4.replace(":ts-input - [0:0]", ":ts-input - [0:0]\n:ts-forward - [0:0]\n:DOCKER - [0:0]", 1)
    return head.replace("-A FORWARD -j DOCKER-USER", TS_FORWARD.replace("BRIDGE", bridge), 1)


def test_forward_walk_ahead_of_docker_user():
    accept_ahead = V4.replace("-A FORWARD -j DOCKER-USER", "-A FORWARD -j ACCEPT\n-A FORWARD -j DOCKER-USER", 1)
    assert reach(accept_ahead, "tcp", 3000, published=True) == "open"
    no_jump = V4.replace("-A FORWARD -j DOCKER-USER\n", "", 1)
    assert "-A DOCKER-USER -i eth0" in no_jump
    assert reach(no_jump, "tcp", 6380, published=True) == "unknown"
    assert reach(_ts(BRIDGE), "tcp", 3000, published=True) == "blocked"
    assert reach(_ts(BRIDGE), "tcp", 6380, published=True) == "open"
    assert reach(_ts(""), "tcp", 6380, published=True) == "unknown"  # no bridge -o known: -o stays maybe
    to_bridge = _ts(BRIDGE).replace("-A FORWARD -j ts-forward", "-A FORWARD -o br-mock -j DROP", 1)
    assert reach(to_bridge, "tcp", 6380, published=True) == "unknown"  # bridge listed: maybe, never yes
    lockdown = V4.replace(" --ctorigdstport 3000 --ctdir ORIGINAL", " --ctorigdstport 3000", 1)
    assert lockdown != V4
    assert reach(lockdown, "tcp", 3000, published=True) == "blocked"


def test_option_table_amendment_a3():
    dhcp = V4.replace(
        "-A ufw-before-input -j ufw-not-local",
        "-A ufw-before-input -p udp -m udp --sport 67 --dport 68 -j ACCEPT\n-A ufw-before-input -j ufw-not-local",
        1,
    )
    assert reach(dhcp, "udp", 68) == "unknown"
    assert reach(dhcp, "udp", 69) == "blocked"
    dnat_state = V4.replace(
        "-A DOCKER-USER -i eth0", "-A DOCKER-USER -m conntrack --ctstate DNAT -j RETURN\n-A DOCKER-USER -i eth0", 1
    )
    assert reach(dnat_state, "tcp", 3000, published=True) == "unknown"
    est = dnat_state.replace("--ctstate DNAT", "--ctstate RELATED,ESTABLISHED", 1)
    assert reach(est, "tcp", 3000, published=True) == "blocked"
    assert reach(_fwd("-A INPUT -m addrtype ! --dst-type LOCAL,BROADCAST -j DROP"), "tcp", 443) == "open"
    assert reach(_fwd("-A INPUT -m addrtype --dst-type LOCAL,BROADCAST -j DROP"), "tcp", 443) == "blocked"
    ports = _fwd("-A INPUT -p tcp -m multiport --ports 443,8443 -j DROP")
    assert reach(ports, "tcp", 443) == "blocked"
    assert reach(ports, "tcp", 80) == "unknown"


def test_bare_unknown_module_and_bad_dnat():
    assert reach(_fwd("-A INPUT -m mockmod -j DROP"), "tcp", 443) == "unknown"
    assert reach(_fwd("-A INPUT -p tcp -m tcp -j LOG"), "tcp", 443) == "open"
    ranged = V4.replace("--to-destination 172.18.0.2:3000", "--to-destination 172.18.0.2:3000-3001", 1)
    assert ranged != V4
    assert reach(ranged, "tcp", 3000, published=True) == "unknown"
    assert reach(ranged, "tcp", 6380, published=True) == "open"

if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    assert len(tests) >= 10, len(tests)
    for name, fn in tests:
        fn()
        print("PASS " + name)
    print("all checks passed")
