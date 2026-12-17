"""REST endpoints of the reverse proxies plugin, mounted at /api/plugins/proxies.

Admins add, change, test and remove proxies. The password is write-only: encrypted on save and never returned. Staff
see sites and numbers; backend addresses and Traefik's error texts are for operators and admins, the proxy's own
address for admins. Customer accounts are refused.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from netsync.api.deps import Session, StaffUser, device_scope, require
from netsync.models import Device, ProxySource, Role, Service, State
from netsync.plugins import settings as plugin_settings
from netsync.plugins.builtin.proxies import client, logic, service
from netsync.probing.checkers.http import validate_url
from netsync.probing.secrets import MASK, decrypt, encrypt, merge

router = APIRouter()
DEVICE_TYPE = "proxy"


def device_hostname(name: str) -> str:
    return f"{name} (proxy)"


class Connection(BaseModel):
    kind: Literal["zoraxy", "traefik"]
    url: str = Field(min_length=1, max_length=512)
    metrics_url: str | None = Field(None, max_length=512)  # Traefik: when not <url>/metrics
    verify_tls: bool = True
    username: str | None = Field(None, max_length=128)
    password: str | None = Field(None, max_length=512)  # None or the mask = keep the stored one, "" = none

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = validate_url(v.strip()).rstrip("/")
        if "?" in v or "#" in v:
            raise ValueError("enter the address only, without ? or #")
        if urlsplit(v).path in ("/dashboard", "/api"):  # pasted from the browser
            v = v.rsplit("/", 1)[0]
        return v

    @field_validator("metrics_url")
    @classmethod
    def _metrics(cls, v: str | None) -> str | None:
        return validate_url(v.strip()) if v and v.strip() else None


class SourceIn(Connection):
    name: str = Field(min_length=1, max_length=64)
    enabled: bool = True
    host_device_id: int | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("name is required")
        return v


class TestIn(Connection):
    source_id: int | None = None  # use the stored password when it is left out


def secrets_for(body: Connection, src: ProxySource | None) -> dict:
    """The credentials to use. The stored password only goes to the address it was saved for, so changing the address
    can't send it somewhere else."""
    stored = decrypt(src.secrets_enc) if src else {}
    if src and stored.get("password") and body.password in (None, MASK):
        here, there = urlsplit(body.url), urlsplit(src.url)
        if (here.scheme, here.netloc) != (there.scheme, there.netloc) or body.kind != src.kind:
            raise HTTPException(422, "The address changed: enter the password again")
    sent = {"username": body.username or ""}
    if body.password is not None:
        sent["password"] = body.password
    return merge(stored, sent)


def view_for(view: dict, role: Role) -> dict:
    """The last numbers, without internal addresses for viewers."""
    if not view or role in (Role.ADMIN, Role.OPERATOR):
        return view
    return {**view, "config_errors": [], "sites": [
        {**s, "backends": [{**b, "target": None} for b in s["backends"]]} for s in view.get("sites", [])]}


def source_out(src: ProxySource, user, services: list[Service], host: dict | None) -> dict:
    role = Role(user.role)
    secrets = decrypt(src.secrets_enc) if role == Role.ADMIN else {}
    return {
        "id": src.id, "kind": src.kind, "name": src.name, "enabled": src.enabled, "device_id": src.device_id,
        "host_device": host,
        **({"url": src.url, "metrics_url": src.metrics_url, "verify_tls": src.verify_tls,
            "username": secrets.get("username", ""), "has_password": bool(secrets.get("password"))}
           if role == Role.ADMIN else {}),
        "last_run": src.last_run, "last_ok": src.last_ok, "last_ms": src.last_ms, "last_error": src.last_error,
        "view": view_for((src.state or {}).get("view") or {}, role) or None,
        "services": [{"id": s.id, "name": s.name, "check": s.check, "state": State(s.state).name,
                      "output": s.output if role != Role.VIEWER or s.check not in ("proxy_site", "proxy_config") else None}
                     for s in services],
    }


async def _cfg(session) -> dict:
    from netsync.plugins.builtin.proxies import plugin

    return (await plugin_settings.get_settings(session, plugin))[1]


async def _out(session, sources: list[ProxySource], user) -> list[dict]:
    svcs: dict[int, list[Service]] = {}
    for s in await session.scalars(select(Service).where(Service.device_id.in_([x.device_id for x in sources] or [0]))
                                   .order_by(Service.name)):
        svcs.setdefault(s.device_id, []).append(s)
    wanted = [x.host_device_id for x in sources if x.host_device_id]
    hosts = {i: {"id": i, "hostname": h} for i, h in await session.execute(
        device_scope(select(Device.id, Device.hostname).where(Device.id.in_(wanted or [0])), user))}
    return [source_out(x, user, svcs.get(x.device_id, []), hosts.get(x.host_device_id)) for x in sources]


@router.get("/overview")
async def overview(user: StaffUser, session: Session):
    sources = list(await session.scalars(select(ProxySource).order_by(ProxySource.name)))
    return {"sources": await _out(session, sources, user), "interval_s": int((await _cfg(session)).get("interval_s") or 120)}


async def _check(session, body: SourceIn, own: ProxySource | None = None) -> None:
    clash = await session.scalar(select(ProxySource.id).where(ProxySource.name == body.name))
    if clash and (own is None or clash != own.id):
        raise HTTPException(409, "A proxy with this name already exists")
    dev = await session.scalar(select(Device.id).where(Device.hostname == device_hostname(body.name)))
    if dev and (own is None or dev != own.device_id):
        raise HTTPException(409, "This name is already used by a device")
    if body.host_device_id and await session.get(Device, body.host_device_id) is None:
        raise HTTPException(400, "Device not found")


@router.post("/sources", status_code=201)
async def create_source(body: SourceIn, session: Session, user=require(Role.ADMIN)):
    await _check(session, body)
    secrets = secrets_for(body, None)
    device = Device(hostname=device_hostname(body.name), device_type=DEVICE_TYPE, sys_name=body.name,
                    vendor=service.LABELS[body.kind], os=body.kind, disabled=not body.enabled, status=State.UNKNOWN,
                    snmp_community=None)
    session.add(device)
    await session.flush()
    src = ProxySource(device_id=device.id, kind=body.kind, name=body.name, url=body.url, metrics_url=body.metrics_url,
                      verify_tls=body.verify_tls, enabled=body.enabled, host_device_id=body.host_device_id,
                      secrets_enc=encrypt(secrets), state={})
    session.add(src)
    await session.commit()
    return (await _out(session, [src], user))[0]


async def _source(session, source_id: int) -> ProxySource:
    src = await session.get(ProxySource, source_id)
    if not src:
        raise HTTPException(404, "Proxy not found")
    return src


@router.put("/sources/{source_id}")
async def update_source(source_id: int, body: SourceIn, session: Session, user=require(Role.ADMIN)):
    src = await _source(session, source_id)
    await _check(session, body, src)
    secrets = secrets_for(body, src)
    if body.url != src.url or body.kind != src.kind:
        src.state = {}  # another proxy: its counters start again
    src.kind, src.name, src.url, src.metrics_url = body.kind, body.name, body.url, body.metrics_url
    src.verify_tls, src.enabled, src.host_device_id = body.verify_tls, body.enabled, body.host_device_id
    if secrets != decrypt(src.secrets_enc):
        src.secrets_enc = encrypt(secrets)
    device = await session.get(Device, src.device_id)
    if device:
        device.hostname, device.sys_name, device.disabled = device_hostname(body.name), body.name, not body.enabled
        device.vendor, device.os = service.LABELS[body.kind], body.kind
    await session.commit()
    return (await _out(session, [src], user))[0]


@router.delete("/sources/{source_id}", status_code=204)
async def delete_source(source_id: int, session: Session, user=require(Role.ADMIN)):
    src = await _source(session, source_id)
    device = await session.get(Device, src.device_id)
    await session.delete(src)
    await session.flush()
    if device:
        await session.delete(device)  # its metrics, services and components go with it
    await session.commit()


@router.post("/test")
async def test_connection(body: TestIn, session: Session, user=require(Role.ADMIN)):
    """Read the proxy once without saving anything."""
    src = await session.get(ProxySource, body.source_id) if body.source_id else None
    secrets = secrets_for(body, src)
    key = f"test-{datetime.now(UTC).timestamp()}"
    try:
        res = await client.read(body.kind, body.url, secrets, session=key, metrics_url=body.metrics_url,
                                verify=body.verify_tls, timeout_s=float((await _cfg(session)).get("timeout_s") or 10))
    finally:
        client.forget(key)
    out = {"ok": res["ok"], "ms": res["ms"], "message": res["message"]}
    if res["ok"]:
        try:
            snap = (logic.traefik if body.kind == "traefik" else logic.zoraxy)(res["raw"])
            out.update({"version": snap["version"], "sites": len(snap["sites"]), "certs": len(snap["certs"]),
                        "notes": snap["notes"]})
        except logic.BadAnswer as e:
            out.update({"ok": False, "message": str(e)})
    return out


@router.post("/sources/{source_id}/run")
async def run_now(source_id: int, session: Session, user=require(Role.ADMIN)):
    """Read this proxy now (also stores the result, like a scheduled read)."""
    await _source(session, source_id)
    res = await service.poll_source(source_id, await _cfg(session))
    return {**(res or {"ok": False, "message": "Proxy not found", "ms": None}), "at": datetime.now(UTC)}
