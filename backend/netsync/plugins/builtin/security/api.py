"""REST endpoints of the Security plugin, mounted at /api/plugins/security. Admins only: a list of weak spots."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from ipaddress import ip_address

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from netsync.api.deps import CurrentUser, Session, require
from netsync.models import Role, SecFinding, SecHost
from netsync.plugins import settings as plugin_settings
from netsync.plugins.builtin.security import rules, service

router = APIRouter(dependencies=[require(Role.ADMIN)])


def finding_out(f: SecFinding) -> dict:
    return {**{k: getattr(f, k) for k in ("id", "host_key", "label", "device_id", "source", "rule", "severity", "title", "detail",
                                          "first_seen", "last_seen", "closed_at", "times", "accepted_at", "accepted_by", "note")},
            **{k: rules.RULES.get(f.rule, {}).get(k) for k in ("why", "todo", "law")}}


def host_out(h: SecHost) -> dict:
    return {k: getattr(h, k) for k in ("key", "label", "device_id", "vmid", "customer", "ips", "ports", "scanned_at", "error")}


def _time(ts) -> datetime | None:
    return datetime.fromtimestamp(float(ts), UTC) if ts else None


@router.get("")
async def overview(session: Session):
    from netsync.plugins.builtin.security import plugin

    enabled, cfg = await plugin_settings.get_settings(session, plugin)
    scan, traffic = await service.read_json(service.SCAN_KEY), await service.read_json(service.TRAFFIC_KEY)
    p = await service.scanner_plugin(session)
    findings = await session.scalars(select(SecFinding).order_by(SecFinding.severity.desc(), SecFinding.last_seen.desc()))
    return {
        "enabled": enabled, "alerts": bool(cfg.get("alerts")), "customers_set": bool((cfg.get("customers") or "").strip()),
        "scan": {"on": bool(cfg.get("scan")), "hour": cfg.get("scan_hour"), "days": cfg.get("scan_days"),
                 "installed": p is not None, "online": bool(p and p.status == "online"), "running": bool(scan.get("job")),
                 "done": scan.get("done", 0), "total": scan.get("total", 0), "ended": _time(scan.get("ended")),
                 "failed": scan.get("failed", 0), "error": scan.get("error")},
        "traffic": {"on": bool(cfg.get("traffic")), "ok": bool(traffic.get("ok")), "at": traffic.get("at"),
                    "error": traffic.get("error"), "router": traffic.get("router"),
                    "connections": traffic.get("connections", 0), "machines": traffic.get("machines", 0)},
        "findings": [finding_out(f) for f in findings],
        "hosts": [host_out(h) for h in await session.scalars(select(SecHost).order_by(SecHost.label))]}


class ScanIn(BaseModel):
    ips: list[str] | None = Field(None, max_length=64)  # None = everything


@router.post("/scan")
async def scan_now(body: ScanIn, session: Session):
    from netsync.alerting import redis

    p = await service.scanner_plugin(session)
    if p is None:
        raise HTTPException(409, "Install the Nmap scanner from the Plugin store first")
    if p.status != "online":
        raise HTTPException(409, "The Nmap scanner is not running yet")
    if (await service.read_json(service.SCAN_KEY)).get("job"):
        raise HTTPException(409, "A scan is already running")
    try:
        only = None if body.ips is None else [str(ip_address(i)) for i in body.ips]
    except ValueError:
        raise HTTPException(422, "Not an address") from None
    await redis().set(service.REQUEST_KEY, json.dumps({"only": only}), ex=300)
    return {"ok": True}


async def _finding(session, finding_id: int) -> SecFinding:
    f = await session.get(SecFinding, finding_id)
    if f is None:
        raise HTTPException(404, "Finding not found")
    return f


class AcceptIn(BaseModel):
    note: str = Field("", max_length=500)


@router.post("/findings/{finding_id}/accept")
async def accept(finding_id: int, body: AcceptIn, user: CurrentUser, session: Session):
    """Expected: no more alerts for it, until it gets more serious."""
    f = await _finding(session, finding_id)
    f.accepted_at, f.accepted_by, f.note = datetime.now(UTC), user.username, body.note.strip() or None
    await session.commit()
    return finding_out(f)


@router.delete("/findings/{finding_id}/accept")
async def unaccept(finding_id: int, session: Session):
    f = await _finding(session, finding_id)
    f.accepted_at = f.accepted_by = f.note = None
    await session.commit()
    return finding_out(f)
