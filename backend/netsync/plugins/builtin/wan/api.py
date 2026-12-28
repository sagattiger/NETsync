"""REST endpoints of the WAN links plugin, mounted at /api/plugins/wan.

Staff only, and only for people who may see the router's device (admins always). Viewers don't get the public addresses.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Query
from sqlalchemy import or_, select

from netsync.api.deps import CurrentUser, Session, device_scope, require, staff_only
from netsync.models import Device, Role, WanSpan
from netsync.plugins import settings as plugin_settings
from netsync.plugins.builtin.wan import logic, service

router = APIRouter(dependencies=[staff_only])
PUBLIC_KEYS = ("interface", "name", "main", "active", "up", "state", "output", "checks", "checks_up", "rtt", "jitter",
               "loss", "in_bps", "out_bps")


def span_out(s: WanSpan) -> dict:
    return {"id": s.id, "kind": s.kind, "interface": s.interface, "name": s.name, "note": s.note,
            "started_at": s.started_at, "ended_at": s.ended_at, "seen_at": s.seen_at}


@router.get("/status")
async def status(user: CurrentUser, session: Session, limit: int = Query(50, ge=1, le=500)):
    from netsync.plugins.builtin.wan import plugin

    enabled, cfg = await plugin_settings.get_settings(session, plugin)
    out = {"enabled": enabled, "configured": bool((cfg.get("links") or "").strip()), "allowed": True, "at": None,
           "ok": False, "error": None, "router": None, "device_id": None, "active": None, "links": [], "history": []}
    st = await service.last_status()
    device_id = st.get("device_id")
    if user.role != Role.ADMIN and (device_id is None or await session.scalar(
            device_scope(select(Device.id).where(Device.id == device_id), user)) is None):
        return {**out, "allowed": False}
    now = datetime.now(UTC)
    since = now - timedelta(days=30)
    recent = list(await session.scalars(select(WanSpan).where(or_(WanSpan.ended_at.is_(None), WanSpan.ended_at >= since))))
    down = logic.downtime(recent, since)
    current = {(s.kind, s.interface): s.started_at for s in recent if s.ended_at is None}
    keys = PUBLIC_KEYS + (("address",) if user.role != Role.VIEWER else ())
    reading = st.get("reading") or {}
    links = [{**{k: x.get(k) for k in keys}, "down_since": current.get(("down", x["interface"])),
              "active_since": current.get(("active", x["interface"])),
              "outages_30d": down.get(x["interface"], {}).get("outages", 0),
              "downtime_30d": down.get(x["interface"], {}).get("seconds", 0)} for x in reading.get("links", [])]
    history = await session.scalars(select(WanSpan).order_by(WanSpan.started_at.desc(), WanSpan.id.desc()).limit(limit))
    return {**out, "at": st.get("at"), "ok": bool(st.get("ok")), "error": st.get("error"), "router": st.get("router"),
            "device_id": device_id, "active": reading.get("active"), "links": links,
            "history": [span_out(s) for s in history]}


@router.post("/run")
async def run_now(session: Session, user=require(Role.ADMIN)):
    from netsync.plugins.builtin.wan import plugin

    _, cfg = await plugin_settings.get_settings(session, plugin)
    st = await service.run_locked(cfg)
    return {"ok": bool(st.get("ok")), "message": st.get("error") or "Read the links"}
