"""Pure functions: the answers of Zoraxy and Traefik -> one common snapshot, and what changed between two reads.

A snapshot: {"version", "sites", "counters", "open", "certs", "config_errors", "notes"}.
  site      {"key", "name", "hosts", "enabled", "backends", "counters"}
  backend   {"target", "up": True | False | None (not checked by the proxy), "code", "ms"}
  counters  requests, s2, s3, s4, s5 (status classes), blocked, failed, retries, lat_ms + lat_n (sum and count)

Zoraxy's statistics also hold visitors' addresses, the URLs they asked for and their browsers. Only the busiest
addresses of the day are kept (``origins``, with their country and reverse-DNS name); URLs and browsers are never read.
Traefik's API has no per-visitor numbers.
"""

from __future__ import annotations

import ipaddress
import re
from datetime import UTC, datetime
from typing import Any

MAX_SITES = 300
MIN_REQUESTS = 20  # requests between two reads before the share of server errors means something
UNUSED_CERT_DAYS = -30  # expired for longer than this: left behind, not in use
MAX_ORIGINS = 20  # busiest visitor addresses kept
MAX_COUNTRIES = 12


class BadAnswer(ValueError):
    pass


def num(v: Any) -> float:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else 0.0


def as_dict(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def as_list(v: Any) -> list:
    return v if isinstance(v, list) else []


def by_class(codes: dict[str, Any]) -> dict[str, float]:
    """{"200": 5, "502": 1} -> {"s2": 5, "s3": 0, "s4": 0, "s5": 1}; 1xx counts as success."""
    out = {"s2": 0.0, "s3": 0.0, "s4": 0.0, "s5": 0.0}
    for code, n in codes.items():
        first = str(code)[:1]
        if len(str(code)) == 3 and first in "12345":
            out["s2" if first in "12" else f"s{first}"] += num(n)
    return out


# ------------------------------------------------------------------------------------------------------ Zoraxy


def is_public(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip.strip("[]")).is_global
    except ValueError:
        return False


def top_ips(summary: Any, n: int = MAX_ORIGINS) -> list[str]:
    """Today's busiest visitor addresses, busiest first."""
    ips = [(str(k), num(v)) for k, v in as_dict(as_dict(summary).get("RequestClientIp")).items() if k]
    return [ip for ip, _ in sorted(ips, key=lambda x: (-x[1], x[0]))[:n]]


def top_origins(summary: dict, geo: dict | None = None, names: dict | None = None) -> dict | None:
    """Where today's requests come from: the busiest addresses and countries. None when Zoraxy didn't send them."""
    if "RequestClientIp" not in summary:
        return None
    counts = {str(k): num(v) for k, v in as_dict(summary["RequestClientIp"]).items() if k}
    bots, geo, names = as_dict(summary.get("BotClientIp")), geo or {}, names or {}
    ips = [{"ip": ip, "requests": int(counts[ip]), "bot": ip in bots, "public": is_public(ip),
            "country": geo.get(ip) or None, "name": names.get(ip) or None} for ip in top_ips(summary)]
    countries = sorted(((str(k).upper(), num(v)) for k, v in as_dict(summary.get("RequestOrigin")).items()),
                       key=lambda x: (-x[1], x[0]))
    return {"addresses": len(counts), "requests": int(sum(counts.values())), "ips": ips,
            "countries": [{"code": c or None, "requests": int(n)} for c, n in countries[:MAX_COUNTRIES]]}


def zoraxy(raw: dict) -> dict:
    """raw: {"summary", "info", "hosts", "uptime", "certs"}: the JSON of each endpoint, None when it has none."""
    summary = raw.get("summary")
    if not isinstance(summary, dict) or "TotalRequest" not in summary:
        raise BadAnswer("unexpected answer (is this Zoraxy's admin page address?)")
    notes = []
    counters = {"requests": num(summary["TotalRequest"])}
    if "StatusCodes" in summary:
        counters |= by_class(as_dict(summary["StatusCodes"]))
        counters["blocked"] = num(as_dict(summary.get("RequestStatus")).get("Blocked"))
        lat = as_dict(summary.get("Latency"))
        counters |= {"lat_ms": num(lat.get("SumUs")) / 1000, "lat_n": num(lat.get("Count"))}
    else:
        counters["failed"] = num(summary.get("ErrorRequest"))
        notes.append("This Zoraxy version doesn't report status codes or response times: only requests and failures.")
    per_rule = as_dict(summary.get("ProxyRules")) or as_dict(summary.get("Downstreams"))
    per_rule = {str(k).lower(): num(v) for k, v in per_rule.items()}

    last: dict[str, dict] = {}
    for key, records in as_dict(raw.get("uptime")).items():
        records = [r for r in as_list(records) if isinstance(r, dict)]
        if records:
            last[str(key).lower()] = records[-1]

    def backend(target: str, uptime_id: str) -> dict:
        r = last.get(uptime_id.lower())
        if r is None:
            return {"target": target, "up": None, "code": None, "ms": None}
        code = int(num(r.get("StatusCode"))) or None
        # Zoraxy asks for the home page and calls a 404 offline; an API without a home page did answer, so it is up
        return {"target": target, "up": bool(r.get("Online")) or code == 404, "code": code,
                "ms": num(r.get("Latency")) or None}

    sites = []
    for h in as_list(raw.get("hosts"))[:MAX_SITES]:
        if not isinstance(h, dict) or not h.get("RootOrMatchingDomain"):
            continue
        host = str(h["RootOrMatchingDomain"])
        origins = [str(as_dict(o).get("OriginIpOrDomain") or "?") for o in as_list(h.get("ActiveOrigins"))]
        backends = [backend(o, f"{host} (upstream:{i})" if len(origins) > 1 else host) for i, o in enumerate(origins)]
        for v in as_list(h.get("VirtualDirectories")):
            path = str(as_dict(v).get("MatchingPath") or "")
            if path and not as_dict(v).get("Disabled"):
                backends.append(backend(f"{path} → {as_dict(v).get('Domain') or '?'}", host + path))
        aliases = [str(a) for a in as_list(h.get("MatchingDomainAlias"))]
        sites.append({"key": host, "name": host, "hosts": [host, *aliases], "enabled": not h.get("Disabled"),
                      "backends": backends, "counters": {"requests": per_rule.get(host.lower(), 0.0)}})
    if raw.get("hosts") is None:
        notes.append("The list of proxy rules could not be read.")

    certs = []
    for c in as_list(raw.get("certs")):
        c = as_dict(c)
        if c.get("ExpireDate") in (None, "", "Unknown") or c.get("IsFallback"):
            continue
        certs.append({"name": str(c.get("Domain") or c.get("Filename") or "?"), "days": int(num(c.get("RemainingDays")))})
    return {"version": as_dict(raw.get("info")).get("Version"), "sites": sites, "counters": counters, "open": None,
            "certs": certs, "config_errors": [], "notes": notes,
            "origins": top_origins(summary, as_dict(raw.get("geo")), as_dict(raw.get("names")))}


# ----------------------------------------------------------------------------------------------------- Traefik

_LINE = re.compile(r"^(traefik_[a-z_]+)(?:\{(.*)\})?\s+(\S+)")
_LABEL = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"')
_HOST = re.compile(r"\bHost\(([^)]*)\)")
_WANTED = {
    "traefik_entrypoint_requests_total", "traefik_service_requests_total", "traefik_service_retries_total",
    "traefik_service_request_duration_seconds_sum", "traefik_service_request_duration_seconds_count",
    "traefik_open_connections", "traefik_tls_certs_not_after",
}


def prometheus(text: str) -> list[tuple[str, dict[str, str], float]]:
    """The Traefik metrics this plugin uses, from a Prometheus text page."""
    out = []
    for line in text.splitlines():
        m = _LINE.match(line)
        if not m or m[1] not in _WANTED:
            continue
        try:
            value = float(m[3])
        except ValueError:
            continue
        if value == value and abs(value) != float("inf"):
            out.append((m[1], dict(_LABEL.findall(m[2] or "")), value))
    return out


def rule_hosts(rule: str) -> list[str]:
    """Host(`a.example`) || Host(`b.example`, `c.example`) -> the three names."""
    out: list[str] = []
    for args in _HOST.findall(rule or ""):
        out += [h for h in re.findall(r"[`\"']([^`\"']+)[`\"']", args) if h not in out]
    return out


def _why(item: dict) -> str | None:
    """Why Traefik refuses (part of) a router or service; None when it is fine."""
    if item.get("status") in ("disabled", "warning") or item.get("error"):
        return "; ".join(str(e) for e in as_list(item.get("error"))) or str(item.get("status"))
    return None


def _traffic() -> dict:
    return {"codes": {}, "lat_ms": 0.0, "lat_n": 0.0, "retries": 0.0}


def traefik(raw: dict, now: datetime | None = None) -> dict:
    """raw: {"overview", "version", "routers", "services", "metrics": text | None}."""
    if not isinstance(raw.get("overview"), dict) or "http" not in raw["overview"]:
        raise BadAnswer("unexpected answer (is this Traefik's API address?)")
    now = now or datetime.now(UTC)
    notes = []
    rows = prometheus(raw.get("metrics") or "")
    per_service: dict[str, dict] = {}
    codes: dict[str, float] = {}
    certs: dict[str, float] = {}
    open_conns = None
    for name, labels, value in rows:
        if name == "traefik_open_connections":
            if labels.get("entrypoint") != "traefik":
                open_conns = (open_conns or 0) + value
        elif name == "traefik_tls_certs_not_after":
            cn = labels.get("cn") or labels.get("sans", "").split(",")[0]
            if cn and cn != "TRAEFIK DEFAULT CERT":
                certs[cn] = max(certs.get(cn, 0), value)  # a renewed certificate can leave its old series behind
        elif name == "traefik_entrypoint_requests_total":
            if labels.get("entrypoint") != "traefik":  # its own dashboard, API and metrics
                codes[labels.get("code", "")] = codes.get(labels.get("code", ""), 0) + value
        elif labels.get("service"):
            s = per_service.setdefault(labels["service"], _traffic())
            if name == "traefik_service_requests_total":
                s["codes"][labels.get("code", "")] = s["codes"].get(labels.get("code", ""), 0) + value
            elif name.endswith("_sum"):
                s["lat_ms"] += value * 1000
            elif name.endswith("_count"):
                s["lat_n"] += value
            else:
                s["retries"] += value
    counters: dict[str, float] = {}
    if rows:
        counters = {"requests": sum(codes.values()), **by_class(codes),
                    **{k: sum(s[k] for s in per_service.values()) for k in ("lat_ms", "lat_n", "retries")}}
    else:
        notes.append("No request numbers: Prometheus metrics are not turned on in Traefik, or not at this address.")

    routers = {str(as_dict(r).get("name")): as_dict(r) for r in as_list(raw.get("routers"))}
    errors = [f"router {name}: {why}" for name, r in routers.items() if (why := _why(r))]
    sites = []
    for svc in as_list(raw.get("services")):
        svc = as_dict(svc)
        name = str(svc.get("name") or "")
        if not name or name.endswith("@internal"):
            continue
        if why := _why(svc):
            errors.append(f"service {name}: {why}")
        if len(sites) >= MAX_SITES:
            continue
        hosts: set[str] = set()
        for router in as_list(svc.get("usedBy")):
            hosts |= set(rule_hosts(str(routers.get(str(router), {}).get("rule") or "")))
        lb = as_dict(svc.get("loadBalancer"))
        # without a health check Traefik says UP for every server, which says nothing
        checked = bool(lb.get("healthCheck") or lb.get("passiveHealthCheck"))
        status = {str(k): str(v) for k, v in as_dict(svc.get("serverStatus")).items()}
        targets = [str(as_dict(s).get("url") or "?") for s in as_list(lb.get("servers"))] or list(status)
        backends = [{"target": t, "code": None, "ms": None,
                     "up": False if status.get(t) == "DOWN" else True if checked and status.get(t) == "UP" else None}
                    for t in targets]
        site_counters = {}
        if rows:  # a service without traffic has no series yet: it counts from 0
            m = per_service.get(name) or _traffic()
            site_counters = {"requests": sum(m["codes"].values()), **by_class(m["codes"]),
                             "lat_ms": m["lat_ms"], "lat_n": m["lat_n"]}
        names = sorted(hosts)
        sites.append({"key": name, "name": names[0] if names else name, "hosts": names, "enabled": bool(svc.get("usedBy")),
                      "backends": backends, "counters": site_counters})
    seen: dict[str, int] = {}
    for s in sites:
        seen[s["name"]] = seen.get(s["name"], 0) + 1
    for s in sites:
        if seen[s["name"]] > 1 and s["name"] != s["key"]:
            s["name"] = f"{s['name']} ({s['key']})"  # one host, several services (paths)
    return {"version": as_dict(raw.get("version")).get("Version"), "sites": sites, "counters": counters,
            "open": open_conns, "config_errors": errors, "notes": notes, "origins": None,
            "certs": [{"name": n, "days": int((t - now.timestamp()) // 86400)} for n, t in certs.items()]}


# ------------------------------------------------------------------------------------------- between two reads


def growth(prev: dict | None, cur: dict) -> dict[str, float]:
    """How much each counter grew. A smaller value means it started over (Zoraxy at midnight, Traefik at a restart)."""
    return {k: (v - prev[k] if v >= prev[k] else v) for k, v in cur.items() if prev and k in prev}


def rates(grown: dict[str, float], dt: float) -> dict[str, float]:
    """Metrics per second, plus the average response time and the share of server errors."""
    names = {"requests": "px_requests", "s2": "px_success", "s3": "px_redirect", "s4": "px_client_err",
             "s5": "px_server_err", "blocked": "px_blocked", "failed": "px_failed", "retries": "px_retries"}
    out = {names[k]: v / dt for k, v in grown.items() if k in names}
    if grown.get("lat_n", 0) > 0 and "lat_ms" in grown:
        out["px_latency_ms"] = grown["lat_ms"] / grown["lat_n"]
    if "s5" in grown:
        out["px_error_pct"] = min(100.0, grown["s5"] / grown["requests"] * 100) if grown.get("requests") else 0.0
    return out


def site_state(site: dict) -> tuple[str, str] | None:
    """("up" | "part" | "down", text) from the backends the proxy checks; None when it checks none of them."""
    known = [b for b in site["backends"] if b["up"] is not None]
    if not site["enabled"] or not known:
        return None
    down = [b for b in known if not b["up"]]
    if not down:
        ms = [b["ms"] for b in known if b["ms"] is not None]
        no_home = " (home page answers HTTP 404)" if any(b["code"] == 404 for b in known) else ""
        return "up", f"{len(known)} of {len(known)} backends up" + (f", {max(ms):.0f} ms" if ms else "") + no_home
    names = ", ".join(b["target"] + (f" (HTTP {b['code']})" if b["code"] else "") for b in down[:5])
    return ("down" if len(down) == len(known) else "part"), f"{len(down)} of {len(known)} backends down: {names}"


def next_expiry(certs: list[dict]) -> dict | None:
    used = [c for c in certs if c["days"] > UNUSED_CERT_DAYS]
    return min(used, key=lambda c: c["days"]) if used else None
