"""Blocks the addresses of an attack on MikroTik routers (RouterOS 7.1+, REST API).

NETsync only adds and removes entries of one address list (LIST), with a timeout, so the router drops a block by
itself even when NETsync is gone. The firewall rule that uses the list is added once by the admin: NETsync reads the
rules to say when it is missing, and never changes them.

An automatic block needs all of this:
  * an attack is running and the address alone sends ``block_ip_rps`` requests per second or more;
  * the router itself sees completed TCP connections from that address to the proxy. A proxy may believe the address a
    visitor writes in X-Forwarded-For, so without this an attacker could have anyone blocked;
  * it is not protected: private addresses, the router's own networks, DNS servers and BGP peers, every address and
    network NETsync knows (devices, IP Book) and the admin's allowlist;
  * an admin didn't unblock it in the last day, and there is room under ``block_max``.
When the router's own networks can't be read nothing is blocked there. IPv4 only.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import delete, func, select

from netsync.models import BlockRouter, Device, IpbBook, IpBlock, IpbNetwork, ProxySource
from netsync.plugins.builtin.proxies.logic import as_dict, as_list
from netsync.probing.secrets import decrypt

log = logging.getLogger(__name__)

LIST = "netsync-ddos"
PORTS = (80, 443)
PER_READ = 30  # new blocks after one read of the proxy
FORGIVE = timedelta(hours=24)  # an address an admin unblocked is left alone this long
KEEP = timedelta(days=90)
CHECK_EVERY = timedelta(minutes=5)
TIMEOUT_S = 15
MAX_BYTES = 8 * 1024 * 1024
# the handshake was completed, so the source address is real
COMPLETED = {"established", "fin-wait", "close-wait", "last-ack", "time-wait", "close"}

Net = ipaddress.IPv4Network


class RouterError(Exception):
    pass


# ------------------------------------------------------------------------------------------------------ pure


def ipv4(text: Any) -> ipaddress.IPv4Address | None:
    """"203.0.113.5", "203.0.113.5:443" -> the address; None for anything else."""
    try:
        return ipaddress.IPv4Address(str(text).strip().split(":")[0]) if str(text).count(":") <= 1 else None
    except ValueError:
        return None


def networks(text: str | None) -> tuple[list[Net], list[str]]:
    """The allowlist: one address or network per line (or split by commas), # starts a comment -> (networks, not understood)."""
    good, bad = [], []
    for line in (text or "").splitlines():
        for part in re.split(r"[,\s]+", line.split("#")[0].strip()):
            if part:
                try:
                    net = ipaddress.ip_network(part, strict=False)
                    good += [net] if isinstance(net, Net) else []
                except ValueError:
                    bad.append(part)
    return good, bad


def known_networks(values: list[Any]) -> list[Net]:
    """Addresses and networks from NETsync or a router; nonsense and huge networks (a default route) are left out."""
    out = []
    for v in values:
        try:
            net = ipaddress.ip_network(str(v).strip(), strict=False)
        except ValueError:
            continue
        if isinstance(net, Net) and net.prefixlen >= 8:
            out.append(net)
    return out


def refuse(ip: str, protected: list[Net]) -> str | None:
    """Why this address must not be blocked; None when it may be."""
    a = ipv4(ip)
    if a is None or str(a) != ip.strip():
        return "only IPv4 addresses can be blocked"
    if not a.is_global or a.is_multicast:
        return "it is a private or reserved address"
    if any(a in n for n in protected):
        return "it is protected (allowlist, or a network NETsync or the router knows as yours)"
    return None


def pick(ips: dict[str, float] | None, protected: list[Net], skip: set[str], min_rps: float, room: int) -> list[str]:
    """The addresses to block after a read, busiest first. ips: address -> requests/s of every address."""
    busy = sorted(((r, ip) for ip, r in (ips or {}).items() if r >= min_rps and ip not in skip), reverse=True)
    return [ip for _, ip in busy if refuse(ip, protected) is None][:max(0, min(room, PER_READ))]


def completed(rows: list[dict]) -> dict[str, int]:
    """Connections per source address whose TCP handshake was completed."""
    out: dict[str, int] = {}
    for r in rows:
        ip = ipv4(as_dict(r).get("src-address"))
        if ip and str(as_dict(r).get("tcp-state") or "") in COMPLETED:
            out[str(ip)] = out.get(str(ip), 0) + 1
    return out


def has_rule(rules: list[dict]) -> bool:
    return any(as_dict(r).get("src-address-list") == LIST and r.get("action") == "drop" and r.get("chain") == "prerouting"
               and str(r.get("disabled", "false")) != "true" and str(r.get("invalid", "false")) != "true" for r in rules)


def to_proxy_query(ips: list[str]) -> list[str]:
    """API query for the connections that end at the proxy. After NAT its address is the source of the replies; some
    versions write the port next to it, others in a field of its own."""
    words = [f"reply-src-address={ip}{p}" for ip in ips for p in ("", *(f":{n}" for n in PORTS))]
    out = words[:1]
    for w in words[1:]:
        out += [w, "#|"]
    return out


# ---------------------------------------------------------------------------------------------------- router


class Router:
    """One RouterOS REST API. Errors are RouterError with a text that never holds the password."""

    def __init__(self, url: str, username: str, password: str, verify: bool = True, transport=None):
        self.base = url.rstrip("/") + "/rest"
        self.http = httpx.AsyncClient(auth=httpx.BasicAuth(username or "", password or ""), verify=verify, transport=transport,
                                      timeout=httpx.Timeout(TIMEOUT_S, connect=5), follow_redirects=False)

    async def __aenter__(self) -> Router:
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.http.aclose()

    async def call(self, method: str, path: str, body: dict | None = None, params: dict | None = None) -> Any:
        try:
            async with self.http.stream(method, self.base + path, json=body, params=params) as r:
                raw = bytearray()
                async for chunk in r.aiter_bytes():
                    raw += chunk
                    if len(raw) > MAX_BYTES:
                        raise RouterError("the router's answer is too large")
                r._content = bytes(raw)
        except httpx.TimeoutException as e:
            raise RouterError("timeout") from e
        except httpx.HTTPError as e:
            text = str(e).lower()
            raise RouterError("its certificate is not trusted (turn the check off for a self-signed one)"
                              if "certificate" in text else "connection failed") from e
        if r.status_code == 401:
            raise RouterError("user name or password refused, or the user may not sign in from NETsync's address")
        if r.status_code == 403:
            raise RouterError("the router refuses the REST API on this service")
        try:
            data = r.json() if raw else None
        except ValueError as e:
            raise RouterError("unexpected answer (is this the router's web address, RouterOS 7.1 or newer?)") from e
        if r.status_code >= 400:
            detail = str(as_dict(data).get("detail") or as_dict(data).get("message") or "")[:120]
            raise RouterError(f"HTTP {r.status_code}" + (f": {detail}" if detail else ""))
        return data

    async def own_networks(self) -> list[Net]:
        """Never blocked: the router's networks, DNS servers and BGP peers."""
        rows = as_list(await self.call("GET", "/ip/address", params={".proplist": "address"}))
        values = [as_dict(r).get("address") for r in rows]
        if not values:
            raise RouterError("the router's addresses could not be read")
        for path, key in (("/ip/dns", "servers"), ("/ip/dns", "dynamic-servers"), ("/routing/bgp/session", "remote.address"),
                          ("/routing/bgp/connection", "remote.address")):
            try:
                data = await self.call("GET", path)
            except RouterError:
                continue  # e.g. the routing package or BGP is not there
            for row in data if isinstance(data, list) else [data]:
                values += str(as_dict(row).get(key) or "").split(",")
        return known_networks([v for v in values if v])

    async def connections(self, proxy_ips: list[str]) -> dict[str, int]:
        if not proxy_ips:
            return {}
        rows = await self.call("POST", "/ip/firewall/connection/print",
                               {".proplist": "src-address,tcp-state", ".query": to_proxy_query(proxy_ips)})
        return completed(as_list(rows))

    async def rule_ok(self) -> bool:
        return has_rule(as_list(await self.call("GET", "/ip/firewall/raw")))

    async def version(self) -> str:
        return str(as_dict(await self.call("GET", "/system/resource")).get("version") or "?")

    async def block(self, ip: str, minutes: int, comment: str) -> None:
        try:
            await self.call("PUT", "/ip/firewall/address-list",
                            {"list": LIST, "address": ip, "timeout": f"{int(minutes)}m", "comment": comment})
        except RouterError as e:
            if "already have such entry" not in str(e):
                raise

    async def unblock(self, ip: str) -> None:
        rows = as_list(await self.call("GET", "/ip/firewall/address-list", params={"list": LIST, "address": ip}))
        for r in rows:
            if as_dict(r).get("list") == LIST and r.get(".id"):
                try:
                    await self.call("DELETE", f"/ip/firewall/address-list/{r['.id']}")
                except RouterError as e:
                    if "404" not in str(e):  # it just expired
                        raise


def connect(url: str, secrets: dict, verify: bool) -> Router:
    return Router(url, secrets.get("username", ""), secrets.get("password", ""), verify)


async def inspect(r: Router, proxy_ips: list[str]) -> dict:
    """What an admin needs to know about a router. Raises RouterError when it can't be used."""
    out: dict[str, Any] = {"version": await r.version(), "rule": await r.rule_ok(), "networks": len(await r.own_networks())}
    out["connections"] = sum((await r.connections(proxy_ips)).values()) if proxy_ips else None
    return out


# -------------------------------------------------------------------------------------------------- database


async def protected_networks(session, cfg: dict) -> list[Net]:
    values: list[Any] = []
    for ip, more in await session.execute(select(Device.ip, Device.ip_addresses)):
        values += [ip, *as_list(more)]
    values += list(await session.scalars(select(IpbNetwork.cidr)))
    values += list(await session.scalars(select(IpbBook.cidr)))
    return networks(cfg.get("block_allow"))[0] + known_networks([v for v in values if v])


async def proxy_addresses(session, source_id: int | None = None) -> list[str]:
    """The IPv4 addresses of the proxies (of one, or of every Zoraxy), to find their connections on a router."""
    q = select(ProxySource).where(ProxySource.id == source_id if source_id else ProxySource.kind == "zoraxy")
    out: list[str] = []
    for src in await session.scalars(q):
        host = urlsplit(src.url).hostname or ""
        found = [host] if ipv4(host) else []
        if not found and host:
            try:
                info = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(host, None), 3)
                found = [i[4][0] for i in info]
            except (OSError, TimeoutError):
                pass
        device = await session.get(Device, src.host_device_id) if src.host_device_id else None
        if device:
            found += [str(a).split("/")[0] for a in [device.ip, *as_list(device.ip_addresses)] if a]
        for ip in found:
            a = ipv4(ip)
            if a and not a.is_loopback and str(a) not in out:
                out.append(str(a))
    return out[:8]


def active(now: datetime):
    return (IpBlock.unblocked_at.is_(None), IpBlock.expires_at > now)


async def count_active(session, now: datetime) -> int:
    return int(await session.scalar(select(func.count()).select_from(IpBlock).where(*active(now))) or 0)


async def _save_status(results: dict[int, tuple[str | None, dict | None]], now: datetime) -> None:
    from netsync.db import SessionLocal

    async with SessionLocal() as s:
        for rid, (error, info) in results.items():
            row = await s.get(BlockRouter, rid)
            if row:
                row.last_check, row.last_error = now, error[:200] if error else None
                if info is not None:
                    row.info = info
        await s.commit()


async def check_routers() -> None:
    """Every few minutes: can each router be used, and is its rule there?"""
    from netsync.db import SessionLocal

    now = datetime.now(UTC)
    async with SessionLocal() as s:
        due = [(r.id, r.url, decrypt(r.secrets_enc), r.verify_tls) for r in
               await s.scalars(select(BlockRouter).where(BlockRouter.enabled.is_(True)))
               if r.last_check is None or now - r.last_check >= CHECK_EVERY]
        proxies = await proxy_addresses(s) if due else []
    results: dict[int, tuple[str | None, dict | None]] = {}
    for rid, url, secrets, verify in due:
        try:
            async with connect(url, secrets, verify) as r:
                results[rid] = (None, await inspect(r, proxies))
        except RouterError as e:
            results[rid] = (str(e), None)
    if results:
        await _save_status(results, now)


async def status(session, now: datetime) -> tuple[int, str] | None:
    """(state, text) of the "Blocking" check from the last look at each router; None without routers."""
    rows = list(await session.scalars(select(BlockRouter).where(BlockRouter.enabled.is_(True)).order_by(BlockRouter.name)))
    if not rows:
        return None
    problems = []
    for r in rows:
        if r.last_error:
            problems.append(f"{r.name}: {r.last_error}")
        elif r.info and not r.info.get("rule"):
            problems.append(f"{r.name}: the drop rule for the list {LIST} is missing, so nothing is blocked")
    n = await count_active(session, now)
    if problems:
        return 1, "; ".join(problems)
    return 0, f"ready on {', '.join(r.name for r in rows)}, {n} address{'' if n == 1 else 'es'} blocked"


async def apply(wanted: list[str], cfg: dict, *, source_id: int | None, rates: dict[str, float], by: str | None,
                confirm: bool) -> dict[str, Any]:
    """Block addresses on every router that may. -> {"blocked": {ip: [router names]}, "errors": [text], "refused": {ip: why}}.

    No DB connection is held while the routers answer."""
    from netsync.db import SessionLocal

    now = datetime.now(UTC)
    minutes = int(cfg.get("block_minutes") or 60)
    out: dict[str, Any] = {"blocked": {}, "errors": [], "refused": {}}
    if not wanted:
        return out
    async with SessionLocal() as s:
        routers = [(r.id, r.name, r.url, decrypt(r.secrets_enc), r.verify_tls) for r in
                   await s.scalars(select(BlockRouter).where(BlockRouter.enabled.is_(True)))]
        proxies = await proxy_addresses(s, source_id) if confirm else []
    for rid, name, url, secrets, verify in routers:
        try:
            async with connect(url, secrets, verify) as r:
                own = await r.own_networks()
                seen = await r.connections(proxies) if confirm else {}
                for ip in wanted:
                    why = refuse(ip, own) or ("the router sees no connection from it to the proxy" if confirm and ip not in seen
                                              else None)
                    if why:
                        out["refused"][ip] = why
                        continue
                    await r.block(ip, minutes, "NETsync: attack on a proxy" if confirm else "NETsync: blocked by an admin")
                    out["blocked"].setdefault(ip, []).append(name)
        except RouterError as e:
            out["errors"].append(f"{name}: {e}")
            await _save_status({rid: (str(e), None)}, now)
    if out["blocked"]:
        async with SessionLocal() as s:
            for ip, names in out["blocked"].items():
                s.add(IpBlock(ip=ip, source_id=source_id, routers=names, rps=rates.get(ip), created_by=by, created_at=now,
                              expires_at=now + timedelta(minutes=minutes)))
            from netsync.plugins.builtin.proxies import mitigation

            await mitigation.bump(s, now, blocked=len(out["blocked"]))
            await s.execute(delete(IpBlock).where(IpBlock.created_at < now - KEEP))
            await s.commit()
        log.info("blocked %d addresses (%s)", len(out["blocked"]), "automatic" if by is None else "by an admin")
    return out


async def block_attackers(source_id: int, ips: dict[str, float] | None, cfg: dict) -> dict[str, Any] | None:
    """After a read during an attack. None when automatic blocking is off or there is no router."""
    from netsync.db import SessionLocal

    if not cfg.get("block_auto", True) or not ips:
        return None
    now = datetime.now(UTC)
    async with SessionLocal() as s:
        if not await s.scalar(select(BlockRouter.id).where(BlockRouter.enabled.is_(True)).limit(1)):
            return None
        if networks(cfg.get("block_allow"))[1]:
            return {"blocked": {}, "refused": {}, "errors": ["the allowlist has entries NETsync doesn't understand"]}
        protected = await protected_networks(s, cfg)
        skip = set(await s.scalars(select(IpBlock.ip).where(*active(now))))
        room = int(cfg.get("block_max") or 200) - len(skip)
        skip |= set(await s.scalars(select(IpBlock.ip).where(IpBlock.unblocked_at > now - FORGIVE)))
    wanted = pick(ips, protected, skip, float(cfg.get("block_ip_rps") or 10), room)
    return await apply(wanted, cfg, source_id=source_id, rates=ips, by=None, confirm=True)


async def unblock(block_id: int) -> list[str]:
    """Remove an address from every router it was blocked on. Returns the errors; without any the block is closed."""
    from netsync.db import SessionLocal

    async with SessionLocal() as s:
        row = await s.get(IpBlock, block_id)
        if not row:
            return ["not found"]
        ip, names = row.ip, set(row.routers or [])
        routers = [(r.name, r.url, decrypt(r.secrets_enc), r.verify_tls) for r in await s.scalars(select(BlockRouter))
                   if r.name in names]
    errors = [f"{n}: no longer in NETsync, remove it on the router" for n in names - {r[0] for r in routers}]
    for name, url, secrets, verify in routers:
        try:
            async with connect(url, secrets, verify) as r:
                await r.unblock(ip)
        except RouterError as e:
            errors.append(f"{name}: {e}")
    if not errors:
        async with SessionLocal() as s:
            row = await s.get(IpBlock, block_id)
            row.unblocked_at = datetime.now(UTC)
            await s.commit()
    return errors
