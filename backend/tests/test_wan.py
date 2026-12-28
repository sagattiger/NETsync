"""WAN links plugin: active link, checks per link, states, rates, history, and what it reads from the router."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from netsync.models import State
from netsync.plugins.builtin.wan import _validate, logic, service

LINKS = [("ppp1", "Main"), ("ppp2", "Backup")]
CFG = {"warn_loss": 20, "warn_rtt": 0}
T0 = datetime(2026, 1, 1, tzinfo=UTC)


def route(dst, gw, active=True, **kw):
    return {"dst-address": dst, "gateway": gw, "immediate-gw": gw, "active": str(active).lower(), "distance": "1",
            "routing-table": "main", "static": "true", **kw}


def nw(host, status="up", rtt="2ms500us", loss="0"):
    return {"host": host, "status": status, "rtt-avg": rtt, "rtt-jitter": "100us", "loss-percent": loss}


def data(**kw):
    base = {
        "interfaces": [{"name": "ppp1", "running": "true", "disabled": "false", "rx-byte": "1000", "tx-byte": "500"},
                       {"name": "ppp2", "running": "true", "disabled": "false", "rx-byte": "10", "tx-byte": "5"}],
        "addresses": [{"interface": "ppp1", "address": "203.0.113.5/32"}],
        "routes": [route("0.0.0.0/0", "ppp1"), route("0.0.0.0/0", "ppp2", active=False, distance="2"),
                   route("192.0.2.1/32", "ppp1"), route("192.0.2.2/32", "ppp2"),
                   {"dst-address": "192.0.2.1/32", "blackhole": "", "static": "true", "distance": "250"}],
        "netwatch": [nw("192.0.2.1"), nw("192.0.2.2", rtt="10ms")],
    }
    return {**base, **kw}


def test_parse_links():
    assert logic.parse_links(" ppp1 = Main fibre \n\nether2") == [("ppp1", "Main fibre"), ("ether2", "ether2")]
    for bad in ("= x", "a = X\na = Y", "a = X\nb = X", "\n".join(f"e{i}" for i in range(9))):
        with pytest.raises(ValueError):
            _validate({"links": bad})


@pytest.mark.parametrize("text,want", [("1ms895us", 1.895), ("2s", 2000), ("1s5ms", 1005), ("", None), (None, None)])
def test_ms(text, want):
    assert logic.ms(text) == want


def test_active_link():
    assert logic.active_iface(data()["routes"]) == "ppp1"
    failover = [*data()["routes"], route("0.0.0.0/1", "ppp2"), route("128.0.0.0/1", "ppp2")]
    assert logic.active_iface(failover) == "ppp2"  # /1 routes win
    off = [*data()["routes"], route("0.0.0.0/1", "ppp2", active=False, disabled="true")]
    assert logic.active_iface(off) == "ppp1"
    other_table = [route("0.0.0.0/0", "ppp2", **{"routing-table": "via-2"})]
    assert logic.active_iface(other_table) is None
    assert logic.active_iface([route("0.0.0.0/0", "192.0.2.9%ether1")]) == "ether1"


def test_normal_reading():
    r = logic.build(LINKS, data(), None, 1000, CFG)
    a, b = r["links"]
    assert (a["active"], a["main"], a["rtt"], a["address"]) == (True, True, 2.5, "203.0.113.5")
    assert (b["active"], b["up"], b["rtt"], b["state"]) == (False, True, 10.0, State.OK)
    assert a["in_bps"] is None  # no earlier reading
    assert logic.internet(r) == (State.OK, "Traffic on Main (main link)")


def test_rates_and_counter_reset():
    prev = logic.build(LINKS, data(), None, 1000, CFG)
    later = data(interfaces=[{"name": "ppp1", "running": "true", "rx-byte": "4000", "tx-byte": "100"}])
    r = logic.build(LINKS, later, prev, 1030, CFG)
    assert r["links"][0]["in_bps"] == 800 and r["links"][0]["out_bps"] is None  # the counter went back
    assert r["links"][1]["output"] == "The router has no such interface"
    assert logic.rate(10, 5, 3600) is None


def test_main_without_internet_and_moved_to_backup():
    routes = [*data()["routes"], route("0.0.0.0/1", "ppp2")]
    r = logic.build(LINKS, data(routes=routes, netwatch=[nw("192.0.2.1", "down", "0us", "100"), nw("192.0.2.2")]), None, 0, CFG)
    a = r["links"][0]
    assert not a["up"] and a["state"] == State.CRIT and "no internet" in a["output"] and a["loss"] == 100
    state, output = logic.internet(r)
    assert state == State.WARN and output == "Traffic moved to Backup (backup), instead of Main"
    assert logic.wanted_spans(r) == {("down", "ppp1"): a["output"], ("active", "ppp2"): ""}


def test_backup_down_is_a_warning_and_no_route_critical():
    ifs = data()["interfaces"]
    r = logic.build(LINKS, data(interfaces=[ifs[0], {**ifs[1], "running": "false"}], routes=[]), None, 0, CFG)
    assert r["links"][1]["state"] == State.WARN and r["links"][1]["output"] == "Not connected"
    assert logic.internet(r)[0] == State.CRIT


def test_one_silent_address_is_not_the_link():
    routes = [*data()["routes"], route("192.0.2.3/32", "ppp1")]
    r = logic.build(LINKS, data(routes=routes, netwatch=[nw("192.0.2.1"), nw("192.0.2.3", "down", "0us", "100")]), None, 0, CFG)
    a = r["links"][0]
    assert a["up"] and a["loss"] == 0 and (a["checks"], a["checks_up"]) == (2, 1)


def test_loss_and_latency_warnings():
    lossy = data(netwatch=[nw("192.0.2.1", loss="25")])
    assert logic.build(LINKS, lossy, None, 0, CFG)["links"][0]["state"] == State.WARN
    assert logic.build(LINKS, lossy, None, 0, {"warn_loss": 0})["links"][0]["state"] == State.OK
    assert logic.build(LINKS, data(), None, 0, {"warn_rtt": 2})["links"][0]["state"] == State.WARN


def span(kind, iface, start, seen, end=None):
    return SimpleNamespace(kind=kind, interface=iface, started_at=start, seen_at=seen, ended_at=end)


def test_history_periods():
    now = T0 + timedelta(minutes=1)
    active = span("active", "ppp1", T0, T0)
    assert logic.span_changes([active], {("active", "ppp1"): ""}, now) == [] and active.seen_at == now
    add = logic.span_changes([active], {("active", "ppp2"): "", ("down", "ppp1"): "x"}, now + timedelta(seconds=30))
    assert active.ended_at == now + timedelta(seconds=30)
    assert add == [("active", "ppp2", ""), ("down", "ppp1", "x")]


def test_history_does_not_invent_what_was_not_seen():
    s = span("active", "ppp1", T0, T0 + timedelta(hours=1))
    add = logic.span_changes([s], {("active", "ppp1"): ""}, T0 + timedelta(hours=9))  # e.g. a power cut
    assert s.ended_at == T0 + timedelta(hours=1) and add == [("active", "ppp1", "")]


def test_downtime():
    since = T0
    spans = [span("down", "ppp1", T0 - timedelta(hours=1), T0, T0 + timedelta(minutes=5)),
             span("down", "ppp1", T0 + timedelta(hours=1), T0 + timedelta(hours=1, minutes=2)),
             span("down", "ppp1", T0 - timedelta(hours=3), T0, T0 - timedelta(hours=2)),
             span("active", "ppp2", T0, T0 + timedelta(hours=1))]
    assert logic.downtime(spans, since) == {"ppp1": {"outages": 2, "seconds": 420}}


def _router_row(monkeypatch):
    import netsync.probing.secrets as sec

    monkeypatch.setattr(sec, "decrypt", lambda _: {"username": "u", "password": "s3cret"})
    return SimpleNamespace(name="gw", url="https://192.0.2.254", verify_tls=True, secrets_enc="x")


def test_reads_only_and_never_the_full_table(monkeypatch):
    seen = []

    def handler(req):
        seen.append(req)
        path = req.url.path.removeprefix("/rest")
        return httpx.Response(200, json=[nw("192.0.2.1")] if path == "/tool/netwatch" else [])

    out = asyncio.run(service.read_router(_router_row(monkeypatch), httpx.MockTransport(handler)))
    assert out["netwatch"][0]["host"] == "192.0.2.1"
    posts = [r for r in seen if r.method != "GET"]
    assert [r.url.path for r in posts] == ["/rest/ip/route/print"]
    assert json.loads(posts[0].content)[".query"] == [
        "dst-address=0.0.0.0/0", "dst-address=0.0.0.0/1", "#|", "dst-address=192.0.2.1/32", "#|"]


def test_router_errors_do_not_carry_the_password(monkeypatch):
    with pytest.raises(service.WanError) as e:
        asyncio.run(service.read_router(_router_row(monkeypatch), httpx.MockTransport(lambda r: httpx.Response(401))))
    assert "gw" in str(e.value) and "s3cret" not in str(e.value)


def test_metrics_and_services():
    prev = logic.build(LINKS, data(), None, 0, CFG)
    r = logic.build(LINKS, data(), prev, 30, CFG)
    names = {m.name for m in service.samples(r)}
    assert {"wan_in.ppp1", "wan_out.ppp2", "wan_rtt.ppp1", "wan_loss.ppp2"} <= names
    assert [c.name for c in service.results(r)] == ["Internet link", "WAN Main", "WAN Backup"]


def test_notification_type_and_widget():
    from netsync.api.dashboards import Widget
    from netsync.notify_rules import problem_type

    assert problem_type("wan_active") == problem_type("wan_link") == "wan"
    assert Widget(id="a", type="wan").type == "wan"
