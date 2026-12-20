"""REST endpoints of the Backups plugin, mounted at /api/plugins/backups.

Staff only. Admins see every guest; operators and viewers only guests whose device (or Proxmox host) they may see.
Proxmox addresses and the token never leave the server.
"""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select

from netsync.api.deps import CurrentUser, Session, device_scope, require, staff_only
from netsync.models import BackupGuest, Device, Role
from netsync.plugins import settings as plugin_settings
from netsync.plugins.builtin.backups import service

router = APIRouter(dependencies=[staff_only])


def guest_out(g: BackupGuest) -> dict:
    return {"vmid": g.vmid, "name": g.name, "type": g.type, "node": g.node, "status": g.status,
            "device_id": g.device_id, "host_id": g.host_id, "jobs": g.jobs or [], "locations": g.locations or [],
            "state": g.state, "output": g.output, "watched": g.watched, "reason": g.reason, "age_h": g.age_h,
            "updated": g.updated}


@router.get("/guests")
async def guests(user: CurrentUser, session: Session):
    from netsync.plugins.builtin.backups import plugin

    rows = list(await session.scalars(select(BackupGuest).order_by(BackupGuest.vmid)))
    if user.role != Role.ADMIN:
        visible = set(await session.scalars(device_scope(select(Device.id), user)))
        rows = [g for g in rows if (g.device_id or g.host_id) in visible]
    enabled, cfg = await plugin_settings.get_settings(session, plugin)
    return {"enabled": enabled, "configured": bool(cfg.get("url") and cfg.get("token_id") and cfg.get("token_secret")),
            "warn_hours": cfg.get("warn_hours"), "crit_hours": cfg.get("crit_hours"),
            "status": await service.last_status(), "guests": [guest_out(g) for g in rows]}


@router.post("/run")
async def run_now(session: Session, user=require(Role.ADMIN)):
    from netsync.plugins.builtin.backups import plugin

    _, cfg = await plugin_settings.get_settings(session, plugin)
    status = await service.run_once(cfg)
    return {"ok": status["ok"], "message": status["error"] or f"Read {status.get('guests', 0)} guests"}
