"""Public reachability inference from iptables-save / ip6tables-save text (pure, stdlib only).

Packet model: "an ordinary public client that has never been here before" -- a NEW
connection from an arbitrary public source address (not in any allow/deny list or
ipset), from an ephemeral source port, with fwmark 0, entering through the default
route interface.

Verdicts: "open" = reachable by the whole public internet; "blocked" = such a client
cannot connect (specific sources may still be allowed); "unknown" = the rules could
not be decided (rendered as "未核实"); "na" = no public address / nothing to reach.

Unknown match options evaluate to "maybe"; both branches are walked and a verdict is
only taken when they agree, so anything unrecognised can only push a result towards
"unknown", never towards a wrong definite answer.
"""

from __future__ import annotations

import ipaddress
import shlex


def _parse_rule(line: str) -> dict:
    try:
        toks = shlex.split(line)
    except ValueError:
        # Unparsable rule: an unknown match with an unknown target degrades to UNKNOWN.
        return {"matches": [(False, "?", [])], "target": "?", "target_args": [], "goto": False}
    matches = []
    target, target_args, goto = None, [], False
    neg = False
    i = 2  # skip "-A CHAIN"
    while i < len(toks):
        t = toks[i]
        if t == "!":
            neg = True
            i += 1
            continue
        if t in ("-j", "--jump", "-g", "--goto"):
            target = toks[i + 1] if i + 1 < len(toks) else None
            target_args = toks[i + 2:]
            goto = t in ("-g", "--goto")
            break
        if t in ("-m", "--match"):
            mod = toks[i + 1] if i + 1 < len(toks) else "?"
            nxt = toks[i + 2] if i + 2 < len(toks) else None
            if mod not in KNOWN_MODULES and (nxt is None or nxt in _MODULE_END):
                matches.append((False, "-m", [mod]))  # option-less unknown module -> maybe
            i += 2  # module name only; its options follow as ordinary options
            continue
        args = []
        i += 1
        while i < len(toks) and not toks[i].startswith("-") and toks[i] != "!":
            args.append(toks[i])
            i += 1
        matches.append((neg, t, args))
        neg = False
    return {"matches": matches, "target": target, "target_args": target_args, "goto": goto}


def parse_save(text: str) -> dict:
    """Parse *-save output into {table: {"policies": {chain: policy|None}, "chains": {chain: [rule]}}}."""
    tables = {}
    cur = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("*"):
            cur = tables.setdefault(line[1:], {"policies": {}, "chains": {}})
        elif cur is None:
            continue
        elif line.startswith(":"):
            parts = line[1:].split()
            if parts:
                pol = parts[1] if len(parts) > 1 else "-"
                cur["policies"][parts[0]] = None if pol == "-" else pol
                cur["chains"].setdefault(parts[0], [])
        elif line.startswith("-A "):
            parts = line.split()
            if len(parts) > 1:
                cur["chains"].setdefault(parts[1], []).append(_parse_rule(line))
    return tables


PROTO_NUM = {"6": "tcp", "17": "udp"}
# Modules whose option-less form never decides anything; any other bare `-m X` evaluates to maybe.
KNOWN_MODULES = {
    "tcp", "udp", "icmp", "icmp6", "multiport", "conntrack", "state", "addrtype", "recent", "set", "mark",
    "connmark", "comment", "limit", "hashlimit", "iprange", "rt",
}
_MODULE_END = {"-m", "--match", "-j", "--jump", "-g", "--goto"}
# Options that never decide a verdict under the packet model (closed set).
IGNORED = {
    "--comment", "--name", "--mask", "--rsource", "--rdest", "--seconds",
    "--hitcount", "--rttl", "--reap", "--icmp-type", "--icmpv6-type",
}
NON_TERMINATING = {
    "LOG", "NFLOG", "ULOG", "MARK", "CONNMARK", "TCPMSS", "TRACE", "AUDIT", "CT",
    "NOTRACK", "SET", "CHECKSUM", "CLASSIFY", "TOS", "DSCP", "TTL", "HL",
}


def _yn(b: bool) -> str:
    return "yes" if b else "no"


def _port_in(port: int, spec: str) -> bool:
    for part in spec.split(","):
        a, sep, b = part.partition(":")
        lo = int(a) if a else 0
        hi = (int(b) if b else 65535) if sep else lo
        if lo <= port <= hi:
            return True
    return False


def _net(spec: str):
    return ipaddress.ip_network(spec, strict=False)


def _opt(opt: str, args: list, pkt: dict):
    """One option -> "yes" | "no" | "maybe" | None (ignored). Raises on malformed args (caller -> maybe)."""
    if opt in IGNORED:
        return None
    if opt == "-p":
        return _yn(PROTO_NUM.get(args[0], args[0]) in (pkt["proto"], "all"))
    if opt == "-o":
        # FORWARD walk only: egress is some docker bridge (one listed in filter DOCKER); unlisted -> no
        a, oifs = args[0], pkt.get("oifs")
        if not oifs:
            return "maybe"
        hit = any(a == o or (a.endswith("+") and o.startswith(a[:-1])) for o in oifs)
        return "maybe" if hit else "no"  # which bridge is unknown, so never yes
    if opt == "-i":
        a = args[0]
        return _yn(a == pkt["iface"] or (a.endswith("+") and pkt["iface"].startswith(a[:-1])))
    if opt == "-s":
        return _yn(_net(args[0]).prefixlen == 0)  # a public client is in no specific source range
    if opt == "-d":
        if pkt.get("dst") is None:
            return "maybe"
        return _yn(ipaddress.ip_address(pkt["dst"]) in _net(args[0]))
    if opt in ("--dport", "--destination-port", "--dports"):
        return _yn(_port_in(pkt["dport"], args[0]))
    if opt == "--ports":
        return "yes" if _port_in(pkt["dport"], args[0]) else "maybe"  # may still match the source port
    if opt in ("--sport", "--sports", "--source-port"):
        return "maybe"  # ephemeral source port: any value is possible
    if opt in ("--ctstate", "--state"):
        states = args[0].split(",")
        if "NEW" in states:
            return "yes"
        return "maybe" if {"DNAT", "SNAT", "UNTRACKED"} & set(states) else "no"
    if opt == "--ctorigdstport":
        return _yn(_port_in(pkt["orig_dport"], args[0]))
    if opt == "--ctdir":
        return {"ORIGINAL": "yes", "REPLY": "no"}.get(args[0], "maybe")
    if opt == "--dst-type":
        return _yn(("LOCAL" if pkt["local"] else "UNICAST") in args[0].split(","))
    if opt == "--syn":
        return _yn(pkt["proto"] == "tcp")
    if opt == "--tcp-flags":
        if pkt["proto"] != "tcp":
            return "no"
        mask = args[0].split(",")
        return "yes" if args[1] == "SYN" and ("SYN" in mask or "ALL" in mask) else "maybe"
    if opt == "--match-set":
        return "no" if "src" in args[1].split(",") else "maybe"
    if opt == "--src-range":
        return "no"
    if opt in ("--mark", "--connmark"):
        # fwmark is 0, so (0 & mask) == value holds exactly when value == 0
        return _yn(int(args[0].partition("/")[0], 0) == 0)
    if opt == "--set":
        return "yes"
    if opt in ("--update", "--rcheck"):
        return "no"  # never seen before: not in any recent list
    return "maybe"  # bare unknown -m, --limit*, --hashlimit*, --dst-range, and anything not in the table


def _match(rule: dict, pkt: dict) -> str:
    res = "yes"
    for neg, opt, args in rule["matches"]:
        if opt == "--rt-type":
            # Amendment A2: an ordinary client sends no routing header -> "no"; negated form stays "maybe"
            if neg:
                res = "maybe"
                continue
            return "no"
        try:
            r = _opt(opt, args, pkt)
        except (ValueError, IndexError, KeyError, TypeError, AttributeError):
            r = "maybe"
        if r is None:
            continue
        if neg and r != "maybe":
            r = "no" if r == "yes" else "yes"
        if r == "no":
            return "no"
        if r == "maybe":
            res = "maybe"
    return res


def _walk(table: dict, chain: str, start: int, pkt: dict, depth: int, budget: list) -> str:
    if depth > 32:
        return "UNKNOWN"
    rules = table["chains"].get(chain)
    if rules is None:
        return "UNKNOWN"
    for i in range(start, len(rules)):
        budget[0] -= 1
        if budget[0] < 0:
            return "UNKNOWN"
        m = _match(rules[i], pkt)
        if m == "no":
            continue
        t = rules[i]["target"]
        if t is None or t in NON_TERMINATING:
            outcome = None
        elif t == "ACCEPT":
            outcome = "ACCEPT"
        elif t in ("DROP", "REJECT"):
            outcome = "DROP"
        elif t == "RETURN":
            outcome = "RETURN"
        elif t in table["chains"]:
            sub = _walk(table, t, 0, pkt, depth + 1, budget)
            outcome = ("RETURN" if rules[i]["goto"] else None) if sub == "RETURN" else sub
        else:
            outcome = "UNKNOWN"  # unknown terminating target (NFQUEUE etc.)
        if m == "yes":
            if outcome is None:
                continue
            return outcome
        rest = _walk(table, chain, i + 1, pkt, depth, budget)  # maybe: assume it did not match
        taken = rest if outcome is None else outcome  # assume it matched
        return rest if taken == rest else "UNKNOWN"
    return "RETURN"


def evaluate(table: dict, chain: str, pkt: dict) -> str:
    """Walk `chain` for `pkt`: "ACCEPT" | "DROP" | "RETURN" | "UNKNOWN"."""
    return _walk(table, chain, 0, pkt, 0, [20000])


def _to_dest(target_args: list, port: int):
    """`--to-destination ip[:port]` / `[v6][:port]` -> (ip, port); malformed or ranged ports raise ValueError."""
    if "--to-destination" not in target_args:
        return None
    v = target_args[target_args.index("--to-destination") + 1]
    if v.startswith("["):
        host, _, p = v[1:].partition("]")
        p = p[1:]
    elif v.count(":") == 1:
        host, _, p = v.partition(":")
    else:
        host, p = v, ""
    return (host, int(p) if p else port)


def find_dnat(nat, proto: str, port: int, wan_addr):
    """First DNAT rule in any nat chain for proto/port whose -d (if any) covers wan_addr -> (ip, port).

    Raises ValueError when a DNAT rule cannot be evaluated (it might be the one that applies).
    """
    for rules in ((nat or {}).get("chains") or {}).values():
        for r in rules:
            if r["target"] != "DNAT":
                continue
            m = {opt: args for neg, opt, args in r["matches"] if not neg}
            try:
                if PROTO_NUM.get(m["-p"][0], m["-p"][0]) != proto or not _port_in(port, m["--dport"][0]):
                    continue
                if "-d" in m and (wan_addr is None or ipaddress.ip_address(wan_addr) not in _net(m["-d"][0])):
                    continue
                return _to_dest(r["target_args"], port)
            except (IndexError, KeyError) as e:
                raise ValueError("unparsable DNAT rule") from e
    return None


def _forward_to_docker_user(filt: dict):
    """filter table whose FORWARD stops right after its unconditional `-j DOCKER-USER`; None if there is none."""
    rules = filt["chains"].get("FORWARD") or []
    for i, r in enumerate(rules):
        if not r["matches"] and r["target"] == "DOCKER-USER" and not r["goto"]:
            return dict(filt, chains=dict(filt["chains"], FORWARD=rules[:i + 1]))
    return None


# ponytail: FORWARD only up to DOCKER-USER; verdicts are inference, B3 checks them with real external connects
def port_reach(rules, *, proto, port, published, has_socket, wan_iface, wan_addr) -> str:
    """Public reachability of one port for one address family: "open" | "blocked" | "unknown" | "na"."""
    if rules is None or wan_iface is None:
        return "unknown"
    if wan_addr is None:
        return "na"
    filt = rules.get("filter")
    if filt is None:
        return "unknown"
    base = {"iface": wan_iface, "proto": proto, "orig_dport": port}
    try:
        hit = find_dnat(rules.get("nat"), proto, port, wan_addr) if published else None
    except ValueError:
        return "unknown"
    if hit:
        fwd = _forward_to_docker_user(filt)
        if fwd is None:
            return "unknown"
        oifs = [a[0] for r in filt["chains"].get("DOCKER") or () for neg, o, a in r["matches"]
                if o == "-o" and not neg and a]
        v = evaluate(fwd, "FORWARD", dict(base, dport=hit[1], dst=hit[0], local=False, oifs=oifs))
        return {"DROP": "blocked", "ACCEPT": "open", "RETURN": "open"}.get(v, "unknown")
    if published and not has_socket:
        return "na"
    v = evaluate(filt, "INPUT", dict(base, dport=port, dst=wan_addr, local=True))
    if v == "RETURN":
        v = filt["policies"].get("INPUT")
    return {"ACCEPT": "open", "DROP": "blocked"}.get(v, "unknown")
