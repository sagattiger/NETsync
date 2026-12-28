"""Saves the configuration of every MikroTik router added under Proxies → Blocking on MikroTik (also the ones where
blocking is off). NETsync only runs ``/export``: nothing on the router is changed. The text is stored encrypted, a new
version only when it changed. A "Config backup" service on the router's device warns when the copies are late."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select

from netsync.models import BlockRouter, ConfigVersion, Service, State
from netsync.plugins.base import AlertEvent, BackgroundService, CheckResult
from netsync.plugins.builtin.configs import logic

log = logging.getLogger(__name__)

TICK = 30
CHECK, SERVICE = "config_backup", "Config backup"
SERVICE_EVERY = 300  # seconds between updates of the service
RETRY = timedelta(hours=1)
EXPORT_TIMEOUT_S = 90
STATUS_KEY = "netsync:configs:status"
LOCK_KEY = "netsync:configs:lock"


async def fetch(row: BlockRouter, transport=None) -> str:
    """The router's configuration, cleaned. Raises RouterError or ExportError, never with a secret in it."""
    from netsync.plugins.builtin.proxies.blocker import Router, RouterError
    from netsync.plugins.builtin.proxies.logic import as_dict
    from netsync.probing.secrets import decrypt

    secrets = decrypt(row.secrets_enc)
    async with Router(row.url, secrets.get("username", ""), secrets.get("password", ""), row.verify_tls, transport) as r:
        r.http.timeout = EXPORT_TIMEOUT_S
        data = as_dict(await r.call("POST", "/execute", {"script": "/export", "as-string": ""}))
    if not isinstance(data.get("ret"), str):
        raise RouterError("the router did not return its configuration (RouterOS 7.1 or newer is needed)")
    return logic.clean(data["ret"])


def pack(text: str) -> str:
    from netsync.probing.secrets import encrypt

    return encrypt({"config": text}) or ""


def unpack(row: ConfigVersion) -> str | None:
    from netsync.probing.secrets import decrypt

    return decrypt(row.content_enc).get("config")


async def newest(session, router_id: int) -> ConfigVersion | None:
    return await session.scalar(select(ConfigVersion).where(ConfigVersion.router_id == router_id)
                                .order_by(ConfigVersion.id.desc()).limit(1))


async def save(session, row: BlockRouter, text: str, now: datetime, keep: int) -> dict | None:
    """Store a copy. Returns the summary of the change, or None when nothing changed or it is the first copy."""
    last, sha = await newest(session, row.id), logic.digest(text)
    if last is not None and last.sha256 == sha:
        last.last_seen = now
        return None
    change = None
    if last is not None:
        old = unpack(last)
        change = logic.summary(await asyncio.to_thread(logic.compare, old, text)) if old is not None else None
    session.add(ConfigVersion(router_id=row.id, router=row.name, taken_at=now, last_seen=now, sha256=sha,
                              content_enc=pack(text), lines=text.count("\n"), version=(logic.version(text) or "")[:32],
                              change=change or {}))
    await session.flush()
    old_ids = list(await session.scalars(select(ConfigVersion.id).where(ConfigVersion.router_id == row.id)
                                         .order_by(ConfigVersion.id.desc()).offset(max(10, keep))))
    if old_ids:
        await session.execute(delete(ConfigVersion).where(ConfigVersion.id.in_(old_ids)))
    return change


async def load_status() -> dict[str, dict]:
    """Per router id: {"tried": ts, "ok": ts, "error": text}."""
    from netsync.alerting import redis

    return json.loads(await redis().get(STATUS_KEY) or "{}")


def due(st: dict, now: float, every: timedelta) -> bool:
    wait = min(RETRY, every) if st.get("error") else every
    return now - float(st.get("tried") or 0) >= wait.total_seconds()


def judge(st: dict, now: float, every: timedelta) -> CheckResult:
    """The state of the "Config backup" service: late after two missed copies."""
    ok = float(st.get("ok") or 0)
    age = (now - ok) / 3600 if ok else None
    late = age is None or age * 3600 > every.total_seconds() * 2 + 3600
    when = "Never saved" if age is None else f"Saved {age:.0f} h ago"
    error = f". Last try failed: {st['error']}" if st.get("error") else ""
    return CheckResult(CHECK, SERVICE, output=when + error, state=int(State.WARN if late else State.OK),
                       value=None if age is None else round(age, 1), unit=" h")


async def run_once(cfg: dict, only_due: bool = True) -> dict[str, dict]:
    """Save the routers that are due (or all). One router that fails does not stop the others."""
    from netsync.alerting import dispatch, redis
    from netsync.db import SessionLocal
    from netsync.general import public_url
    from netsync.plugins.builtin.proxies.blocker import RouterError
    from netsync.plugins.builtin.wan.service import find_device
    from netsync.poller.pipeline import store_results

    status, every = await load_status(), timedelta(hours=float(cfg.get("interval_h") or 24))
    async with SessionLocal() as s:
        rows = list(await s.scalars(select(BlockRouter).order_by(BlockRouter.id)))
    status = {k: v for k, v in status.items() if k in {str(r.id) for r in rows}}
    for row in rows:
        st = status.setdefault(str(row.id), {})
        change, now = None, datetime.now(UTC)
        if not only_due or due(st, now.timestamp(), every):
            st["tried"] = now.timestamp()
            try:
                text = await fetch(row)
                async with SessionLocal() as s:
                    change = await save(s, row, text, now, int(cfg.get("keep") or 100))
                    await s.commit()
                st.update(ok=now.timestamp(), error=None)
            except (RouterError, logic.ExportError) as e:
                st["error"] = str(e)[:200]
            except Exception:  # noqa: BLE001
                log.exception("%s: saving the configuration failed", row.name)
                st["error"] = "saving failed (see the NETsync logs)"
            await redis().set(STATUS_KEY, json.dumps(status))
        async with SessionLocal() as s:
            device = await find_device(s, row.url)
            if device is None:
                continue
            events = await store_results(s, device, [], [judge(st, now.timestamp(), every)], now)
            await s.commit()
            if change and cfg.get("alert_change", True):
                svc = await s.scalar(select(Service).where(Service.device_id == device.id, Service.name == SERVICE))
                if svc is not None:  # a notice, not a state: the service itself stays OK
                    events.append((svc.id, AlertEvent(device.id, device.hostname, SERVICE, State.OK, State.WARN,
                                                      logic.describe(change), now, f"{public_url()}/configs")))
        await dispatch(events)
    return status


async def run_locked(cfg: dict, only_due: bool = True) -> dict[str, dict] | None:
    """None when another run is busy."""
    from netsync.alerting import redis

    if not await redis().set(LOCK_KEY, "1", nx=True, ex=600):
        return None
    try:
        return await run_once(cfg, only_due)
    finally:
        await redis().delete(LOCK_KEY)


class ConfigsService(BackgroundService):
    name = "configs"

    async def run(self, stop: asyncio.Event) -> None:
        from netsync.plugins.builtin.configs import plugin
        from netsync.plugins.settings import cached_settings

        last = float("-inf")
        while not stop.is_set():
            try:
                enabled, cfg = await cached_settings(plugin)
                if enabled and time.monotonic() - last >= SERVICE_EVERY:
                    last = time.monotonic()
                    await run_locked(cfg)
            except Exception:
                log.exception("router configs scheduler failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=TICK)
            except TimeoutError:
                pass
