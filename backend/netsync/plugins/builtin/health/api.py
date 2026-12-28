"""REST endpoints of the Server health plugin, mounted at /api/plugins/health. Staff only, own devices only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from netsync.api.deps import CurrentUser, Session, device_scope, staff_only
from netsync.models import Device, DeviceGap, Service, State, real_device
from netsync.plugins.builtin.health import outages

router = APIRouter(dependencies=[staff_only])
CHECKS = ("clock", "time_sync", "restart", "disk_health", "health_script")
NETWORK = ("router", "switch", "firewall", "network", "wireless")
AFTER = timedelta(hours=24)  # a problem that starts later has nothing to do with the outage


def layer(d: Device) -> int:
    """The order things come back in: network, hosts, everything on them."""
    return 0 if d.device_type in NETWORK else 1 if d.os == "proxmox" else 2


async def _devices(session, user) -> dict[int, Device]:
    q = device_scope(select(Device).where(real_device(), Device.disabled.is_(False)), user)
    return {d.id: d for d in await session.scalars(q)}


@router.get("/servers")
async def servers(user: CurrentUser, session: Session):
    devices = await _devices(session, user)
    rows: dict[int, dict] = {}
    for s in await session.scalars(select(Service).where(Service.check.in_(CHECKS), Service.device_id.in_(devices))
                                   .order_by(Service.name)):
        d = devices[s.device_id]
        r = rows.setdefault(d.id, {"id": d.id, "hostname": d.hostname, "os": d.os, "status": d.status, "uptime": d.uptime,
                                   "layer": layer(d), "state": int(State.OK), "disks": []})
        item = {"state": s.state, "output": s.output, "name": s.name}
        r["state"] = max(r["state"], s.state if s.state != State.UNKNOWN else 0)
        if s.check == "disk_health":
            r["disks"].append(item)
        else:
            r[s.check] = item
    return sorted(rows.values(), key=lambda r: (r["layer"], r["hostname"]))


async def _outages(session, devices: dict[int, Device], now: datetime) -> list[outages.Outage]:
    """Grouped over every device, so an outage looks the same to everybody; then only the user's own devices are kept."""
    gaps = [outages.Gap(g.device_id, g.gone_at, g.back_at, g.booted_at) for g in await session.scalars(select(DeviceGap))]
    for d in await session.scalars(select(Device).where(real_device(), Device.disabled.is_(False))):
        if d.status == State.CRIT:  # still gone: no measurement yet that closes the gap
            since = await session.scalar(select(Service.last_change).where(Service.device_id == d.id, Service.name == "SNMP"))
            if since and now - since > outages.GAP:
                gaps.append(outages.Gap(d.id, since, None))
    out = []
    for o in outages.group(gaps, now):
        o.gaps = [g for g in o.gaps if g.device_id in devices]
        if o.gaps:
            out.append(o)
    return out


def _summary(o: outages.Outage) -> dict:
    return {"key": int(o.start.timestamp()), "start": o.start, "end": o.end, "restarted": o.restarted,
            "devices": len({g.device_id for g in o.gaps}),
            "missing": len({g.device_id for g in o.gaps if g.back is None})}


@router.get("/outages")
async def list_outages(user: CurrentUser, session: Session):
    return [_summary(o) for o in (await _outages(session, await _devices(session, user), datetime.now(UTC)))[:50]]


@router.get("/outages/{key}")
async def outage(key: int, user: CurrentUser, session: Session):
    devices, now = await _devices(session, user), datetime.now(UTC)
    o = next((x for x in await _outages(session, devices, now) if int(x.start.timestamp()) == key), None)
    if o is None:
        raise HTTPException(404, "Outage not found")
    rows: dict[int, dict] = {}
    for g in sorted(o.gaps, key=lambda g: g.gone):  # a device can go twice in one outage: first gone, last back
        d = devices[g.device_id]
        old = rows.get(d.id)
        rows[d.id] = {"id": d.id, "hostname": d.hostname, "os": d.os, "status": d.status, "layer": layer(d),
                      "gone": old["gone"] if old else g.gone, "back": g.back, "booted": g.booted,
                      "restarted": bool(g.restarted or (old and old["restarted"]))}
    services = list(await session.scalars(device_scope(select(Service).join(Device).where(Device.disabled.is_(False)), user)))
    names = {d.id: d.hostname for d in await session.scalars(device_scope(select(Device), user))}
    until = o.end + AFTER if o.end else now

    def out(s: Service) -> dict:
        return {"device_id": s.device_id, "hostname": names.get(s.device_id), "name": s.name, "state": s.state,
                "output": s.output, "since": s.last_change, "last_check": s.last_check, "acknowledged": s.acknowledged}

    problems = [out(s) for s in services if s.state in (State.WARN, State.CRIT) and s.last_change
                and o.start <= s.last_change <= until and s.last_check and s.last_check > o.start]
    # measured right up to the outage and never since, although the device is back: a disk or a port that did not return
    silent = [out(s) for s in services if s.device_id in rows and rows[s.device_id]["back"] and s.last_check
              and rows[s.device_id]["gone"] - timedelta(minutes=30) <= s.last_check < rows[s.device_id]["back"]]
    problems.sort(key=lambda p: (-p["state"], p["hostname"] or "", p["name"]))
    return {**_summary(o), "rows": sorted(rows.values(), key=lambda r: (r["layer"], r["hostname"])),
            "problems": problems, "silent": silent}
