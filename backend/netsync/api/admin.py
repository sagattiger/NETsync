"""Users, device groups, plugins and nodes."""

import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from netsync import terminal
from netsync.access import customer_role
from netsync.api.dashboards import ensure_share
from netsync.api.deps import CurrentUser, Session, StaffUser, require
from netsync.api.schemas import GroupIn, GroupOut, GroupUpdate, UserIn, UserOut, UserUpdate
from netsync.models import Dashboard, DeviceGroup, Node, PluginSetting, Role, User
from netsync.plugins import settings as plugin_settings
from netsync.plugins.registry import registry
from netsync.security import hash_password

log = logging.getLogger(__name__)
router = APIRouter(tags=["admin"])


async def _check_dashboard(session, dashboard_id: int | None) -> None:
    if dashboard_id is not None and not await session.get(Dashboard, dashboard_id):
        raise HTTPException(400, "That dashboard doesn't exist")


async def _groups(session, ids: list[int]) -> list[DeviceGroup]:
    return list(await session.scalars(select(DeviceGroup).where(DeviceGroup.id.in_(ids))))


@router.get("/users", response_model=list[UserOut], dependencies=[require(Role.ADMIN)])
async def list_users(session: Session):
    return list(await session.scalars(select(User).order_by(User.username)))


@router.post("/users", response_model=UserOut, dependencies=[require(Role.ADMIN)])
async def add_user(body: UserIn, session: Session):
    if await session.scalar(select(User.id).where(User.username == body.username)):
        raise HTTPException(409, "User exists")
    try:
        role = customer_role(body.role, body.customer)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    await _check_dashboard(session, body.home_dashboard_id)
    user = User(username=body.username, email=body.email, role=role, customer=body.customer,
                home_dashboard_id=body.home_dashboard_id,
                password_hash=hash_password(body.password), groups=await _groups(session, body.group_ids))
    session.add(user)
    await session.flush()
    if user.home_dashboard_id:
        await ensure_share(session, user.home_dashboard_id, user_id=user.id)
    await session.commit()
    return user


@router.patch("/users/{user_id}", response_model=UserOut, dependencies=[require(Role.ADMIN)])
async def update_user(user_id: int, body: UserUpdate, session: Session):
    user = await session.get(User, user_id)
    if not user:
        raise HTTPException(404)
    data = body.model_dump(exclude_unset=True)
    if (pw := data.pop("password", None)) is not None:
        user.password_hash = hash_password(pw)
    if (gids := data.pop("group_ids", None)) is not None:
        user.groups = await _groups(session, gids)
    if data.pop("reset_2fa", None):
        from netsync.api.auth import clear_two_factor

        clear_two_factor(user)
    try:
        customer_role(data.get("role", user.role), data.get("customer", user.customer))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if "home_dashboard_id" in data:
        await _check_dashboard(session, data["home_dashboard_id"])
    was_active = user.is_active
    for k, v in data.items():
        setattr(user, k, v)
    if data.get("home_dashboard_id"):
        await ensure_share(session, data["home_dashboard_id"], user_id=user.id)
    await session.commit()
    if was_active and not user.is_active:
        await terminal.user_gone(user)
    return user


@router.delete("/users/{user_id}")
async def delete_user(user_id: int, session: Session, me=require(Role.ADMIN)):
    if user_id == me.id:
        raise HTTPException(400, "You cannot delete yourself")
    user = await session.get(User, user_id)
    if user:
        await session.delete(user)
        await session.commit()
        await terminal.user_gone(user)
    return {"ok": True}


@router.get("/groups", response_model=list[GroupOut])
async def list_groups(user: CurrentUser, session: Session):
    q = select(DeviceGroup).order_by(DeviceGroup.name)
    if user.role != Role.ADMIN:
        q = q.where(DeviceGroup.id.in_([g.id for g in user.groups]))
        # report recipients are other people's addresses: admins only
        return [GroupOut.model_validate(g).model_copy(update={"report_to": None}) for g in await session.scalars(q)]
    return list(await session.scalars(q))


@router.post("/groups", response_model=GroupOut, dependencies=[require(Role.ADMIN)])
async def add_group(body: GroupIn, session: Session):
    group = DeviceGroup(**body.model_dump())
    session.add(group)
    await session.commit()
    return group


@router.patch("/groups/{group_id}", response_model=GroupOut, dependencies=[require(Role.ADMIN)])
async def update_group(group_id: int, body: GroupUpdate, session: Session):
    group = await session.get(DeviceGroup, group_id)
    if not group:
        raise HTTPException(404)
    data = body.model_dump(exclude_unset=True)
    if "home_dashboard_id" in data:
        home = data.pop("home_dashboard_id")
        await _check_dashboard(session, home)
        group.home_dashboard_id = home
        if home:
            await ensure_share(session, home, group_id=group.id)
    if "report_to" in data:
        from netsync.reports import clean_addresses

        try:
            group.report_to = clean_addresses(data.pop("report_to") or "") or None
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
    for k, v in data.items():
        if v is not None:
            setattr(group, k, v)
    await session.commit()
    return group


@router.delete("/groups/{group_id}", dependencies=[require(Role.ADMIN)])
async def delete_group(group_id: int, session: Session):
    group = await session.get(DeviceGroup, group_id)
    if group:
        await session.delete(group)
        await session.commit()
    return {"ok": True}


@router.get("/plugins")
async def plugins(user: CurrentUser, session: Session):
    out = []
    for p in registry.plugins.values():
        enabled, _ = await plugin_settings.get_settings(session, p)
        out.append({
            "name": p.name,
            "label": p.label or p.name,
            "version": p.version,
            "description": p.description,
            "builtin": p.builtin,
            "enabled": enabled,
            "configurable": bool(p.settings),
            "modules": [m.name for m in p.modules],
            "channels": [c.name for c in p.channels],
            "services": [s.name for s in p.services],
            "ui_tabs": [t.__dict__ for t in p.ui_tabs],
        })
    return out


class PluginSettingsIn(BaseModel):
    enabled: bool
    config: dict[str, Any] = {}


def _plugin(name: str):
    if name not in registry.plugins:
        raise HTTPException(404, "Plugin not found")
    return registry.plugins[name]


@router.get("/plugins/{name}/settings", dependencies=[require(Role.ADMIN)])
async def get_plugin_settings(name: str, session: Session):
    p = _plugin(name)
    enabled, config = await plugin_settings.get_settings(session, p)
    return {"name": p.name, "label": p.label or p.name, "enabled": enabled, "fields": p.settings,
            "actions": p.actions, "config": plugin_settings.masked(p, config)}


@router.put("/plugins/{name}/settings", dependencies=[require(Role.ADMIN)])
async def save_plugin_settings(name: str, body: PluginSettingsIn, session: Session):
    p = _plugin(name)
    _, current = await plugin_settings.get_settings(session, p)
    try:
        config = plugin_settings.coerce(p, body.config, current)
        if p.validate:
            p.validate(config)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    row = await session.get(PluginSetting, p.name)
    if row is None:
        row = PluginSetting(name=p.name)
        session.add(row)
    row.enabled = body.enabled
    row.config = {k: v for k, v in config.items() if k in {f["key"] for f in p.settings}}
    await session.commit()
    plugin_settings.invalidate(p.name)
    notes = []
    for fn in p.hooks.get("settings_saved", []):  # e.g. General removes what the new ignore rules leave out
        try:
            note = await fn(session, config)
            if note:
                notes.append(note)
        except Exception:
            log.exception("plugin %s: settings_saved hook failed", p.name)
    return {**await get_plugin_settings(name, session), "notes": notes}


@router.get("/nodes")
async def nodes(user: StaffUser, session: Session):
    return [
        {"id": n.id, "name": n.name, "is_local": n.is_local, "last_seen": n.last_seen, "version": n.version}
        for n in await session.scalars(select(Node).order_by(Node.name))
    ]


@router.get("/presets")
async def presets(user: CurrentUser):
    """Graph presets (single source of truth, see netsync/presets.py)."""
    from netsync.presets import PRESETS

    return [p.as_dict() for p in PRESETS]
