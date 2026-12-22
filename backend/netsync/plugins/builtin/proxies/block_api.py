"""REST endpoints for blocking attackers on MikroTik routers, under /api/plugins/proxies/blocking.

Only admins add routers, block and unblock. Operators see the blocked addresses, viewers how many there are. The
router's password is write-only.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from netsync.api.deps import CurrentUser, Session, StaffUser, require
from netsync.models import BlockRouter, IpBlock, Role
from netsync.plugins import settings as plugin_settings
from netsync.plugins.builtin.proxies import blocker, mitigation
from netsync.probing.checkers.http import validate_url
from netsync.probing.secrets import MASK, decrypt, encrypt, merge

router = APIRouter(prefix="/blocking")
SHOWN = 100


class RouterIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    url: str = Field(min_length=1, max_length=512)
    verify_tls: bool = True
    username: str = Field("", max_length=128)
    password: str | None = Field(None, max_length=512)  # None or the mask = keep the stored one
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("name is required")
        return v

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = validate_url(v.strip()).rstrip("/").removesuffix("/rest")
        if urlsplit(v).path or "?" in v or "#" in v:
            raise ValueError("enter only the router's address, e.g. https://192.0.2.1")
        return v


class TestIn(RouterIn):
    router_id: int | None = None


class BlockIn(BaseModel):
    ip: str = Field(min_length=7, max_length=15)
    source_id: int | None = None


def secrets_for(body: RouterIn, row: BlockRouter | None) -> dict:
    """The stored password only goes to the address it was saved for."""
    stored = decrypt(row.secrets_enc) if row else {}
    if row and stored.get("password") and body.password in (None, MASK) and body.url != row.url:
        raise HTTPException(422, "The address changed: enter the password again")
    sent = {"username": body.username}
    if body.password is not None:
        sent["password"] = body.password
    return merge(stored, sent)


async def _cfg(session) -> dict:
    from netsync.plugins.builtin.proxies import plugin

    return (await plugin_settings.get_settings(session, plugin))[1]


def router_out(r: BlockRouter, admin: bool) -> dict:
    secrets = decrypt(r.secrets_enc) if admin else {}
    return {"id": r.id, "name": r.name, "enabled": r.enabled, "last_check": r.last_check, "last_error": r.last_error,
            "info": r.info or None,
            **({"url": r.url, "verify_tls": r.verify_tls, "username": secrets.get("username", ""),
                "has_password": bool(secrets.get("password"))} if admin else {})}


@router.get("")
async def overview(user: StaffUser, session: Session):
    now = datetime.now(UTC)
    cfg = await _cfg(session)
    admin = user.role == Role.ADMIN
    rows = []
    if user.role in (Role.ADMIN, Role.OPERATOR):
        rows = list(await session.scalars(select(IpBlock).where(IpBlock.created_at > now - timedelta(days=30))
                                          .order_by(IpBlock.created_at.desc()).limit(SHOWN)))
    return {
        "list": blocker.LIST, "auto": bool(cfg.get("block_auto", True)), "minutes": int(cfg.get("block_minutes") or 60),
        "ip_rps": float(cfg.get("block_ip_rps") or 10), "bad_allow": blocker.networks(cfg.get("block_allow"))[1] if admin else [],
        "active": await blocker.count_active(session, now),
        "routers": [router_out(r, admin) for r in await session.scalars(select(BlockRouter).order_by(BlockRouter.name))],
        "blocks": [{"id": b.id, "ip": b.ip, "rps": b.rps, "routers": b.routers, "by": b.created_by, "at": b.created_at,
                    "expires": b.expires_at, "unblocked": b.unblocked_at,
                    "active": b.unblocked_at is None and b.expires_at > now} for b in rows],
    }


@router.get("/widget")
async def widget(user: CurrentUser, session: Session, limit: int = 5):
    """The DDoS protection widget. Admins and operators get whole addresses; everybody else the public form."""
    full = user.role in (Role.ADMIN, Role.OPERATOR)
    data = await mitigation.summary(session, limit=limit, full=full)
    return mitigation.public_widget({"id": "w", "type": "ddos"}, {}, data)


async def _unique(session, name: str, own: int | None = None) -> None:
    clash = await session.scalar(select(BlockRouter.id).where(BlockRouter.name == name))
    if clash and clash != own:
        raise HTTPException(409, "A router with this name already exists")


async def _get(session, router_id: int) -> BlockRouter:
    row = await session.get(BlockRouter, router_id)
    if not row:
        raise HTTPException(404, "Router not found")
    return row


@router.post("/routers", status_code=201)
async def create(body: RouterIn, session: Session, user=require(Role.ADMIN)):
    await _unique(session, body.name)
    row = BlockRouter(name=body.name, url=body.url, verify_tls=body.verify_tls, enabled=body.enabled, info={},
                      secrets_enc=encrypt(secrets_for(body, None)))
    session.add(row)
    await session.commit()
    return router_out(row, True)


@router.put("/routers/{router_id}")
async def update(router_id: int, body: RouterIn, session: Session, user=require(Role.ADMIN)):
    row = await _get(session, router_id)
    await _unique(session, body.name, row.id)
    secrets = secrets_for(body, row)
    if body.name != row.name:  # blocks remember the router by name
        for b in await session.scalars(select(IpBlock).where(*blocker.active(datetime.now(UTC)))):
            b.routers = [body.name if n == row.name else n for n in b.routers or []]
    row.name, row.url, row.verify_tls, row.enabled = body.name, body.url, body.verify_tls, body.enabled
    row.secrets_enc, row.last_check, row.last_error, row.info = encrypt(secrets), None, None, {}
    await session.commit()
    return router_out(row, True)


@router.delete("/routers/{router_id}", status_code=204)
async def remove(router_id: int, session: Session, user=require(Role.ADMIN)):
    """Forget a router. Addresses already blocked on it expire there by themselves."""
    await session.delete(await _get(session, router_id))
    await session.commit()


@router.post("/routers/test")
async def test(body: TestIn, session: Session, user=require(Role.ADMIN)):
    """Read the router once: nothing is saved and nothing is changed on it."""
    secrets = secrets_for(body, await session.get(BlockRouter, body.router_id) if body.router_id else None)
    proxies = await blocker.proxy_addresses(session)
    try:
        async with blocker.connect(body.url, secrets, body.verify_tls) as r:
            return {"ok": True, **await blocker.inspect(r, proxies)}
    except blocker.RouterError as e:
        return {"ok": False, "message": str(e)}


@router.post("/block")
async def block(body: BlockIn, session: Session, user=require(Role.ADMIN)):
    """An admin blocks one address. The protected addresses stay protected."""
    ip, cfg = body.ip.strip(), await _cfg(session)
    why = blocker.refuse(ip, await blocker.protected_networks(session, cfg))
    if why:
        raise HTTPException(422, f"Not blocked: {why}")
    if await session.scalar(select(IpBlock.id).where(IpBlock.ip == ip, *blocker.active(datetime.now(UTC)))):
        raise HTTPException(409, "This address is already blocked")
    res = await blocker.apply([ip], cfg, source_id=body.source_id, rates={}, by=user.username, confirm=False)
    if not res["blocked"]:
        raise HTTPException(502, "Not blocked: " + ("; ".join(res["errors"]) or res["refused"].get(ip) or "no router is set up"))
    return {"routers": res["blocked"][ip], "errors": res["errors"]}


@router.post("/blocks/{block_id}/unblock")
async def unblock(block_id: int, session: Session, user=require(Role.ADMIN)):
    errors = await blocker.unblock(block_id)
    if errors:
        raise HTTPException(502, "Still blocked. " + "; ".join(errors))
    return {"ok": True}
