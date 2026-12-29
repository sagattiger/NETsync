"""Security plugin: what the port scan and the router's connections turn into, and the nmap container's limits."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from netsync.models import State
from netsync.notify_rules import problem_type
from netsync.plugins.builtin.security import _validate, rules, service, targets, traffic

sys.path.insert(0, str(Path(__file__).parents[2] / "plugins" / "nmap"))
import scanner  # noqa: E402

NOW = datetime(2026, 1, 10, 12, tzinfo=UTC)


# ------------------------------------------------------------------------------------------- nmap container

@pytest.mark.parametrize("bad", ["8.8.8.8", "127.0.0.1", "169.254.1.1", "0.0.0.0", "224.0.0.1", "-iL", "10.0.0.1 8.8.8.8",
                                 "10.0.0.0/24", "example.com", ""])
def test_scanner_refuses_everything_but_one_private_address(bad):
    with pytest.raises(ValueError):
        scanner.command(bad, "22", 100)


def test_scan_command_is_unprivileged_and_harmless():
    cmd = scanner.command(" 10.0.0.5 ", "22,80", 75)
    assert cmd[-1] == "10.0.0.5" and "-sT" in cmd and "--unprivileged" in cmd
    assert not any(w in " ".join(cmd) for w in ("brute", "exploit", "vuln", "intrusive", "dos"))


def test_common_ports():
    text = "# x\nhttp\t80/tcp\t0.48\nssh 22/tcp 0.18\nx 1/udp 0.9\nrare 60000/tcp 0.0001\n"
    got = scanner.common_ports(text, top=2)
    assert 80 in got and 22 in got and 60000 not in got and 1 not in got and 2375 in got and got == sorted(set(got))


XML = """<?xml version="1.0"?><nmaprun><host {host}><ports><extraports state="closed" count="9"/>
<port protocol="tcp" portid="6379"><state state="open"/><service name="redis" product="Redis key-value store" version="7.2" method="probed" conf="10"/>
<script id="redis-info" output="&#xa;  Version: 7.2&#xa;"/><script id="other" output="x"/></port>
<port protocol="tcp" portid="22"><state state="filtered"/></port></ports></host>
<runstats><finished exit="{exit}" errormsg="no route"/></runstats></nmaprun>"""


def test_parse():
    got = scanner.parse(XML.format(host="", exit="success"))
    assert not got["timed_out"] and len(got["ports"]) == 1
    p = got["ports"][0]
    assert p["port"] == 6379 and p["probed"] and p["scripts"] == {"redis-info": "Version: 7.2"}
    late = XML.format(host="", exit="success").replace("Version: 7.2&#xa;", "Module: x&#xa;" * 60 + "Version: 7.2&#xa;")
    assert "Version" in scanner.parse(late)["ports"][0]["scripts"]["redis-info"]
    assert scanner.parse(XML.format(host='timedout="true"', exit="success"))["timed_out"]
    for bad in ("", "<nmaprun/>", XML.format(host="", exit="error")):
        with pytest.raises(ValueError):
            scanner.parse(bad)


# ---------------------------------------------------------------------------------------------- port rules

def port(n, service="", probed=True, ip="10.0.0.5", exposed=False, **kw):
    return {"port": n, "service": service, "probed": probed, "ip": ip, "exposed": exposed, "scripts": {}, **kw}


def found(*ports):
    return [(f.rule, f.severity) for f in rules.judge_host(list(ports))]


def test_normal_ports_raise_nothing():
    assert found(port(22, "ssh", product="OpenSSH", version="9.6p1 Ubuntu"), port(80, "http", product="nginx"),
                 port(443, "http", tls=True, exposed=True), port(25, "smtp", exposed=True)) == []


@pytest.mark.parametrize("scripts,service", [
    ({"redis-info": "Version: 7.2"}, "redis"), ({"mongodb-databases": "databases  totalSize = 1"}, "mongodb"),
    ({"docker-version": "Version: 27"}, "docker"), ({"vnc-info": "Security types:  None (1)"}, "vnc"),
    ({"memcached-info": "Authentication: no"}, "memcached"), ({"ftp-anon": "Anonymous FTP login allowed (FTP code 230)"}, "ftp")])
def test_no_password(scripts, service):
    assert ("no_password", rules.WARN) in found(port(1, service, scripts=scripts))
    assert ("no_password", rules.CRIT) in found(port(1, service, scripts=scripts, exposed=True))


@pytest.mark.parametrize("scripts", [{"redis-info": "ERROR: Authentication required"}, {"memcached-info": "Authentication: yes"},
                                     {"mongodb-databases": "errmsg = requires authentication"}, {"vnc-info": "VNC Authentication (2)"}])
def test_password_set(scripts):
    assert not any(r == "no_password" for r, _ in found(port(1, "x", scripts=scripts)))


def test_databases_are_a_notice_inside_and_critical_outside():
    assert found(port(3306, "mysql")) == [("sensitive", rules.NOTICE)]
    assert found(port(3306, "mysql", exposed=True)) == [("exposed", rules.CRIT)]
    assert found(port(33060, "mysql", exposed=True)) == [("exposed", rules.CRIT)]
    assert found(port(5432, "http")) == []  # a web page on that port, not a database
    # the same port on two addresses, only one of them exposed: said once, the worse
    assert found(port(3306, "mysql"), port(3306, "mysql", ip="10.0.1.5", exposed=True)) == [("exposed", rules.CRIT)]


def test_forbidden_and_weak_services():
    assert found(port(9091, "http", scripts={"http-title": "Transmission Web Interface"})) == [("torrent", rules.WARN)]
    assert found(port(9050, "tor-socks")) == [("tor", rules.WARN)]
    assert found(port(9050, "tor-socks", probed=False)) == []  # only nmap's guess from the number
    assert found(port(4444, "http", product="Metasploit")) == [("backdoor", rules.CRIT)]
    assert found(port(23, "telnet", probed=False)) == [("cleartext", rules.WARN)]
    assert found(port(1080, "socks5", scripts={"socks-open-proxy": "status: open"})) == [("open_proxy", rules.WARN)]
    assert found(port(22, "ssh", product="OpenSSH", version="7.2p2")) == [("old_version", rules.NOTICE)]
    assert found(port(22, "ftp", product="vsftpd", version="2.0.8 or later")) == [("cleartext", rules.NOTICE)]
    assert found(port(80, "http", product="Apache httpd", version="2.4.49", exposed=True)) == [("old_version", rules.WARN)]
    assert all(set(r) >= {"why", "todo"} for r in rules.RULES.values())


def test_forwards():
    base = {"chain": "dstnat", "action": "dst-nat", "to-addresses": "10.0.0.5"}
    got = rules.forwards([{**base, "protocol": "tcp", "dst-port": "2201", "to-ports": "22"},
                          {**base, "protocol": "tcp", "dst-port": "8000-8002"}, {**base, "protocol": "udp", "dst-port": "53"},
                          {**base, "protocol": "tcp", "dst-port": "99", "disabled": "true"},
                          {"chain": "srcnat", "action": "masquerade"}])
    assert got == {("10.0.0.5", p) for p in (22, 8000, 8001, 8002)}


# ------------------------------------------------------------------------------------------------- traffic

VPS, NET, CUST = "10.0.50.7", traffic.Networks(["10.0.50.0/24", "10.0.0.0/24"]), traffic.Networks(["10.0.50.0/24"])


def row(dst, dport, proto="tcp", src=VPS, sport=40000, reply=True, **kw):
    return {".id": f"*{src}{dst}{dport}{proto}{sport}", "protocol": proto, "src-address": src, "src-port": str(sport), "dst-address": dst,
            "dst-port": str(dport), "seen-reply": str(reply).lower(), **kw}


def outside(n):
    return [f"9.9.{i // 250}.{i % 250 + 1}" for i in range(n)]


def judge(rows, lists=traffic.NO_LISTS, customers=CUST):
    w = traffic.Watch()
    w.add(traffic.parse(rows), 1000, NET, customers)
    return {ip: [(f.rule, f.severity) for f in fs] for ip, fs in w.judge(customers, lists).items()}


def test_normal_traffic_raises_nothing():
    rows = [row(ip, 443, sport=40000 + i) for i, ip in enumerate(outside(200))]
    rows += [row(ip, 53, "udp", sport=50000 + i) for i, ip in enumerate(outside(100))]
    rows += [row("9.9.9.9", 25), row("9.9.9.9", 22), row("10.0.0.53", 53, "udp"), {"src-address": "fe80::1"}, {}]
    assert judge(rows) == {}


def test_abuse_is_recognised():
    assert judge([row(ip, 25) for ip in outside(5)]) == {VPS: [("spam", rules.WARN)]}
    assert judge([row(ip, 25) for ip in outside(30)]) == {VPS: [("spam", rules.CRIT)]}
    assert judge([row(ip, 22, reply=False) for ip in outside(60)]) == {VPS: [("attack", rules.CRIT)]}
    assert judge([row(ip, 8080, reply=False) for ip in outside(60)]) == {VPS: [("port_scan", rules.WARN)]}
    assert judge([row("9.9.9.9", p, reply=False) for p in range(8000, 8040)]) == {VPS: [("port_scan", rules.WARN)]}
    assert judge([row(ip, 6881 + i, "udp") for i, ip in enumerate(outside(4))]) == {VPS: [("torrent", rules.WARN)]}
    assert judge([row(ip, 20000 + i, "udp", sport=33333) for i, ip in enumerate(outside(45))]) == {VPS: [("p2p", rules.WARN)]}
    assert judge([row("9.9.9.9", 14444)]) == {VPS: [("mining", rules.WARN)]}
    assert judge([row("9.9.9.9", 443, sport=i) for i in range(2000, 2300)]) == {VPS: [("flood", rules.WARN)]}


def test_threat_lists():
    lists = traffic.Lists(traffic.Networks(["9.9.0.0/24"]), frozenset({"8.8.4.4"}), frozenset(outside(3)))
    assert judge([row("9.9.0.5", 443)], lists) == {VPS: [("malware", rules.WARN)]}
    assert judge([row("8.8.4.4", 443)], lists) == {VPS: [("malware", rules.CRIT)]}
    assert ("tor", rules.NOTICE) in judge([row(ip, 443) for ip in outside(3)], lists)[VPS]
    assert traffic.parse_drop('{"cidr":"9.9.0.0/20"}\n{"type":"metadata"}\nnonsense\n{"cidr":"0.0.0.0/0"}\n{"cidr":"10.0.0.0/8"}') == ["9.9.0.0/20"]
    assert traffic.parse_ips("# c\n8.8.4.4\n10.0.0.1\n[2001:db8::1]\n") == ["8.8.4.4"]


def test_customers_reaching_into_other_networks():
    rows = [row("10.0.0.9", 22, reply=False), row("10.0.0.9", 443), row("10.0.50.8", 22)]
    assert judge(rows) == {VPS: [("intrusion", rules.WARN)]}
    assert judge([row("10.0.0.9", 22, src="10.0.0.3")]) == {}  # not a customer
    assert judge([row("9.9.9.9", 25, src="172.16.0.1")]) == {}  # not a watched network


def test_flood_needs_two_readings_and_ignores_two_way_traffic():
    w = traffic.Watch()

    def read(t, up, down):
        w.add(traffic.parse([row("9.9.9.9", 443, "udp", **{"orig-bytes": str(up), "repl-bytes": str(down)})]), t, NET)
        return [f.rule for f in w.judge().get(VPS, [])]

    gb = 10**9
    assert read(0, 0, 0) == [] and read(60, gb, 0) == [] and read(120, 2 * gb, 0) == ["flood"]
    assert read(180, 3 * gb, gb // 10) == [] and read(240, 3 * gb, gb // 10) == []


def test_old_connections_are_forgotten():
    w = traffic.Watch()
    w.add(traffic.parse([row(ip, 25) for ip in outside(9)]), 0, NET)
    assert w.judge()
    w.add([], traffic.WINDOW + 1, NET)
    assert not w.judge() and not w.flows


def test_networks_lookup_matches_ipaddress():
    n = traffic.Networks(["10.0.0.0/25", "10.0.0.128/25", "192.0.2.4/32", "2001:db8::/32"])
    assert "10.0.0.255" in n and "10.0.1.0" not in n and "192.0.2.4" in n and "192.0.2.3" not in n and not traffic.Networks()


# ----------------------------------------------------------------------------------------- targets, service

def test_only_ip_book_networks_are_scanned():
    d = SimpleNamespace(id=4, hostname="vm1", guest_id=101, ip="10.0.0.5", ip_addresses=["10.0.0.5", "172.17.0.1", "8.8.8.8"])
    directory = targets.Directory([d], {"10.0.0.9": "web"})
    got = targets.to_scan(directory, {"10.0.0.9", "10.0.0.10", "10.0.0.255"}, {*d.ip_addresses}, targets.networks("10.0.0.0/24"),
                          targets.networks("10.0.0.10"))
    assert {ip: (m.key, m.label) for ip, m in got.items()} == {"10.0.0.5": ("d4", "vm1"), "10.0.0.9": ("10.0.0.9", "web (10.0.0.9)")}
    with pytest.raises(ValueError):
        _validate({"exclude": "10.0.0.300"})


def test_when_to_scan():
    cfg, at = {"scan": True, "scan_hour": 3, "scan_days": 1}, datetime(2026, 1, 10, 3, 5, tzinfo=UTC)
    assert service.scan_due({}, cfg, at) and service.scan_due({"nightly": at.timestamp() - 86000}, cfg, at)
    assert not service.scan_due({"nightly": at.timestamp() - 300}, cfg, at)
    assert not service.scan_due({}, cfg, at.replace(hour=4)) and not service.scan_due({"job": "x"}, cfg, at)
    assert not service.scan_due({}, {**cfg, "scan": False}, at)
    assert not service.scan_due({"nightly": at.timestamp() - 2 * 86400}, {**cfg, "scan_days": 7}, at)


def test_new_ports_are_marked():
    first = service.merge_ports([], [{"ip": "a", "port": 22}], True, NOW)
    assert first[0]["new"] is False
    second = service.merge_ports(first, [{"ip": "a", "port": 22}, {"ip": "a", "port": 80}], False, NOW + timedelta(days=1))
    assert [(p["port"], p["new"]) for p in second] == [(22, False), (80, True)] and second[0]["since"] == NOW.isoformat()


def finding(**kw):
    return SimpleNamespace(**{"label": "vm1", "severity": 1, "title": "Telnet", "closed_at": None, "accepted_at": None, **kw})


def test_one_service_per_machine():
    def states(*f):
        return {c.name: (c.state, c.output) for c in service.host_checks(f, NOW)}

    assert states(finding(), finding(severity=2, title="Spam")) == {"vm1": (State.CRIT, "Spam; Telnet")}
    assert states(finding(accepted_at=NOW)) == {"vm1": (State.OK, "Nothing open")}
    assert states(finding(closed_at=NOW)) == {"vm1": (State.OK, "Nothing open")}
    assert states(finding(severity=0), finding(closed_at=NOW - timedelta(days=2))) == {}
    assert problem_type("security_host") == "security"


class Rows:
    """Just enough of a session for save_findings."""

    def __init__(self):
        self.rows = []

    async def scalars(self, _):
        return list(self.rows)

    def add(self, r):
        self.rows.append(r)


async def _life():
    s, m = Rows(), targets.Machine("d1", "vm1", 1)

    async def save(at, *f, **kw):
        await service.save_findings(s, m, "scan", list(f), at, **kw)

    small, big = (rules.Found("exposed", "23", sev, "t") for sev in (1, 2))
    await save(NOW, small)
    r = s.rows[0]
    r.accepted_at, r.accepted_by = NOW, "admin"
    await save(NOW, small)
    assert r.accepted_at and len(s.rows) == 1
    await save(NOW, big)
    assert r.accepted_at is None and r.severity == 2  # worse than what was accepted
    await save(NOW + timedelta(hours=1), close_after=timedelta(days=14))
    assert r.closed_at is None  # part of the machine could not be scanned
    await save(NOW + timedelta(hours=1))
    assert r.closed_at
    await save(NOW + timedelta(hours=2), small)
    assert r.closed_at is None and r.times == 2 and len(s.rows) == 1


def test_life_of_a_finding():
    import asyncio

    asyncio.run(_life())


def test_widget_is_saved_but_never_public():
    from netsync.api.dashboards import Widget
    from netsync.api.public import build_payload

    w = Widget(id="s", type="security", limit=8, compact=True)
    assert w.type == "security" and w.limit == 8
    dash = SimpleNamespace(id=1, name="x", public_name=None, description=None, widgets=[w.model_dump()])
    assert build_payload(dash, "24h", {}, [], {}, {})["widgets"] == []
