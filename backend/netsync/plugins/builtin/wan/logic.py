"""WAN links, the pure part: from the router's answers to one row per link, the active link, states and history."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from netsync.models import State

GAP = timedelta(minutes=15)  # not read for longer than this: what happened in between is unknown
MAX_LINKS = 8
_UNITS = {"us": 0.001, "ms": 1.0, "s": 1000.0, "m": 60_000.0, "h": 3_600_000.0}


def parse_links(text: str | None) -> list[tuple[str, str]]:
    """"interface = name" lines -> [(interface, name)], the main link first."""
    out: list[tuple[str, str]] = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        iface, _, name = (p.strip() for p in line.partition("="))
        name = name or iface
        if not iface or len(iface) > 48:
            raise ValueError(f"Links: “{line.strip()[:60]}” should look like: interface = name")
        if len(name) > 48:
            raise ValueError(f"Links: the name of {iface} is too long (48 characters at most)")
        if iface in [i for i, _ in out] or name in [n for _, n in out]:
            raise ValueError(f"Links: {iface} or its name is there twice")
        out.append((iface, name))
    if len(out) > MAX_LINKS:
        raise ValueError(f"Links: {MAX_LINKS} at most")
    return out


def ms(text: Any) -> float | None:
    """RouterOS time ("1ms895us", "2s") in milliseconds."""
    parts = re.findall(r"(\d+(?:\.\d+)?)(us|ms|s|m|h)", str(text or ""))
    return round(sum(float(n) * _UNITS[u] for n, u in parts), 3) if parts else None


def num(value: Any) -> float | None:
    try:
        return float(str(value).rstrip("%"))
    except ValueError:
        return None


def yes(row: dict, key: str) -> bool:
    return str(row.get(key, "false")).lower() in ("true", "yes")


def route_iface(route: dict) -> str | None:
    """The interface a route leaves through: "pppoe-out1", "192.0.2.1%ether1"."""
    for key in ("immediate-gw", "gateway"):
        v = str(route.get(key) or "").strip()
        if v:
            return v.split("%")[-1]
    return None


def _main(route: dict) -> bool:
    return str(route.get("routing-table") or "main") == "main" and not yes(route, "disabled")


def active_iface(routes: list[dict]) -> str | None:
    """Where the internet traffic goes now. A pair of /1 routes wins over the default route (a common failover trick)."""
    for dst in ("0.0.0.0/1", "0.0.0.0/0"):
        hits = [r for r in routes if r.get("dst-address") == dst and _main(r) and yes(r, "active")]
        if hits:
            return route_iface(min(hits, key=lambda r: num(r.get("distance")) or 0))
    return None


def checks_by_iface(routes: list[dict], netwatch: list[dict]) -> dict[str, list[dict]]:
    """Netwatch checks per link: a check belongs to the link its host has a /32 route through."""
    via: dict[str, str] = {}
    for r in routes:
        dst = str(r.get("dst-address") or "")
        if dst.endswith("/32") and _main(r) and "blackhole" not in r and yes(r, "static") and route_iface(r):
            via.setdefault(dst[:-3], route_iface(r) or "")
    out: dict[str, list[dict]] = {}
    for n in netwatch:
        iface = via.get(str(n.get("host") or ""))
        if iface and not yes(n, "disabled") and n.get("status") in ("up", "down"):
            out.setdefault(iface, []).append({
                "host": n["host"], "up": n["status"] == "up", "rtt": ms(n.get("rtt-avg")),
                "jitter": ms(n.get("rtt-jitter")), "loss": num(n.get("loss-percent"))})
    return out


def rate(now: float | None, before: float | None, seconds: float) -> float | None:
    """Bits per second between two byte counters; None after a reset or for a too old reading."""
    if now is None or before is None or now < before or not 0 < seconds <= 600:
        return None
    return round((now - before) * 8 / seconds, 1)


def _avg(values: list[float | None]) -> float | None:
    got = [v for v in values if v is not None]
    return round(sum(got) / len(got), 2) if got else None


def build(links: list[tuple[str, str]], data: dict[str, list[dict]], prev: dict | None, ts: float, cfg: dict) -> dict:
    """One reading: {"active": interface, "links": [...]}. ``prev`` is the last one, for the traffic rates."""
    ifaces = {i.get("name"): i for i in data["interfaces"]}
    addresses = {a.get("interface"): str(a.get("address") or "").split("/")[0]
                 for a in data["addresses"] if not yes(a, "disabled")}
    checks = checks_by_iface(data["routes"], data["netwatch"])
    active = active_iface(data["routes"])
    old = {x["interface"]: x for x in (prev or {}).get("links", [])}
    seconds = ts - float((prev or {}).get("ts") or 0)
    rows = []
    for n, (iface, name) in enumerate(links):
        i, cs = ifaces.get(iface), checks.get(iface, [])
        alive = [c for c in cs if c["up"]]  # one address not answering is that address's problem, not the link's
        rx, tx = num((i or {}).get("rx-byte")), num((i or {}).get("tx-byte"))
        before = old.get(iface, {})
        row = {
            "interface": iface, "name": name, "main": n == 0, "active": iface == active,
            "address": addresses.get(iface), "checks": len(cs), "checks_up": len(alive),
            "rtt": _avg([c["rtt"] for c in alive]), "jitter": _avg([c["jitter"] for c in alive]),
            "loss": _avg([c["loss"] for c in alive]) if alive else (100.0 if cs else None),
            "rx": rx, "tx": tx, "in_bps": rate(rx, before.get("rx"), seconds), "out_bps": rate(tx, before.get("tx"), seconds),
        }
        down = None
        if i is None:
            down = "The router has no such interface"
        elif yes(i, "disabled"):
            down = "Turned off on the router"
        elif not yes(i, "running"):
            down = "Not connected"
        elif cs and not alive:
            down = "Connected, but no internet through it"
        row["up"] = down is None
        row["state"], row["output"] = judge(row, down, cfg)
        rows.append(row)
    return {"ts": ts, "active": active, "links": rows}


def judge(row: dict, down: str | None, cfg: dict) -> tuple[int, str]:
    if down:
        return int(State.CRIT if row["main"] else State.WARN), down
    parts = []
    if row["rtt"] is not None:
        parts.append(f"latency {row['rtt']:.1f} ms")
    if row["loss"] is not None:
        parts.append(f"loss {row['loss']:.0f} %")
    warn_loss, warn_rtt = float(cfg.get("warn_loss") or 0), float(cfg.get("warn_rtt") or 0)
    bad = (warn_loss and (row["loss"] or 0) >= warn_loss) or (warn_rtt and (row["rtt"] or 0) >= warn_rtt)
    return int(State.WARN if bad else State.OK), ", ".join(["Connected", *parts])


def internet(reading: dict) -> tuple[int, str]:
    """State of the "Internet link" service: which link carries the traffic."""
    links = reading["links"]
    on = next((x for x in links if x["active"]), None)
    if reading["active"] is None:
        return int(State.CRIT), "No link carries the internet traffic (the router has no active default route)"
    if on is None:
        return int(State.WARN), f"Traffic goes out through {reading['active']}, which is not one of the links in NETsync"
    if on["main"]:
        return int(State.OK), f"Traffic on {on['name']} (main link)"
    return int(State.WARN), f"Traffic moved to {on['name']} (backup), instead of {links[0]['name']}"


def wanted_spans(reading: dict) -> dict[tuple[str, str], str]:
    """What is true now, as history periods: (kind, interface) -> note."""
    out = {("down", x["interface"]): x["output"] for x in reading["links"] if not x["up"]}
    if reading["active"]:
        out[("active", reading["active"])] = ""
    return out


def span_changes(open_spans: list[Any], wanted: dict[tuple[str, str], str], now: datetime) -> list[tuple[str, str, str]]:
    """Updates the open periods in place (ended_at, seen_at) and returns the ones to add: (kind, interface, note)."""
    kept = set()
    for s in open_spans:
        key = (s.kind, s.interface)
        if now - s.seen_at > GAP:
            s.ended_at = s.seen_at  # NETsync was off too: only what was seen counts
        elif key not in wanted:
            s.ended_at = now
        else:
            s.seen_at = now
            kept.add(key)
    return [(k, i, note) for (k, i), note in wanted.items() if (k, i) not in kept]


def downtime(spans: list[Any], since: datetime) -> dict[str, dict]:
    """Per interface: outages and seconds down since a moment (up to when it was last seen)."""
    out: dict[str, dict] = {}
    for s in spans:
        end = s.ended_at or s.seen_at
        if s.kind == "down" and end >= since:
            d = out.setdefault(s.interface, {"outages": 0, "seconds": 0})
            d["outages"] += 1
            d["seconds"] += round((end - max(s.started_at, since)).total_seconds())
    return out
