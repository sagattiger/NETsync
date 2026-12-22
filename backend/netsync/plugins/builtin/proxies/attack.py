"""Attack detection on a reverse proxy: is this flood of requests more than it normally serves, and does it hurt?

Pure functions (tests: tests/test_proxy_attack.py); service.py reads the proxy and the history. One read is enough to
raise an attack, because a read already covers one or two minutes. While it lasts the proxy is read more often and the
level only goes up; it ends after CALM_S without a flood, so it can't flap.

What starts an attack:
  flood        requests/s over the limit: ``factor`` x the normal peak (95th percentile of 7 days), at least ``min_rps``
  connections  open connections far over the normal peak (Traefik): a slow flood that sends few requests
What makes it critical: 5 x the limit, requests from far more addresses than normal (distributed), or harm: server
errors, slow answers, sites that went down, or a proxy that stops answering.

This sees attacks on websites (layer 7). A flood that fills the internet line never reaches the proxy.
"""

from __future__ import annotations

from typing import Any

from netsync.models import State

LEARN_HOURS = 24  # history needed before "normal" means something
LEARNING_FACTOR = 3  # until then: only a flood of this many times min_rps
CALM_S = 300
CALM_SHARE = 0.7  # under this share of the limit it counts as calm
CRIT_FACTOR = 5
MIN_VISITORS = 50  # active addresses before a flood is "distributed"
SOLO_SHARE = 0.5  # one address with this share of the requests: not distributed
MIN_OPEN = 500
HARM_ERR_PCT = 20
HARM_MS = 1000
KEEP_IPS = 10
KEEP_RECENT = 20

KINDS = {
    "distributed": "Possible DDoS attack",
    "single": "Flood from one address",
    "flood": "Flood of requests",
    "connections": "Flood of open connections",
}


def limits(base: dict, cfg: dict) -> dict[str, Any]:
    """base: {"hours", "rps", "visitors", "latency", "open"} (95th percentiles, None when never measured)."""
    floor = float(cfg.get("attack_min_rps") or 20)
    factor = float(cfg.get("attack_factor") or 8)
    learned = (base.get("hours") or 0) >= LEARN_HOURS and base.get("rps") is not None
    return {"learned": learned, "hours": int(base.get("hours") or 0), "normal": base.get("rps"),
            "rps": max(floor, factor * base["rps"]) if learned else floor * LEARNING_FACTOR,
            "open": max(MIN_OPEN, factor * base["open"]) if learned and base.get("open") is not None else None}


def ip_rates(prev: dict[str, float] | None, cur: dict[str, float], dt: float) -> dict[str, float] | None:
    """Requests/s of each address between two reads; counters that went back started again at midnight."""
    if prev is None or dt <= 0:
        return None
    out = {}
    for ip, n in cur.items():
        before = prev.get(ip, 0)
        grown = n - before if n >= before else n
        if grown > 0:
            out[ip] = grown / dt
    return out


def harm(s: dict, base: dict, calm_down: int) -> list[str]:
    out = []
    if (s.get("err_pct") or 0) >= HARM_ERR_PCT and s.get("enough"):
        out.append(f"{s['err_pct']:.0f}% of requests fail")
    if s.get("latency") is not None and s["latency"] >= max(HARM_MS, 5 * (base.get("latency") or 0)):
        out.append(f"answers take {s['latency'] / 1000:.1f} s")
    if s.get("down", 0) > calm_down:
        n = s["down"] - calm_down
        out.append(f"{n} site{'' if n == 1 else 's'} went down")
    return out


def _rate(v: float) -> str:
    return f"{v:,.0f}" if v >= 10 else f"{v:.1f}"


def _text(ep: dict, lim: dict, bans: int, blocked: int = 0) -> str:
    """No visitor addresses here: alerts and problem lists go further than the Proxies page."""
    parts = [f"{KINDS[ep['kind']]}: {_rate(ep['rps'])} requests/s"
             + (f" (normally up to {_rate(lim['normal'])})" if lim["learned"] else "")]
    if ep["kind"] == "connections":
        parts.append(f"{ep['open']:,.0f} open connections")
    if ep.get("visitors"):
        parts.append(f"{ep['visitors']:,} addresses")
    if ep.get("site"):
        parts.append(f"mostly {ep['site']}")
    parts += ep["harm"]
    if bans:
        parts.append(f"CrowdSec banned {bans} new address{'' if bans == 1 else 'es'} in the last 15 minutes")
    if blocked:
        parts.append(f"{blocked} address{'' if blocked == 1 else 'es'} blocked on the router")
    return ", ".join(parts)


def judge(state: dict | None, s: dict, base: dict, cfg: dict, now: float, bans: int = 0,
          blocked: int = 0) -> dict[str, Any]:
    """One read -> {"state", "level", "output"}.

    s: {"rps" (None: not known this time), "err_pct", "enough", "latency", "open", "down",
        "ips": {address: requests/s} of every address or None, "site": name of the site that gets most of it}"""
    st = {"episode": None, "recent": [], "calm_down": 0, **(state or {})}
    lim = limits(base, cfg)
    ep = dict(st["episode"]) if st["episode"] else None
    st["limit"], st["normal"], st["learned"], st["hours"] = lim["rps"], lim["normal"], lim["learned"], lim["hours"]
    rps, conns = s.get("rps"), s.get("open")
    if rps is None:  # nothing to compare with yet
        if ep:
            return {"state": st, "level": ep["level"], "output": ep["text"]}
        return {"state": st, "level": State.OK, "output": "waiting for the next read"}

    share = CALM_SHARE if ep else 1
    flood = rps >= lim["rps"] * share
    slow = lim["open"] is not None and conns is not None and conns >= lim["open"] * share
    ips = s.get("ips")
    st["visitors"] = len(ips) if ips is not None else None
    if flood or slow:
        hurt = harm(s, base, st["calm_down"])
        top = max(ips.values(), default=0) if ips else 0
        total = sum(ips.values()) if ips else 0
        solo = bool(total) and top / total >= SOLO_SHARE
        wide = ips is not None and not solo and len(ips) >= max(MIN_VISITORS, 5 * (base.get("visitors") or 0))
        kind = "connections" if not flood else "single" if solo else "distributed" if wide else "flood"
        level = State.CRIT if hurt or wide or rps >= CRIT_FACTOR * lim["rps"] else State.WARN
        if ep is None:
            ep = {"since": now, "peak": 0, "level": int(level), "kind": kind, "ips": {}, "visitors": 0, "harm": []}
        # the worst of the whole attack; the kind follows the read with the most requests
        if rps >= ep["peak"]:
            ep["kind"], ep["site"] = kind, s.get("site")
        best = dict(ep["ips"])
        for ip, r in (ips or {}).items():
            best[ip] = max(best.get(ip, 0), round(r, 2))
        ep |= {"hot_at": now, "rps": rps, "open": conns, "peak": max(ep["peak"], rps), "level": max(ep["level"], int(level)),
               "visitors": max(ep["visitors"], len(ips or {})), "harm": hurt,
               "ips": dict(sorted(best.items(), key=lambda x: (-x[1], x[0]))[:KEEP_IPS])}
        ep["text"] = _text(ep, lim, bans, blocked)
        st["episode"] = ep
        return {"state": st, "level": ep["level"], "output": ep["text"]}

    if ep and now - ep["hot_at"] < CALM_S:
        ep |= {"rps": rps, "open": conns}
        st["episode"] = ep
        return {"state": st, "level": ep["level"],
                "output": f"{KINDS[ep['kind']]} is easing: {_rate(rps)} requests/s, peak {_rate(ep['peak'])}"}
    if ep:
        done = {k: ep.get(k) for k in ("since", "peak", "level", "kind", "site", "visitors", "mitigated")}
        st["recent"] = [{**done, "end": ep["hot_at"]}, *st["recent"]][:KEEP_RECENT]
        st["episode"] = None
    st["calm_down"] = s.get("down", 0)
    if not lim["learned"]:
        text = f"{_rate(rps)} requests/s; learning what is normal ({min(lim['hours'], LEARN_HOURS)} of {LEARN_HOURS} hours)"
    else:
        text = f"{_rate(rps)} requests/s, normally up to {_rate(lim['normal'])}; attack from {_rate(lim['rps'])}"
    return {"state": st, "level": State.OK, "output": text}


def unreachable(state: dict | None, message: str, now: float) -> dict[str, Any] | None:
    """The proxy can't be read. During an attack that is harm; otherwise the API check says it already."""
    ep = (state or {}).get("episode")
    if not ep:
        return None
    ep = {**ep, "hot_at": now, "level": int(State.CRIT)}
    ep["text"] = f"{KINDS[ep['kind']]}, peak {_rate(ep['peak'])} requests/s: the proxy stopped answering ({message})"
    return {"state": {**state, "episode": ep}, "level": State.CRIT, "output": ep["text"]}
