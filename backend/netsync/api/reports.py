"""Availability report API: view a group's month (admins, and the group's own members), send it now (admins)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse

from netsync import mailer, reports
from netsync.api.deps import CurrentUser, Session, require
from netsync.models import DeviceGroup, Role, User

router = APIRouter(prefix="/reports", tags=["reports"])


async def _group(session, user: User, group_id: int) -> DeviceGroup:
    group = await session.get(DeviceGroup, group_id)
    if not group or (user.role != Role.ADMIN and group_id not in {g.id for g in user.groups}):
        raise HTTPException(404, "Group not found")
    return group


async def _build(session, group, month: str | None) -> dict:
    try:
        start, end, label = reports.month_bounds(month, reports.local_tz())
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return await reports.build(session, group, start, end, label)


@router.get("/groups/{group_id}")
async def group_report(group_id: int, user: CurrentUser, session: Session, month: str | None = None):
    return await _build(session, await _group(session, user, group_id), month)


@router.get("/groups/{group_id}/html", response_class=HTMLResponse)
async def group_report_html(group_id: int, user: CurrentUser, session: Session, month: str | None = None):
    """The report exactly as it is emailed."""
    return reports.render_html(await _build(session, await _group(session, user, group_id), month), reports.local_tz())


@router.post("/groups/{group_id}/send")
async def send_now(group_id: int, session: Session, month: str | None = None, user=require(Role.ADMIN)):
    group = await _group(session, user, group_id)
    try:
        return await reports.send_report(session, group, month)
    except (ValueError, mailer.MailNotConfigured) as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # noqa: BLE001 - SMTP errors
        raise HTTPException(502, f"Sending failed: {e}") from e


@router.get("/recipients/{group_id}", dependencies=[require(Role.ADMIN)])
async def report_recipients(group_id: int, session: Session):
    group = await session.get(DeviceGroup, group_id)
    if not group:
        raise HTTPException(404)
    return {"to": await reports.recipients(session, group), "email": mailer.configured()}
