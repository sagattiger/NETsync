"""Read-only monitoring API (/api/integration/*) and its "monitor" tokens."""

from types import SimpleNamespace as NS

from netsync.api import integration as I
from netsync.api.tokens import MONITOR_PREFIX, TOKEN_PREFIX, generate_token


def test_monitor_token_has_its_own_prefix():
    assert generate_token("monitor").startswith(MONITOR_PREFIX) and len(generate_token("monitor")) == 44
    assert generate_token().startswith(TOKEN_PREFIX)
    assert MONITOR_PREFIX != TOKEN_PREFIX


def test_port_counts():
    ports = [NS(values={"oper": 1, "admin": 1}), NS(values={"oper": 2, "admin": 1}), NS(values={"oper": 2, "admin": 2}), NS(values={})]
    assert I.port_counts(ports) == {"total": 4, "up": 1, "down": 1}


def test_health_by_device():
    comps = [NS(kind="processor", device_id=1, values={"load": 10}), NS(kind="processor", device_id=1, values={"load": 30}),
             NS(kind="mempool", device_id=1, values={"used_pct": 40}), NS(kind="mempool", device_id=1, values={"used_pct": 70}),
             NS(kind="processor", device_id=2, values={})]
    cpu, mem = I.health_by_device(comps)
    assert cpu == {1: 20.0} and mem == {1: 70.0}


def test_top_ports_sorted_with_utilisation():
    p = lambda i, a, b, speed=None: NS(id=i, device_id=1, name=f"eth{i}", descr="uplink" if i == 2 else None,
                                       attrs={"speed": speed} if speed else {}, values={"oper": 1, "in_bps": a, "out_bps": b})
    rows = I.top_ports([p(1, 10, 10), p(2, 900_000_000, 100, 1_000_000_000), NS(id=3, device_id=1, name="x", descr=None, attrs={}, values={})], {1: "core"}, 5)
    assert [r["name"] for r in rows] == ["eth2", "eth1"]
    assert rows[0]["util"] == 90 and rows[0]["hostname"] == "core" and rows[0]["alias"] == "uplink"
    assert rows[1]["util"] is None


def test_device_row_has_no_credentials():
    d = NS(id=7, hostname="pve001", sys_name="pve001", device_type="server", os="linux", hardware="x", version="6",
           location_manual=None, sys_location="Osasco", status=2, status_reason="ping lost", uptime=99, last_polled=None,
           app_name=None, snmp_community="secret", snmp_v3={"auth_key": "k"}, ip="10.0.0.1", ip_addresses=["10.0.0.1"])
    row = I.device_row(d, 12.4, None, {"crit": 1})
    assert row["status"] == "crit" and row["cpu"] == 12 and row["mem"] is None and row["location"] == "Osasco"
    assert "secret" not in str(row) and "10.0.0.1" not in str(row) and "snmp" not in " ".join(row)


def test_every_integration_route_requires_the_monitor_token():
    routes = I.router.routes
    assert {r.path for r in routes} == {"/integration/summary", "/integration/devices", "/integration/problems",
                                        "/integration/ports/top", "/integration/events"}
    for r in routes:
        deps = [d.call.__name__ for d in r.dependant.dependencies]
        assert "monitor_token" in deps, r.path
        assert r.methods == {"GET"}, r.path
