"""Reads a proxy over HTTP. GET requests only, apart from Zoraxy's sign-in. Never raises; messages never hold secrets.

Zoraxy has no API keys: its API needs the session cookie of an admin sign-in. The cookie is kept in memory only, and
a refused password is not tried again for a while.
"""

from __future__ import annotations

import html
import json
import re
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from netsync.plugins.builtin.proxies import logic

USER_AGENT = "NETsync-proxies/1.0"
MAX_BYTES = 16 * 1024 * 1024
RETRY_LOGIN_S = 900
MAX_PAGES = 10
_CSRF = re.compile(r'<meta[^>]+name="zoraxy\.csrf\.Token"[^>]+content="([^"]*)"', re.I)

GEO_TTL_S = 24 * 3600
_geo: dict[str, tuple[str, float]] = {}  # address -> (country code or "", when it was looked up)
_cookies: dict[str, dict[str, str]] = {}  # session key -> cookies
_refused: dict[str, float] = {}  # session key -> when the sign-in was refused


class ReadError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class TooLarge(ReadError):
    pass


async def _get(client: httpx.AsyncClient, url: str, params: dict | None = None, auth=None) -> tuple[httpx.Response, bytes]:
    async with client.stream("GET", url, params=params, auth=auth) as r:
        body = bytearray()
        async for chunk in r.aiter_bytes():
            body += chunk
            if len(body) > MAX_BYTES:
                raise TooLarge("the answer is too large", r.status_code)
        return r, bytes(body)


def _json(body: bytes) -> Any:
    try:
        return json.loads(body)
    except ValueError:
        return None


# ------------------------------------------------------------------------------------------------------ Zoraxy


async def _zoraxy_json(client, base: str, path: str, params: dict | None = None) -> Any:
    """The JSON answer, or None when not signed in or the endpoint doesn't exist (Zoraxy sends its sign-in page)."""
    r, body = await _get(client, base + path, params)
    data = _json(body) if r.status_code == 200 else None
    return None if isinstance(data, dict) and set(data) == {"error"} else data


async def _zoraxy_login(client, base: str, username: str, password: str) -> None:
    r, body = await _get(client, base + "/login.html")
    m = _CSRF.search(body.decode("utf-8", "replace"))
    if r.status_code != 200 or not m:
        raise ReadError("no Zoraxy sign-in page here (is this Zoraxy's admin address, usually port 8000?)", r.status_code)
    r = await client.post(base + "/api/auth/login", data={"username": username, "password": password, "rmbme": "true"},
                          headers={"X-CSRF-Token": html.unescape(m[1]), "Referer": base + "/login.html"})
    if r.status_code != 200:
        raise ReadError(f"sign-in failed (HTTP {r.status_code})", r.status_code)
    if _json(r.content) != "OK":
        raise ReadError("user name or password refused", 401)


async def _zoraxy_countries(client, base: str, summary: Any, ips: list[str] | None = None) -> dict[str, str]:
    """Country of today's busiest public addresses (or of ``ips``), from Zoraxy's own GeoIP database; kept a day.
    An address that couldn't be looked up is left out ("" means Zoraxy doesn't know)."""
    now, out = time.monotonic(), {}
    for ip in logic.top_ips(summary) if ips is None else ips:
        if not logic.is_public(ip):
            continue
        hit = _geo.get(ip)
        if hit is None or now - hit[1] > GEO_TTL_S:
            try:
                ans = await _zoraxy_json(client, base, "/api/info/geoip", {"ip": ip})
            except (httpx.HTTPError, ReadError):
                break  # optional: the rest of the read still counts
            if ans is None:  # signed out, or a Zoraxy without GeoIP
                break
            code = ans.get("CountryIsoCode") if isinstance(ans, dict) else ans  # {"CountryIsoCode": "BE", ...}
            hit = _geo[ip] = (code.upper() if isinstance(code, str) and len(code) == 2 and code.isalpha() else "", now)
        out[ip] = hit[0]
    if len(_geo) > 5000:
        for ip in [k for k, (_, t) in _geo.items() if now - t > GEO_TTL_S] or list(_geo)[:1000]:
            _geo.pop(ip, None)
    return out


async def _zoraxy(client, base: str, secrets: dict, session: str) -> dict:
    client.cookies.update(_cookies.get(session, {}))

    async def summary():
        try:
            return await _zoraxy_json(client, base, "/api/stats/summary")
        except TooLarge:  # a very busy day: the totals alone
            return await _zoraxy_json(client, base, "/api/stats/summary", {"fast": "true"})

    data = await summary()
    if data is None:
        if not secrets.get("username") or not secrets.get("password"):
            raise ReadError("Zoraxy asks for a user name and password", 401)
        if session in _refused and time.monotonic() - _refused[session] < RETRY_LOGIN_S:
            raise ReadError("user name or password refused (tried again every 15 minutes)", 401)
        client.cookies.clear()
        try:
            await _zoraxy_login(client, base, secrets["username"], secrets["password"])
        except ReadError as e:
            if e.status == 401:
                _refused[session] = time.monotonic()
            raise
        _refused.pop(session, None)
        _cookies[session] = {c.name: c.value or "" for c in client.cookies.jar}
        data = await summary()
        if data is None:
            raise ReadError("signed in, but the statistics can't be read")
    return {"summary": data, "geo": await _zoraxy_countries(client, base, data),
            "info": await _zoraxy_json(client, base, "/api/info/x"),
            "hosts": await _zoraxy_json(client, base, "/api/proxy/list", {"type": "host"}),
            "uptime": await _zoraxy_json(client, base, "/api/utm/list"),
            "certs": await _zoraxy_json(client, base, "/api/cert/list", {"date": "true"})}


# ----------------------------------------------------------------------------------------------------- Traefik


async def _traefik_list(client, url: str, auth) -> list:
    out: list = []
    page = 1
    for _ in range(MAX_PAGES):
        r, body = await _get(client, url, {"page": page, "per_page": 100}, auth)
        data = _json(body)
        if r.status_code != 200 or not isinstance(data, list):
            raise ReadError(f"HTTP {r.status_code} from the API", r.status_code)
        out += data
        following = r.headers.get("X-Next-Page", "")
        if not following.isdigit() or int(following) <= page:  # the last page points back to 1
            break
        page = int(following)
    return out


async def _traefik(client, base: str, metrics_url: str | None, secrets: dict) -> dict:
    auth = httpx.BasicAuth(secrets["username"], secrets.get("password") or "") if secrets.get("username") else None
    r, body = await _get(client, base + "/api/overview", auth=auth)
    if r.status_code in (401, 403):
        raise ReadError(f"HTTP {r.status_code} (user name or password refused)", r.status_code)
    if r.status_code == 404:
        raise ReadError("HTTP 404 (is the API turned on in Traefik, and is this its address?)", 404)
    if r.status_code != 200:
        raise ReadError(f"HTTP {r.status_code}", r.status_code)
    out = {"overview": _json(body), "version": None, "metrics": None,
           "routers": await _traefik_list(client, base + "/api/http/routers", auth),
           "services": await _traefik_list(client, base + "/api/http/services", auth)}
    r, body = await _get(client, base + "/api/version", auth=auth)
    out["version"] = _json(body) if r.status_code == 200 else None
    metrics_url = metrics_url or base + "/metrics"
    same_host = urlsplit(metrics_url)[:1] + (urlsplit(metrics_url).hostname,) == urlsplit(base)[:1] + (urlsplit(base).hostname,)
    try:  # optional
        r, body = await _get(client, metrics_url, auth=auth if same_host else None)  # the password stays on its host
        if r.status_code == 200:
            out["metrics"] = body.decode("utf-8", "replace")
    except (httpx.HTTPError, TooLarge):
        pass
    return out


# ------------------------------------------------------------------------------------------------------- entry


def forget(session: str) -> None:
    """Sign in again on the next read."""
    _cookies.pop(session, None)
    _refused.pop(session, None)


async def countries(base_url: str, ips: list[str], *, session: str, verify: bool = True,
                    timeout_s: float = 10) -> dict[str, str]:
    """Country codes of these addresses from Zoraxy's GeoIP, with the sign-in of the last read (never signs in)."""
    base = base_url.rstrip("/")
    if not _cookies.get(session) and not all(ip in _geo for ip in ips):
        return {ip: _geo[ip][0] for ip in ips if ip in _geo}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_s, connect=min(4.0, timeout_s)), verify=verify,
                                     follow_redirects=False, headers={"User-Agent": USER_AGENT},
                                     cookies=_cookies.get(session) or {}) as client:
            return await _zoraxy_countries(client, base, None, ips)
    except Exception:  # noqa: BLE001 - optional
        return {}


async def read(kind: str, base_url: str, secrets: dict, *, session: str, metrics_url: str | None = None,
               verify: bool = True, timeout_s: float = 10, transport=None) -> dict[str, Any]:
    """{"ok", "status", "raw", "message", "ms"}."""
    from netsync.probing.base import error_message

    base = base_url.rstrip("/")
    started = time.monotonic()
    out: dict[str, Any] = {"ok": False, "status": None, "raw": None, "message": "", "ms": None}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_s, connect=min(4.0, timeout_s)), verify=verify,
                                     follow_redirects=False, transport=transport,
                                     headers={"User-Agent": USER_AGENT}) as client:
            out["raw"] = (await _traefik(client, base, metrics_url, secrets) if kind == "traefik"
                          else await _zoraxy(client, base, secrets, session))
        out["ok"] = True
    except ReadError as e:
        out["message"], out["status"] = str(e), e.status
    except httpx.TimeoutException:
        out["message"] = "timeout"
    except httpx.HTTPError as e:
        cause = e.__cause__ or e.__context__ or e
        out["message"] = error_message(cause) if isinstance(cause, OSError | TimeoutError) else "connection failed"
    except Exception:  # noqa: BLE001 - a bad URL must not stop the loop
        out["message"] = "connection failed"
    out["ms"] = round((time.monotonic() - started) * 1000, 1)
    return out
