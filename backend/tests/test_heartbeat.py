"""Outside alert: the signal goes out only while NETsync works, and its address never leaks."""

import logging
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from netsync import general, heartbeat
from netsync.plugins import settings as plugin_settings

NOW = datetime(2026, 1, 1, tzinfo=UTC)
URL = "https://watch.example.com/secret-id"


class FakeRedis:
    def __init__(self):
        self.data = {}

    async def get(self, k):
        return self.data.get(k)

    async def set(self, k, v):
        self.data[k] = v


@pytest.mark.parametrize("devices,ago,stuck", [
    (0, None, False), (3, None, True), (3, 60, False), (3, 900, False), (3, 960, True),
])
def test_stale(devices, ago, stuck):
    last = None if ago is None else NOW - timedelta(seconds=ago)
    assert bool(heartbeat.stale(devices, last, NOW, 300)) is stuck


async def test_problem_when_database_or_queue_fails(monkeypatch):
    def broken():
        raise ConnectionError("password=hunter2")

    monkeypatch.setattr(heartbeat, "redis", broken)
    got = await heartbeat.problem()
    assert "not answering" in got and "hunter2" not in got


@pytest.mark.parametrize("status,ok", [(200, True), (204, True), (302, False), (404, False), (500, False)])
async def test_send_status(status, ok):
    err = await heartbeat.send(URL, httpx.MockTransport(lambda r: httpx.Response(status)))
    assert (err is None) is ok
    assert "secret-id" not in (err or "")


async def test_send_unreachable_hides_the_address():
    def fail(request):
        raise httpx.ConnectError(f"cannot reach {request.url}")

    err = await heartbeat.send(URL, httpx.MockTransport(fail))
    assert "could not be reached" in err and "secret-id" not in err


async def test_beat_sends_only_when_healthy_and_keeps_last_ok(monkeypatch):
    r, sent, trouble = FakeRedis(), [], [None]

    async def problem():
        return trouble[0]

    async def send(url):
        sent.append(url)

    monkeypatch.setattr(heartbeat, "redis", lambda: r)
    monkeypatch.setattr(heartbeat, "problem", problem)
    monkeypatch.setattr(heartbeat, "send", send)
    good = await heartbeat.beat(URL)
    assert good["ok"] and sent == [URL]
    trouble[0] = "stuck"
    bad = await heartbeat.beat(URL)
    assert not bad["ok"] and bad["error"] == "stuck" and sent == [URL]
    assert bad["last_ok"] == good["ts"]


def test_address_is_validated_and_masked():
    general.validate({**general.DEFAULTS, "heartbeat_url": URL})
    for bad in ("hc-ping.com/x", "ftp://a/b", "https://a b"):
        with pytest.raises(ValueError):
            general.validate({**general.DEFAULTS, "heartbeat_url": bad})
    assert plugin_settings.masked(general.plugin, {"heartbeat_url": URL})["heartbeat_url"] == plugin_settings.MASK


async def test_address_is_not_logged(caplog, monkeypatch):
    from netsync.cli import _logging

    before = logging.getLogger("httpx").level
    try:
        _logging()
        with caplog.at_level(logging.INFO):
            await heartbeat.send(URL, httpx.MockTransport(lambda r: httpx.Response(200)))
    finally:
        logging.getLogger("httpx").setLevel(before)
    assert "secret-id" not in caplog.text
