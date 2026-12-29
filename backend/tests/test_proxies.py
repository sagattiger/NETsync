"""Reverse proxies plugin: Zoraxy and Traefik answers, the sign-in, counters between two reads, checks, secrets."""

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi import HTTPException
from pytest import approx

from netsync.models import Role, State
from netsync.plugins.builtin.proxies import api, client, logic, service
from netsync.probing.secrets import MASK, decrypt, encrypt

USER, PW = "admin", "s3cret-pw"
VISITOR = "151.101.1.77"


def summary(total, codes=None, rules=None, lat=(0, 0), blocked=0):
    return {"TotalRequest": total, "ErrorRequest": 0, "ValidRequest": total, "RequestClientIp": {VISITOR: total},
            "RequestURL": {"/private?token=x": total}, "UserAgent": {"curl": total}, "Downstreams": {},
            "StatusCodes": codes or {}, "ProxyRules": rules or {}, "RequestStatus": {"Blocked": blocked},
            "Latency": {"SumUs": lat[0], "Count": lat[1]}}


HOSTS = [
    {"RootOrMatchingDomain": "app.example.com", "MatchingDomainAlias": ["www.example.com"], "Disabled": False,
     "ActiveOrigins": [{"OriginIpOrDomain": "192.0.2.1:80"}, {"OriginIpOrDomain": "192.0.2.2:80"}], "VirtualDirectories": []},
    {"RootOrMatchingDomain": "Git.example.com", "Disabled": False, "ActiveOrigins": [{"OriginIpOrDomain": "192.0.2.3:80"}],
     "VirtualDirectories": [{"MatchingPath": "/api", "Domain": "192.0.2.4:80"}]},
    {"RootOrMatchingDomain": "old.example.com", "Disabled": True, "ActiveOrigins": [{"OriginIpOrDomain": "192.0.2.5:80"}]},
]
UPTIME = {
    "app.example.com (upstream:0)": [{"Online": False, "StatusCode": 0, "Latency": 0}, {"Online": True, "StatusCode": 200, "Latency": 12}],
    "app.example.com (upstream:1)": [{"Online": False, "StatusCode": 502, "Latency": 3}],
    "Git.example.com": [{"Online": False, "StatusCode": 0, "Latency": 0}],
    "Git.example.com/api": [{"Online": False, "StatusCode": 0, "Latency": 0}],
}
CERTS = [
    {"Domain": "*.example.com", "Filename": "a", "ExpireDate": "2027-01-01 00:00:00", "RemainingDays": 40, "IsFallback": False},
    {"Domain": "unused.example", "Filename": "b", "ExpireDate": "2024-01-01 00:00:00", "RemainingDays": -400, "IsFallback": False},
    {"Domain": "localhost", "Filename": "default", "ExpireDate": "2026-12-18 00:00:00", "RemainingDays": 1, "IsFallback": True},
    {"Domain": "", "Filename": "broken", "ExpireDate": "Unknown", "RemainingDays": 0, "IsFallback": False},
]


def zoraxy_raw(**kw):
    return {"summary": summary(1000, {"200": 900, "502": 100}, {"app.example.com": 700, "git.example.com": 300}),
            "info": {"Version": "3.3.6"}, "hosts": HOSTS, "uptime": UPTIME, "certs": CERTS, **kw}


# ---------------------------------------------------------------------------------------------------- Zoraxy


def test_zoraxy_sites_backends_and_certificates():
    s = logic.zoraxy(zoraxy_raw())
    app, git, old = s["sites"]
    assert app["hosts"] == ["app.example.com", "www.example.com"]
    assert [(b["up"], b["code"], b["ms"]) for b in app["backends"]] == [(True, 200, 12), (False, 502, 3)]  # newest record
    assert logic.site_state(app) == ("part", "1 of 2 backends down: 192.0.2.2:80 (HTTP 502)")
    assert logic.site_state(git)[0] == "down" and len(git["backends"]) == 2
    assert git["counters"]["requests"] == 300  # names are matched without case
    assert not old["enabled"] and logic.site_state(old) is None
    assert [c["name"] for c in s["certs"]] == ["*.example.com", "unused.example"]  # no fallback, no unreadable one
    assert logic.next_expiry(s["certs"])["days"] == 40  # expired long ago = not in use


def test_zoraxy_without_status_codes():
    old = {"TotalRequest": 50, "ErrorRequest": 5, "ValidRequest": 45, "Downstreams": {"app.example.com": 50}}
    s = logic.zoraxy(zoraxy_raw(summary=old))
    assert s["counters"] == {"requests": 50, "failed": 5} and s["notes"]
    assert s["sites"][0]["counters"]["requests"] == 50


@pytest.mark.parametrize("bad", [None, [], "x", {"error": "no"}, {}])
def test_wrong_answers_are_refused(bad):
    with pytest.raises(logic.BadAnswer):
        logic.zoraxy(zoraxy_raw(summary=bad))
    with pytest.raises(logic.BadAnswer):
        logic.traefik({"overview": bad})


def test_only_the_busiest_addresses_are_kept_never_urls_or_browsers():
    ev = service.evaluate("zoraxy", {}, {"ok": True, "raw": zoraxy_raw()}, 1000)
    text = json.dumps([ev["state"], ev["metrics"], [c.output for c in ev["checks"]]])
    assert "token" not in text and "curl" not in text
    assert ev["state"]["view"]["origins"]["ips"][0]["ip"] == VISITOR


def test_top_origins_with_country_and_name():
    summ = summary(100) | {
        "RequestClientIp": {**{f"151.101.9.{i}": i for i in range(1, 31)}, "10.0.0.5": 50, "": 9},
        "BotClientIp": {"151.101.9.30": 30}, "RequestOrigin": {"br": 70, "us": 20, "": 10}}
    o = logic.top_origins(summ, {"151.101.9.30": "NL"}, {"10.0.0.5": "pc.lan"})
    assert o["addresses"] == 31 and o["requests"] == sum(range(1, 31)) + 50
    first, second = o["ips"][:2]
    assert first == {"ip": "10.0.0.5", "requests": 50, "bot": False, "public": False, "country": None, "name": "pc.lan"}
    assert second == {"ip": "151.101.9.30", "requests": 30, "bot": True, "public": True, "country": "NL", "name": None}
    assert len(o["ips"]) == logic.MAX_ORIGINS
    assert o["countries"] == [{"code": "BR", "requests": 70}, {"code": "US", "requests": 20}, {"code": None, "requests": 10}]
    assert logic.top_origins({"TotalRequest": 5}) is None  # the totals alone (a very busy day) or an old version
    assert logic.traefik(traefik_raw())["origins"] is None


# --------------------------------------------------------------------------------------------------- Traefik

NOW = datetime(2026, 12, 17, tzinfo=UTC)
METRICS = f"""# HELP traefik_entrypoint_requests_total x
traefik_entrypoint_requests_total{{code="200",entrypoint="websecure",method="GET",protocol="http"}} 90
traefik_entrypoint_requests_total{{code="502",entrypoint="websecure",method="GET",protocol="http"}} 10
traefik_entrypoint_requests_total{{code="200",entrypoint="traefik",method="GET",protocol="http"}} 5000
traefik_service_requests_total{{code="200",method="GET",protocol="http",service="web@docker"}} 90
traefik_service_request_duration_seconds_sum{{code="200",service="web@docker"}} 4.5
traefik_service_request_duration_seconds_count{{code="200",service="web@docker"}} 90
traefik_service_request_duration_seconds_bucket{{code="200",service="web@docker",le="0.1"}} 80
traefik_open_connections{{entrypoint="websecure",protocol="TCP"}} 7
traefik_open_connections{{entrypoint="traefik",protocol="TCP"}} 1
traefik_tls_certs_not_after{{cn="example.com",sans="example.com",serial="1"}} {NOW.timestamp() + 5 * 86400}
traefik_tls_certs_not_after{{cn="example.com",sans="example.com",serial="2"}} {NOW.timestamp() + 60.5 * 86400}
traefik_tls_certs_not_after{{cn="TRAEFIK DEFAULT CERT",sans="",serial="3"}} 1.7e+09
go_goroutines 12
"""


def traefik_raw(**kw):
    return {
        "overview": {"http": {}}, "version": {"Version": "3.5.0"}, "metrics": METRICS,
        "routers": [
            {"name": "web@docker", "rule": "Host(`shop.example.com`) || Host(`a.example.com`, `b.example.com`)", "status": "enabled"},
            {"name": "bad@file", "rule": "Host(`x.example.com`)", "status": "disabled", "error": ["the service \"no@file\" does not exist"]},
            {"name": "plain@docker", "rule": "PathPrefix(`/p`)", "status": "enabled"},
        ],
        "services": [
            {"name": "web@docker", "status": "enabled", "usedBy": ["web@docker"], "serverStatus": {"http://192.0.2.1:80": "UP", "http://192.0.2.2:80": "DOWN"},
             "loadBalancer": {"servers": [{"url": "http://192.0.2.1:80"}, {"url": "http://192.0.2.2:80"}], "healthCheck": {"path": "/"}}},
            {"name": "plain@docker", "status": "enabled", "usedBy": ["plain@docker"], "serverStatus": {"http://192.0.2.3:80": "UP"},
             "loadBalancer": {"servers": [{"url": "http://192.0.2.3:80"}]}},
            {"name": "api@internal", "status": "enabled"},
        ], **kw}


def test_traefik_sites_metrics_and_errors():
    s = logic.traefik(traefik_raw(), NOW)
    assert [x["key"] for x in s["sites"]] == ["web@docker", "plain@docker"]
    web, plain = s["sites"]
    assert web["name"] == "a.example.com" and web["hosts"] == ["a.example.com", "b.example.com", "shop.example.com"]
    assert logic.site_state(web)[0] == "part"
    assert plain["backends"][0]["up"] is None and logic.site_state(plain) is None  # no health check: UP says nothing
    assert s["counters"]["requests"] == 100 and s["counters"]["s5"] == 10  # its own entry point is left out
    assert s["counters"]["lat_ms"] == 4500 and s["counters"]["lat_n"] == 90 and s["open"] == 7
    assert s["certs"] == [{"name": "example.com", "days": 60}]
    assert s["config_errors"] == ['router bad@file: the service "no@file" does not exist']


def test_traefik_without_metrics_still_shows_sites():
    s = logic.traefik(traefik_raw(metrics=None), NOW)
    assert len(s["sites"]) == 2 and s["counters"] == {} and "Prometheus" in s["notes"][0]


def test_two_services_of_one_host_keep_their_own_name():
    svc = {"status": "enabled", "loadBalancer": {"servers": []}}
    s = logic.traefik(traefik_raw(services=[{**svc, "name": "x@file", "usedBy": ["web@docker"]},
                                            {**svc, "name": "y@file", "usedBy": ["web@docker"]}]), NOW)
    assert [x["name"] for x in s["sites"]] == ["a.example.com (x@file)", "a.example.com (y@file)"]


# -------------------------------------------------------------------------------------------- between two reads


def read(total, codes, **kw):
    return {"ok": True, "raw": zoraxy_raw(summary=summary(total, codes, {"app.example.com": total}, **kw))}


def check(ev, name):
    return next((c for c in ev["checks"] if c.name == name), None)


def test_rates_errors_and_response_time():
    first = service.evaluate("zoraxy", {}, read(1000, {"200": 1000}, lat=(1_000_000, 100)), 10_000)
    assert "px_requests" not in first["metrics"] and check(first, "Server errors") is None
    ev = service.evaluate("zoraxy", first["state"], read(1200, {"200": 1150, "404": 10, "502": 40}, lat=(3_000_000, 200)), 10_100)
    m = ev["metrics"]
    assert m["px_requests"] == approx(2) and m["px_success"] == approx(1.5) and m["px_server_err"] == approx(0.4)
    assert m["px_latency_ms"] == approx(20) and check(ev, "Server errors").value == approx(20)
    assert ev["site_metrics"]["app.example.com"]["px_requests"] == approx(2)
    assert check(ev, "Site app.example.com").state == State.WARN and check(ev, "Site Git.example.com").state == State.CRIT
    assert check(ev, "Site old.example.com") is None
    assert check(ev, "Certificates").value == 40


def test_counters_start_over_at_midnight():
    first = service.evaluate("zoraxy", {}, read(90_000, {"200": 90_000}), 10_000)
    ev = service.evaluate("zoraxy", first["state"], read(50, {"200": 50}), 10_100)
    assert ev["metrics"]["px_requests"] == approx(0.5)


def test_few_requests_are_not_judged_and_long_gaps_are_skipped():
    first = service.evaluate("zoraxy", {}, read(100, {"200": 100}), 10_000)
    few = service.evaluate("zoraxy", first["state"], read(104, {"200": 101, "502": 3}), 10_100)
    assert check(few, "Server errors").value is None and "too few" in check(few, "Server errors").output
    late = service.evaluate("zoraxy", first["state"], read(9000, {"200": 9000}), 10_000 + 4 * 3600)
    assert "px_requests" not in late["metrics"]


def test_failure_is_critical_and_keeps_the_numbers():
    first = service.evaluate("zoraxy", {}, read(100, {"200": 100}), 10_000)
    ev = service.evaluate("zoraxy", first["state"], {"ok": False, "message": "timeout"}, 10_100)
    assert [(c.name, c.state) for c in ev["checks"]] == [("API", State.CRIT)]
    assert ev["state"] == first["state"] and ev["sites"] is None


def test_traefik_configuration_errors_warn():
    ev = service.evaluate("traefik", {}, {"ok": True, "raw": traefik_raw()}, NOW.timestamp())
    assert check(ev, "Configuration").state == State.WARN and "bad@file" in check(ev, "Configuration").output


# ------------------------------------------------------------------------------------------------ HTTP: Zoraxy


class FakeZoraxy:
    def __init__(self, password=PW):
        self.password, self.logins, self.paths, self.session, self.geo = password, 0, [], "s1", []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.paths.append((req.method, path))
        cookies = req.headers.get("cookie", "")
        if path == "/login.html":
            return httpx.Response(200, headers={"set-cookie": "zoraxy_csrf=c1; Path=/"},
                                  text='<meta name="zoraxy.csrf.Token" content="a&#43;b==">')
        if path == "/api/auth/login":
            self.logins += 1
            assert "zoraxy_csrf=c1" in cookies and req.headers["x-csrf-token"] == "a+b=="
            form = parse_qs(req.content.decode())
            if form["username"] != [USER] or form["password"] != [self.password]:
                return httpx.Response(200, json={"error": "Invalid username or password"})
            return httpx.Response(200, headers={"set-cookie": f"Zoraxy={self.session}; Path=/"}, json="OK")
        if f"Zoraxy={self.session}" not in cookies:
            return httpx.Response(307, headers={"location": "/login.html"})
        raw = zoraxy_raw()
        if path == "/api/info/geoip":
            self.geo.append(req.url.params["ip"])
            return httpx.Response(200, json={"CountryIsoCode": "br", "ContinetCode": ""})
        answers = {"/api/stats/summary": raw["summary"], "/api/info/x": raw["info"], "/api/proxy/list": HOSTS,
                   "/api/utm/list": UPTIME, "/api/cert/list": CERTS}
        return httpx.Response(200, json=answers[path])


async def zread(fake, password=PW, session="t"):
    return await client.read("zoraxy", "http://proxy.test:8000", {"username": USER, "password": password},
                             session=session, transport=httpx.MockTransport(fake))


async def test_country_of_busy_addresses_is_looked_up_once():
    client.forget("t")
    client._geo.clear()
    fake = FakeZoraxy()
    r = await zread(fake)
    assert r["ok"] and r["raw"]["geo"] == {VISITOR: "BR"} and fake.geo == [VISITOR]
    r = await zread(fake)
    assert r["raw"]["geo"] == {VISITOR: "BR"} and fake.geo == [VISITOR]  # kept a day
    assert logic.zoraxy(r["raw"])["origins"]["ips"][0]["country"] == "BR"


async def test_zoraxy_signs_in_once_and_again_when_the_session_ends():
    client.forget("t")
    fake = FakeZoraxy()
    r = await zread(fake)
    assert r["ok"] and len(logic.zoraxy(r["raw"])["sites"]) == 3
    assert (await zread(fake))["ok"] and fake.logins == 1
    fake.session = "s2"  # Zoraxy restarted or the session expired
    assert (await zread(fake))["ok"] and fake.logins == 2
    assert {p for m, p in fake.paths if m != "GET"} == {"/api/auth/login"}  # everything else only reads
    client.forget("t")


async def test_a_refused_password_is_not_hammered():
    client.forget("bad")
    fake = FakeZoraxy()
    r = await zread(fake, "wrong-pw", "bad")
    assert not r["ok"] and r["message"] == "user name or password refused" and "wrong-pw" not in json.dumps(r)
    r = await zread(fake, "wrong-pw", "bad")
    assert not r["ok"] and fake.logins == 1
    client.forget("bad")


async def test_not_zoraxy_and_connection_errors():
    r = await client.read("zoraxy", "http://x.test", {"username": USER, "password": PW}, session="n",
                          transport=httpx.MockTransport(lambda q: httpx.Response(200, text="<html>hello")))
    assert not r["ok"] and "no Zoraxy sign-in page" in r["message"]

    def refused(req):
        raise httpx.ConnectError("refused", request=req)

    r = await client.read("traefik", "http://x.test", {}, session="n", transport=httpx.MockTransport(refused))
    assert not r["ok"] and r["message"]


# ----------------------------------------------------------------------------------------------- HTTP: Traefik


def fake_traefik(seen):
    raw = traefik_raw()

    def handler(req):
        seen.append((str(req.url), req.headers.get("authorization")))
        path = req.url.path
        if path == "/api/http/routers":
            page = int(req.url.params["page"])
            part = raw["routers"][:2] if page == 1 else raw["routers"][2:]
            return httpx.Response(200, json=part, headers={"X-Next-Page": "2" if page == 1 else "1"})
        answers = {"/api/overview": raw["overview"], "/api/version": raw["version"], "/api/http/services": raw["services"]}
        return httpx.Response(200, text=METRICS) if path == "/metrics" else httpx.Response(200, json=answers[path])

    return httpx.MockTransport(handler)


async def test_traefik_pages_and_basic_auth():
    seen = []
    r = await client.read("traefik", "http://t.test:8080", {"username": "u", "password": PW}, session="t",
                          transport=fake_traefik(seen))
    assert r["ok"] and len(r["raw"]["routers"]) == 3 and r["raw"]["metrics"]
    assert all(auth for _, auth in seen)


async def test_password_is_not_sent_to_another_metrics_host():
    seen = []
    await client.read("traefik", "http://t.test:8080", {"username": "u", "password": PW}, session="t",
                      metrics_url="http://other.test/metrics", transport=fake_traefik(seen))
    assert [auth for url, auth in seen if "other.test" in url] == [None]


@pytest.mark.parametrize(("code", "text"), [(401, "refused"), (404, "turned on"), (500, "HTTP 500")])
async def test_traefik_errors(code, text):
    r = await client.read("traefik", "http://t.test", {}, session="t",
                          transport=httpx.MockTransport(lambda q: httpx.Response(code)))
    assert not r["ok"] and text in r["message"]


# ------------------------------------------------------------------------------------------------------ secrets


def source(**kw):
    ev = service.evaluate("zoraxy", {}, {"ok": True, "raw": zoraxy_raw()}, 1000)
    return SimpleNamespace(**{"id": 1, "kind": "zoraxy", "name": "Edge", "enabled": True, "device_id": 9, "url": "http://proxy.test:8000",
                              "metrics_url": None, "verify_tls": True, "host_device_id": None, "last_run": None, "last_ok": None,
                              "last_ms": None, "last_error": None, "state": ev["state"],
                              "secrets_enc": encrypt({"username": USER, "password": PW}), **kw})


def body(**kw):
    return api.SourceIn(**{"kind": "zoraxy", "name": "Edge", "url": "http://proxy.test:8000", "username": USER, "password": MASK, **kw})


def test_stored_password_is_kept_but_never_sent_to_a_new_address():
    src = source()
    assert api.secrets_for(body(), src)["password"] == PW
    assert api.secrets_for(body(password="new"), src)["password"] == "new"
    assert "password" not in api.secrets_for(body(password=""), src)
    with pytest.raises(HTTPException):
        api.secrets_for(body(url="http://elsewhere.test:8000"), src)
    assert api.secrets_for(body(url="http://elsewhere.test:8000", password="typed"), src)["password"] == "typed"


def test_who_sees_what():
    src = source()
    out = {r: json.dumps(api.source_out(src, SimpleNamespace(role=r), [], None), default=str) for r in Role}
    assert PW not in "".join(out.values()) and decrypt(src.secrets_enc)["password"] == PW
    assert "proxy.test" in out[Role.ADMIN] and "proxy.test" not in out[Role.OPERATOR]
    assert "192.0.2.1" in out[Role.OPERATOR] and "192.0.2.1" not in out[Role.VIEWER]
    assert "app.example.com" in out[Role.VIEWER]
    assert VISITOR in out[Role.OPERATOR] and VISITOR not in out[Role.VIEWER]


def test_move_up_and_down():
    assert api.moved([1, 2, 3], 3, "up") == [1, 3, 2]
    assert api.moved([1, 2, 3], 1, "down") == [2, 1, 3]
    assert api.moved([1, 2, 3], 1, "up") == [1, 2, 3] and api.moved([1, 2, 3], 3, "down") == [1, 2, 3]


def test_address_is_cleaned():
    assert body(url="http://t.test:8080/dashboard/").url == "http://t.test:8080"
    assert body(url="https://t.test/traefik/").url == "https://t.test/traefik"
    for bad in ("ftp://t.test", "http://u:p@t.test", "http://t.test/?a=1"):
        with pytest.raises(ValueError):
            body(url=bad)


def test_zoraxy_404_home_page_counts_as_up():
    """An API without a home page: the server answered, so it is up. Server errors and no answer stay down."""
    def site(record):
        raw = {"summary": {"TotalRequest": 1}, "hosts": [{"RootOrMatchingDomain": "api.example.com",
               "ActiveOrigins": [{"OriginIpOrDomain": "192.0.2.10:80"}]}], "uptime": {"api.example.com": [record]}}
        return logic.zoraxy(raw)["sites"][0]

    s = site({"Online": False, "StatusCode": 404, "Latency": 5})
    assert s["backends"][0]["up"] is True and s["backends"][0]["code"] == 404
    assert logic.site_state(s) == ("up", "1 of 1 backends up, 5 ms (home page answers HTTP 404)")
    for code in (0, 403, 500, 502):
        assert logic.site_state(site({"Online": False, "StatusCode": code, "Latency": 5}))[0] == "down"
