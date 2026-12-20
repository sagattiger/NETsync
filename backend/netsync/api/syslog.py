from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Query
from sqlalchemy import func, or_, select

from netsync.api.deps import CurrentUser, Session, device_scope
from netsync.api.schemas import SyslogOut
from netsync.models import AIJob, Device, Role, SyslogMessage

router = APIRouter(prefix="/syslog", tags=["syslog"])


def visible(query, user):
    """Unmatched messages (no device) are only visible to admins; everyone else sees their own devices."""
    if user.role == Role.ADMIN:
        return query
    return device_scope(query.where(SyslogMessage.device_id.is_not(None)), user, SyslogMessage.device_id)


def filtered(query, *, device_id=None, source_ip=None, q=None, program=None, max_severity=7, severity=None, hours=None,
             before=None):
    query = query.where(SyslogMessage.severity <= max_severity)
    if severity is not None:
        query = query.where(SyslogMessage.severity == severity)
    if device_id:
        query = query.where(SyslogMessage.device_id == device_id)
    if source_ip:
        # a sender that is not a device in NETsync
        query = query.where(SyslogMessage.source_ip == source_ip, SyslogMessage.device_id.is_(None))
    if q:
        query = query.where(or_(SyslogMessage.message.icontains(q, autoescape=True),
                                SyslogMessage.program.icontains(q, autoescape=True)))
    if program:
        query = query.where(SyslogMessage.program == program)
    if hours:
        query = query.where(SyslogMessage.time > datetime.now(UTC) - timedelta(hours=hours))
    if before:
        query = query.where(SyslogMessage.time < before)
    return query


@router.get("/filters")
async def filters(user: CurrentUser, session: Session, hours: int = Query(24, ge=1, le=24 * 3650),
                  device_id: int | None = None, source_ip: str | None = None):
    """What the Syslog page can filter by: the servers that sent messages in this period, and their programs."""
    sent = await session.execute(visible(filtered(
        select(SyslogMessage.device_id, Device.hostname, SyslogMessage.source_ip, SyslogMessage.hostname, func.count())
        .outerjoin(Device, Device.id == SyslogMessage.device_id), hours=hours), user)
        .group_by(SyslogMessage.device_id, Device.hostname, SyslogMessage.source_ip, SyslogMessage.hostname))
    senders: dict = {}
    for did, name, ip, said, n in sent:
        # one entry per device, whichever of its addresses it sent from
        known = did is not None and name is not None
        e = senders.setdefault(did if known else ip, {
            "device_id": did if known else None, "source_ip": None if known else ip, "name": name or said or ip, "count": 0})
        e["count"] += n
    programs = await session.execute(visible(filtered(
        select(SyslogMessage.program, func.count()), hours=hours, device_id=device_id, source_ip=source_ip), user)
        .where(SyslogMessage.program.is_not(None))
        .group_by(SyslogMessage.program).order_by(func.count().desc()).limit(200))
    return {"senders": sorted(senders.values(), key=lambda e: e["name"].lower()),
            "programs": [{"name": p, "count": n} for p, n in programs]}


@router.get("", response_model=list[SyslogOut])
async def search(
    user: CurrentUser,
    session: Session,
    device_id: int | None = None,
    source_ip: str | None = None,
    q: str | None = None,
    program: str | None = None,
    max_severity: int = 7,
    severity: int | None = None,
    hours: int | None = Query(None, ge=1, le=24 * 3650),
    before: datetime | None = None,
    limit: int = 200,
):
    query = visible(filtered(select(SyslogMessage), device_id=device_id, source_ip=source_ip, q=q, program=program,
                             max_severity=max_severity, severity=severity, hours=hours, before=before), user)
    query = query.order_by(SyslogMessage.time.desc(), SyslogMessage.id.desc()).limit(min(limit, 2000))
    rows = [SyslogOut.model_validate(m) for m in await session.scalars(query)]
    if rows:
        names = dict((await session.execute(
            select(Device.id, Device.hostname).where(Device.id.in_({r.device_id for r in rows if r.device_id})))).all())
        for r in rows:
            r.device_name = names.get(r.device_id)
        # latest AI analysis per message (sticker in the UI)
        jobs = await session.execute(
            select(AIJob.syslog_id, AIJob.id, AIJob.status)
            .where(AIJob.kind == "syslog", AIJob.syslog_id.in_([r.id for r in rows]))
            .order_by(AIJob.created_at)
        )
        latest = {sid: {"job_id": jid, "status": st} for sid, jid, st in jobs}
        for r in rows:
            r.ai = latest.get(r.id)
    return rows
