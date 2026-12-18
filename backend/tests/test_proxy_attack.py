"""Attack detection on reverse proxies (plugins/builtin/proxies/attack.py)."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from test_proxies import read, source

from netsync.models import Role, State
from netsync.notify_rules import problem_type
from netsync.plugins.builtin.proxies import api, attack, service

CFG = {"attack_min_rps": 20, "attack_factor": 8}
BASE = {"hours": 100, "rps": 5.0, "visitors": 20, "latency": 50, "open": 30}  # an attack from 40 requests/s


def crowd(n, each=0.5):
    return {f"203.0.{i // 250}.{i % 250 + 1}": each for i in range(n)}


def step(state, now, rps, bans=0, base=BASE, **kw):
    return attack.judge(state, {"rps": rps, "down": 0, "ips": crowd(10, (rps or 0) / 10), **kw}, base, CFG, now, bans)


def test_the_limit_follows_what_is_normal():
    assert attack.limits(BASE, CFG)["rps"] == 40
    assert attack.limits({**BASE, "rps": 0.6}, CFG)["rps"] == 20  # a quiet proxy: never below the floor
    new = attack.limits({"hours": 3, "rps": 0.5}, CFG)
    assert not new["learned"] and new["rps"] == 60 and new["open"] is None
    out = step(None, 0, 1, base={"hours": 3, "rps": 0.5})
    assert out["level"] == State.OK and "learning" in out["output"]


def test_normal_traffic_and_small_peaks_are_fine():
    out = step(None, 0, 39)
    assert out["level"] == State.OK and out["state"]["episode"] is None and "attack from 40" in out["output"]


def test_a_flood_warns_and_gets_critical_when_it_hurts():
    a = step(None, 1000, 60, site="shop.example.com")
    assert a["level"] == State.WARN and "mostly shop.example.com" in a["output"] and "normally up to 5.0" in a["output"]
    b = step(a["state"], 1030, 70, err_pct=45, enough=True)
    assert b["level"] == State.CRIT and "45% of requests fail" in b["output"]
    c = step(b["state"], 1060, 60)  # the level of an attack never goes down while it lasts
    assert c["level"] == State.CRIT


@pytest.mark.parametrize("extra,text", [({"latency": 4000}, "answers take 4.0 s"), ({"down": 2}, "2 sites went down")])
def test_other_harm(extra, text):
    out = step(None, 0, 60, **extra)
    assert out["level"] == State.CRIT and text in out["output"]


def test_a_site_that_was_down_before_is_not_harm():
    calm = step(None, 0, 1, down=2)
    assert step(calm["state"], 100, 60, down=2)["level"] == State.WARN


def test_kinds():
    ddos = step(None, 0, 100, ips=crowd(200), bans=3)
    assert ddos["level"] == State.CRIT and ddos["output"].startswith("Possible DDoS attack") and "200 addresses" in ddos["output"]
    assert "CrowdSec banned 3 new addresses" in ddos["output"]
    one = step(None, 0, 100, ips={"203.0.113.9": 90, **crowd(120, 0.05)})
    assert one["level"] == State.WARN and one["output"].startswith("Flood from one address")
    assert "203.0.113.9" not in one["output"]  # alerts don't carry visitors' addresses
    assert list(one["state"]["episode"]["ips"])[0] == "203.0.113.9" and len(one["state"]["episode"]["ips"]) == attack.KEEP_IPS
    slow = step(None, 0, 2, open=900)
    assert slow["level"] == State.WARN and "900 open connections" in slow["output"]
    assert step(None, 0, 200, ips=None)["level"] == State.CRIT  # 5 x the limit


def test_it_ends_after_five_calm_minutes_and_is_remembered():
    a = step(None, 1000, 60)
    b = step(a["state"], 1100, 30)  # under the limit, not calm yet (70%)
    assert b["state"]["episode"]["hot_at"] == 1100
    c = step(b["state"], 1200, 3)
    assert c["level"] == State.WARN and "easing" in c["output"]
    d = step(c["state"], 1401, 3)
    assert d["level"] == State.OK and d["state"]["episode"] is None
    [r] = d["state"]["recent"]
    assert (r["since"], r["end"], r["peak"]) == (1000, 1100, 60) and "ips" not in r


def test_a_read_without_numbers_keeps_the_attack():
    a = step(None, 1000, 60)
    assert step(a["state"], 1030, None)["level"] == State.WARN
    assert step(None, 1000, None)["level"] == State.OK


def test_requests_per_address():
    assert attack.ip_rates(None, {"a": 5}, 60) is None
    assert attack.ip_rates({"a": 10, "b": 5, "c": 100}, {"a": 70, "b": 5, "c": 30, "d": 6}, 60) == {"a": 1, "c": 0.5, "d": 0.1}


# ------------------------------------------------------------------------------------------- with the proxy's read


def watch(**kw):
    return {"cfg": CFG, "base": BASE, "ips": None, "bans": 0, **kw}


def attack_check(ev):
    return next((c for c in ev["checks"] if c.check == "proxy_attack"), None)


def test_a_flood_seen_in_the_proxys_own_counters():
    first = service.evaluate("zoraxy", {}, read(1000, {"200": 1000}), 10_000, watch())
    assert attack_check(first).state == State.OK
    ev = service.evaluate("zoraxy", first["state"], read(13_000, {"200": 13_000}), 10_100, watch(ips=crowd(240)))
    c = attack_check(ev)
    assert c.state == State.CRIT and c.value == 120 and "mostly app.example.com" in c.output
    assert ev["metrics"]["px_visitors"] == 240
    down = service.evaluate("zoraxy", ev["state"], {"ok": False, "message": "timeout"}, 10_130, watch())
    assert attack_check(down).state == State.CRIT and "stopped answering" in attack_check(down).output
    assert attack_check(service.evaluate("zoraxy", first["state"], {"ok": False, "message": "timeout"}, 10_130, watch())) is None


def test_off_or_without_request_numbers_there_is_no_check():
    assert attack_check(service.evaluate("zoraxy", {}, read(1, {"200": 1}), 1)) is None
    from test_proxies import traefik_raw

    raw = {"ok": True, "raw": traefik_raw(metrics=None)}
    assert attack_check(service.evaluate("traefik", {}, raw, 1, watch())) is None


def test_a_proxy_is_read_more_often_during_an_attack():
    now = datetime.now(UTC)
    src = SimpleNamespace(last_run=now - timedelta(seconds=40), last_ms=50, state={"attack": {"episode": {"since": 1}}})
    assert service.is_due(src, 120, now)
    src.last_ms = 5000  # reading it is heavy: don't make it worse
    assert not service.is_due(src, 120, now)
    src.last_ms, src.state = 50, {}
    assert not service.is_due(src, 120, now)


def test_attacking_addresses_are_for_operators_and_admins():
    src = source()
    src.state = {**src.state, "attack": step(None, 0, 100, ips={"203.0.113.9": 90})["state"]}
    out = {r: json.dumps(api.source_out(src, SimpleNamespace(role=r), [], None), default=str) for r in Role}
    assert "203.0.113.9" in out[Role.ADMIN] and "203.0.113.9" in out[Role.OPERATOR] and "203.0.113.9" not in out[Role.VIEWER]
    assert problem_type("proxy_attack") == "attack"
