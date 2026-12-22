"""Reads every enabled proxy on its interval and stores the results the NETsync way.

Per proxy (its virtual device): px_* metrics, one ``proxy_site`` component per site, and these services:
  API             CRIT when the proxy can't be read
  Site <name>     WARN when some backends are down, CRIT when all are (only backends the proxy itself checks)
  Server errors   share of 5xx answers since the last read (threshold rules for 'proxy_errors')
  Certificates    days until the next certificate expires ('proxy_cert')
  Configuration   WARN when Traefik refuses a router or service
  Blocking        WARN when a router that blocks attackers can't be used (blocker.py)
  Attack detection  WARN / CRIT during a flood of requests (attack.py); not there without request numbers
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text

from netsync.models import Component, CrowdSecSource, Device, ProxySource, Service, State
from netsync.plugins.base import BackgroundService, CheckResult, MetricSample
from netsync.plugins.builtin.proxies import attack, blocker, client, logic, mitigation

log = logging.getLogger(__name__)

TICK = 10
NAME_TTL_S = 12 * 3600
_names: dict[str, tuple[str | None, float]] = {}  # address -> (reverse-DNS name, when it was looked up)
SITE_KIND = "proxy_site"
SITE_STATES = {"up": State.OK, "part": State.WARN, "down": State.CRIT}
ATTACK = ("proxy_attack", "Attack detection")
ATTACK_READ_S = 30  # how often a proxy is read during an attack...
ATTACK_MAX_MS = 3000  # ...unless reading it is heavy work for it
BASE_TTL_S = 3600
# Requests per visitor address at the last read, to see who sends a flood. Only in memory: never stored.
_visitors: dict[int, tuple[float, dict[str, float]]] = {}
_bases: dict[int, tuple[dict, float]] = {}  # device id -> (what is normal, when it was looked up)
LABELS = {"zoraxy": "Zoraxy", "traefik": "Traefik"}


def evaluate(kind: str, state: dict | None, res: dict, now: float, watch: dict | None = None) -> dict[str, Any]:
    """Pure: one read -> new source state, metrics and checks. On failure the last good numbers stay.

    watch: what attack detection needs, {"cfg", "base", "ips", "bans", "blocked"}; None when it is turned off."""
    state = dict(state or {})
    snap = None
    if res.get("ok"):
        try:
            snap = logic.traefik(res["raw"], datetime.fromtimestamp(now, UTC)) if kind == "traefik" else logic.zoraxy(res["raw"])
        except logic.BadAnswer as e:
            res = {**res, "ok": False, "message": str(e)}
    if snap is None:
        msg = res.get("message") or "connection failed"
        checks = [CheckResult("proxy_api", "API", state=State.CRIT, output=msg)]
        if watch and (hit := attack.unreachable(state.get("attack"), msg, now)):
            state["attack"] = hit["state"]
            checks.append(CheckResult(*ATTACK, state=hit["level"], output=hit["output"]))
        return {"ok": False, "state": state, "metrics": {}, "sites": None, "site_metrics": {}, "message": msg,
                "checks": checks}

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

    if watch and "requests" in snap["counters"]:
        busiest = max(view, key=lambda v: v["px_requests"] or 0, default=None)
        failed = metrics.get("px_error_pct")
        if failed is None and grown.get("requests"):  # an older Zoraxy counts failures only
            failed = min(100.0, grown.get("failed", 0) / grown["requests"] * 100)
        hit = attack.judge(state.get("attack"), {
            "rps": metrics.get("px_requests"), "err_pct": failed, "enough": grown.get("requests", 0) >= logic.MIN_REQUESTS,
            "latency": metrics.get("px_latency_ms"), "open": snap["open"], "down": down_sites, "ips": watch["ips"],
            "site": busiest["name"] if busiest and (busiest["px_requests"] or 0) >= (metrics.get("px_requests") or 0) / 2 > 0
            else None}, watch["base"], watch["cfg"], now, watch["bans"], watch.get("blocked", 0))
        state["attack"] = hit["state"]
        if watch["ips"] is not None:
            metrics["px_visitors"] = len(watch["ips"])
        checks.append(CheckResult(*ATTACK, state=hit["level"], output=hit["output"], value=metrics.get("px_requests"), unit="/s"))
    else:
        state.pop("attack", None)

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


async def record(session, src: ProxySource, device: Device, res: dict, now: datetime, watch: dict | None = None) -> list:
    """Store one read: metrics, site components, services, source state. Returns alert events."""
    from netsync.poller.pipeline import store_results

    ev = evaluate(src.kind, src.state, res, now.timestamp(), watch)
    if ev["ok"] and src.kind == "zoraxy" and (ready := await blocker.status(session, now)):
        ev["checks"].append(CheckResult("proxy_block", "Blocking", state=ready[0], output=ready[1]))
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
            if svc.name not in names and svc.check in ("proxy_site", "proxy_cert", "proxy_attack", "proxy_block"):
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


_BASE_QUERY = text(
    "SELECT name, percentile_cont(0.95) WITHIN GROUP (ORDER BY value), extract(epoch FROM max(time) - min(time)) / 3600 "
    "FROM metrics WHERE device_id = :dev AND component_id = 0 AND time >= :since "
    "AND name IN ('px_requests', 'px_visitors', 'px_latency_ms', 'px_open') GROUP BY name")
_BANS_QUERY = text("SELECT sum(value) FROM metrics WHERE device_id = ANY(:devs) AND component_id = 0 AND name = 'cs_new' "
                   "AND time >= :since")


async def watch_for(session, src: ProxySource, res: dict, cfg: dict, now: datetime) -> dict | None:
    """What attack detection compares this read with: the proxy's normal week, its visitors and CrowdSec's new bans."""
    if not cfg.get("attack_detection", True):
        return None
    hit = _bases.get(src.device_id)
    if hit is None or time.monotonic() - hit[1] > BASE_TTL_S:
        rows = (await session.execute(_BASE_QUERY, {"dev": src.device_id, "since": now - timedelta(days=7)})).all()
        p95 = {name: (float(v), float(h)) for name, v, h in rows}
        base = {"hours": p95.get("px_requests", (0, 0))[1],
                **{k: p95[m][0] if m in p95 else None for k, m in (
                    ("rps", "px_requests"), ("visitors", "px_visitors"), ("latency", "px_latency_ms"), ("open", "px_open"))}}
        hit = _bases[src.device_id] = (base, time.monotonic())
    ips = None
    summary = logic.as_dict(logic.as_dict(res.get("raw")).get("summary")) if res.get("ok") else {}
    if "RequestClientIp" in summary:
        counts = {str(k): logic.num(v) for k, v in logic.as_dict(summary["RequestClientIp"]).items() if k}
        before = _visitors.get(src.id)
        if before and now.timestamp() - before[0] <= 900:  # "Read now" runs in another process, with its own memory
            ips = attack.ip_rates(before[1], counts, now.timestamp() - before[0])
        _visitors[src.id] = (now.timestamp(), counts)
    devices = list(await session.scalars(select(CrowdSecSource.device_id).where(CrowdSecSource.enabled.is_(True))))
    bans = await session.scalar(_BANS_QUERY, {"devs": devices, "since": now - timedelta(minutes=15)}) if devices else 0
    return {"cfg": cfg, "base": hit[0], "ips": ips, "bans": int(bans or 0),
            "blocked": await blocker.count_active(session, now)}


def is_due(src: ProxySource, every_s: int, now: datetime) -> bool:
    if src.last_run is None:
        return True
    if ((src.state or {}).get("attack") or {}).get("episode") and (src.last_ms or 0) < ATTACK_MAX_MS:
        every_s = min(every_s, ATTACK_READ_S)
    return now - src.last_run >= timedelta(seconds=every_s)


def told(events: list, result: dict | None) -> list:
    """Add to the alert of a new attack what was blocked, or why nothing could be."""
    if not result:
        return events
    parts = []
    if n := len(result["blocked"]):
        parts.append(f"{n} address{'' if n == 1 else 'es'} blocked automatically")
    if result["errors"]:
        parts.append("Blocking failed on " + "; ".join(result["errors"]))
    if not parts:
        return events
    return [(i, dataclasses.replace(e, output=f"{e.output}. {'. '.join(parts)}"))
            if e.service == ATTACK[1] and e.new_state != State.OK else (i, e) for i, e in events]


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
        now = datetime.now(UTC)
        watch = await watch_for(s, src, res, cfg, now)
        before = ((src.state or {}).get("attack") or {}).get("episode")
        events = await record(s, src, device, res, now, watch)
        message = src.last_error or ""
        episode = ((src.state or {}).get("attack") or {}).get("episode") or {}
        await s.commit()
    try:
        if episode and not before:
            await mitigation.attack_started(source_id, episode["since"])
    except Exception:  # numbers for the widget only
        log.exception("counting the attack failed")
    if watch and watch["ips"] and episode.get("hot_at") == now.timestamp():  # the flood is on in this very read
        try:
            result = await blocker.block_attackers(source_id, watch["ips"], cfg)
            events = told(events, result)
            if result and result["blocked"]:
                await mitigation.attack_mitigated(source_id)
        except Exception:  # the alert must go out
            log.exception("blocking attackers failed")
    await dispatch(events)
    if res["ok"] and kind == "zoraxy":
        try:
            await mitigation.look_up(url, session=key, verify=kw["verify"], timeout_s=float(cfg.get("timeout_s") or 10))
        except Exception:
            log.exception("looking up blocked addresses failed")
    return {"ok": not message, "message": message, "ms": res["ms"]}


class ProxyService(BackgroundService):
    name = "proxies"

    async def run(self, stop: asyncio.Event) -> None:
        from netsync.db import SessionLocal
        from netsync.plugins.builtin.proxies import plugin
        from netsync.plugins.settings import cached_settings

        try:
            async with SessionLocal() as s:
                if await mitigation.seed(s):
                    log.info("DDoS protection totals seeded from the blocks and attacks NETsync still has")
        except Exception:
            log.exception("seeding the DDoS protection totals failed")
        while not stop.is_set():
            try:
                enabled, cfg = await cached_settings(plugin)
                if enabled:
                    every = int(cfg.get("interval_s") or 120)
                    now = datetime.now(UTC)
                    async with SessionLocal() as s:
                        due = [src.id for src in await s.scalars(select(ProxySource).where(ProxySource.enabled.is_(True)))
                               if is_due(src, every, now)]
                    await blocker.check_routers()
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
