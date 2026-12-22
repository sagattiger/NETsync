"""DDoS protection in numbers: attacks seen, attacks where addresses were blocked on MikroTik, and those addresses.

For the ``ddos`` dashboard widget, also on public pages, to show customers that the protection works. ip_blocks keeps
90 days, so the totals live in mitigation_days, one row per local day, kept for good. The first run seeds it from what
NETsync still has: the blocks of the last 90 days and each proxy's last 20 attacks.

Country (Zoraxy's GeoIP) and reverse-DNS name of a blocked address are looked up after the next Zoraxy read.

Who sees what: admins and operators the full address and name. Everybody else (viewers, customers, public pages) the
address with its last part hidden (203.0.113.x) and only the domain of the name (example.net). Never router or proxy
names, their addresses, or who blocked.
"""

from __future__ import annotations

import ipaddress
import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from netsync.models import IpBlock, MitigationDay, ProxySource
from netsync.reports import local_tz

log = logging.getLogger(__name__)

MONTHS = 12
LOOKUP_BATCH = 25
COUNTRIES = 8
# second-level labels under a country code: the domain of x.y.com.br is y.com.br
SECOND_LEVEL = {"com", "net", "org", "gov", "edu", "co", "ac", "or", "ne", "go", "mil", "nom", "art", "ind", "inf"}


# ------------------------------------------------------------------------------------------------ pure helpers

def aware(when: datetime | float) -> datetime:
    """A time with its zone (a timestamp, or a time SQLite gave back without one, is UTC)."""
    if isinstance(when, int | float):
        return datetime.fromtimestamp(when, UTC)
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def local_day(when: datetime | float) -> date:
    return aware(when).astimezone(local_tz()).date()


def mask_ip(ip: str) -> str:
    """203.0.113.7 -> 203.0.113.x; IPv6 keeps its /48."""
    try:
        a = ipaddress.ip_address(ip.strip("[]"))
    except ValueError:
        return "hidden"
    if a.version == 4:
        return ".".join(str(a).split(".")[:3]) + ".x"
    return str(ipaddress.ip_network(f"{a}/48", strict=False).network_address).rstrip(":") + "::/48"


def domain_of(name: str | None) -> str | None:
    """The registered domain of a reverse-DNS name: ec2-1-2-3-4.compute.amazonaws.com -> amazonaws.com."""
    if not name:
        return None
    labels = [p for p in name.strip(".").lower().split(".") if p]
    if len(labels) < 2:
        return None
    keep = 3 if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in SECOND_LEVEL else 2
    return ".".join(labels[-keep:])


def months_back(today: date, n: int = MONTHS) -> list[str]:
    """'YYYY-MM' of the last n months, oldest first (this month last)."""
    y, m, out = today.year, today.month, []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return out[::-1]


def merge_counts(dicts: list[dict]) -> list[dict]:
    total: dict[str, int] = {}
    for d in dicts:
        for k, v in (d or {}).items():
            if isinstance(k, str) and len(k) == 2:
                total[k] = total.get(k, 0) + int(v or 0)
    return [{"code": k, "n": v} for k, v in sorted(total.items(), key=lambda x: (-x[1], x[0])) if v > 0]


def episodes_of(state: dict | None) -> list[dict]:
    """The attacks a proxy remembers: the running one and its last 20."""
    att = (state or {}).get("attack") or {}
    eps = list(att.get("recent") or [])
    if att.get("episode"):
        eps.append(att["episode"])
    return [e for e in eps if isinstance(e, dict) and e.get("since")]


# -------------------------------------------------------------------------------------------------------- store

async def _day(s, day: date) -> MitigationDay:
    row = await s.get(MitigationDay, day, with_for_update=True)
    if row is None:
        row = MitigationDay(day=day, attacks=0, mitigated=0, blocked=0, countries={})
        s.add(row)
    return row


async def bump(s, when: datetime | float, *, attacks: int = 0, mitigated: int = 0, blocked: int = 0,
               country: str | None = None) -> None:
    """Add to the counters of the day of ``when``. The caller commits."""
    row = await _day(s, local_day(when))
    row.attacks = (row.attacks or 0) + attacks
    row.mitigated = (row.mitigated or 0) + mitigated
    row.blocked = (row.blocked or 0) + blocked
    if country:
        c = dict(row.countries or {})
        c[country] = c.get(country, 0) + 1
        row.countries = c


async def seed(s) -> bool:
    """Once, on an empty table: the blocks and attacks NETsync still has. True when it seeded."""
    if await s.scalar(select(func.count()).select_from(MitigationDay)):
        return False
    blocks = list(await s.scalars(select(IpBlock)))
    for b in blocks:
        await bump(s, b.created_at, blocked=1, country=b.country if b.looked_up else None)
    for src in await s.scalars(select(ProxySource)):
        for ep in episodes_of(src.state):
            start = aware(ep["since"])
            end = aware(ep.get("end") or ep.get("hot_at") or ep["since"]) + timedelta(minutes=5)
            hit = ep.get("mitigated") or any(b.source_id == src.id and b.created_by is None
                                             and start <= aware(b.created_at) <= end for b in blocks)
            await bump(s, start, attacks=1, mitigated=1 if hit else 0)
    await _day(s, local_day(datetime.now(UTC)))  # the table is no longer empty: never seed again
    await s.commit()
    return True


async def attack_started(source_id: int, since: float) -> None:
    from netsync.db import SessionLocal

    async with SessionLocal() as s:
        await bump(s, since, attacks=1)
        await s.commit()


async def attack_mitigated(source_id: int) -> None:
    """Addresses of the running attack were blocked: count it once, and remember that on the attack."""
    from netsync.db import SessionLocal

    async with SessionLocal() as s:
        src = await s.get(ProxySource, source_id, with_for_update=True)
        state = dict((src.state if src else None) or {})
        att = dict(state.get("attack") or {})
        ep = att.get("episode")
        if not ep or ep.get("mitigated"):
            return
        att["episode"] = {**ep, "mitigated": True}
        state["attack"] = att
        src.state = state
        await bump(s, ep["since"], mitigated=1)
        await s.commit()


async def look_up(base_url: str, *, session: str, verify: bool, timeout_s: float = 10) -> int:
    """After a Zoraxy read: country and name of blocked addresses not looked up yet. Returns how many were done."""
    from netsync.db import SessionLocal
    from netsync.plugins.builtin.proxies import client
    from netsync.plugins.builtin.proxies.service import reverse_names

    async with SessionLocal() as s:
        todo = [(b.id, b.ip) for b in await s.scalars(
            select(IpBlock).where(IpBlock.looked_up.is_(False)).order_by(IpBlock.created_at.desc()).limit(LOOKUP_BATCH))]
    if not todo:
        return 0
    ips = sorted({ip for _, ip in todo})
    codes = await client.countries(base_url, ips, session=session, verify=verify, timeout_s=timeout_s)
    if not codes:
        return 0
    names = await reverse_names(list(codes))
    done = 0
    async with SessionLocal() as s:
        for bid, ip in todo:
            if ip not in codes:
                continue
            b = await s.get(IpBlock, bid)
            if not b or b.looked_up:
                continue
            b.country, b.ptr, b.looked_up = codes[ip] or None, (names.get(ip) or None), True
            if b.ptr:
                b.ptr = b.ptr[:255]
            await bump(s, b.created_at, country=b.country)
            done += 1
        await s.commit()
    return done


# ------------------------------------------------------------------------------------------------------ summary

async def summary(s, *, limit: int = 5, full: bool = False, now: datetime | None = None) -> dict[str, Any]:
    """The widget's numbers. ``full``: whole addresses and names (admins and operators only)."""
    from netsync.plugins.builtin.proxies import blocker

    now = now or datetime.now(UTC)
    limit = max(1, min(10, int(limit or 5)))
    rows = list(await s.scalars(select(MitigationDay).order_by(MitigationDay.day)))
    used = [r for r in rows if r.attacks or r.mitigated or r.blocked]
    months = months_back(local_day(now))
    per_month = {m: [0, 0] for m in months}
    for r in rows:
        key = r.day.strftime("%Y-%m")
        if key in per_month:
            per_month[key][0] += r.blocked or 0
            per_month[key][1] += r.mitigated or 0
    attacking = False
    sources = list(await s.scalars(select(ProxySource).where(ProxySource.enabled.is_(True))))
    for src in sources:
        if ((src.state or {}).get("attack") or {}).get("episode"):
            attacking = True
    recent = list(await s.scalars(select(IpBlock).order_by(IpBlock.created_at.desc()).limit(limit)))
    since_30 = local_day(now - timedelta(days=30))
    return {
        "status": "ok" if sources else "none",
        "attacking": attacking,
        "since": used[0].day.isoformat() if used else None,
        "attacks": sum(r.attacks or 0 for r in rows),
        "mitigated": sum(r.mitigated or 0 for r in rows),
        "blocked": sum(r.blocked or 0 for r in rows),
        "blocked_30d": sum(r.blocked or 0 for r in rows if r.day >= since_30),
        "active": await blocker.count_active(s, now),
        "months": [[m, per_month[m][0], per_month[m][1]] for m in months],
        "countries": merge_counts([r.countries for r in rows])[:COUNTRIES],
        "recent": [{"ip": b.ip if full else mask_ip(b.ip), "country": b.country,
                    "name": (b.ptr if full else domain_of(b.ptr)), "at": b.created_at,
                    "auto": b.created_by is None,
                    "active": b.unblocked_at is None and b.expires_at > now} for b in recent],
        "updated_at": now,
    }


EMPTY = {"status": "none", "attacking": False, "since": None, "attacks": 0, "mitigated": 0, "blocked": 0,
         "blocked_30d": 0, "active": 0, "months": [], "countries": [], "recent": [], "updated_at": None}


def public_widget(base: dict, w: dict, data: dict) -> dict:
    """The public form of a ``ddos`` widget: the allow-list, from a summary made with full=False."""
    return {**base, "title": w.get("public_title") or "DDoS protection",
            **{k: data.get(k, EMPTY[k]) for k in EMPTY}}
