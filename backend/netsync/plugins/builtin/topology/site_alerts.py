"""Alerts for what can hurt a site: power cuts, heavy rain, wind, storms, official warnings, fires and floods.

Every site with a position gets a virtual device "<site> (site)" (device_type "site") whose services follow the risks
the weather map shows (weather.site_risks): problems, notifications, downtimes and acknowledgements work as for any
other service. Risks have levels 1 (yellow) to 3 (red); level 3 is CRIT, levels from the chosen alert level up are
WARN, lower ones stay OK with their text. The services are always all there, so a risk that passes turns them OK.

Power: all of a site's devices unreachable (a power cut or a lost uplink), or an INMET warning that mentions power
cuts. No free, real-time feed of power cuts exists for Brazil, so these two signs are what NETsync can see.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

from sqlalchemy import delete, select

from netsync.models import Device, Site, State, monitored, real_device
from netsync.plugins.base import BackgroundService, CheckResult

log = logging.getLogger(__name__)

DEVICE_TYPE = "site"
EVERY_S = 600
TICK = 30
# (service check, service name, risk kinds, text when nothing is expected)
GROUPS = [
    ("site_power", "Power", {"power"}, "All devices reachable, no warning of power cuts"),
    ("site_rain", "Rain and snow", {"rain", "snow"}, "No heavy rain or snow in the next 12 h"),
    ("site_wind", "Wind", {"wind"}, "No strong wind in the next 12 h"),
    ("site_storm", "Thunderstorms", {"storm"}, "No thunderstorms in the next 12 h"),
    ("site_warning", "Weather warning", {"warning"}, "No official warning for this place"),
    ("site_fire", "Fire nearby", {"fire"}, "No fire seen nearby"),
    ("site_flood", "Flood", {"flood"}, "No flood reported nearby"),
]
CHECKS = {g[0] for g in GROUPS}


def device_hostname(name: str) -> str:
    return f"{name} (site)"


def power_hints(risks: list[dict]) -> list[dict]:
    """An official warning that mentions power cuts also counts for the Power service."""
    return [{"kind": "power", "level": r["level"], "text": "Power cuts possible: " + r["text"].replace("; power cuts possible", ""), "start": r.get("start")}
            for r in risks if r["kind"] == "warning" and "power cuts possible" in r["text"]]


def state_of(level: int, alert_level: int) -> int:
    if level >= 3:
        return State.CRIT
    if level and level >= alert_level:
        return State.WARN
    return State.OK


def site_checks(risks: list[dict], alert_level: int = 2) -> list[CheckResult]:
    """One check per group: the worst level of its risks and all their texts."""
    risks = risks + power_hints(risks)
    out = []
    for check, name, kinds, calm in GROUPS:
        mine = sorted((r for r in risks if r["kind"] in kinds), key=lambda r: -r["level"])
        level = mine[0]["level"] if mine else 0
        text = "; ".join(dict.fromkeys(r["text"] for r in mine)) or calm
        if mine and state_of(level, alert_level) == State.OK:
            text += " (below the alert level)"
        out.append(CheckResult(check, name, output=text[:500], state=state_of(level, alert_level), value=float(level)))
    return out


async def sync_devices(session, sites: list[Site]) -> dict[int, Device]:
    """One virtual device per site with a position; devices of sites gone or without a position are removed."""
    devs = {d.site_id: d for d in await session.scalars(select(Device).where(Device.device_type == DEVICE_TYPE))}
    keep: dict[int, Device] = {}
    for s in sites:
        d = devs.pop(s.id, None)
        if d is None:
            d = Device(hostname=device_hostname(s.name), device_type=DEVICE_TYPE, sys_name=s.name, vendor="NETsync",
                       os=DEVICE_TYPE, site_id=s.id, status=State.UNKNOWN, snmp_community=None)
            session.add(d)
        elif d.sys_name != s.name:
            d.hostname, d.sys_name = device_hostname(s.name), s.name
        keep[s.id] = d
    gone = [d.id for d in devs.values()]
    if gone:
        await session.execute(delete(Device).where(Device.id.in_(gone)))
    await session.flush()
    return keep


async def remove_all(session) -> None:
    await session.execute(delete(Device).where(Device.device_type == DEVICE_TYPE))


async def run_once(config: dict) -> int:
    """Read the risks of every site and store them. Returns how many sites were checked."""
    from netsync.alerting import dispatch
    from netsync.db import SessionLocal
    from netsync.plugins.builtin.topology import weather
    from netsync.poller.pipeline import store_results

    async with SessionLocal() as s:
        sites = list(await s.scalars(select(Site).where(Site.lat.is_not(None), Site.lon.is_not(None))))
        await sync_devices(s, sites)
        power: dict[int, tuple[int, int]] = {}
        for site_id, status in await s.execute(
                select(Device.site_id, Device.status).where(Device.site_id.is_not(None), real_device(), monitored())):
            total, dark = power.get(site_id, (0, 0))
            power[site_id] = (total + 1, dark + (status == State.CRIT))
        await s.commit()
        ids = [{"id": x.id, "lat": x.lat, "lon": x.lon} for x in sites]
    if not ids:
        return 0
    data = await weather.collect(ids, power, config.get("weather_contact"))
    level = int(config.get("weather_alert_level") or 2)
    now = datetime.now(UTC)
    events = []
    async with SessionLocal() as s:
        devs = {d.site_id: d for d in await s.scalars(select(Device).where(Device.device_type == DEVICE_TYPE))}
        for site in data["sites"]:
            dev = devs.get(site["id"])
            if dev is None:
                continue
            checks = site_checks(site["risks"], level)
            events += await store_results(s, dev, [], checks, now)
            worst = max(c.state for c in checks)
            dev.status, dev.last_polled = worst, now
            dev.status_reason = next((c.output for c in checks if c.state == worst), None) if worst else None
        await s.commit()
    await dispatch(events)
    return len(data["sites"])


class SiteAlertsService(BackgroundService):
    name = "site_alerts"

    async def run(self, stop: asyncio.Event) -> None:
        from netsync.db import SessionLocal
        from netsync.plugins.builtin.topology import plugin
        from netsync.plugins.settings import cached_settings

        last = 0.0
        while not stop.is_set():
            try:
                enabled, cfg = await cached_settings(plugin)
                on = enabled and cfg.get("weather") and cfg.get("weather_alerts")
                if not on:
                    if last >= 0:  # once after start and after being turned off: no stale site problems
                        async with SessionLocal() as s:
                            await remove_all(s)
                            await s.commit()
                        last = -1.0
                elif asyncio.get_running_loop().time() - max(last, 0) >= EVERY_S or last <= 0:
                    last = asyncio.get_running_loop().time()
                    await run_once(cfg)
            except Exception:
                log.exception("site alerts failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=TICK)
            except TimeoutError:
                pass
