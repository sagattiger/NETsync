"""Reads the WAN links from the router's REST API and stores the reading: metrics and services on the router's device,
the history of failovers and outages, and the last reading (Redis) for the page. Read only: nothing on the router is
changed. The router's sign-in is the one saved for blocking attackers (plugin proxies)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select

from netsync.models import BlockRouter, Device, Service, WanSpan, real_device
from netsync.plugins.base import BackgroundService, CheckResult, MetricSample
from netsync.plugins.builtin.wan import logic

log = logging.getLogger(__name__)

TICK = 5
CHECK_LINK, CHECK_ACTIVE = "wan_link", "wan_active"
ACTIVE_NAME = "Internet link"
STATUS_KEY = "netsync:wan:status"
LOCK_KEY = "netsync:wan:lock"


class WanError(Exception):
    pass


async def pick_router(session, name: str | None) -> BlockRouter:
    rows = list(await session.scalars(select(BlockRouter).order_by(BlockRouter.id)))
    name = (name or "").strip().lower()
    hit = next((r for r in rows if r.name.lower() == name), None) if name else next(iter(rows), None)
    if hit is None:
        raise WanError(f"No router named “{name}”" if name else
                       "No MikroTik router yet: add one under Proxies → Blocking on MikroTik")
    return hit


async def read_router(row: BlockRouter, transport=None) -> dict[str, list[dict]]:
    from netsync.plugins.builtin.proxies.blocker import Router, RouterError
    from netsync.plugins.builtin.proxies.logic import as_dict, as_list
    from netsync.probing.secrets import decrypt

    secrets = decrypt(row.secrets_enc)
    paths = {
        "interfaces": ("/interface", {".proplist": "name,running,disabled,rx-byte,tx-byte"}),
        "addresses": ("/ip/address", {".proplist": "interface,address,disabled"}),
        "netwatch": ("/tool/netwatch", {".proplist": "host,status,disabled,rtt-avg,rtt-jitter,loss-percent"}),
    }
    try:
        async with Router(row.url, secrets.get("username", ""), secrets.get("password", ""), row.verify_tls, transport) as r:
            out = {k: [as_dict(x) for x in as_list(await r.call("GET", p, params=q))] for k, (p, q) in paths.items()}
            # only default and single-address routes: a router can hold a full BGP table
            words = ["dst-address=0.0.0.0/0", "dst-address=0.0.0.0/1", "#|"]
            for host in {n["host"] for n in out["netwatch"] if n.get("host")}:
                words += [f"dst-address={host}/32", "#|"]
            out["routes"] = [as_dict(x) for x in as_list(await r.call("POST", "/ip/route/print", {".query": words}))]
            return out
    except RouterError as e:
        raise WanError(f"{row.name}: {e}") from None


async def find_device(session, url: str) -> Device | None:
    """The router's own device in NETsync, by the address or name in its URL."""
    host = (urlsplit(url).hostname or "").lower()
    for d in await session.scalars(select(Device).where(real_device()).order_by(Device.id)):
        if host and host in {(d.hostname or "").lower(), d.ip or "", *(d.ip_addresses or [])}:
            return d
    return None


def samples(reading: dict) -> list[MetricSample]:
    out = []
    for x in reading["links"]:
        for name, key in (("wan_in", "in_bps"), ("wan_out", "out_bps"), ("wan_rtt", "rtt"), ("wan_loss", "loss")):
            if x[key] is not None:
                out.append(MetricSample(f"{name}.{x['interface']}", x[key]))
    return out


def results(reading: dict) -> list[CheckResult]:
    state, output = logic.internet(reading)
    out = [CheckResult(CHECK_ACTIVE, ACTIVE_NAME, output=output, state=state)]
    for x in reading["links"]:
        perf = {k: x[k] for k in ("in_bps", "out_bps", "rtt", "loss") if x[k] is not None}
        out.append(CheckResult(CHECK_LINK, f"WAN {x['name']}", output=x["output"], state=x["state"], perf=perf))
    return out


async def store(session, reading: dict, device: Device | None, now: datetime) -> list:
    """History, metrics and services. Returns the alert events."""
    from netsync.poller.pipeline import store_results

    names = {x["interface"]: x["name"] for x in reading["links"]}
    open_spans = list(await session.scalars(select(WanSpan).where(WanSpan.ended_at.is_(None))))
    for kind, iface, note in logic.span_changes(open_spans, logic.wanted_spans(reading), now):
        session.add(WanSpan(kind=kind, interface=iface[:64], name=names.get(iface, iface)[:64], note=note[:200],
                            started_at=now, seen_at=now))
    checks = results(reading)
    keep = {c.name for c in checks}
    for svc in await session.scalars(select(Service).where(Service.check.in_((CHECK_LINK, CHECK_ACTIVE)))):
        if device is None or svc.device_id != device.id or svc.name not in keep:
            await session.delete(svc)  # a link renamed or taken out of the settings
    await session.flush()
    return await store_results(session, device, samples(reading), checks, now) if device else []


async def last_status() -> dict:
    from netsync.alerting import redis

    try:
        return json.loads(await redis().get(STATUS_KEY) or "{}")
    except Exception:  # noqa: BLE001
        return {}


async def run_once(cfg: dict) -> dict:
    """One reading. Never raises; returns the status the page shows (with the last good reading when it fails)."""
    from netsync.alerting import dispatch, redis
    from netsync.db import SessionLocal

    prev = await last_status()
    now, ts = datetime.now(UTC), time.time()
    status: dict[str, Any] = {**prev, "at": now.isoformat(), "ok": False, "error": None}
    try:
        links = logic.parse_links(cfg.get("links"))
        if not links:
            raise WanError("not set up: add the links in the settings")
        async with SessionLocal() as s:
            row = await pick_router(s, cfg.get("router"))
            data = await read_router(row)
            reading = logic.build(links, data, prev.get("reading"), ts, cfg)
            device = await find_device(s, row.url)
            events = await store(s, reading, device, now)
            await s.commit()
        await dispatch(events)
        status.update(ok=True, reading=reading, router=row.name, device_id=device.id if device else None)
    except (WanError, ValueError) as e:
        status["error"] = str(e)
    except Exception:  # noqa: BLE001 - one bad reading must not stop the loop
        log.exception("WAN links read failed")
        status["error"] = "read failed (see the NETsync logs)"
    try:
        await redis().set(STATUS_KEY, json.dumps(status))
    except Exception:  # noqa: BLE001
        log.warning("wan: could not save the reading")
    return status


async def run_locked(cfg: dict) -> dict:
    """One reader at a time (worker and "Read now"), so no period is written twice."""
    from netsync.alerting import redis

    if not await redis().set(LOCK_KEY, "1", nx=True, ex=60):
        return await last_status()
    try:
        return await run_once(cfg)
    finally:
        await redis().delete(LOCK_KEY)


class WanService(BackgroundService):
    name = "wan"

    async def run(self, stop: asyncio.Event) -> None:
        from netsync.plugins.builtin.wan import plugin
        from netsync.plugins.settings import cached_settings

        due = 0.0
        while not stop.is_set():
            try:
                enabled, cfg = await cached_settings(plugin)
                if enabled and (cfg.get("links") or "").strip() and time.monotonic() >= due:
                    due = time.monotonic() + max(30, int(cfg.get("interval_s") or 30))
                    await run_locked(cfg)
            except Exception:
                log.exception("wan scheduler failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=TICK)
            except TimeoutError:
                pass
