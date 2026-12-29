"""Runs nmap and turns its XML into plain data. No NETsync or web code here.

Only TCP connect scans: the container has no privileges, and a full connection is the gentlest thing for the scanned
host. Scripts are limited to a fixed list that reads what a service tells anyone; nothing guesses passwords, exploits
or changes anything.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import xml.etree.ElementTree as ET
from pathlib import Path

SERVICES = Path("/usr/share/nmap/nmap-services")
SCRIPTS = ("docker-version", "ftp-anon", "http-open-proxy", "http-title", "memcached-info", "mongodb-databases",
           "redis-info", "socks-open-proxy", "vnc-info")
# always scanned, also when they are not among the 1000 most common ports
EXTRA = (22, 23, 2323, 2375, 2376, 2379, 3333, 4444, 5432, 5555, 5672, 6379, 6443, 6881, 7547, 8006, 8112, 8291, 8545,
         8728, 9001, 9050, 9091, 9200, 9300, 10250, 11211, 14444, 15672, 27017, 45700, 51413)
TOP = 1000
HOST_TIMEOUT_MIN = 20
MAX_TEXT = 300
MAX_SCRIPT = 4000  # nmap prints a script's fields in any order: cut late, or the telling one can be missing


def private_ip(value: object) -> str:
    """The address, when it is one private host address. ValueError for anything else: this scanner can't be pointed at
    somebody else's network."""
    ip = ipaddress.ip_address(str(value).strip())
    if not ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        raise ValueError(f"{ip} is not a private address")
    return str(ip)


def common_ports(text: str, top: int = TOP) -> list[int]:
    """The most used TCP ports of an nmap-services file, plus EXTRA."""
    seen = []
    for line in text.splitlines():
        m = re.match(r"\S+\s+(\d+)/tcp\s+([\d.]+)", line)
        if m:
            seen.append((float(m[2]), int(m[1])))
    best = [p for _, p in sorted(seen, key=lambda x: (-x[0], x[1]))[:top]]
    return sorted({*best, *EXTRA})


def port_list(kind: str) -> str:
    if kind == "all":
        return "1-65535"
    return ",".join(map(str, common_ports(SERVICES.read_text(errors="replace") if SERVICES.exists() else "")))


def command(ip: str, ports: str, rate: int) -> list[str]:
    ip = private_ip(ip)
    return ["nmap", "--unprivileged", "-sT", "-Pn", "-n", "-T3", "--max-retries", "2", "--max-rate", str(int(rate)),
            "--host-timeout", f"{HOST_TIMEOUT_MIN}m", "-sV", "--version-light", "--script", ",".join(SCRIPTS),
            "--script-args", "ftp-anon.maxlist=0", "--script-timeout", "30s", "-p", ports, "-oX", "-",
            *(["-6"] if ":" in ip else []), ip]


def _text(value: str | None, limit: int = MAX_TEXT) -> str:
    return "".join(c if c.isprintable() else " " for c in value or "").strip()[:limit]


def parse(xml: str) -> dict:
    """{"ports": [...], "timed_out": bool} of a one-host scan. ValueError when nmap did not finish."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise ValueError("nmap gave no result") from e
    done = root.find("runstats/finished")
    if done is None or done.get("exit") != "success":
        raise ValueError(_text(done.get("errormsg") if done is not None else "") or "nmap did not finish")
    host = root.find("host")
    if host is None:
        raise ValueError("nmap skipped the host")
    ports = []
    for p in host.iterfind("ports/port"):
        state, svc = p.find("state"), p.find("service")
        if state is None or state.get("state") != "open":
            continue
        g = (lambda k: _text(svc.get(k))) if svc is not None else (lambda k: "")
        ports.append({"port": int(p.get("portid", 0)), "service": g("name"), "product": g("product"),
                      "version": g("version"), "tls": g("tunnel") == "ssl", "probed": g("method") == "probed",
                      "scripts": {s.get("id", ""): _text(s.get("output"), MAX_SCRIPT) for s in p.iterfind("script")
                                  if s.get("id") in SCRIPTS}})
    return {"ports": ports, "timed_out": host.get("timedout") == "true"}


async def scan(ip: str, ports: str, rate: int) -> dict:
    proc = await asyncio.create_subprocess_exec(*command(ip, ports, rate), stdin=asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), HOST_TIMEOUT_MIN * 60 + 120)
    except (TimeoutError, asyncio.CancelledError):
        proc.kill()
        await proc.wait()
        raise
    if proc.returncode:
        raise ValueError(_text(err.decode(errors="replace")) or f"nmap stopped with code {proc.returncode}")
    return parse(out.decode(errors="replace"))
