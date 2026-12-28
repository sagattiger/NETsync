"""Outside alert: a signal sent every minute to a service outside the network (Healthchecks.io, Uptime Kuma push,
Better Stack...). When NETsync, its server or the internet goes down the signal stops, and that service warns you.

The signal is only sent while NETsync works: database and queue answer, and devices are being polled. Its URL is a
secret (whoever has it can fake the signal), so it is never logged nor put in an error."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import func, select

from netsync.alerting import redis
from netsync.config import get_settings
from netsync.db import SessionLocal
from netsync.models import Device, real_device
from netsync.plugins.base import BackgroundService

log = logging.getLogger(__name__)

EVERY = 60  # seconds
STALE_POLLS = 3  # poll intervals without any polled device before NETsync counts as stuck
STATUS_KEY = "netsync:heartbeat:last"


def stale(devices: int, last_polled: datetime | None, now: datetime, poll_interval: int) -> str | None:
    """Why polling counts as stuck, or None. Without devices there is nothing to poll."""
    if not devices:
        return None
    if last_polled is None:
        return "No device has been polled yet"
    minutes = (now - last_polled).total_seconds() / 60
    if minutes * 60 > poll_interval * STALE_POLLS:
        return f"No device has been polled for {round(minutes)} minutes"
    return None


async def problem() -> str | None:
    """What is wrong with NETsync itself, or None when it works."""
    async def check() -> str | None:
        await redis().ping()
        async with SessionLocal() as s:
            devices, last = (await s.execute(select(func.count(Device.id), func.max(Device.last_polled)).where(
                Device.disabled.is_(False), real_device()))).one()
        return stale(devices, last, datetime.now(UTC), get_settings().poll_interval)

    try:
        return await asyncio.wait_for(check(), timeout=20)
    except Exception as e:  # noqa: BLE001 - any failure here means NETsync can't do its job
        return f"Database or queue not answering ({type(e).__name__})"


async def send(url: str, transport: httpx.AsyncBaseTransport | None = None) -> str | None:
    """Send one signal; the reason it failed, or None. Never contains the URL."""
    try:
        async with httpx.AsyncClient(timeout=10, transport=transport) as c:
            r = await c.get(url)
    except Exception as e:  # noqa: BLE001
        return f"The outside service could not be reached ({type(e).__name__})"
    return None if r.is_success else f"The outside service answered HTTP {r.status_code}"


async def beat(url: str) -> dict[str, Any]:
    """Check NETsync, send the signal, and keep the result for the settings page."""
    error = await problem()
    if error is None:
        error = await send(url)
    now = time.time()
    try:
        last = json.loads(await redis().get(STATUS_KEY) or "{}")
        status = {"ts": now, "ok": error is None, "error": error, "last_ok": now if error is None else last.get("last_ok")}
        await redis().set(STATUS_KEY, json.dumps(status))
    except Exception:  # noqa: BLE001 - only the status shown in the settings
        status = {"ts": now, "ok": error is None, "error": error, "last_ok": None}
    return status


class HeartbeatService(BackgroundService):
    name = "heartbeat"

    async def run(self, stop: asyncio.Event) -> None:
        from netsync import general

        was_ok = True
        while not stop.is_set():
            started = time.monotonic()
            try:
                url = ((await general.get()).get("heartbeat_url") or "").strip()
                if url:
                    status = await beat(url)
                    if status["ok"] != was_ok:
                        log.log(logging.INFO if status["ok"] else logging.WARNING, "outside alert signal: %s",
                                status["error"] or "sent again")
                        was_ok = status["ok"]
            except Exception as e:  # noqa: BLE001
                log.warning("heartbeat loop: %s", type(e).__name__)
            try:
                await asyncio.wait_for(stop.wait(), timeout=max(5, EVERY - (time.monotonic() - started)))
            except TimeoutError:
                pass
