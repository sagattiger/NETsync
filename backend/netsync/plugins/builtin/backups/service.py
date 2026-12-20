"""Reads the Proxmox VE cluster API on the plugin's interval and stores the backup status of every guest.

One read: guests (/cluster/resources?type=vm), backup jobs (/cluster/backup), then on every online node each enabled
storage that holds backups (/nodes/{node}/storage?content=backup) and its backup files. Shared storages (NFS, PBS)
are read once. Per guest a "Backup" service (check ``backup_age``, value = hours since the newest backup) goes on the
guest's own device, or "Backup <name>" on its Proxmox host's device when NETsync does not monitor the guest.

The API token is only used for the request header and is never written to a log or an error text.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy import select

from netsync.models import BackupGuest, Device, Service, real_device
from netsync.plugins.base import BackgroundService, CheckResult
from netsync.plugins.builtin.backups import logic

log = logging.getLogger(__name__)

TICK = 15
CHECK = "backup_age"
STATUS_KEY = "netsync:backups:status"
USER_AGENT = "NETsync-backups/1.0"


class ReadError(Exception):
    pass


def auth_header(token_id: str, secret: str) -> str:
    return f"PVEAPIToken={token_id.strip()}={secret.strip()}"


def scrub(text: str, *secrets: str) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    return text


async def read_cluster(cfg: dict, transport=None) -> dict[str, Any]:
    """Everything one read needs. Raises ReadError (generic, no secret) when the cluster can't be read; a storage
    that fails is skipped and named in ``errors``."""
    base = str(cfg.get("url") or "").rstrip("/")
    token_id, secret = str(cfg.get("token_id") or ""), str(cfg.get("token_secret") or "")
    if not base or not token_id or not secret:
        raise ReadError("not set up: Proxmox address and API token are needed")
    timeout = float(cfg.get("timeout_s") or 20)
    headers = {"Authorization": auth_header(token_id, secret), "User-Agent": USER_AGENT, "Accept": "application/json"}

    async with httpx.AsyncClient(base_url=base + "/api2/json", headers=headers, transport=transport,
                                 verify=bool(cfg.get("verify_tls")), follow_redirects=False,
                                 timeout=httpx.Timeout(timeout, connect=min(5.0, timeout))) as client:

        async def get(path: str, **params) -> Any:
            try:
                r = await client.get(path, params=params or None)
            except httpx.TimeoutException:
                raise ReadError(f"timeout on {path}") from None
            except httpx.HTTPError:
                raise ReadError("connection failed") from None
            if r.status_code == 401:
                raise ReadError("HTTP 401 (API token refused)")
            if r.status_code == 403:
                raise ReadError(f"HTTP 403 on {path} (the token lacks a permission, see docs/BACKUPS.md)")
            if r.status_code != 200:
                raise ReadError(f"HTTP {r.status_code} on {path}")
            try:
                return r.json().get("data")
            except (ValueError, AttributeError):
                raise ReadError(f"unexpected answer on {path}") from None

        guests = await get("/cluster/resources", type="vm") or []
        jobs = await get("/cluster/backup") or []
        nodes = [n["node"] for n in await get("/nodes") or [] if n.get("status") == "online" and n.get("node")]
        files, errors, seen_shared = [], [], set()
        for node in sorted(nodes):
            for st in await get(f"/nodes/{quote(node)}/storage", content="backup", enabled=1) or []:
                name = st.get("storage")
                if not name or not int(st.get("active", 0) or 0):
                    continue
                if int(st.get("shared", 0) or 0):
                    if name in seen_shared:
                        continue
                    seen_shared.add(name)
                try:
                    files += await get(f"/nodes/{quote(node)}/storage/{quote(name)}/content", content="backup") or []
                except ReadError as e:
                    errors.append(f"{name}: {e}")
    return {"guests": guests, "jobs": jobs, "files": files, "errors": errors}


def _first(name: str | None) -> str:
    return (name or "").strip().lower().rstrip(".").split(".")[0]


def match_devices(rows: list[dict], hosts: list[Device], devices: list[Device]) -> None:
    """Set row["host_id"] (Proxmox host by node name) and row["device_id"] (guest by host + VMID, else by name)."""
    host_by_node = {}
    for h in hosts:
        for n in (h.hostname, h.sys_name):
            if _first(n):
                host_by_node.setdefault(_first(n), h.id)
    by_guest = {(d.hypervisor_id, d.guest_id): d.id for d in devices if d.hypervisor_id and d.guest_id is not None}
    by_name: dict[str, list[int]] = {}
    for d in devices:
        for n in {_first(d.hostname), _first(d.sys_name)} - {""}:
            by_name.setdefault(n, []).append(d.id)
    for r in rows:
        r["host_id"] = host_by_node.get(_first(r["node"]))
        dev = by_guest.get((r["host_id"], r["vmid"])) if r["host_id"] else None
        if dev is None:
            hits = by_name.get(_first(r["name"]), [])
            dev = hits[0] if len(hits) == 1 else None
        r["device_id"] = dev


def service_name(row: dict) -> str:
    return "Backup" if row.get("device_id") else f"Backup {_first(row['name']) or row['vmid']}"


async def store(session, rows: list[dict], now: datetime) -> list:
    """Write the rows and the services; remove guests and Backup services no longer there. Returns alert events."""
    from netsync.poller.pipeline import store_results

    hosts = list(await session.scalars(select(Device).where(Device.os == "proxmox")))
    devices = list(await session.scalars(select(Device).where(real_device(), Device.os != "proxmox")))
    match_devices(rows, hosts, devices)
    dev_by_id = {d.id: d for d in hosts + devices}

    existing = {g.vmid: g for g in await session.scalars(select(BackupGuest))}
    for r in rows:
        g = existing.pop(r["vmid"], None) or BackupGuest(vmid=r["vmid"])
        for k in ("name", "type", "node", "status", "device_id", "host_id", "jobs", "locations", "state", "output",
                  "watched", "reason", "age_h"):
            setattr(g, k, r.get(k))
        g.name, g.type = (g.name or "")[:128], (g.type or "")[:8]
        g.updated = now
        session.add(g)
    for g in existing.values():
        await session.delete(g)

    by_device: dict[int, list[CheckResult]] = {}
    for r in rows:
        target = r["device_id"] or r["host_id"]
        if not r["watched"] or target is None:
            continue
        by_device.setdefault(target, []).append(CheckResult(
            CHECK, service_name(r), output=r["output"], state=r["state"], unit=" h",
            value=r["age_h"] if r["age_h"] is not None else None))
    # Backup services not produced now (guest gone, not watched any more, moved) are removed
    keep = {(dev, cr.name) for dev, crs in by_device.items() for cr in crs}
    for svc in await session.scalars(select(Service).where(Service.check == CHECK)):
        if (svc.device_id, svc.name) not in keep:
            await session.delete(svc)
    await session.flush()
    events = []
    for dev_id, checks in by_device.items():
        if dev_id in dev_by_id:
            events += await store_results(session, dev_by_id[dev_id], [], checks, now)
    return events


async def run_once(cfg: dict) -> dict:
    """Read the cluster and store the result. Never raises; returns the status the page shows."""
    from netsync.alerting import dispatch, redis
    from netsync.db import SessionLocal

    started = time.monotonic()
    now = datetime.now(UTC)
    status: dict[str, Any] = {"at": now.isoformat(), "ok": False, "error": None, "errors": [], "ms": None}
    try:
        data = await read_cluster(cfg)
        rows = logic.summarize(data["guests"], data["jobs"], data["files"], cfg, now.timestamp())
        async with SessionLocal() as s:
            events = await store(s, rows, now)
            await s.commit()
        await dispatch(events)
        status.update(ok=True, errors=data["errors"], guests=len(rows))
    except ReadError as e:
        status["error"] = scrub(str(e), str(cfg.get("token_secret") or ""))
    except Exception:  # noqa: BLE001 - one bad read must not stop the loop
        log.exception("backups read failed")
        status["error"] = "read failed (see the NETsync logs)"
    status["ms"] = round((time.monotonic() - started) * 1000)
    try:
        await redis().set(STATUS_KEY, json.dumps(status))
    except Exception:  # noqa: BLE001
        log.warning("backups: could not save the read status")
    return status


async def last_status() -> dict | None:
    from netsync.alerting import redis

    try:
        raw = await redis().get(STATUS_KEY)
        return json.loads(raw) if raw else None
    except Exception:  # noqa: BLE001
        return None


class BackupsService(BackgroundService):
    name = "backups"

    async def run(self, stop: asyncio.Event) -> None:
        from netsync.plugins.builtin.backups import plugin
        from netsync.plugins.settings import cached_settings

        last: datetime | None = None
        while not stop.is_set():
            try:
                enabled, cfg = await cached_settings(plugin)
                every = timedelta(seconds=int(cfg.get("interval_s") or 900))
                if enabled and cfg.get("url") and (last is None or datetime.now(UTC) - last >= every):
                    last = datetime.now(UTC)
                    await run_once(cfg)
            except Exception:
                log.exception("backups scheduler failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=TICK)
            except TimeoutError:
                pass
