"""Reads every enabled proxy on its interval and stores the results the NETsync way.

Per proxy (its virtual device): px_* metrics, one ``proxy_site`` component per site, and these services:
  API             CRIT when the proxy can't be read
  Site <name>     WARN when some backends are down, CRIT when all are (only backends the proxy itself checks)
  Server errors   share of 5xx answers since the last read (threshold rules for 'proxy_errors')
  Certificates    days until the next certificate expires ('proxy_cert')
  Configuration   WARN when Traefik refuses a router or service
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from netsync.models import Component, Device, ProxySource, Service, State
from netsync.plugins.base import BackgroundService, CheckResult, MetricSample
from netsync.plugins.builtin.proxies import client, logic

log = logging.getLogger(__name__)

TICK = 10
NAME_TTL_S = 12 * 3600
_names: dict[str, tuple[str | None, float]] = {}  # address -> (reverse-DNS name, when it was looked up)
SITE_KIND = "proxy_site"
SITE_STATES = {"up": State.OK, "part": State.WARN, "down": State.CRIT}
LABELS = {"zoraxy": "Zoraxy", "traefik": "Traefik"}


def evaluate(kind: str, state: dict | None, res: dict, now: float) -> dict[str, Any]:
    """Pure: one read -> new source state, metrics and checks. On failure the last good numbers stay."""
    state = dict(state or {})
    snap = None
    if res.get("ok"):
        try:
            snap = logic.traefik(res["raw"], datetime.fromtimestamp(now, UTC)) if kind == "traefik" else logic.zoraxy(res["raw"])
        except logic.BadAnswer as e:
            res = {**res, "ok": False, "message": str(e)}
    if snap is None:
        msg = res.get("message") or "connection failed"
        return {"ok": False, "state": state, "metrics": {}, "sites": None, "site_metrics": {}, "message": msg,
                "checks": [CheckResult("proxy_api", "API", state=State.CRIT, output=msg)]}

    prev = state.get("prev") or {}
    dt = now - prev.get("ts", 0)
    fresh = 0 < dt < 3 * 3600  # after a long gap an average over all of it would mislead
    grown = logic.growth(prev.get("counters"), snap["counters"]) if fresh else {}
    metrics = logic.rates(grown, dt) if grown else {}
    if snap["open"] is not None:
        metrics["px_open"] = snap["open"]

    checks = [CheckResult("proxy_api", "API", state=State.OK,
                          output=f"{len(snap['sites'])} sites" + (f", version {snap['version']}" if snap["version"] else ""))]
    view, site_metrics, counters = [], {}, {}
    down_sites = down_backends = 0
    for s in snap["sites"]:
        counters[s["key"]] = s["counters"]
        g = logic.growth((prev.get("sites") or {}).get(s["key"]), s["counters"]) if fresh else {}
        m = logic.rates(g, dt) if g else {}
        st = logic.site_state(s)
        if st:
            checks.append(CheckResult("proxy_site", f"Site {s['name']}"[:255], state=SITE_STATES[st[0]], output=st[1],
                                      kind=SITE_KIND, index=s["key"][:128]))
            down_sites += st[0] == "down"
            down_backends += sum(b["up"] is False for b in s["backends"])
            m["px_up"] = {"up": 100.0, "part": 50.0, "down": 0.0}[st[0]]
        site_metrics[s["key"]] = m
        view.append({"key": s["key"], "name": s["name"], "hosts": s["hosts"], "enabled": s["enabled"],
                     "backends": s["backends"], "state": st[0] if st else None,
                     **{k: m.get(k) for k in ("px_requests", "px_server_err", "px_error_pct", "px_latency_ms")}})
    metrics |= {"px_sites": len(snap["sites"]), "px_sites_down": down_sites, "px_backends_down": down_backends}

    if "s5" in grown:
        enough = grown.get("requests", 0) >= logic.MIN_REQUESTS
        checks.append(CheckResult(
            "proxy_errors", "Server errors", value=round(metrics["px_error_pct"], 2) if enough else None, unit="%",
            output=f"{metrics['px_error_pct']:.1f}% of {grown.get('requests', 0):.0f} requests answered with a 5xx error"
                   + ("" if enough else " (too few requests to judge)")))
    cert = logic.next_expiry(snap["certs"])
    if cert:
        metrics["px_cert_days"] = cert["days"]
        when = f"expires in {cert['days']} days" if cert["days"] >= 0 else f"expired {-cert['days']} days ago"
        checks.append(CheckResult("proxy_cert", "Certificates", value=float(cert["days"]), unit=" days",
                                  output=f"{cert['name']} {when} ({len(snap['certs'])} certificates)"))
    if kind == "traefik":
        errs = snap["config_errors"]
        checks.append(CheckResult("proxy_config", "Configuration", state=State.WARN if errs else State.OK,
                                  output=f"{len(errs)} with errors: " + " | ".join(errs[:3])[:400] if errs else "no errors"))
    state.update({
        "prev": {"ts": now, "counters": snap["counters"], "sites": counters},
        "view": {"version": snap["version"], "sites": view, "notes": snap["notes"], "ok_at": now,
                 "origins": snap.get("origins"),
                 "certs": sorted(snap["certs"], key=lambda c: c["days"])[:50],
                 "config_errors": snap["config_errors"][:20],
                 "now": {k: round(v, 4) for k, v in metrics.items()}},
    })
    return {"ok": True, "state": state, "metrics": metrics, "sites": {s["key"]: s["name"] for s in view},
            "site_metrics": site_metrics, "message": "", "checks": checks}


async def record(session, src: ProxySource, device: Device, res: dict, now: datetime) -> list:
    """Store one read: metrics, site components, services, source state. Returns alert events."""
    from netsync.poller.pipeline import store_results

    ev = evaluate(src.kind, src.state, res, now.timestamp())
    comps = list(await session.scalars(select(Component).where(Component.device_id == device.id)))
    metrics = [MetricSample(k, float(v)) for k, v in ev["metrics"].items()]
    if res.get("ms") is not None:
        metrics.append(MetricSample("response_ms", float(res["ms"])))
    if ev["sites"] is not None:
        by_key = {c.index: c for c in comps if c.kind == SITE_KIND}
        for key, name in ev["sites"].items():
            c = by_key.get(key[:128])
            if c is None:
                c = Component(device_id=device.id, kind=SITE_KIND, index=key[:128], name=name[:255], module="proxies",
                              attrs={}, values={})
                session.add(c)
                by_key[key[:128]] = c
                comps.append(c)
            c.name, c.deleted, c.last_seen = name[:255], False, now
            c.values = dict(ev["site_metrics"][key])
            metrics += [MetricSample(k, float(v), SITE_KIND, c.index) for k, v in c.values.items()]
        current = {k[:128] for k in ev["sites"]}
        for key, c in by_key.items():
            if key not in current:
                c.deleted = True
        # a site that was removed, renamed, turned off or is no longer checked must not stay a problem
        names = {c.name for c in ev["checks"]}
        for svc in await session.scalars(select(Service).where(Service.device_id == device.id)):
            if svc.name not in names and svc.check in ("proxy_site", "proxy_cert"):
                await session.delete(svc)
        await session.flush()
    events = await store_results(session, device, metrics, ev["checks"], now, components=comps)
    src.state, src.last_run, src.last_ms = ev["state"], now, res.get("ms")
    if ev["ok"]:
        src.last_ok, src.last_error = now, None
    else:
        src.last_error = ev["message"][:200]
    device.status = State.OK if ev["ok"] else State.CRIT
    device.status_reason = src.last_error
    device.last_polled = now
    return events


async def reverse_names(ips: list[str]) -> dict[str, str | None]:
    """Reverse-DNS name of each address, kept 12 hours."""
    from netsync.plugins.builtin.ipbook.service import reverse_names as lookup

    now = time.monotonic()
    want = [ip for ip in ips if ip not in _names or now - _names[ip][1] > NAME_TTL_S]
    if want:
        found = await lookup([ip.strip("[]") for ip in want])  # Zoraxy may write [v6]
        for ip in want:
            _names[ip] = (found.get(ip.strip("[]")), now)
    if len(_names) > 5000:
        for ip in [k for k, (_, t) in _names.items() if now - t > NAME_TTL_S] or list(_names)[:1000]:
            _names.pop(ip, None)
    return {ip: _names[ip][0] for ip in ips if ip in _names}


async def poll_source(source_id: int, cfg: dict) -> dict | None:
    """Read one proxy now (no DB connection held during the requests) and store the result."""
    from netsync.alerting import dispatch
    from netsync.db import SessionLocal
    from netsync.probing.secrets import decrypt

    async with SessionLocal() as s:
        src = await s.get(ProxySource, source_id)
        if not src:
            return None
        kind, url, secrets = src.kind, src.url, decrypt(src.secrets_enc)
        kw = {"metrics_url": src.metrics_url, "verify": src.verify_tls}
        # a changed address or password signs in again (the API and the worker are separate processes)
        key = f"source-{source_id}-{hash((src.url, src.secrets_enc))}"
    res = await client.read(kind, url, secrets, session=key, timeout_s=float(cfg.get("timeout_s") or 10), **kw)
    if res["ok"] and kind == "zoraxy":
        res["raw"]["names"] = await reverse_names(logic.top_ips(res["raw"].get("summary")))
    async with SessionLocal() as s:
        src = await s.get(ProxySource, source_id)
        device = await s.get(Device, src.device_id) if src else None
        if not src or not device:
            return None
        events = await record(s, src, device, res, datetime.now(UTC))
        message = src.last_error or ""
        await s.commit()
    await dispatch(events)
    return {"ok": not message, "message": message, "ms": res["ms"]}


class ProxyService(BackgroundService):
    name = "proxies"

    async def run(self, stop: asyncio.Event) -> None:
        from netsync.db import SessionLocal
        from netsync.plugins.builtin.proxies import plugin
        from netsync.plugins.settings import cached_settings

        while not stop.is_set():
            try:
                enabled, cfg = await cached_settings(plugin)
                if enabled:
                    every = timedelta(seconds=int(cfg.get("interval_s") or 120))
                    now = datetime.now(UTC)
                    async with SessionLocal() as s:
                        due = [src.id for src in await s.scalars(select(ProxySource).where(ProxySource.enabled.is_(True)))
                               if src.last_run is None or now - src.last_run >= every]
                    for sid in due:
                        try:
                            await poll_source(sid, cfg)
                        except Exception:
                            log.exception("proxy source %s failed", sid)
            except Exception:
                log.exception("proxies scheduler failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=TICK)
            except TimeoutError:
                pass
