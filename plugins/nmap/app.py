"""NETsync container plugin: nmap. NETsync (the built-in Security plugin) says which addresses to scan and judges what
was found; this container only runs nmap, one job at a time, and only on private addresses."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

import scanner
from fastapi import HTTPException, Request
from netsync_plugin import NetsyncPlugin
from pydantic import BaseModel, Field

log = logging.getLogger("netsync.nmap")
PARALLEL = 2
KEEP_S = 24 * 3600

plugin = NetsyncPlugin("nmap", version="1.0.0", permissions=["scan"],
                       description="Finds open ports and the services behind them on your own private addresses")
app = plugin.app()
job: dict[str, Any] | None = None
task: asyncio.Task | None = None


class ScanIn(BaseModel):
    targets: list[str] = Field(min_length=1, max_length=4096)
    ports: str = Field("common", pattern="^(common|all)$")
    rate: int = Field(150, ge=10, le=2000)  # connection attempts per second, all hosts together


async def run(j: dict, targets: list[str], ports: str, rate: int) -> None:
    queue = list(reversed(targets))

    async def worker() -> None:
        while queue:
            ip = queue.pop()
            try:
                j["results"][ip] = await scanner.scan(ip, ports, max(5, rate // PARALLEL))
            except Exception as e:  # noqa: BLE001 - reported for this address, the others go on
                log.warning("%s: %s", ip, e)
                j["results"][ip] = {"error": str(e)[:200] or type(e).__name__}

    try:
        await asyncio.gather(*(worker() for _ in range(PARALLEL)))
        j["status"] = "done"
    except asyncio.CancelledError:
        j["status"] = "cancelled"
        raise
    finally:
        j["finished"] = time.time()


def out(j: dict, results: bool) -> dict:
    d = {k: j[k] for k in ("id", "status", "total", "started", "finished")}
    return {**d, "done": len(j["results"]), **({"results": j["results"]} if results else {})}


@app.post("/scan")
async def start(body: ScanIn, request: Request):
    global job, task
    plugin._check(request)
    if job and job["status"] == "running":
        raise HTTPException(409, "a scan is already running")
    try:
        targets = list(dict.fromkeys(scanner.private_ip(t) for t in body.targets))
        ports = scanner.port_list(body.ports)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    job = {"id": uuid.uuid4().hex[:12], "status": "running", "total": len(targets), "started": time.time(),
           "finished": None, "results": {}}
    task = asyncio.create_task(run(job, targets, ports, body.rate))
    return out(job, False)


@app.get("/scan/{job_id}")
async def status(job_id: str, request: Request):
    """Progress, and the results once it is over."""
    plugin._check(request)
    if not job or job["id"] != job_id or (job["finished"] and time.time() - job["finished"] > KEEP_S):
        raise HTTPException(404, "no such scan (the container restarted?)")
    return out(job, job["status"] != "running")


@app.delete("/scan/{job_id}")
async def cancel(job_id: str, request: Request):
    plugin._check(request)
    if job and job["id"] == job_id and task and not task.done():
        task.cancel()
    return {"ok": True}
