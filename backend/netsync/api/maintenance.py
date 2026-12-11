"""Scheduled maintenance: downtimes for a group or a set of devices at once, and notices to the customers.

A maintenance is one downtime per device sharing a batch id. With "notify customers" on, every active customer
account with an email address, in a group that holds one of the devices, gets one email listing its own devices
(and another if the maintenance is cancelled before it ends). Customers also see upcoming maintenance in NETsync.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from netsync import mailer
from netsync.api.deps import CurrentUser, Session, device_scope, require
from netsync.db import SessionLocal
from netsync.models import Device, DeviceGroup, Downtime, Role, User, device_group_members
from netsync.reports import EMAIL, local_tz

log = logging.getLogger(__name__)
router = APIRouter(prefix="/maintenance", tags=["maintenance"])

UPCOMING_DAYS = 14  # how far ahead customers see maintenance in NETsync
MAX_DEVICES = 500


class MaintenanceIn(BaseModel):
    group_id: int | None = None
    device_ids: list[int] = Field(default_factory=list)
    start: datetime
    end: datetime
    comment: str | None = Field(None, max_length=2000)  # shown to customers when notify is on
    notify: bool = True


def plan_notices(device_groups: dict[int, set[int]], customers: list[tuple[str, set[int]]],
                 names: dict[int, str]) -> dict[str, list[str]]:
    """{email: [hostnames]}: each customer address with the maintained devices it can see (via its groups)."""
    out: dict[str, list[str]] = {}
    for email, groups in customers:
        mine = sorted(names[d] for d, gs in device_groups.items() if gs & groups)
        if mine:
            out.setdefault(email, [])
            out[email] = sorted(set(out[email]) | set(mine))
    return out


def notice_text(kind: str, start: datetime, end: datetime, comment: str | None, devices: list[str]) -> tuple[str, str]:
    tz = local_tz()
    when = f"{start.astimezone(tz):%a %d %b %Y %H:%M} to {end.astimezone(tz):%a %d %b %Y %H:%M} ({tz.key})"
    if kind == "cancel":
        subject = f"[NETsync] Maintenance cancelled: {start.astimezone(tz):%d %b %H:%M}"
        body = f"The maintenance planned for {when} has been cancelled.\n"
    else:
        subject = f"[NETsync] Scheduled maintenance: {start.astimezone(tz):%d %b %H:%M}"
        body = f"Maintenance is scheduled for {when}.\nThe devices below may be unavailable during that time.\n"
    if comment and kind != "cancel":
        body += f"\n{comment.strip()}\n"
    body += "\nDevices:\n" + "".join(f"  - {d}\n" for d in devices)
    return subject, body


async def send_notices(device_ids: list[int], kind: str, start: datetime, end: datetime, comment: str | None) -> int:
    """Emails the customers of these devices; returns how many addresses were sent to."""
    async with SessionLocal() as session:
        names = {d.id: d.hostname for d in await session.scalars(select(Device).where(Device.id.in_(device_ids or [0])))}
        device_groups: dict[int, set[int]] = {}
        for r in (await session.execute(select(device_group_members).where(
                device_group_members.c.device_id.in_(device_ids or [0])))).all():
            device_groups.setdefault(r.device_id, set()).add(r.group_id)
        users = await session.scalars(select(User).where(User.customer.is_(True), User.is_active.is_(True)))
        customers = [(u.email.strip(), {g.id for g in u.groups}) for u in users if u.email and EMAIL.match(u.email.strip())]
    plan = plan_notices(device_groups, customers, names)
    sent = 0
    for email, devices in plan.items():
        subject, body = notice_text(kind, start, end, comment, devices)
        try:
            await mailer.send([email], subject, body)
            sent += 1
        except Exception as e:  # noqa: BLE001 - one address failing must not stop the others
            log.warning("maintenance notice to %s failed: %s", email, e)
    return sent


async def _notify_later(device_ids, kind, start, end, comment) -> None:
    try:
        n = await send_notices(device_ids, kind, start, end, comment)
        log.info("maintenance %s notice sent to %d customer addresses", kind, n)
    except Exception:
        log.exception("maintenance notices")


def _background(coro) -> None:
    task = asyncio.get_running_loop().create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


_tasks: set[asyncio.Task] = set()


def batches(rows: list[tuple[Downtime, str]]) -> list[dict]:
    """Downtimes grouped into maintenances (older ones without a batch stand alone), newest first."""
    out: dict[str, dict] = {}
    for dt, hostname in rows:
        key = dt.batch or f"dt{dt.id}"
        m = out.setdefault(key, {"id": key, "start": dt.start, "end": dt.end, "comment": dt.comment, "author": dt.author,
                                 "notify": dt.notify, "service_only": dt.service_id is not None, "devices": []})
        m["devices"].append({"id": dt.device_id, "hostname": hostname})
    return sorted(out.values(), key=lambda m: m["start"], reverse=True)


async def _rows(session, user: User, *where) -> list[tuple[Downtime, str]]:
    q = device_scope(select(Downtime, Device.hostname).join(Device, Device.id == Downtime.device_id), user, Downtime.device_id)
    return [(dt, h) for dt, h in (await session.execute(q.where(*where).order_by(Device.hostname))).all()]


@router.get("")
async def list_maintenance(user: CurrentUser, session: Session, days: int = 30):
    """Planned, running, and those that ended in the last ``days`` days."""
    since = datetime.now(UTC) - timedelta(days=max(0, min(days, 400)))
    return {"maintenance": batches(await _rows(session, user, Downtime.end >= since)), "email": mailer.configured()}


@router.get("/upcoming")
async def upcoming(user: CurrentUser, session: Session):
    """Running now or starting in the next two weeks, for the banner customers see."""
    now = datetime.now(UTC)
    rows = await _rows(session, user, Downtime.end >= now, Downtime.start <= now + timedelta(days=UPCOMING_DAYS),
                       Downtime.service_id.is_(None))
    return [{k: m[k] for k in ("id", "start", "end", "comment", "devices")} | {"active": m["start"] <= now}
            for m in batches(rows)][::-1]


@router.post("")
async def schedule(body: MaintenanceIn, session: Session, user=require(Role.OPERATOR)):
    if body.end <= body.start:
        raise HTTPException(400, "End must be after start")
    if body.end <= datetime.now(UTC):
        raise HTTPException(400, "That time is already over")
    ids = set(body.device_ids)
    if body.group_id is not None:
        if not await session.get(DeviceGroup, body.group_id):
            raise HTTPException(404, "Group not found")
        ids |= set(await session.scalars(select(device_group_members.c.device_id)
                                         .where(device_group_members.c.group_id == body.group_id)))
    allowed = list(await session.scalars(device_scope(select(Device.id).where(Device.id.in_(ids or {0})), user)))
    if not allowed:
        raise HTTPException(400, "Pick a group with devices, or some devices")
    if len(allowed) > MAX_DEVICES:
        raise HTTPException(400, f"At most {MAX_DEVICES} devices at once")
    batch = uuid.uuid4().hex[:16]
    comment = (body.comment or "").strip() or None
    for did in allowed:
        session.add(Downtime(device_id=did, start=body.start, end=body.end, comment=comment, author=user.username,
                             batch=batch, notify=body.notify))
    await session.commit()
    if body.notify and mailer.configured():
        _background(_notify_later(allowed, "planned", body.start, body.end, comment))
    return {"id": batch, "devices": len(allowed), "notified": body.notify and mailer.configured(),
            "email": mailer.configured()}


@router.delete("/{maintenance_id}")
async def cancel(maintenance_id: str, session: Session, user=require(Role.OPERATOR)):
    where = (Downtime.id == int(maintenance_id[2:]),) if maintenance_id.startswith("dt") and maintenance_id[2:].isdigit() \
        else (Downtime.batch == maintenance_id,)
    rows = await _rows(session, user, *where)
    if not rows:
        raise HTTPException(404, "Maintenance not found")
    first = rows[0][0]
    tell = first.notify and first.end > datetime.now(UTC) and mailer.configured()
    for dt, _ in rows:
        await session.delete(dt)
    await session.commit()
    if tell:
        _background(_notify_later([dt.device_id for dt, _ in rows], "cancel", first.start, first.end, first.comment))
    return {"ok": True, "notified": tell}
