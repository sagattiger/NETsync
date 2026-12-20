"""Workflow alerts (n8n and friends): payload, auth header, HMAC signature, retries."""

import asyncio
import hashlib
import hmac
import json
from datetime import UTC, datetime

import httpx
import pytest

from netsync import general
from netsync.plugins.base import AlertEvent
from netsync.plugins.builtin import notify

EV = AlertEvent(0, "pve002", "Memory", 0, 2, "97% used", datetime(2026, 11, 15, 10, 0, tzinfo=UTC),
                "http://netsync:8080/devices/4")



@pytest.fixture(autouse=True)
def address(monkeypatch):
    monkeypatch.setitem(general._current, "public_url", "http://netsync:8080/")


def run(config, responses):
    sent = []
    real = httpx.AsyncClient

    def handler(request):
        sent.append(request)
        return httpx.Response(responses.pop(0) if responses else 200)

    class Client(real):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(handler), **kw)

    orig, notify.httpx.AsyncClient = notify.httpx.AsyncClient, Client
    orig_sleep = asyncio.sleep

    async def no_sleep(_):
        await orig_sleep(0)

    asyncio.sleep = no_sleep
    try:
        error = None
        try:
            asyncio.run(notify.WorkflowChannel().send(EV, config))
        except Exception as e:  # noqa: BLE001
            error = e
    finally:
        notify.httpx.AsyncClient = orig
        asyncio.sleep = orig_sleep
    return sent, error


def test_payload_is_complete_and_signed():
    sent, error = run({"url": "http://n8n/webhook/x", "auth_header": "X-API-Key", "auth_value": "k1", "signing_secret": "s1"}, [])
    assert error is None and len(sent) == 1
    r = sent[0]
    body = json.loads(r.content)
    assert body["event"] == "problem" and body["state"] == "CRIT" and body["previous_state"] == "OK"
    assert body["device"]["hostname"] == "pve002" and body["service"]["name"] == "Memory"
    assert body["links"]["problems"] == "http://netsync:8080/problems" and "97% used" in body["text"]
    assert r.headers["X-API-Key"] == "k1" and r.headers["X-NETsync-Event"] == "problem"
    want = "sha256=" + hmac.new(b"s1", r.content, hashlib.sha256).hexdigest()
    assert r.headers["X-NETsync-Signature"] == want


def test_retries_server_errors_but_not_client_errors():
    sent, error = run({"url": "http://n8n/x"}, [502, 503, 200])
    assert error is None and len(sent) == 3
    sent, error = run({"url": "http://n8n/x"}, [404])
    assert isinstance(error, httpx.HTTPStatusError) and len(sent) == 1


def test_recovery_and_state_change_names():
    async def payload(old, new):
        return await notify.workflow_payload(AlertEvent(0, "h", "s", old, new, "", EV.time, EV.url))

    assert asyncio.run(payload(2, 0))["event"] == "recovery"
    assert asyncio.run(payload(1, 2))["event"] == "change"


def test_summary_links_to_the_device_and_not_to_the_host_name():
    ev = AlertEvent(0, "web01.example.net", "TCP", 0, 1, "failed opens 0.07/s, loss 10%", EV.time, EV.url)
    body = asyncio.run(notify.workflow_payload(ev))
    assert body["summary"] == ("WARN - web01 / TCP: failed opens 0.07 per second, loss 10%\n"
                               "http://netsync:8080/devices/4")
    assert body["text"] == body["summary"] and body["links"]["device"] == "http://netsync:8080/devices/4"
    assert body["device"]["hostname"] == "web01.example.net"  # workflows that match on the name keep working
    assert body["service"]["output"] == "failed opens 0.07/s, loss 10%"
    assert "web01.example.net" not in notify.subject(ev) + notify.body(ev)


def test_probe_links_do_not_break_the_problems_link():
    ev = AlertEvent(0, "Site (probe)", "Status", 0, 2, "down", EV.time, "http://netsync:8080/probes/7")
    links = asyncio.run(notify.workflow_payload(ev))["links"]
    assert links == {"device": "http://netsync:8080/probes/7", "problems": "http://netsync:8080/problems"}


@pytest.mark.parametrize(("name", "label"), [
    ("web01.example.net", "web01"), ("web01", "web01"), ("10.0.0.5", "10.0.0.5"), ("fd00::5", "fd00::5"),
    ("Site a.example.net (probe)", "Site a.example.net (probe)"),
])
def test_host_label(name, label):
    assert notify.host_label(name) == label
