"""Blocking attackers on MikroTik routers (plugins/builtin/proxies/blocker.py), against a simulated RouterOS."""

import base64
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from netsync.models import State
from netsync.plugins.base import AlertEvent
from netsync.plugins.builtin.proxies import block_api, blocker, service
from netsync.probing.secrets import encrypt

# is_global is False for the documentation ranges, so these tests use well-known public addresses
BAD, BAD2, FAKED, OFFICE = "8.8.4.4", "9.9.9.9", "1.1.1.1", "8.8.8.8"
PROXY = "192.168.50.10"


class RouterOS:
    """Just enough of the REST API."""

    def __init__(self, rule=True):
        self.entries, self.calls, self.n = {}, [], 0
        self.rules = [{"chain": "prerouting", "action": "drop", "src-address-list": blocker.LIST, "disabled": "false"}] if rule else []
        self.conns = [{"src-address": f"{BAD}:50001", "tcp-state": "established"}, {"src-address": BAD, "tcp-state": "time-wait"},
                      {"src-address": f"{BAD2}:40000", "tcp-state": "syn-sent"}]
        self.addresses = [{"address": "192.168.50.1/24"}, {"address": "4.2.2.1/24"}]

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.raw_path.decode().split("?")[0].removeprefix("/rest")
        self.calls.append((req.method, path))
        if req.headers["authorization"] != "Basic " + base64.b64encode(b"netsync:pw").decode():
            return httpx.Response(401, json={"error": 401, "message": "Unauthorized"})
        if path == "/system/resource":
            return httpx.Response(200, json={"version": "7.21.4 (stable)"})
        if path == "/ip/address":
            return httpx.Response(200, json=self.addresses)
        if path == "/ip/dns":
            return httpx.Response(200, json={"servers": "208.67.222.222", "dynamic-servers": ""})
        if path == "/ip/firewall/raw":
            return httpx.Response(200, json=self.rules)
        if path == "/ip/firewall/connection/print":
            assert f"reply-src-address={PROXY}:443" in json.loads(req.content)[".query"]
            return httpx.Response(200, json=self.conns)
        if path == "/ip/firewall/address-list":
            if req.method == "PUT":
                b = json.loads(req.content)
                if b["address"] in [e["address"] for e in self.entries.values()]:
                    return httpx.Response(400, json={"error": 400, "message": "Bad Request", "detail": "failure: already have such entry"})
                self.n += 1
                self.entries[f"*{self.n}"] = b
                return httpx.Response(201, json={".id": f"*{self.n}", **b})
            return httpx.Response(200, json=[{".id": i, **e} for i, e in self.entries.items() if e["address"] == req.url.params["address"]])
        if req.method == "DELETE" and path.startswith("/ip/firewall/address-list/*"):  # the router doesn't decode %2A
            self.entries.pop(path.rsplit("/", 1)[1])
            return httpx.Response(204)
        return httpx.Response(404, json={"error": 404, "message": "Not Found"})


def router(ros, password="pw"):
    return blocker.Router("http://router.test", "netsync", password, transport=httpx.MockTransport(ros))


# ------------------------------------------------------------------------------------------------------ rules


def test_what_is_never_blocked():
    allow = blocker.networks("8.8.8.0/24  # office\n1.2.3.4, 5.6.7.0/24\n\nnonsense")
    assert [str(n) for n in allow[0]] == ["8.8.8.0/24", "1.2.3.4/32", "5.6.7.0/24"] and allow[1] == ["nonsense"]
    for ip in ("10.0.0.5", "192.168.1.1", "100.64.0.9", "127.0.0.1", "0.0.0.0", "224.0.0.5", "2001:4860:4860::8888", "x", "8.8.4.4:80", OFFICE):
        assert blocker.refuse(ip, allow[0]), ip
    assert blocker.refuse(BAD, allow[0]) is None
    assert blocker.known_networks(["0.0.0.0/0", "", None, "2001:db8::/32", "4.2.2.1/24"]) == blocker.known_networks(["4.2.2.0/24"])


def test_pick_takes_only_the_busy_ones():
    ips = {BAD: 50, BAD2: 80, OFFICE: 500, "192.168.1.9": 900, "4.4.4.4": 9, "5.5.5.5": 70}
    protected = blocker.known_networks([OFFICE])
    assert blocker.pick(ips, protected, {"5.5.5.5"}, 10, 100) == [BAD2, BAD]
    assert blocker.pick(ips, protected, set(), 10, 1) == [BAD2]
    assert blocker.pick(ips, protected, set(), 10, -3) == [] and blocker.pick(None, [], set(), 10, 5) == []
    assert len(blocker.pick({f"8.1.{i}.1": 99 for i in range(90)}, [], set(), 10, 100)) == blocker.PER_READ


def test_rule_and_query():
    ok = RouterOS().rules[0]
    assert blocker.has_rule([ok])
    for change in ({"disabled": "true"}, {"action": "accept"}, {"src-address-list": "other"}, {"chain": "output"}):
        assert not blocker.has_rule([{**ok, **change}])
    q = blocker.to_proxy_query(["192.168.1.2"])
    assert q[0] == "reply-src-address=192.168.1.2" and q.count("#|") == 2 and q[-1] == "#|"


# ----------------------------------------------------------------------------------------------------- router


async def test_router_block_twice_and_unblock():
    ros = RouterOS()
    async with router(ros) as r:
        assert await blocker.inspect(r, [PROXY]) == {"version": "7.21.4 (stable)", "rule": True, "networks": 3, "connections": 2}
        assert await r.connections([PROXY]) == {BAD: 2}  # a half-open connection proves nothing: its address can be faked
        await r.block(BAD, 60, "x")
        await r.block(BAD, 60, "x")
        assert [e["timeout"] for e in ros.entries.values()] == ["60m"] and list(ros.entries.values())[0]["list"] == blocker.LIST
        await r.unblock(BAD)
        assert ros.entries == {}


async def test_router_errors_never_show_the_password():
    async with router(RouterOS(), "wrong-secret") as r:
        with pytest.raises(blocker.RouterError, match="refused") as e:
            await r.version()
        assert "wrong-secret" not in str(e.value)

    def down(_):
        raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")

    async with blocker.Router("https://router.test", "a", "b", transport=httpx.MockTransport(down)) as r:
        with pytest.raises(blocker.RouterError, match="certificate is not trusted"):
            await r.version()


# -------------------------------------------------------------------------------------- from attack to block


@pytest.fixture
async def db(tmp_path, monkeypatch):
    pytest.importorskip("aiosqlite")
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import netsync.db
    from netsync.models import (Base, BlockRouter, Device, IpbBook, IpBlock, IpbNetwork, MitigationDay, ProxySource,
                                Service)

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    async with engine.begin() as c:
        await c.run_sync(lambda conn: Base.metadata.create_all(conn, tables=[
            m.__table__ for m in (Device, ProxySource, BlockRouter, IpBlock, IpbBook, IpbNetwork, Service, MitigationDay)]))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(netsync.db, "SessionLocal", maker)
    async with maker() as s:
        s.add(Device(id=1, hostname="edge (proxy)", device_type="proxy", ip_addresses=[]))
        s.add(Device(id=2, hostname="office", ip=OFFICE, ip_addresses=[]))
        s.add(ProxySource(id=1, device_id=1, kind="zoraxy", name="Edge", url=f"http://{PROXY}:8000", state={}))
        s.add(BlockRouter(id=1, name="Border", url="http://router.test", secrets_enc=encrypt({"username": "netsync", "password": "pw"}), info={}))
        await s.commit()
    yield maker
    await engine.dispose()


@pytest.fixture
def ros(monkeypatch):
    fake = RouterOS()
    monkeypatch.setattr(blocker, "connect", lambda url, sec, verify: blocker.Router(
        url, sec["username"], sec["password"], transport=httpx.MockTransport(fake)))
    return fake


IPS = {BAD: 200, BAD2: 90, FAKED: 80, OFFICE: 300, "4.2.2.9": 70, "10.0.0.8": 500}


def aware(monkeypatch):
    """SQLite gives times back without a zone: compare without one."""
    class Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(UTC).replace(tzinfo=None)

    monkeypatch.setattr(blocker, "datetime", Now)


async def test_only_confirmed_attackers_are_blocked(db, ros, monkeypatch):
    aware(monkeypatch)
    res = await blocker.block_attackers(1, IPS, {})
    assert res["blocked"] == {BAD: ["Border"]} and not res["errors"]
    assert "no connection" in res["refused"][FAKED] and "no connection" in res["refused"][BAD2]
    assert "protected" in res["refused"]["4.2.2.9"]  # in the router's own network
    assert OFFICE not in res["refused"]  # a device in NETsync: not even asked
    assert [e["address"] for e in ros.entries.values()] == [BAD]
    assert (await blocker.block_attackers(1, {BAD: 200}, {}))["blocked"] == {}  # already blocked
    async with db() as s:
        row = await s.get(blocker.IpBlock, 1)
        assert row.rps == 200 and row.created_by is None and await blocker.count_active(s, blocker.datetime.now()) == 1
    assert await blocker.unblock(1) == [] and ros.entries == {}
    assert (await blocker.block_attackers(1, {BAD: 200}, {}))["blocked"] == {}  # an admin unblocked it: left alone for a day
    async with db() as s:
        assert await blocker.count_active(s, blocker.datetime.now()) == 0


async def test_when_nothing_is_blocked(db, ros, monkeypatch):
    aware(monkeypatch)
    assert await blocker.block_attackers(1, IPS, {"block_auto": False}) is None
    assert "allowlist" in (await blocker.block_attackers(1, IPS, {"block_allow": "8.8.4.4/99"}))["errors"][0]
    assert (await blocker.block_attackers(1, IPS, {"block_allow": f"{BAD}"}))["blocked"] == {}
    ros.addresses = []  # what belongs to the router can't be read
    res = await blocker.block_attackers(1, IPS, {})
    assert res["blocked"] == {} and "Border" in res["errors"][0] and ros.entries == {}


async def test_status_says_when_the_rule_is_missing(db, ros, monkeypatch):
    aware(monkeypatch)
    ros.rules = []
    await blocker.check_routers()
    async with db() as s:
        state, text = await blocker.status(s, blocker.datetime.now())
        assert state == State.WARN and "drop rule" in text


def test_the_alert_says_what_was_blocked():
    ev = AlertEvent(1, "edge", "Attack detection", 0, 2, "Flood", datetime.now(UTC), "")
    other = AlertEvent(1, "edge", "API", 0, 2, "timeout", datetime.now(UTC), "")
    out = service.told([(1, ev), (2, other)], {"blocked": {BAD: ["Border"]}, "errors": ["B: timeout"]})
    assert out[0][1].output == "Flood. 1 address blocked automatically. Blocking failed on B: timeout" and out[1][1] is other
    assert service.told([(1, ev)], None) == [(1, ev)]


def test_router_password_stays_with_its_address():
    row = SimpleNamespace(url="https://router.test", secrets_enc=encrypt({"username": "netsync", "password": "pw"}))
    body = block_api.RouterIn(name="Border", url="https://router.test/rest/", username="netsync", password="********")
    assert body.url == "https://router.test" and block_api.secrets_for(body, row)["password"] == "pw"
    with pytest.raises(HTTPException):
        block_api.secrets_for(block_api.RouterIn(name="B", url="https://evil.test", username="netsync"), row)
    out = block_api.router_out(SimpleNamespace(id=1, name="B", enabled=True, last_check=None, last_error=None, info={}, verify_tls=True, **vars(row)), False)
    assert "url" not in out and "username" not in out


# ------------------------------------------------------------------------------- DDoS protection widget numbers

from netsync.plugins.builtin.proxies import mitigation  # noqa: E402


def test_what_others_than_staff_see():
    assert mitigation.mask_ip("203.0.113.7") == "203.0.113.x"
    assert mitigation.mask_ip("2804:6ee0:140:0:71ae::d") == "2804:6ee0:140::/48"
    assert mitigation.mask_ip("nonsense") == "hidden"
    assert mitigation.domain_of("ec2-1-2-3-4.compute.amazonaws.com.") == "amazonaws.com"
    assert mitigation.domain_of("201-1-2-3.dsl.telesp.net.br") == "telesp.net.br"
    assert mitigation.domain_of("host.example.de") == "example.de"
    assert mitigation.domain_of("localhost") is None and mitigation.domain_of(None) is None


def test_months_and_countries():
    from datetime import date

    assert mitigation.months_back(date(2026, 2, 10), 3) == ["2025-12", "2026-01", "2026-02"]
    assert mitigation.merge_counts([{"BR": 2, "US": 1}, {"US": 3, "bad": 9}, {}]) == [{"code": "US", "n": 4},
                                                                                       {"code": "BR", "n": 2}]


def mitigation_aware(monkeypatch):
    aware(monkeypatch)
    monkeypatch.setattr(mitigation, "datetime", blocker.datetime)


async def test_blocks_and_attacks_are_counted_for_good(db, ros, monkeypatch):
    mitigation_aware(monkeypatch)
    now = blocker.datetime.now()
    async with db() as s:
        src = await s.get(blocker.ProxySource, 1)
        src.state = {"attack": {"episode": {"since": now.timestamp(), "hot_at": now.timestamp(), "level": 2}}}
        await s.commit()
    await mitigation.attack_started(1, now.timestamp())
    assert (await blocker.block_attackers(1, IPS, {}))["blocked"] == {BAD: ["Border"]}
    await mitigation.attack_mitigated(1)
    await mitigation.attack_mitigated(1)  # the same attack counts once

    async def countries(url, ips, **kw):
        return {ip: "BR" for ip in ips}

    async def names(ips):
        return {ip: "bad-host.dsl.example.com.br" for ip in ips}

    monkeypatch.setattr(mitigation_client(), "countries", countries)
    monkeypatch.setattr(service, "reverse_names", names)
    assert await mitigation.look_up("http://zoraxy", session="k", verify=True) == 1
    assert await mitigation.look_up("http://zoraxy", session="k", verify=True) == 0  # nothing left to look up
    async with db() as s:
        assert (await s.get(blocker.ProxySource, 1)).state["attack"]["episode"]["mitigated"] is True
        staff = await mitigation.summary(s, full=True, now=now)
        public = await mitigation.summary(s, full=False, now=now)
    assert (staff["attacks"], staff["mitigated"], staff["blocked"], staff["active"]) == (1, 1, 1, 1)
    assert staff["attacking"] is True and staff["countries"] == [{"code": "BR", "n": 1}]
    assert staff["recent"][0] | {"at": None} == {"ip": BAD, "country": "BR", "name": "bad-host.dsl.example.com.br",
                                                 "at": None, "auto": True, "active": True}
    assert public["recent"][0]["ip"] == "8.8.4.x" and public["recent"][0]["name"] == "example.com.br"
    assert staff["months"][-1][1:] == [1, 1]
    out = mitigation.public_widget({"id": "w", "type": "ddos"}, {"public_title": "Protection"}, public)
    assert out["title"] == "Protection" and set(out) == {"id", "type", "title", *mitigation.EMPTY}
    assert "Border" not in str(out) and BAD not in str(out)


def mitigation_client():
    from netsync.plugins.builtin.proxies import client

    return client


async def test_first_run_seeds_from_what_is_kept(db, monkeypatch):
    mitigation_aware(monkeypatch)
    now = blocker.datetime.now()
    start = now.replace(tzinfo=UTC).timestamp() - 3600
    async with db() as s:
        s.add(blocker.IpBlock(ip=BAD, source_id=1, routers=["Border"], created_at=now.replace(microsecond=0) - __import__(
            "datetime").timedelta(minutes=50), expires_at=now))
        s.add(blocker.IpBlock(ip=BAD2, source_id=None, routers=["Border"], created_by="admin", created_at=now,
                              expires_at=now, looked_up=True, country="US"))
        src = await s.get(blocker.ProxySource, 1)
        src.state = {"attack": {"recent": [{"since": start, "end": start + 900}, {"since": start - 86400 * 3,
                                                                                   "end": start - 86400 * 3 + 60}]}}
        await s.commit()
    async with db() as s:
        assert await mitigation.seed(s) is True
    async with db() as s:
        assert await mitigation.seed(s) is False  # only once
        data = await mitigation.summary(s, full=True, now=now)
    assert (data["attacks"], data["mitigated"], data["blocked"]) == (2, 1, 2)
    assert data["countries"] == [{"code": "US", "n": 1}] and data["since"] is not None
