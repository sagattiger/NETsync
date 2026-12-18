"""Weather around the sites on the map (plugins/builtin/topology/weather.py)."""

import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from netsync.plugins.builtin.topology import weather as w

NOW = datetime(2026, 6, 1, 12, 30, tzinfo=UTC)
SQUARE = [[[[-50, -25], [-45, -25], [-45, -20], [-50, -20], [-50, -25]]]]
SITE = {"id": 1, "lat": -23.0, "lon": -47.0}


def hour(n=0, **kw):
    return {"at": f"2026-06-01T{12 + n}:00:00Z", "temp": 20, "humidity": 50, "wind": 10, "wind_from": 90, "rain": 0,
            "symbol": "cloudy", **kw}


def risks(hours=(), warnings=(), fires=(), events=(), power=(3, 0)):
    return [(r["kind"], r["level"]) for r in w.site_risks(SITE, list(hours), list(warnings), list(fires), list(events), power, NOW)]


def test_area_and_distance():
    assert w.in_area(-23, -47, SQUARE) and not w.in_area(-23, -40, SQUARE)
    hole = [[*SQUARE[0], [[-48, -24], [-46, -24], [-46, -22], [-48, -22], [-48, -24]]]]
    assert not w.in_area(-23, -47, hole)
    assert w.km(0, 0, 0, 1) == pytest.approx(111.2, abs=0.2)


def test_forecast_is_read_by_hour():
    body = {"properties": {"timeseries": [
        {"time": "2026-06-01T12:00:00Z", "data": {"instant": {"details": {"air_temperature": 21.5, "wind_speed": 10, "wind_from_direction": 180}},
         "next_1_hours": {"summary": {"symbol_code": "rain"}, "details": {"precipitation_amount": 2.5}}}},
        {"time": "2026-06-03T12:00:00Z", "data": {"instant": {"details": {}}}}]}}
    [h] = w.parse_forecast(body)
    assert (h["temp"], h["wind"], h["rain"], h["symbol"]) == (21.5, 36, 2.5, "rain")


def test_inmet_warning_times_are_brasilia_and_bad_ones_are_skipped():
    good = {"id": 1, "descricao": "Tempestade", "severidade": "Perigo", "inicio": "2026-06-01 09:00", "fim": "2026-06-01 23:59",
            "encerrado": False, "riscos": ["Risco de corte de energia elétrica"],
            "poligono": json.dumps({"type": "Polygon", "coordinates": SQUARE[0]})}
    out = w.parse_inmet({"hoje": [good, {**good, "id": 2, "encerrado": True}, {**good, "id": 3, "poligono": "broken"}], "futuro": [good]})
    assert [(x["id"], x["level"], x["start"]) for x in out] == [(1, 2, "2026-06-01T12:00:00+00:00")]
    [r] = w.site_risks(SITE, [], out, [], [], (1, 0), NOW)
    assert r["kind"] == "warning" and "power cuts possible" in r["text"]


def test_fires_and_disasters():
    fires = w.parse_fires("lat,lon,satelite,data\n  -23.05, -47.0,GOES-19,2026-06-01 11:40:00\nbad,row,x,y\n")
    assert len(fires) == 1 and risks(fires=fires) == [("fire", 2)]
    feature = {"geometry": {"coordinates": [-47.2, -23.1]}, "properties": {
        "eventtype": "FL", "iscurrent": "true", "alertlevel": "Orange", "name": "Flood in Brazil", "url": {"report": "javascript:x"}}}
    quake = {**feature, "properties": {**feature["properties"], "eventtype": "EQ"}}
    [e] = w.parse_gdacs({"features": [feature, quake]})
    assert e["url"] is None and risks(events=[e]) == [("flood", 2)]


def test_rain_wind_snow_and_power_levels():
    assert risks([hour()]) == []
    assert risks([hour(), hour(1, rain=16, symbol="heavyrainandthunder"), hour(2, wind=95)]) == [("wind", 3), ("rain", 2), ("storm", 1)]
    assert risks([hour(n, rain=3, symbol="snow") for n in range(4)]) == [("snow", 2)]
    assert risks(power=(4, 4)) == [("power", 3)] and risks(power=(4, 3)) == [] and risks(power=(0, 0)) == []


class FakeRedis(dict):
    async def get(self, k):
        return super().get(k)

    async def set(self, k, v, ex=None):
        self[k] = v


def test_answers_are_cached_and_an_old_one_survives_a_failure(monkeypatch):
    store, calls = FakeRedis(), []
    monkeypatch.setattr(w, "redis", lambda: store)
    fail = False

    def answer(req):
        calls.append(req)
        if fail:
            return httpx.Response(503)
        return httpx.Response(200, json={"properties": {"timeseries": []}}, headers={"Last-Modified": "x"})

    async def run():
        nonlocal fail
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as c:
            a = await w.forecast(c, -23.123456, -47.987654, "noc@example.com\r\nX: y")
            await w.forecast(c, -23.12, -47.99, None)
            assert a["ok"] and len(calls) == 1
            assert dict(calls[0].url.params) == {"lat": "-23.12", "lon": "-47.99"}  # rounded: about 1 km
            assert calls[0].headers["user-agent"] == "NETsync-weather/1.0 noc@example.com X: y"
            [key] = store
            store[key] = json.dumps({**json.loads(store[key]), "until": 0})
            fail = True
            b = await w.forecast(c, -23.12, -47.99, None)
            assert b["data"] == [] and b["ok"] is False
            await w.forecast(c, -23.12, -47.99, None)
            assert len(calls) == 2  # waits before it asks again

    asyncio.run(run())


def test_a_slow_gdacs_does_not_hold_the_map_and_arrives_later(monkeypatch):
    store = FakeRedis()
    monkeypatch.setattr(w, "redis", lambda: store)
    monkeypatch.setattr(w, "PATIENCE", 0.01)
    real = httpx.AsyncClient

    async def slow(_req):
        await asyncio.sleep(0.1)
        return httpx.Response(200, json={"features": []})

    monkeypatch.setattr(w.httpx, "AsyncClient", lambda **_kw: real(transport=httpx.MockTransport(slow)))

    async def run():
        assert (await w.gdacs())["ok"] is False
        await asyncio.sleep(0.3)
        assert (await w.gdacs())["ok"] is True

    asyncio.run(run())


def test_only_the_sources_that_cover_the_sites_are_asked(monkeypatch):
    asked = []

    def source(name, data):
        async def get(*_a):
            asked.append(name)
            return {"data": data, "at": 1, "ok": True}
        return get

    soon = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    for name, data in (("forecast", [hour() | {"at": soon}]), ("inmet", []), ("inpe", {}), ("gdacs", [])):
        monkeypatch.setattr(w, name, source(name, data))
    out = asyncio.run(w.collect([{"id": 7, "lat": 48.8, "lon": 2.3}], {7: (2, 2)}))
    assert asked == ["forecast", "gdacs"]
    assert [s["name"] for s in out["sources"]] == ["MET Norway", "GDACS"]
    assert out["sites"][0]["risks"][0]["kind"] == "power" and len(out["sites"][0]["hours"]) == 1
