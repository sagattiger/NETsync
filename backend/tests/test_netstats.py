from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from pytest import approx

from netsync.plugins.base import DeviceContext
from netsync.plugins.builtin.netstats import COUNTERS, GAUGES, NetstatsModule


class FakeSnmp:
    def __init__(self, values: dict):
        self.values = values

    async def get(self, *oids):
        return {o: self.values.get(o) for o in oids}


def snmp_with(**named):
    oids = {**GAUGES, **COUNTERS}
    return FakeSnmp({oids[k]: v for k, v in named.items()})


def component(values=None):
    return SimpleNamespace(kind="netstat", index="0", enabled=True, deleted=False, values=values or {})


async def test_discover_only_when_tcp_mib_answers():
    ctx = DeviceContext(None, snmp_with(), [], datetime.now(UTC))
    assert await NetstatsModule().discover(ctx) == []
    ctx = DeviceContext(None, snmp_with(tcp_estab=3), [], datetime.now(UTC))
    assert [s.kind for s in await NetstatsModule().discover(ctx)] == ["netstat"]


async def test_rates_and_checks_over_two_polls():
    mod = NetstatsModule()
    t0 = datetime.now(UTC)
    first = await mod.poll(DeviceContext(None, snmp_with(tcp_estab=5, tcp_out_segs=1000, tcp_retrans_segs=10,
                                                         udp_in_errors=0), [component()], t0))
    assert first.checks == []  # no rates on the first poll
    stored = first.values[("netstat", "0")]

    second = await mod.poll(DeviceContext(None, snmp_with(tcp_estab=7, tcp_out_segs=11000, tcp_retrans_segs=1010,
                                                          udp_in_errors=600), [component(stored)], t0 + timedelta(seconds=100)))
    metrics = {m.name: m.value for m in second.metrics}
    assert metrics["tcp_estab"] == 7
    assert metrics["tcp_out_segs"] == approx(100)  # (11000-1000)/100s
    assert metrics["tcp_retrans_pct"] == approx(10)  # 10 of 100 segs/s retransmitted
    checks = {c.check: c for c in second.checks}
    assert checks["tcp_retrans"].value == approx(10)
    assert checks["udp_errors"].value == approx(6)


async def test_retransmit_rate_not_judged_on_idle_host():
    mod = NetstatsModule()
    t0 = datetime.now(UTC)
    stored = {"ts": t0.timestamp(), "tcp_out_segs": 1000, "tcp_retrans_segs": 0}
    # 80 segments in 100 s (0.8/s), 50 of them retransmits = 62.5% but meaningless
    res = await mod.poll(DeviceContext(None, snmp_with(tcp_estab=2, tcp_out_segs=1080, tcp_retrans_segs=50),
                                       [component(stored)], t0 + timedelta(seconds=100)))
    tcp = next(c for c in res.checks if c.check == "tcp_retrans")
    assert tcp.value is None
    assert "low traffic" in tcp.output


async def test_counter_wrap_is_skipped():
    mod = NetstatsModule()
    t0 = datetime.now(UTC)
    stored = {"ts": t0.timestamp(), "tcp_out_segs": 5000}
    res = await mod.poll(DeviceContext(None, snmp_with(tcp_estab=1, tcp_out_segs=10), [component(stored)],
                                       t0 + timedelta(seconds=60)))
    assert "tcp_out_segs" not in {m.name for m in res.metrics}


class ExtendSnmp(FakeSnmp):
    """A host with the netsync-tcp extend."""

    def __init__(self, values, lines):
        super().__init__(values)
        self.lines, self.walked = lines, []

    async def walk(self, oid):
        self.walked.append(oid)
        return {str(i + 1): line.encode() for i, line in enumerate(self.lines)}


def lines(out, retrans, syn, fast=0, slow=0, lost=0, timeouts=0):
    return ["# netsync-tcp 1", f"TCPLostRetransmit {lost}", f"TCPFastRetrans {fast}", f"TCPSlowStartRetrans {slow}",
            f"TCPTimeouts {timeouts}", f"TCPSynRetrans {syn}", f"OutSegs {out}", f"RetransSegs {retrans}", "SynSent 1", "SynRecv 12"]


async def two_polls(after):
    mod, t0 = NetstatsModule(), datetime.now(UTC)
    comp = component()
    comp.attrs = {"tcp_types": True}
    first = await mod.poll(DeviceContext(None, ExtendSnmp(snmp_with(tcp_out_segs=0, tcp_retrans_segs=0).values,
                                                          lines(0, 0, 0)), [comp], t0))
    comp.values = first.values[("netstat", "0")]
    snmp = ExtendSnmp(snmp_with(tcp_out_segs=10000, tcp_retrans_segs=3000).values, after)
    res = await mod.poll(DeviceContext(None, snmp, [comp], t0 + timedelta(seconds=100)))
    return {m.name: m.value for m in res.metrics}, next(c for c in res.checks if c.check == "tcp_retrans")


async def test_unanswered_connection_attempts_are_not_data_loss():
    m, tcp = await two_polls(lines(10000, 3000, 2990, fast=6, slow=3, timeouts=2990))
    assert m["tcp_rtx_syn"] == approx(29.9) and m["tcp_rtx_data"] == approx(0.1)
    parts = m["tcp_rtx_syn"] + m["tcp_rtx_fast"] + m["tcp_rtx_slowstart"] + m["tcp_rtx_timeout"]
    assert parts == approx(30)  # the chart's parts add up to the total
    assert m["tcp_syn_sent"] == 1 and m["tcp_syn_recv"] == 12
    assert m["tcp_retrans_pct"] == approx(30)  # the total is still graphed
    assert not any(k.startswith("tcpx_") for k in m)
    assert tcp.value == approx(0.1)  # no alert
    assert "data 0.10%" in tcp.output and "1 outgoing, 12 incoming" in tcp.output


async def test_lost_data_still_alerts():
    _, tcp = await two_polls(lines(10000, 3000, 100, fast=2000, slow=500, lost=50))
    assert tcp.value == approx(29)


async def test_without_an_answer_the_total_is_judged():
    m, tcp = await two_polls([])
    assert tcp.value == approx(30) and "tcp_rtx_data" not in m


async def test_extend_is_found_at_discovery_and_only_then_polled():
    snmp = ExtendSnmp(snmp_with(tcp_estab=3).values, lines(1, 0, 0))
    [spec] = await NetstatsModule().discover(DeviceContext(None, snmp, [], datetime.now(UTC)))
    assert spec.attrs == {"tcp_types": True}
    snmp.walked.clear()
    await NetstatsModule().poll(DeviceContext(None, snmp, [component()], datetime.now(UTC)))
    assert not any("8072" in o for o in snmp.walked)
