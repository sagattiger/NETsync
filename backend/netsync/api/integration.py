"""Read-only monitoring API for trusted integrations (e.g. the Paymenter admin "Network" page).

Authentication: ``Authorization: Bearer nsr_…`` (an API token of kind "monitor", created in
Setup → API tokens). These tokens are accepted ONLY here, and this router accepts nothing else:
no JWTs, no public ``nst_`` tokens. Nothing here changes data.

Unlike /api/public, answers include hostnames and device details (an admin page needs them), but
never SNMP communities/credentials, IP lists, syslog text or users.
"""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Query, Response
from sqlalchemy import func, select

from netsync.api.deps import Session
from netsync.api.tokens import MonitorToken
from netsync.models import Component, Device, Service, State, StateChange, real_device

router = APIRouter(prefix="/integration", tags=["integration"])

CACHE = "private, max-age=30"
STATE = {int(s): s.name.lower() for s in State}  # 0 ok, 1 warn, 2 crit, 3 unknown


def state_name(v) -> str:
    return STATE.get(int(v) if v is not None else 3, "unknown")


def iso(t: datetime | None) -> str | None:
    if t is None:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=UTC)).astimezone(UTC).isoformat().replace("+00:00", "Z")


def clip(text: str | None, n: int = 300) -> str | None:
    if not text:
        return None
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


# --------------------------------------------------------------------------- pure builders (unit tested)

def port_counts(ports) -> dict[str, int]:
    """ports: components of kind "port" → total / up / down (admin up but not operationally up)."""
    total = up = down = 0
    for p in ports:
        v = p.values or {}
        total += 1
        if v.get("oper") == 1:
            up += 1
        elif v.get("admin") == 1:
            down += 1
    return {"total": total, "up": up, "down": down}


def device_row(d, cpu: float | None, mem: float | None, services: dict[str, int] | None = None) -> dict:
    return {
        "id": d.id,
        "hostname": d.hostname,
        "sys_name": d.sys_name,
        "type": d.device_type,
        "os": d.os,
        "hardware": d.hardware,
        "version": d.version,
        "location": d.location_manual or d.sys_location,
        "status": state_name(d.status),
        "status_reason": clip(d.status_reason, 200),
        "uptime": d.uptime,
        "last_polled": iso(d.last_polled),
        "cpu": round(cpu) if cpu is not None else None,
        "mem": round(mem) if mem is not None else None,
        "app": d.app_name,
        "services": services or {},
    }


def health_by_device(components) -> tuple[dict[int, float], dict[int, float]]:
    """CPU = average processor load, memory = highest mempool used % (like Observium's device list)."""
    loads: dict[int, list[float]] = {}
    mem: dict[int, float] = {}
    for c in components:
        v = c.values or {}
        if c.kind == "processor" and isinstance(v.get("load"), (int, float)):
            loads.setdefault(c.device_id, []).append(float(v["load"]))
        elif c.kind == "mempool" and isinstance(v.get("used_pct"), (int, float)):
            mem[c.device_id] = max(mem.get(c.device_id, 0.0), float(v["used_pct"]))
    return {k: sum(x) / len(x) for k, x in loads.items()}, mem


def top_ports(ports, hostnames: dict[int, str], limit: int = 10) -> list[dict]:
    rows = []
    for p in ports:
        v = p.values or {}
        i, o = v.get("in_bps"), v.get("out_bps")
        if not isinstance(i, (int, float)) and not isinstance(o, (int, float)):
            continue
        i, o = float(i or 0), float(o or 0)
        speed = (p.attrs or {}).get("speed") or 0
        rows.append({
            "id": p.id, "device_id": p.device_id, "hostname": hostnames.get(p.device_id), "name": p.name,
            "alias": clip(p.descr, 120), "speed": speed or None, "oper": "up" if v.get("oper") == 1 else "down",
            "in_bps": i, "out_bps": o,
            "util": min(100, round(max(i, o) / speed * 100)) if speed else None,
        })
    rows.sort(key=lambda r: -(r["in_bps"] + r["out_bps"]))
    return rows[:limit]


# --------------------------------------------------------------------------- endpoints

async def _hostnames(session, ids) -> dict[int, str]:
    ids = list(set(ids))
    if not ids:
        return {}
    return dict((await session.execute(select(Device.id, Device.hostname).where(Device.id.in_(ids)))).all())


def _active_devices():
    return select(Device).where(real_device(), Device.disabled.is_(False))


@router.get("/summary")
async def summary(_: MonitorToken, session: Session, response: Response):
    response.headers["Cache-Control"] = CACHE
    devices = list(await session.scalars(_active_devices()))
    ids = [d.id for d in devices]
    ports = list(await session.scalars(select(Component).where(
        Component.kind == "port", Component.deleted.is_(False), Component.device_id.in_(ids)))) if ids else []
    problems = await session.scalar(select(func.count()).select_from(Service).where(
        Service.state > State.OK, Service.device_id.in_(ids))) if ids else 0
    unhandled = await session.scalar(select(func.count()).select_from(Service).where(
        Service.state > State.OK, Service.acknowledged.is_(False), Service.device_id.in_(ids))) if ids else 0
    up = sum(1 for d in devices if d.status == State.OK)
    return {
        "devices": len(devices), "up": up, "down": len(devices) - up,
        "ports": port_counts(ports), "problems": problems or 0, "unhandled": unhandled or 0,
        "at": iso(datetime.now(UTC)),
    }


@router.get("/devices")
async def devices(_: MonitorToken, session: Session, response: Response, limit: int = Query(200, ge=1, le=1000)):
    response.headers["Cache-Control"] = CACHE
    rows = list(await session.scalars(_active_devices().order_by(Device.hostname)))
    ids = [d.id for d in rows]
    comps = list(await session.scalars(select(Component).where(
        Component.device_id.in_(ids), Component.kind.in_(("processor", "mempool")), Component.deleted.is_(False)))) if ids else []
    cpu, mem = health_by_device(comps)
    counts: dict[int, dict[str, int]] = {}
    if ids:
        for did, st, n in await session.execute(
                select(Service.device_id, Service.state, func.count()).where(Service.device_id.in_(ids))
                .group_by(Service.device_id, Service.state)):
            counts.setdefault(did, {})[state_name(st)] = n
    out = [device_row(d, cpu.get(d.id), mem.get(d.id), counts.get(d.id)) for d in rows]
    # worst first (crit, warn, unknown, ok), then by name: like the Observium list it replaces
    order = {"crit": 0, "warn": 1, "unknown": 2, "ok": 3}
    out.sort(key=lambda r: (order.get(r["status"], 2), r["hostname"].lower()))
    return out[:limit]


@router.get("/problems")
async def problems(_: MonitorToken, session: Session, response: Response, limit: int = Query(50, ge=1, le=500)):
    response.headers["Cache-Control"] = CACHE
    q = (select(Service, Device.hostname).join(Device, Device.id == Service.device_id)
         .where(Service.state > State.OK, real_device(), Device.disabled.is_(False))
         .order_by(Service.state.desc(), Service.last_change.desc()).limit(limit))
    return [{
        "device_id": s.device_id, "hostname": host, "service": s.name, "check": s.check, "state": state_name(s.state),
        "output": clip(s.output), "since": iso(s.last_change), "acknowledged": bool(s.acknowledged),
    } for s, host in await session.execute(q)]


@router.get("/ports/top")
async def ports_top(_: MonitorToken, session: Session, response: Response, limit: int = Query(10, ge=1, le=100)):
    response.headers["Cache-Control"] = CACHE
    ids = list(await session.scalars(select(Device.id).where(real_device(), Device.disabled.is_(False))))
    ports = list(await session.scalars(select(Component).where(
        Component.kind == "port", Component.deleted.is_(False), Component.enabled.is_(True), Component.device_id.in_(ids)))) if ids else []
    return top_ports(ports, await _hostnames(session, [p.device_id for p in ports]), limit)


@router.get("/events")
async def events(_: MonitorToken, session: Session, response: Response, limit: int = Query(15, ge=1, le=200),
                 days: int = Query(7, ge=1, le=90)):
    """Latest state changes of checks (what Observium called the event log)."""
    response.headers["Cache-Control"] = CACHE
    since = datetime.now(UTC) - timedelta(days=days)
    q = (select(StateChange, Service.name, Device.hostname)
         .join(Service, Service.id == StateChange.service_id)
         .join(Device, Device.id == StateChange.device_id)
         .where(StateChange.time >= since, real_device())
         .order_by(StateChange.time.desc()).limit(limit))
    return [{
        "at": iso(sc.time), "device_id": sc.device_id, "hostname": host, "service": name,
        "from": state_name(sc.old_state), "to": state_name(sc.new_state), "message": clip(sc.output),
    } for sc, name, host in await session.execute(q)]
