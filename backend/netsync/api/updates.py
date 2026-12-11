"""NETsync updates (admins): is newer code on GitHub, and update now.

The check compares the commit this NETsync was built from with the main branch on GitHub (one API call, cached for
an hour). Updating asks the installer container to run scripts/update.sh, which pulls, rebuilds and restarts.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
from fastapi import APIRouter

from netsync import __commit__, __version__
from netsync.api.deps import require
from netsync.models import Role
from netsync.store import installer

router = APIRouter(prefix="/updates", tags=["updates"], dependencies=[require(Role.ADMIN)])

GITHUB = "https://api.github.com/repos/sagattiger/NETsync"
BRANCH = "main"
CHECK_SECONDS = 3600
RETRY_SECONDS = 300  # after a failed check
_cache: tuple[float, dict] | None = None


def summarize(data: dict[str, Any], commit: str) -> dict:
    """GitHub's compare of the running commit with main: what is new, newest first."""
    commits = [{
        "sha": str(c.get("sha", ""))[:7],
        "message": (((c.get("commit") or {}).get("message") or "").splitlines() or [""])[0][:200],
        "date": ((c.get("commit") or {}).get("committer") or {}).get("date"),
    } for c in data.get("commits") or []]
    behind = int(data.get("ahead_by") or 0)  # main is ahead of us by this many commits
    return {"available": behind > 0, "behind": behind, "commits": commits[::-1][:50],
            "latest": commits[-1]["sha"] if commits else commit, "diverged": data.get("status") == "diverged"}


async def fetch(commit: str) -> dict:
    async with httpx.AsyncClient(timeout=15, headers={"Accept": "application/vnd.github+json"}) as c:
        if not commit:  # built without a commit: we can name the latest one but not compare
            r = await c.get(f"{GITHUB}/commits/{BRANCH}")
            r.raise_for_status()
            return {"available": None, "behind": None, "commits": [], "latest": str(r.json().get("sha", ""))[:7]}
        r = await c.get(f"{GITHUB}/compare/{commit}...{BRANCH}")
        r.raise_for_status()
        return summarize(r.json(), commit)


async def check(refresh: bool = False) -> dict:
    global _cache
    now = time.time()
    if not refresh and _cache and now < _cache[0]:
        return _cache[1]
    try:
        result = {**await fetch(__commit__), "error": None}
        ttl = CHECK_SECONDS
    except (httpx.HTTPError, ValueError) as e:
        status = getattr(getattr(e, "response", None), "status_code", None)
        msg = ("GitHub doesn't know this commit (a local build?)" if status == 404 else
               "GitHub rate limit reached, try again later" if status in (403, 429) else
               f"Couldn't reach GitHub: {type(e).__name__}")
        result = {"available": None, "behind": None, "commits": [], "latest": None, "error": msg}
        ttl = RETRY_SECONDS
    result.update(version=__version__, commit=__commit__ or None, checked_at=now)
    _cache = (now + ttl, result)
    return result


@router.get("")
async def updates(refresh: bool = False):
    return await check(refresh)


@router.get("/progress")
async def progress():
    return await installer("GET", "/update")


@router.post("/apply")
async def apply():
    return await installer("POST", "/update")
