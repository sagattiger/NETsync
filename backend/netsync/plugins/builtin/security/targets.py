"""Which machine an address belongs to, and which addresses are scanned. Pure, except ``load``."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field


def networks(text: str | None) -> list:
    """One address or network per line (or split by commas), # starts a comment."""
    out = []
    for line in (text or "").splitlines():
        for part in re.split(r"[,\s]+", line.split("#")[0].strip()):
            if part:
                try:
                    out.append(ipaddress.ip_network(part, strict=False))
                except ValueError:
                    raise ValueError(f"“{part}” is not an address or network") from None
    return out


def inside(ip: str, nets: list) -> bool:
    a = ipaddress.ip_address(ip)
    return any(a.version == n.version and a in n for n in nets)


@dataclass
class Machine:
    key: str  # "d<device id>" or the address
    label: str
    device_id: int | None = None
    vmid: int | None = None
    ips: list[str] = field(default_factory=list)


class Directory:
    """Address -> machine: a NETsync device, else what the IP Book says, else the address itself."""

    def __init__(self, devices, names: dict[str, str]):
        self.by_ip: dict[str, Machine] = {}
        self.names = names
        for d in devices:
            m = Machine(f"d{d.id}", d.hostname, d.id, d.guest_id)
            for ip in {d.ip, *(d.ip_addresses or [])} - {None, ""}:
                self.by_ip.setdefault(ip, m)

    def find(self, ip: str) -> Machine:
        m = self.by_ip.get(ip)
        if m is None:
            name = self.names.get(ip)
            m = self.by_ip[ip] = Machine(ip, f"{name} ({ip})" if name else ip)
        return m


def to_scan(directory: Directory, live: set[str], device_ips: set[str], books: list, exclude: list) -> dict[str, Machine]:
    """{address: machine}: private addresses inside the IP Book networks that answer ping or belong to a device."""
    out = {}
    for ip in live | device_ips:
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            continue
        ends = {e for n in books if n.version == a.version == 4 and a in n and n.prefixlen <= 30
                for e in (n.network_address, n.broadcast_address)}
        if a.is_private and inside(ip, books) and a not in ends and not inside(ip, exclude):
            out[ip] = directory.find(ip)
    return dict(sorted(out.items(), key=lambda x: int(ipaddress.ip_address(x[0]))))


async def load(session) -> tuple[Directory, set[str], set[str], list]:
    """(directory, live addresses, device addresses, IP Book networks)."""
    from sqlalchemy import select

    from netsync.alerting import redis
    from netsync.models import Device, IpbAddress, IpbBook, IpbRow, real_device
    from netsync.plugins.builtin.ipbook import health
    from netsync.plugins.builtin.ipbook.columns import EXTRA_IP_KEYS
    from netsync.plugins.builtin.ipbook.netlogic import row_ips

    devices = list(await session.scalars(select(Device).where(real_device()).order_by(Device.id)))
    books = [ipaddress.ip_network(b.cidr, strict=False)
             for b in await session.scalars(select(IpbBook).where(IpbBook.kind == "ip", IpbBook.cidr.is_not(None)))]
    names: dict[str, str] = {}
    states = await health.read(redis())
    live = set()
    for key, st in states.items():
        ip = key.split(":", 1)[1]
        if st.get("state") == "up":
            live.add(ip)
        if st.get("name"):
            names[ip] = st["name"]
    for a in await session.scalars(select(IpbAddress)):
        if name := (a.values or {}).get("addr_hostname"):
            names[a.ip] = str(name)
    for r in await session.scalars(select(IpbRow)):
        name = ((r.values or {}).get("service") or {}).get("name") or (r.values or {}).get("hostname")
        for _, ip in row_ips(r, {"ip_mgmt", "ip_wan", "ip_lan"} | set(EXTRA_IP_KEYS)):
            if name and not r.sensitive:
                names.setdefault(ip, str(name))
    device_ips = {ip for d in devices if not d.disabled for ip in {d.ip, *(d.ip_addresses or [])} if ip}
    return Directory(devices, names), live, device_ips, books
