"""Weather for the map of sites: forecast, official warnings, fires and disasters near each site.

Every source is free for commercial use with attribution and needs no key:

- MET Norway (CC BY 4.0): forecast per site. The only one that is told where a site is, rounded to about 1 km.
- INMET: official warnings in Brazil, with the area they cover.
- INPE: fires seen by satellite in South America, a new list every 10 minutes.
- GDACS (UN / EU): floods, cyclones and large fires worldwide.

Answers are cached in Redis, so the number of people looking at the map doesn't change the number of requests. The
pictures (clouds, rain, snow, floods, fires) are NASA tiles that the browser loads by itself.
"""

from __future__ import annotations

import asyncio
import csv
import json
import logging
import math
import re
import time
from datetime import UTC, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import httpx

from netsync.alerting import redis

log = logging.getLogger(__name__)

USER_AGENT = "NETsync-weather/1.0"
MET = "https://api.met.no/weatherapi/locationforecast/2.0/compact"
INMET = "https://apiprevmet3.inmet.gov.br/avisos/ativos"
INPE = "https://dataserver-coids.inpe.br/queimadas/queimadas/focos/csv/10min/"
GDACS = "https://www.gdacs.org/gdacsapi/api/events/geteventlist/EVENTS4APP"

KEEP = 6 * 3600  # an old answer is better than none for this long
RETRY = 300
PATIENCE = 8  # seconds the map waits for GDACS, which can take a minute
FIRE_HOURS = 3
FIRE_KM = 25
EVENT_KM = {"FL": 100, "WF": 50, "TC": 300}
BRASILIA = timezone(timedelta(hours=-3))  # INMET's times; no daylight saving since 2019

_locks: dict[str, asyncio.Lock] = {}
_met_slots = asyncio.Semaphore(4)
_background: set[asyncio.Task] = set()


# ---------------------------------------------------------------- geometry


def km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 12742 * math.asin(min(1.0, math.sqrt(h)))


def in_ring(lat: float, lon: float, ring: list) -> bool:
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1], strict=True):
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def in_area(lat: float, lon: float, area: list) -> bool:
    """``area``: a list of polygons, each an outer ring and its holes, as in a GeoJSON MultiPolygon."""
    return any(p and in_ring(lat, lon, p[0]) and not any(in_ring(lat, lon, hole) for hole in p[1:]) for p in area)


# ---------------------------------------------------------------- what each source says


def parse_forecast(body: dict) -> list[dict]:
    """Hour by hour, the first two days. Wind in km/h, rain (or melted snow) in mm."""
    out = []
    for t in body["properties"]["timeseries"]:
        one = t["data"].get("next_1_hours")
        if not one or len(out) >= 48:
            break
        now = t["data"]["instant"]["details"]
        out.append({"at": t["time"], "temp": now.get("air_temperature"), "humidity": now.get("relative_humidity"),
                    "wind": round((now.get("wind_speed") or 0) * 3.6), "wind_from": now.get("wind_from_direction"),
                    "rain": one["details"].get("precipitation_amount") or 0, "symbol": one["summary"]["symbol_code"]})
    return out


def parse_inmet(body: dict) -> list[dict]:
    out = {}
    for w in (body.get("hoje") or []) + (body.get("futuro") or []):
        try:
            geo = w["poligono"]
            geo = json.loads(geo) if isinstance(geo, str) else geo
            area = [geo["coordinates"]] if geo["type"] == "Polygon" else geo["coordinates"]
            area = [[[[round(float(x), 3), round(float(y), 3)] for x, y, *_ in ring] for ring in p] for p in area]
            start, end = (datetime.strptime(w[k][:16], "%Y-%m-%d %H:%M").replace(tzinfo=BRASILIA).astimezone(UTC)
                          for k in ("inicio", "fim"))
        except (KeyError, TypeError, ValueError) as e:
            log.debug("INMET warning %s skipped: %s", w.get("id"), e)
            continue
        if w.get("encerrado"):
            continue
        level = {"perigo potencial": 1, "perigo": 2, "grande perigo": 3}.get(str(w.get("severidade", "")).strip().lower(), 1)
        risks = w.get("riscos") or []
        out[w["id"]] = {"id": w["id"], "title": str(w.get("descricao") or "Aviso")[:120], "level": level,
                        "severity": str(w.get("severidade") or "")[:40], "start": start.isoformat(), "end": end.isoformat(),
                        "text": " ".join(map(str, risks if isinstance(risks, list) else [risks]))[:600], "area": area}
    return sorted(out.values(), key=lambda w: w["level"])  # the worst one is drawn on top


def parse_fires(text: str) -> list[list]:
    out = []
    for row in csv.DictReader(text.splitlines()):
        try:
            at = datetime.strptime(row["data"].strip(), "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
            out.append([round(float(row["lat"]), 3), round(float(row["lon"]), 3), int(at.timestamp())])
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return out


def parse_gdacs(body: dict) -> list[dict]:
    out = []
    for f in body.get("features") or []:
        p = f.get("properties") or {}
        if p.get("eventtype") not in EVENT_KM or str(p.get("iscurrent")).lower() != "true":
            continue
        try:
            lon, lat = f["geometry"]["coordinates"][:2]
            url = (p.get("url") or {}).get("report") or ""
            out.append({"kind": p["eventtype"], "name": str(p.get("name") or "")[:160], "lat": float(lat), "lon": float(lon),
                        "level": {"green": 1, "orange": 2, "red": 3}.get(str(p.get("alertlevel")).lower(), 1),
                        "since": p.get("fromdate"), "url": url if url.startswith("https://www.gdacs.org/") else None})
        except (KeyError, TypeError, ValueError):
            continue
    return out


# ---------------------------------------------------------------- what it means for a site


def _wet_text(hours: list[dict], now: datetime) -> str:
    peak = max(hours, key=lambda h: h["rain"])
    wait = (datetime.fromisoformat(peak["at"]) - now).total_seconds() / 3600
    return f"{peak['rain']:.0f} mm/h " + ("now" if wait < 1 else f"in {wait:.0f} h")


def site_risks(site: dict, hours: list[dict], warnings: list[dict], fires: list, events: list[dict],
               power: tuple[int, int], now: datetime) -> list[dict]:
    """[{kind, level 1-3, text, start (when it is still to come)}], the worst first. ``hours``: the next 12; ``power``: (devices, unreachable ones)."""
    out: list[dict] = []

    def add(kind: str, level: int, text: str, start: str | None = None) -> None:
        if level:
            out.append({"kind": kind, "level": level, "text": text, "start": start})

    total, dark = power
    if total and total == dark:
        add("power", 3 if total > 1 else 2, (f"All {total} devices are" if total > 1 else "Its only device is")
            + " unreachable: possible power cut or lost uplink")
    if hours:
        snow = [h for h in hours if re.search("snow|sleet", h["symbol"])]
        wet = [h for h in hours if h not in snow]
        if wet:
            mm = max(h["rain"] for h in wet)
            add("rain", 3 if mm >= 30 else 2 if mm >= 15 else 1 if mm >= 7 else 0, f"Heavy rain, {_wet_text(wet, now)}")
        if snow:
            mm = sum(h["rain"] for h in snow)  # 1 mm of water is about 1 cm of snow
            add("snow", 3 if mm >= 20 else 2 if mm >= 10 else 1 if mm >= 2 else 0, f"Snow, about {mm:.0f} cm in 12 h")
        wind = max(h["wind"] for h in hours)  # average over 10 minutes; gusts are stronger
        add("wind", 3 if wind >= 90 else 2 if wind >= 62 else 1 if wind >= 45 else 0, f"Strong wind, {wind} km/h")
        if any("thunder" in h["symbol"] for h in hours):
            add("storm", 1, "Thunderstorms in the next 12 h")
    for w in warnings:
        if datetime.fromisoformat(w["end"]) > now and in_area(site["lat"], site["lon"], w["area"]):
            later = datetime.fromisoformat(w["start"]) > now
            cut = "; power cuts possible" if "energia" in w["text"].lower() else ""
            add("warning", w["level"], f"INMET: {w['title']} ({w['severity']}){cut}", w["start"] if later else None)
    near = [d for d in (km(site["lat"], site["lon"], f[0], f[1]) for f in fires) if d <= FIRE_KM]
    if near:
        d = min(near)
        add("fire", 3 if d < 3 else 2 if d < 10 else 1, f"Fire seen {d:.0f} km away in the last {FIRE_HOURS} h")
    for e in events:
        if (d := km(site["lat"], site["lon"], e["lat"], e["lon"])) <= EVENT_KM[e["kind"]]:
            add({"FL": "flood", "WF": "fire", "TC": "wind"}[e["kind"]], e["level"], f"{e['name']}, {d:.0f} km away")
    return sorted(out, key=lambda r: -r["level"])


# ---------------------------------------------------------------- fetching, with a shared cache


def _headers(contact: str | None = None) -> dict:
    contact = re.sub(r"[^\x21-\x7e]+", " ", contact or "").strip()[:120]
    return {"User-Agent": f"{USER_AGENT} {contact}".strip()}


async def _cached(key: str, load) -> dict:
    """{data, at, ok}. ``load(previous)`` returns (data, seconds to keep, Last-Modified)."""
    name = f"netsync:weather:{key}"

    async def read() -> dict:
        raw = await redis().get(name)
        return json.loads(raw) if raw else {"data": None, "at": 0, "until": 0, "modified": None, "ok": False}

    hit = await read()
    if hit["until"] > time.time():
        return hit
    async with _locks.setdefault(key, asyncio.Lock()):
        hit = await read()
        if hit["until"] > time.time():
            return hit
        now = time.time()
        try:
            data, ttl, modified = await load(hit)
            hit = {"data": data, "at": now, "until": now + ttl, "modified": modified, "ok": True}
        except Exception as e:  # noqa: BLE001 - the map must load whatever a weather service answers
            log.warning("weather source %s failed: %s", key.split(":")[0], type(e).__name__)
            hit = {**hit, "data": hit["data"] if now - hit["at"] < KEEP else None, "until": now + RETRY, "ok": False}
        await redis().set(name, json.dumps(hit), ex=KEEP)
        return hit


async def forecast(client: httpx.AsyncClient, lat: float, lon: float, contact: str | None) -> dict:
    lat, lon = round(lat, 2), round(lon, 2)

    async def load(old):
        headers = _headers(contact)
        if old["modified"] and old["data"]:
            headers["If-Modified-Since"] = old["modified"]
        async with _met_slots:
            r = await client.get(MET, params={"lat": lat, "lon": lon}, headers=headers)
        ttl = 1800
        try:  # MET Norway asks not to come back before this time
            ttl = max(ttl, (parsedate_to_datetime(r.headers["Expires"]) - datetime.now(UTC)).total_seconds() + 60)
        except (KeyError, TypeError, ValueError):
            pass
        if r.status_code == 304:
            return old["data"], ttl, old["modified"]
        r.raise_for_status()
        return parse_forecast(r.json()), ttl, r.headers.get("Last-Modified")

    return await _cached(f"met:{lat}:{lon}", load)


async def inmet(client: httpx.AsyncClient) -> dict:
    async def load(_old):
        r = await client.get(INMET, headers=_headers())
        r.raise_for_status()
        return parse_inmet(r.json()), 600, None

    return await _cached("inmet", load)


async def gdacs() -> dict:
    """Not waited for longer than PATIENCE: a slow answer goes on in the background, for the next time."""
    async def load(_old):
        async with httpx.AsyncClient(timeout=90, follow_redirects=True) as client:
            r = await client.get(GDACS, headers=_headers())
        r.raise_for_status()
        return parse_gdacs(r.json()), 1800, None

    task = asyncio.create_task(_cached("gdacs", load))
    _background.add(task)
    task.add_done_callback(_background.discard)
    done, _ = await asyncio.wait({task}, timeout=PATIENCE)
    if done:
        return task.result()
    raw = await redis().get("netsync:weather:gdacs")
    return {**(json.loads(raw) if raw else {"data": None, "at": 0}), "ok": False}


async def inpe(client: httpx.AsyncClient) -> dict:
    """One small file per 10 minutes; the ones already read are not asked for again."""
    async def load(old):
        files = dict(old["data"] or {})
        r = await client.get(INPE, headers=_headers())
        r.raise_for_status()
        names = sorted(set(re.findall(r"focos_10min_\d{8}_\d{4}\.csv", r.text)))[-FIRE_HOURS * 6:]
        if not names:
            raise ValueError("no files")
        for n in names:
            if n not in files:
                f = await client.get(INPE + n, headers=_headers())
                f.raise_for_status()
                files[n] = parse_fires(f.text)
        return {n: files[n] for n in names}, 600, None

    return await _cached("inpe", load)


def _inside(sites: list[dict], south: float, north: float, west: float, east: float) -> bool:
    return any(south <= s["lat"] <= north and west <= s["lon"] <= east for s in sites)


async def collect(sites: list[dict], power: dict[int, tuple[int, int]], contact: str | None = None) -> dict:
    """Everything the map needs. ``sites``: [{id, lat, lon}]."""
    none = {"data": None, "at": 0, "ok": None}  # not asked: no site in its area

    async def skip():
        return none

    async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
        *fc, warn, fire, events = await asyncio.gather(
            *(forecast(client, s["lat"], s["lon"], contact) for s in sites),
            inmet(client) if _inside(sites, -34, 6, -74, -34) else skip(),
            inpe(client) if _inside(sites, -57, 13, -82, -34) else skip(),
            gdacs())
    now = datetime.now(UTC)
    oldest = now.timestamp() - FIRE_HOURS * 3600
    warnings = [w for w in warn["data"] or [] if datetime.fromisoformat(w["end"]) > now]
    fires = [list(f) for f in sorted({tuple(f) for rows in (fire["data"] or {}).values() for f in rows if f[2] >= oldest - 3600})]
    out = []
    for s, f in zip(sites, fc, strict=True):
        hours = [h for h in f["data"] or [] if datetime.fromisoformat(h["at"]) > now - timedelta(hours=1)][:12]
        out.append({"id": s["id"], "hours": hours,
                    "risks": site_risks(s, hours, warnings, fires, events["data"] or [], power.get(s["id"], (0, 0)), now)})
    sources = [{"name": n, "ok": all(x["ok"] for x in xs), "at": min(x["at"] for x in xs) or None}
               for n, xs in (("MET Norway", fc), ("INMET", [warn]), ("INPE", [fire]), ("GDACS", [events]))
               if xs and xs[0]["ok"] is not None]
    return {"sites": out, "warnings": warnings, "fires": fires, "events": events["data"] or [], "sources": sources}
