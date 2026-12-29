"""Runs the scans and reads the router, keeps the findings and raises the alerts.

* Scans: the nmap container plugin does the scanning (POST /scan, then polled); the results are judged here.
* Traffic: the open connections of a MikroTik router, read through its REST API. Nothing on the router is changed.
* Findings live in sec_findings. One service per machine on the virtual device "security.netsync" turns them into normal
  problems: Problems page, notification rules, acknowledge, downtime.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import delete, select

from netsync.models import Device, RemotePlugin, SecFinding, SecHost, Service, State
from netsync.plugins.base import BackgroundService, CheckResult
from netsync.plugins.builtin.security import rules, targets, traffic

log = logging.getLogger(__name__)

HOSTNAME = "security.netsync"
CHECK_HOST, CHECK_SCAN, CHECK_TRAFFIC = "security_host", "security_scan", "security_traffic"
SCAN_SERVICE, TRAFFIC_SERVICE = "Port scan", "Traffic watch"
SCAN_KEY = "netsync:security:scan"
REQUEST_KEY = "netsync:security:request"
TRAFFIC_KEY = "netsync:security:traffic"
TICK = 10
QUIET = timedelta(minutes=30)  # a traffic finding closes after this long without the sign
SERVICE_STAYS = timedelta(days=1)  # so the recovery is seen before the service goes away
MAX_CONNECTIONS = 20_000
LISTS = {"drop": "https://www.spamhaus.org/drop/drop_v4.json",
         "botnet": "https://feodotracker.abuse.ch/downloads/ipblocklist.txt",
         "tor": "https://onionoo.torproject.org/details?running=true&fields=or_addresses"}


class SecurityError(Exception):
    pass


async def read_json(key: str) -> dict:
    from netsync.alerting import redis

    return json.loads(await redis().get(key) or "{}")


async def write_json(key: str, value: dict) -> None:
    from netsync.alerting import redis

    await redis().set(key, json.dumps(value))


# ------------------------------------------------------------------------------------------------ findings


def finding_key(host_key: str, source: str, f: rules.Found) -> str:
    return f"{host_key}|{source}|{f.rule}|{f.key}"[:400]


async def save_findings(session, machine: targets.Machine, source: str, found: list[rules.Found], now: datetime,
                        close_after: timedelta = timedelta(0)) -> None:
    """Adds, refreshes, reopens and closes the findings of one machine and source."""
    rows = {r.key: r for r in await session.scalars(select(SecFinding).where(
        SecFinding.host_key == machine.key, SecFinding.source == source))}
    seen = set()
    for f in found:
        key = finding_key(machine.key, source, f)
        seen.add(key)
        r = rows.get(key)
        if r is None:
            r = SecFinding(host_key=machine.key, source=source, rule=f.rule, key=key, severity=f.severity, first_seen=now,
                           times=1)
            session.add(r)
        elif r.closed_at is not None:
            r.closed_at, r.first_seen, r.times = None, now, (r.times or 1) + 1
        if f.severity > r.severity:  # accepted as something smaller: look again
            r.accepted_at = r.accepted_by = r.note = None
        r.severity, r.title, r.detail = f.severity, f.title[:300], f.detail
        r.label, r.device_id, r.last_seen = machine.label[:255], machine.device_id, now
    for key, r in rows.items():
        if key not in seen and r.closed_at is None and now - r.last_seen >= close_after:
            r.closed_at = now


def host_checks(findings, now: datetime) -> list[CheckResult]:
    """One service per machine: the worst open finding nobody accepted. Notices stay on the page."""
    by_host: dict[str, list] = {}
    for f in findings:
        if f.severity >= rules.WARN and (f.closed_at is None or now - f.closed_at < SERVICE_STAYS):
            by_host.setdefault(f.label, []).append(f)
    out = []
    for label, rows in sorted(by_host.items()):
        bad = sorted((r for r in rows if r.closed_at is None and r.accepted_at is None), key=lambda r: (-r.severity, r.title))
        text = "; ".join(r.title for r in bad[:3]) + (f"; and {len(bad) - 3} more" if len(bad) > 3 else "")
        state = State.OK if not bad else State.CRIT if bad[0].severity >= rules.CRIT else State.WARN
        out.append(CheckResult(CHECK_HOST, label, output=text or "Nothing open", state=state))
    return out


def scan_check(st: dict, cfg: dict, now: float) -> CheckResult | None:
    if not cfg.get("scan") or not (st.get("ended") or st.get("error")):
        return None
    if st.get("error"):
        return CheckResult(CHECK_SCAN, SCAN_SERVICE, output=f"Last scan failed: {st['error']}", state=State.WARN)
    age_h = (now - st["ended"]) / 3600
    late = age_h > float(cfg.get("scan_days") or 1) * 24 + 26
    return CheckResult(CHECK_SCAN, SCAN_SERVICE, output=f"Scanned {st.get('total', 0)} addresses {age_h:.0f} h ago",
                       state=State.WARN if late else State.OK)


async def publish(cfg: dict, now: datetime | None = None) -> None:
    """Findings -> services -> alerts."""
    from netsync.alerting import dispatch
    from netsync.db import SessionLocal
    from netsync.poller.pipeline import store_results

    now = now or datetime.now(UTC)
    scan, reading = await read_json(SCAN_KEY), await read_json(TRAFFIC_KEY)
    async with SessionLocal() as s:
        dev = await s.scalar(select(Device).where(Device.device_type == "security"))
        if dev is None:
            dev = Device(hostname=HOSTNAME, device_type="security", sys_name="Security", vendor="NETsync", os="security",
                         status=State.UNKNOWN, snmp_community=None)
            s.add(dev)
            await s.flush()
        checks: list[CheckResult] = []
        if cfg.get("alerts", True):
            checks = host_checks(await s.scalars(select(SecFinding)), now)
            if c := scan_check(scan, cfg, now.timestamp()):
                checks.append(c)
            if cfg.get("traffic") and reading.get("failed", 0) >= 5:
                checks.append(CheckResult(CHECK_TRAFFIC, TRAFFIC_SERVICE, output=reading.get("error") or "", state=State.WARN))
            elif cfg.get("traffic") and reading.get("ok"):
                checks.append(CheckResult(CHECK_TRAFFIC, TRAFFIC_SERVICE, output="Reading the router", state=State.OK))
        keep = {c.name for c in checks}
        for svc in await s.scalars(select(Service).where(Service.device_id == dev.id)):
            # a failed reading that is not yet a problem keeps the service it had
            if svc.name not in keep and not (svc.name == TRAFFIC_SERVICE and cfg.get("alerts", True) and cfg.get("traffic")):
                await s.delete(svc)
        await s.flush()
        events = await store_results(s, dev, [], checks, now, [])
        dev.status, dev.last_polled = State.OK, now
        await s.commit()
    await dispatch(events)


# --------------------------------------------------------------------------------------------------- scan


async def scanner_plugin(session) -> RemotePlugin | None:
    rows = await session.scalars(select(RemotePlugin).where(RemotePlugin.enabled.is_(True)).order_by(RemotePlugin.id))
    return next((p for p in rows if "scan" in (p.granted or [])), None)


async def ask_scanner(method: str, path: str, **kw) -> dict:
    from netsync.db import SessionLocal
    from netsync.tools import remote

    async with SessionLocal() as s:
        p = await scanner_plugin(s)
    if p is None:
        raise SecurityError("the Nmap scanner is not installed (Plugin store)")
    try:
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.request(method, p.url + path, headers={"Authorization": f"Bearer {remote.secret_of(p)}"}, **kw)
    except httpx.HTTPError as e:
        raise SecurityError("the Nmap scanner does not answer") from e
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = None
        raise SecurityError(f"the scanner said: {str(detail or r.status_code)[:150]}")
    return r.json()


def scan_due(st: dict, cfg: dict, local: datetime) -> bool:
    """In the chosen hour, when the last nightly scan is old enough."""
    if not cfg.get("scan") or st.get("job") or local.hour != int(cfg.get("scan_hour") or 0):
        return False
    return local.timestamp() - float(st.get("nightly") or 0) >= float(cfg.get("scan_days") or 1) * 86400 - 6 * 3600


async def start_scan(cfg: dict, only: list[str] | None = None) -> None:
    """``only``: these addresses (asked on the page); None = everything."""
    from netsync.db import SessionLocal

    st, now = await read_json(SCAN_KEY), time.time()
    if only is None:
        st["nightly"] = now
    try:
        async with SessionLocal() as s:
            directory, live, device_ips, books = await targets.load(s)
        todo = targets.to_scan(directory, live, device_ips, books, targets.networks(cfg.get("exclude")))
        if only is not None:
            todo = {ip: m for ip, m in todo.items() if ip in only}
        if not todo:
            raise SecurityError("nothing to scan: no live address inside the IP Book networks")
        job = await ask_scanner("POST", "/scan", json={"targets": list(todo), "ports": cfg.get("ports") or "common",
                                                      "rate": int(cfg.get("rate") or 150)})
        st.update(job=job["id"], started=now, total=job["total"], done=0, error=None, full=only is None)
    except (SecurityError, ValueError) as e:
        st.update(job=None, error=str(e))
    await write_json(SCAN_KEY, st)


def merge_ports(old: list[dict], new: list[dict], first_time: bool, now: datetime) -> list[dict]:
    """Every open port with the day it was first seen; ``new`` marks one that was not there in the scan before."""
    before = {(p["ip"], p["port"]): p for p in old}
    out = []
    for p in new:
        was = before.get((p["ip"], p["port"]))
        out.append({**p, "since": was["since"] if was else now.isoformat(), "new": False if first_time else was is None})
    return sorted(out, key=lambda p: (p["port"], p["ip"]))


async def port_forwards(cfg: dict) -> set[tuple[str, int]] | None:
    """None when the router can't be read: then what the last scan knew stays."""
    try:
        data = await read_router(cfg, connections=False)
    except SecurityError as e:
        log.warning("security: port forwards not read: %s", e)
        return None
    return rules.forwards(data["nat"])


async def finish_scan(cfg: dict, results: dict[str, dict], now: datetime) -> dict:
    """Judge and store the results. Returns {"failed": n}."""
    from netsync.db import SessionLocal

    fwd = await port_forwards(cfg)
    customers = targets.networks(cfg.get("customers"))
    async with SessionLocal() as s:
        directory, *_ = await targets.load(s)
        by_machine: dict[str, tuple[targets.Machine, dict[str, dict]]] = {}
        for ip, r in results.items():
            m = directory.find(ip)
            by_machine.setdefault(m.key, (m, {}))[1][ip] = r
        hosts = {h.key: h for h in await s.scalars(select(SecHost))}
        failed = 0
        for key, (m, res) in by_machine.items():
            h = hosts.get(key)
            old = (h.ports or []) if h else []
            good = {ip for ip, r in res.items() if "error" not in r}
            partial = len(good) < len(res) or any(res[ip].get("timed_out") for ip in good)
            failed += len(res) - len(good)
            if h is None:
                h = SecHost(key=key)
                s.add(h)
            known = {(p["ip"], p["port"]) for p in old if p.get("exposed")}
            fresh = [{**_short(p), "ip": ip, "exposed": (ip, p["port"]) in (known if fwd is None else fwd)}
                     for ip in good for p in res[ip]["ports"]]
            kept = [p for p in old if p["ip"] not in good and (p["ip"] in res or p["ip"] in (h.ips or []))]
            h.label, h.device_id, h.vmid = m.label[:255], m.device_id, m.vmid
            ips = {*res, *(h.ips or [])}
            h.ips = sorted(ips)
            h.customer = bool(ips) and all(targets.inside(ip, customers) for ip in ips)  # not a router with one leg there
            h.ports = merge_ports(old, fresh, h.scanned_at is None, now) + kept
            h.error = next((str(r["error"])[:300] for r in res.values() if "error" in r),
                           "Took too long: part of the ports is missing" if partial else None)
            if good:
                h.scanned_at = now
                found = rules.judge_host([{**p, "ip": ip, "exposed": (ip, p["port"]) in (known if fwd is None else fwd)}
                                          for ip in good for p in res[ip]["ports"]])
                # an incomplete look at the machine proves nothing is gone
                await save_findings(s, m, "scan", found, now, timedelta(days=14) if partial or kept else timedelta(0))
        await s.commit()
    return {"failed": failed}


def _short(p: dict) -> dict:
    """What is kept of a port: no script output, only the page title."""
    return {"port": p["port"], "service": p.get("service", ""), "product": p.get("product", ""),
            "version": p.get("version", ""), "tls": bool(p.get("tls")), "probed": bool(p.get("probed")),
            "title": (p.get("scripts") or {}).get("http-title", "").split("  ")[0][:120]}


async def drop_gone(seen: set[str], now: datetime) -> None:
    """After a full scan: machines not seen for 14 days leave the list, and their findings close."""
    from netsync.db import SessionLocal

    async with SessionLocal() as s:
        for h in list(await s.scalars(select(SecHost))):
            if not seen & set(h.ips or []) and (h.scanned_at is None or now - h.scanned_at > timedelta(days=14)):
                for f in await s.scalars(select(SecFinding).where(SecFinding.host_key == h.key, SecFinding.source == "scan",
                                                                  SecFinding.closed_at.is_(None))):
                    f.closed_at = now
                await s.delete(h)
        await s.commit()


async def follow_scan(cfg: dict) -> bool:
    """Checks the running scan. True when it just ended."""
    st = await read_json(SCAN_KEY)
    if not st.get("job"):
        return False
    try:
        job = await ask_scanner("GET", f"/scan/{st['job']}")
    except SecurityError as e:
        st["missed"] = st.get("missed", 0) + 1
        if st["missed"] >= 30 or "no such scan" in str(e):
            st.update(job=None, missed=0, error=str(e))
        await write_json(SCAN_KEY, st)
        return st["job"] is None
    st.update(done=job["done"], total=job["total"], missed=0)
    if job["status"] == "running":
        await write_json(SCAN_KEY, st)
        return False
    now = datetime.now(UTC)
    st["job"] = None
    if job["status"] == "done":
        out = await finish_scan(cfg, job["results"], now)
        if st.get("full"):
            await drop_gone(set(job["results"]), now)
        all_failed = out["failed"] and out["failed"] == job["total"]
        st.update(failed=out["failed"], error="no address could be scanned" if all_failed else None)
        if not all_failed:
            st["ended"] = now.timestamp()
    else:
        st["error"] = "stopped before the end"
    await write_json(SCAN_KEY, st)
    return True


# ------------------------------------------------------------------------------------------------ traffic


async def read_router(cfg: dict, connections: bool = True, transport=None) -> dict:
    """{"router", "own": addresses of the router, "nat", "connections"}."""
    from netsync.db import SessionLocal
    from netsync.plugins.builtin.proxies.blocker import Router, RouterError
    from netsync.plugins.builtin.proxies.logic import as_dict, as_list
    from netsync.plugins.builtin.wan.service import WanError, pick_router
    from netsync.probing.secrets import decrypt

    try:
        async with SessionLocal() as s:
            row = await pick_router(s, cfg.get("router"))
    except WanError as e:
        raise SecurityError(str(e)) from None
    secrets = decrypt(row.secrets_enc)
    try:
        async with Router(row.url, secrets.get("username", ""), secrets.get("password", ""), row.verify_tls, transport) as r:
            out: dict = {"router": row.name}
            addresses = as_list(await r.call("GET", "/ip/address", params={".proplist": "address"}))
            out["own"] = frozenset(str(as_dict(a).get("address") or "").split("/")[0] for a in addresses)
            if not connections:
                out["nat"] = [as_dict(x) for x in as_list(await r.call("GET", "/ip/firewall/nat"))]
                return out
            total = int(as_dict(await r.call("GET", "/ip/firewall/connection/tracking")).get("total-entries") or 0)
            if total > MAX_CONNECTIONS:
                raise SecurityError(f"{total} open connections, too many to read. Normal is far less: look for a flood")
            out["connections"] = as_list(await r.call("GET", "/ip/firewall/connection", params={
                ".proplist": ".id,protocol,src-address,src-port,dst-address,dst-port,seen-reply,orig-bytes,repl-bytes,"
                             "orig-fasttrack-bytes,repl-fasttrack-bytes"}))
            return out
    except RouterError as e:
        raise SecurityError(f"{row.name}: {e}") from None


async def load_lists(old: traffic.Lists) -> traffic.Lists:
    """Today's threat lists; one that can't be downloaded keeps its last version."""
    got = {"drop": old.drop, "botnet": old.botnet, "tor": old.tor}
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as c:
        for name, url in LISTS.items():
            try:
                r = await c.get(url)
                r.raise_for_status()
                if name == "drop":
                    nets = traffic.parse_drop(r.text)
                    got[name] = traffic.Networks(nets) if nets else old.drop
                elif name == "botnet":
                    got[name] = frozenset(traffic.parse_ips(r.text))
                else:
                    addrs = [a.rsplit(":", 1)[0] for x in r.json().get("relays", []) for a in x.get("or_addresses", [])]
                    got[name] = frozenset(traffic.parse_ips("\n".join(addrs))) or old.tor
            except (httpx.HTTPError, ValueError, AttributeError) as e:
                log.warning("security: list %s not updated: %s", name, type(e).__name__)
    return traffic.Lists(**got)


async def read_traffic(cfg: dict, watch: traffic.Watch, lists: traffic.Lists) -> None:
    """One reading of the router: store the findings of every machine that has or had one."""
    from netsync.db import SessionLocal

    st, now = await read_json(TRAFFIC_KEY), datetime.now(UTC)
    st["at"] = now.isoformat()
    try:
        data = await read_router(cfg)
        async with SessionLocal() as s:
            directory, _, _, books = await targets.load(s)
            customers = targets.networks(cfg.get("customers"))
            conns = traffic.parse(data["connections"])
            watch.add(conns, time.monotonic(), traffic.Networks([*books, *customers]),
                      traffic.Networks(customers), data["own"], float(cfg.get("flood_mbps") or 50))
            found: dict[str, tuple[targets.Machine, dict]] = {}
            for ip, items in watch.judge(traffic.Networks(customers), lists).items():
                m = directory.find(ip)
                best = found.setdefault(m.key, (m, {}))[1]
                for f in items:
                    f.detail["ips"] = [ip]
                    if f.rule not in best or f.severity > best[f.rule].severity:
                        best[f.rule] = f
            for r in await s.scalars(select(SecFinding).where(SecFinding.source == "traffic", SecFinding.closed_at.is_(None))):
                found.setdefault(r.host_key, (targets.Machine(r.host_key, r.label, r.device_id), {}))
            for m, best in found.values():
                await save_findings(s, m, "traffic", list(best.values()), now, QUIET)
            await s.commit()
        st.update(ok=True, error=None, failed=0, router=data["router"], connections=len(conns),
                  machines=len({c.src for c in conns if c.src in watch.flows}))
    except (SecurityError, ValueError) as e:
        st.update(ok=False, error=str(e), failed=st.get("failed", 0) + 1)
    await write_json(TRAFFIC_KEY, st)


async def cleanup(cfg: dict) -> None:
    from netsync.db import SessionLocal

    limit = datetime.now(UTC) - timedelta(days=int(cfg.get("keep_days") or 90))
    async with SessionLocal() as s:
        await s.execute(delete(SecFinding).where(SecFinding.closed_at < limit))
        await s.commit()


class SecurityService(BackgroundService):
    name = "security"

    def __init__(self) -> None:
        self.watch, self.lists = traffic.Watch(), traffic.NO_LISTS
        self.lists_at = self.read_at = self.published_at = self.cleaned_at = float("-inf")

    async def tick(self, cfg: dict) -> None:
        from netsync.alerting import redis
        from netsync.reports import local_tz

        now, changed = time.monotonic(), False
        request = await redis().getdel(REQUEST_KEY)
        st = await read_json(SCAN_KEY)
        if request and not st.get("job"):
            await start_scan(cfg, json.loads(request).get("only"))
        elif scan_due(st, cfg, datetime.now(local_tz())):
            await start_scan(cfg)
        elif st.get("job"):
            changed = await follow_scan(cfg)
        if cfg.get("traffic") and now - self.read_at >= max(30, int(cfg.get("interval_s") or 60)):
            self.read_at = now
            if not cfg.get("lists"):
                self.lists = traffic.NO_LISTS
                self.lists_at = float("-inf")
            elif now - self.lists_at >= 86400:
                self.lists_at = now
                self.lists = await load_lists(self.lists)
            await read_traffic(cfg, self.watch, self.lists)
            changed = True
        if changed or now - self.published_at >= 60:
            self.published_at = now
            await publish(cfg)
        if now - self.cleaned_at >= 86400:
            self.cleaned_at = now
            await cleanup(cfg)

    async def run(self, stop: asyncio.Event) -> None:
        from netsync.plugins.builtin.security import plugin
        from netsync.plugins.settings import cached_settings

        while not stop.is_set():
            try:
                enabled, cfg = await cached_settings(plugin)
                if enabled:
                    await self.tick(cfg)
            except Exception:
                log.exception("security check failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=TICK)
            except TimeoutError:
                pass
