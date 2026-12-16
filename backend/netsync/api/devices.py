from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import case, func, select, text

from netsync.metrics_query import bucketed_series, latest_values
from netsync.api.collab import author_avatars, comment_out, comments_for
from netsync.api.deps import CurrentUser, Session, device_scope, get_device_for, require
from netsync.api.schemas import (
    ComponentOut,
    DeviceIn,
    DeviceOut,
    DeviceSummary,
    DeviceUpdate,
    ServiceOut,
)
from netsync.models import (
    Component,
    Device,
    DeviceGroup,
    Downtime,
    Role,
    Service,
    Site,
    State,
    StateChange,
    real_device,
)
from netsync.poller.worker import enqueue_job

router = APIRouter(prefix="/devices", tags=["devices"])



@router.get("", response_model=list[DeviceSummary])
async def list_devices(user: CurrentUser, session: Session, q: str | None = None, group_id: int | None = None,
                       probes: bool = False):
    query = device_scope(select(Device).order_by(Device.hostname), user)
    if not probes:  # probe virtual devices live on the Probes page
        query = query.where(real_device())
    if q:
        like = f"%{q}%"
        query = query.where(Device.hostname.ilike(like) | Device.ip.ilike(like) | Device.sys_name.ilike(like))
    if group_id:
        query = query.where(Device.groups.any(DeviceGroup.id == group_id))
    devices = list(await session.scalars(query))
    ids = [d.id for d in devices]

    counts: dict[int, dict] = {}
    if ids:
        rows = await session.execute(
            select(
                Service.device_id,
                *[func.sum(case((Service.state == s, 1), else_=0)).label(s.name) for s in State],
            ).where(Service.device_id.in_(ids)).group_by(Service.device_id)
        )
        ignored = {d.id for d in devices if d.disabled}
        for r in rows:
            if r.device_id in ignored:
                continue  # frozen at their last state: not problems
            counts[r.device_id] = {f"services_{s.name.lower()}": getattr(r, s.name) or 0 for s in State}
        ports = await session.execute(
            select(Component.device_id, func.count()).where(
                Component.device_id.in_(ids), Component.kind == "port", Component.deleted.is_(False)
            ).group_by(Component.device_id)
        )
        for did, n in ports:
            counts.setdefault(did, {})["ports"] = n
    return [DeviceSummary.model_validate(d).model_copy(update=counts.get(d.id, {})) for d in devices]


async def _set_groups(session, device: Device, group_ids: list[int]) -> None:
    device.groups = list(await session.scalars(select(DeviceGroup).where(DeviceGroup.id.in_(group_ids))))


@router.post("", response_model=DeviceOut, dependencies=[require(Role.OPERATOR)])
async def add_device(body: DeviceIn, session: Session):
    if await session.scalar(select(Device.id).where(Device.hostname == body.hostname)):
        raise HTTPException(409, "Device already exists")
    device = Device(**body.model_dump(exclude={"group_ids"}))
    await _set_groups(session, device, body.group_ids)
    session.add(device)
    await session.commit()
    await enqueue_job(device.id, "discover")
    return device


@router.get("/{device_id}", response_model=DeviceOut)
async def get_device(device_id: int, user: CurrentUser, session: Session):
    return await get_device_for(session, user, device_id)


def set_ignored(session, device: Device, ignored: bool, author: str) -> None:
    """Ignore a device, or monitor it again. The ignored time is kept as maintenance, so the monthly report
    leaves it out even after the device is back."""
    now = datetime.now(UTC)
    if ignored and not device.disabled:
        device.disabled_at = now
    elif not ignored and device.disabled:
        since = device.disabled_at or device.last_polled
        if since and since < now:
            session.add(Downtime(device_id=device.id, start=since, end=now, author=author, comment="Ignored (not monitored)"))
        device.disabled_at = None
    device.disabled = ignored


@router.patch("/{device_id}", response_model=DeviceOut)
async def update_device(device_id: int, body: DeviceUpdate, session: Session, user=require(Role.OPERATOR)):
    device = await get_device_for(session, user, device_id)
    data = body.model_dump(exclude_unset=True)
    if (group_ids := data.pop("group_ids", None)) is not None:
        await _set_groups(session, device, group_ids)
    if data.get("site_id") is not None and await session.get(Site, data["site_id"]) is None:
        raise HTTPException(400, "Site not found")
    for key, col, snmp_col in (("location", "location_manual", "sys_location"), ("contact", "contact_manual", "sys_contact")):
        if key in data:
            value = data.pop(key)
            setattr(device, col, value)
            if value:
                setattr(device, snmp_col, value)  # shown at once; the agent's value comes back at the next discovery
    if data.pop("hypervisor_auto", None):
        data.pop("hypervisor_id", None)
        device.hypervisor_source = "auto"
        from netsync.plugins.builtin.proxmox import link_guests

        await link_guests(session, device)
    elif "hypervisor_id" in data:
        hid = data.pop("hypervisor_id")
        if hid is not None and (hid == device.id or await session.get(Device, hid) is None):
            raise HTTPException(400, "Hypervisor device not found")
        device.hypervisor_id, device.hypervisor_source, device.guest_id = hid, "manual", None
    if "disabled" in data:
        set_ignored(session, device, bool(data.pop("disabled")), user.username)
    for k, v in data.items():
        setattr(device, k, v)
    await session.commit()
    return device


@router.delete("/{device_id}")
async def delete_device(device_id: int, session: Session, user=require(Role.ADMIN)):
    device = await get_device_for(session, user, device_id)
    await session.delete(device)
    # its graphs, syslog and events are removed by the housekeeping job (big deletes don't belong in a request)
    await session.execute(text("INSERT INTO deleted_devices (id) VALUES (:id) ON CONFLICT DO NOTHING"), {"id": device_id})
    await session.commit()
    return {"ok": True}


@router.post("/{device_id}/discover")
async def discover_now(device_id: int, session: Session, user=require(Role.OPERATOR)):
    await get_device_for(session, user, device_id)
    await enqueue_job(device_id, "discover")
    return {"queued": True}


@router.post("/{device_id}/poll")
async def poll_now(device_id: int, session: Session, user=require(Role.OPERATOR)):
    await get_device_for(session, user, device_id)
    await enqueue_job(device_id, "poll")
    return {"queued": True}


@router.get("/{device_id}/components", response_model=list[ComponentOut])
async def components(device_id: int, user: CurrentUser, session: Session, kind: str | None = None):
    await get_device_for(session, user, device_id)
    q = select(Component).where(Component.device_id == device_id, Component.deleted.is_(False))
    if kind:
        q = q.where(Component.kind == kind)
    rows = list(await session.scalars(q))
    # natural-ish sort by numeric index when possible
    return sorted(rows, key=lambda c: (c.kind, int(c.index) if c.index.isdigit() else 0, c.index))


@router.get("/{device_id}/services", response_model=list[ServiceOut])
async def services(device_id: int, user: CurrentUser, session: Session):
    await get_device_for(session, user, device_id)
    q = select(Service).where(Service.device_id == device_id).order_by(Service.state.desc(), Service.name)
    return list(await session.scalars(q))


@router.get("/{device_id}/metrics")
async def metrics(
    device_id: int,
    user: CurrentUser,
    session: Session,
    name: list[str] = Query(...),
    component_id: int = 0,
    range: str = "24h",
):
    """Time-bucketed series: {name: [[iso_time, avg, min, max], ...]}"""
    await get_device_for(session, user, device_id)
    return await bucketed_series(session, device_id, component_id, name, range)


@router.get("/{device_id}/metric-names")
async def metric_names(device_id: int, user: CurrentUser, session: Session):
    """Device-level series that received data in the last 6 hours (the device page hides empty graphs)."""
    await get_device_for(session, user, device_id)
    rows = await session.execute(text(
        "SELECT DISTINCT name FROM metrics WHERE device_id = :d AND component_id = 0 AND time >= now() - interval '6 hours'"
    ), {"d": device_id})
    return sorted(r[0] for r in rows)


@router.get("/{device_id}/latest")
async def latest(device_id: int, user: CurrentUser, session: Session, name: list[str] = Query(...),
                 kind: str | None = None):
    """Last sample per component: [{component_id, name, values: {metric: value}}] (top-N bar widgets).
    ``kind`` keeps only components of that kind (e.g. port)."""
    await get_device_for(session, user, device_id)
    values = await latest_values(session, device_id, name[:8])
    q = select(Component).where(Component.device_id == device_id, Component.id.in_(list(values)),
                                Component.deleted.is_(False))
    if kind:
        q = q.where(Component.kind == kind)
    return [{"component_id": c.id, "name": c.name, "values": values[c.id]} for c in await session.scalars(q)]


@router.get("/{device_id}/history")
async def history(device_id: int, user: CurrentUser, session: Session, limit: int = 100):
    await get_device_for(session, user, device_id)
    q = (
        select(StateChange, Service.name)
        .join(Service, Service.id == StateChange.service_id, isouter=True)
        .where(StateChange.device_id == device_id)
        .order_by(StateChange.time.desc())
        .limit(min(limit, 1000))
    )
    events = list(await session.execute(q))
    comments = await comments_for(session, [device_id])
    avatars = await author_avatars(session, comments)
    by_event: dict[tuple, list] = {}
    for c in comments:
        by_event.setdefault((c.service_id, c.event_time), []).append(comment_out(c, avatars))
    return [
        {
            "time": sc.time, "service_id": sc.service_id, "service": name, "old_state": sc.old_state,
            "new_state": sc.new_state, "output": sc.output,
            "comments": (cs := by_event.get((sc.service_id, sc.time), [])),
            "pinned": any(c["pinned"] for c in cs),
        }
        for sc, name in events
    ]
