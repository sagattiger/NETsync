"""REST endpoints of the Router configs plugin, mounted at /api/plugins/configs. Admins only: a configuration shows how
the network is protected."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import defer

from netsync.api.deps import Session, require
from netsync.models import BlockRouter, ConfigVersion, Role
from netsync.plugins import settings as plugin_settings
from netsync.plugins.builtin.configs import logic, service

router = APIRouter(dependencies=[require(Role.ADMIN)])


def version_out(v: ConfigVersion) -> dict:
    return {"id": v.id, "taken_at": v.taken_at, "last_seen": v.last_seen, "lines": v.lines, "version": v.version,
            "change": v.change or None}


def _time(ts) -> datetime | None:
    return datetime.fromtimestamp(float(ts), UTC) if ts else None


@router.get("")
async def overview(session: Session):
    from netsync.plugins.builtin.configs import plugin

    enabled, cfg = await plugin_settings.get_settings(session, plugin)
    status = await service.load_status()
    out = {r.id: {"key": str(r.id), "name": r.name, "removed": False, "saved_at": _time(status.get(str(r.id), {}).get("ok")),
                  "tried_at": _time(status.get(str(r.id), {}).get("tried")),
                  "error": status.get(str(r.id), {}).get("error"), "versions": []}
           for r in await session.scalars(select(BlockRouter).order_by(BlockRouter.name))}
    gone: dict[str, dict] = {}
    for v in await session.scalars(select(ConfigVersion).options(defer(ConfigVersion.content_enc))
                                   .order_by(ConfigVersion.id.desc())):
        r = out.get(v.router_id) or gone.setdefault(v.router, {
            "key": f"removed:{v.router}", "name": v.router, "removed": True, "saved_at": v.last_seen, "tried_at": None,
            "error": None, "versions": []})
        r["versions"].append(version_out(v))
    return {"enabled": enabled, "interval_h": cfg.get("interval_h"), "routers": [*out.values(), *gone.values()]}


async def _version(session, version_id: int) -> tuple[ConfigVersion, str]:
    v = await session.get(ConfigVersion, version_id)
    if v is None:
        raise HTTPException(404, "Version not found")
    text = service.unpack(v)
    if text is None:
        raise HTTPException(409, "This version can't be read: NETSYNC_SECRET_KEY changed since it was saved")
    return v, text


@router.get("/versions/{version_id}")
async def read_version(version_id: int, session: Session):
    v, text = await _version(session, version_id)
    return {**version_out(v), "router": v.router, "content": text}


@router.get("/versions/{version_id}/changes")
async def changes(version_id: int, session: Session, since: int | None = None):
    """What changed in this version since another one of the same router (default: the one before it)."""
    v, text = await _version(session, version_id)
    same = ConfigVersion.router_id == v.router_id if v.router_id is not None else (
        ConfigVersion.router_id.is_(None) & (ConfigVersion.router == v.router))
    q = select(ConfigVersion.id).where(same, ConfigVersion.id < v.id)
    old_id = await session.scalar(q.where(ConfigVersion.id == since) if since else q.order_by(ConfigVersion.id.desc()).limit(1))
    if old_id is None:
        if since:
            raise HTTPException(422, "Pick an older version of the same router")
        return {"from": None, "to": version_out(v), "sections": []}
    old, old_text = await _version(session, old_id)
    return {"from": version_out(old), "to": version_out(v),
            "sections": await asyncio.to_thread(logic.compare, old_text, text)}


@router.post("/run")
async def run_now(session: Session):
    from netsync.plugins.builtin.configs import plugin

    _, cfg = await plugin_settings.get_settings(session, plugin)
    status = await service.run_locked(cfg, only_due=False)
    if status is None:
        return {"ok": False, "message": "Already saving, try again in a moment"}
    if not status:
        return {"ok": False, "message": "No MikroTik router yet: add one under Proxies → Blocking on MikroTik"}
    bad = [st["error"] for st in status.values() if st.get("error")]
    return {"ok": not bad, "message": "; ".join(bad) or f"Saved {len(status)} router{'s' if len(status) > 1 else ''}"}
