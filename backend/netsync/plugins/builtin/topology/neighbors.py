"""Who a device sees next to it, read over SNMP at discovery, for the topology (docs/TOPOLOGY.md).

Every table is optional: a device that doesn't answer one is skipped quietly. The answers are kept as one
``topo_nbrs`` component per device; ``logic.build`` turns them into links.

  LLDP      LLDP-MIB lldpRemTable (+ lldpRemManAddrTable for the address, lldpLocPortTable for our port)
  MikroTik  MIKROTIK-MIB mtxrNeighborTable (MNDP, on by default in RouterOS)
  CDP       CISCO-CDP-MIB cdpCacheTable
  ARP       IP-MIB ipNetToMediaTable, or ipNetToPhysicalTable on newer agents
  FDB       BRIDGE-MIB dot1dTpFdbTable and Q-BRIDGE-MIB dot1qTpFdbTable (which MAC is learned on which port)
"""

from __future__ import annotations

import ipaddress
import logging
from typing import Any

from netsync.plugins.base import ComponentSpec, DeviceContext, Module
from netsync.snmp.client import mac, text

log = logging.getLogger(__name__)

KIND = "topo_nbrs"
MAX_ARP = 3000
MAX_FDB = 6000  # MAC entries kept per device (all ports together)

LLDP_REM = "1.0.8802.1.1.2.1.4.1.1"
LLDP_REM_COLS = {"chassis": f"{LLDP_REM}.5", "port_id": f"{LLDP_REM}.7", "port_desc": f"{LLDP_REM}.8",
                 "name": f"{LLDP_REM}.9"}
LLDP_MAN_ADDR = "1.0.8802.1.1.2.1.4.2.1.3"  # lldpRemManAddrIfSubtype, the address is in the index
LLDP_LOC_PORT = {"port_id": "1.0.8802.1.1.2.1.3.7.1.3", "port_desc": "1.0.8802.1.1.2.1.3.7.1.4"}
MT_NBR = "1.3.6.1.4.1.14988.1.1.11.1.1"
MT_NBR_COLS = {"ip": f"{MT_NBR}.2", "mac": f"{MT_NBR}.3", "version": f"{MT_NBR}.4", "platform": f"{MT_NBR}.5",
               "name": f"{MT_NBR}.6", "if": f"{MT_NBR}.8"}
CDP = "1.3.6.1.4.1.9.9.23.1.2.1.1"
CDP_COLS = {"address": f"{CDP}.4", "name": f"{CDP}.6", "port": f"{CDP}.7", "platform": f"{CDP}.8"}
ARP_MEDIA = {"mac": "1.3.6.1.2.1.4.22.1.2", "type": "1.3.6.1.2.1.4.22.1.4"}
ARP_PHYS = {"mac": "1.3.6.1.2.1.4.35.1.4", "type": "1.3.6.1.2.1.4.35.1.6"}
BASE_PORT_IFINDEX = "1.3.6.1.2.1.17.1.4.1.2"
FDB = {"port": "1.3.6.1.2.1.17.4.3.1.2", "status": "1.3.6.1.2.1.17.4.3.1.3"}
QFDB = {"port": "1.3.6.1.2.1.17.7.1.2.2.1.2", "status": "1.3.6.1.2.1.17.7.1.2.2.1.3"}
FDB_SELF = 4  # status "self": the switch's own MAC


def _ip4(value: Any) -> str | None:
    if isinstance(value, bytes) and len(value) == 4:
        return ".".join(str(b) for b in value)
    if isinstance(value, str):
        try:
            return str(ipaddress.IPv4Address(value))
        except ValueError:
            return None
    return None


def _id_text(value: Any) -> str | None:
    """A chassis or port ID: a MAC when it is six bytes that aren't readable text (like "ether7"), otherwise text."""
    if isinstance(value, bytes) and len(value) == 6 and not all(32 <= b < 127 for b in value):
        return mac(value)
    return text(value) or None


def _mac_from_index(parts: list[str]) -> str | None:
    if len(parts) != 6:
        return None
    try:
        return ":".join(f"{int(p):02x}" for p in parts)
    except ValueError:
        return None


def parse_lldp(rows: dict[str, dict], man: dict[str, Any], loc: dict[str, dict]) -> list[dict]:
    """Rows of lldpRemTable (index timeMark.localPort.remIndex) -> [{if, local, name, port_id, port_desc, chassis, ip}].

    ``if`` is LLDP's local port number; ``local`` is that port's ID/description (to find our port by name)."""
    addrs: dict[tuple[str, str], str] = {}
    for suffix in man:
        p = suffix.split(".")
        # timeMark.localPort.remIndex.addrSubtype.addrLen.addr...
        if len(p) >= 9 and p[3] == "1" and p[4] == "4":
            addrs.setdefault((p[1], p[2]), ".".join(p[5:9]))
    out = []
    for suffix, r in rows.items():
        p = suffix.split(".")
        if len(p) < 3:
            continue
        lp = loc.get(p[1]) or {}
        out.append({"if": p[1], "local": text(lp.get("port_id")) or text(lp.get("port_desc")),
                    "name": text(r.get("name")) or None, "port_id": _id_text(r.get("port_id")),
                    "port_desc": text(r.get("port_desc")) or None, "chassis": _id_text(r.get("chassis")),
                    "ip": addrs.get((p[1], p[2]))})
    return out


def parse_mndp(rows: dict[str, dict]) -> list[dict]:
    """mtxrNeighborTable -> [{if, ip, mac, name, platform, version}]."""
    out = []
    for r in rows.values():
        ip, m = _ip4(r.get("ip")), mac(r.get("mac"))
        if not (ip or m or r.get("name")):
            continue
        out.append({"if": str(r["if"]) if r.get("if") is not None else None, "ip": ip, "mac": m,
                    "name": text(r.get("name")) or None, "platform": text(r.get("platform")) or None,
                    "version": text(r.get("version")) or None})
    return out


def parse_cdp(rows: dict[str, dict]) -> list[dict]:
    """cdpCacheTable (index ifIndex.devIndex) -> [{if, ip, name, port, platform}]."""
    out = []
    for suffix, r in rows.items():
        out.append({"if": suffix.split(".")[0], "ip": _ip4(r.get("address")), "name": text(r.get("name")) or None,
                    "port": text(r.get("port")) or None, "platform": text(r.get("platform")) or None})
    return out


def parse_arp(media: dict[str, dict], phys: dict[str, dict]) -> list[dict]:
    """ARP entries -> [{if, ip, mac}], IPv4 only, without invalid (type 2) entries."""
    out, seen = [], set()
    for suffix, r in media.items():  # ifIndex.a.b.c.d
        p = suffix.split(".")
        m = mac(r.get("mac"))
        if len(p) != 5 or not m or r.get("type") == 2:
            continue
        key = (p[0], ".".join(p[1:]))
        seen.add(key)
        out.append({"if": p[0], "ip": key[1], "mac": m})
    for suffix, r in phys.items():  # ifIndex.addrType.len.a.b.c.d (or ifIndex.addrType.a.b.c.d)
        p = suffix.split(".")
        m = mac(r.get("mac"))
        if not m or r.get("type") == 2 or len(p) < 6 or p[1] != "1":
            continue
        key = (p[0], ".".join(p[-4:]))
        if key not in seen:
            seen.add(key)
            out.append({"if": p[0], "ip": key[1], "mac": m})
    return out[:MAX_ARP]


def parse_fdb(fdb: dict[str, dict], qfdb: dict[str, dict], base: dict[str, Any]) -> dict[str, list[str]]:
    """Learned MACs per port: {ifIndex: [mac, ...]}. The switch's own MACs and unknown bridge ports are left out."""
    out: dict[str, set[str]] = {}
    total = 0
    for rows, skip in ((fdb, 0), (qfdb, 1)):  # Q-BRIDGE index starts with the VLAN
        for suffix, r in rows.items():
            if r.get("status") == FDB_SELF or not r.get("port"):
                continue
            m = _mac_from_index(suffix.split(".")[skip:])
            if_index = base.get(str(r["port"]))
            if not m or if_index is None or total >= MAX_FDB:
                continue
            bucket = out.setdefault(str(if_index), set())
            if m not in bucket:
                bucket.add(m)
                total += 1
    return {k: sorted(v) for k, v in out.items()}


def local_port(ports: list, number: str, label: str | None) -> str:
    """LLDP's local port number -> our ifIndex: the same number when such a port exists, else the port of that name."""
    indexes = {p.index for p in ports}
    if number in indexes:
        return number
    if label:
        low = label.lower()
        for p in ports:
            names = {(p.name or "").lower(), ((p.attrs or {}).get("if_descr") or "").lower()}
            if low in names:
                return p.index
    return number


async def discovery_on() -> bool:
    """The "Discover devices and links" setting, read fresh: a rediscovery runs right after it is turned on."""
    from netsync.db import SessionLocal
    from netsync.plugins.builtin.topology import plugin
    from netsync.plugins.settings import get_settings

    async with SessionLocal() as s:
        _, cfg = await get_settings(s, plugin)
    return bool(cfg.get("auto_discovery"))


class NeighborsModule(Module):
    name = "neighbors"
    kinds = (KIND,)
    order = 15  # after interfaces

    async def _try(self, ctx: DeviceContext, what: str, cols: dict[str, str]) -> dict[str, dict]:
        try:
            return await ctx.snmp.table(cols)
        except Exception as e:  # noqa: BLE001 - a table the agent doesn't have, or a slow one
            log.debug("%s: %s: %s", ctx.device.hostname, what, e)
            return {}

    async def _walk(self, ctx: DeviceContext, oid: str) -> dict[str, Any]:
        try:
            return await ctx.snmp.walk(oid)
        except Exception as e:  # noqa: BLE001
            log.debug("%s: %s: %s", ctx.device.hostname, oid, e)
            return {}

    async def discover(self, ctx: DeviceContext) -> list[ComponentSpec]:
        if not await discovery_on():
            return []
        ports = ctx.components("port")
        lldp = parse_lldp(await self._try(ctx, "lldp", LLDP_REM_COLS), await self._walk(ctx, LLDP_MAN_ADDR),
                          await self._try(ctx, "lldp ports", LLDP_LOC_PORT))
        for n in lldp:
            n["if"] = local_port(ports, n["if"], n.pop("local"))
        mndp = parse_mndp(await self._try(ctx, "mikrotik", MT_NBR_COLS))
        cdp = parse_cdp(await self._try(ctx, "cdp", CDP_COLS))
        media = await self._try(ctx, "arp", ARP_MEDIA)
        arp = parse_arp(media, {} if media else await self._try(ctx, "arp", ARP_PHYS))
        base = await self._walk(ctx, BASE_PORT_IFINDEX)
        fdb = {}
        if base:  # only bridges have it
            fdb = parse_fdb(await self._try(ctx, "fdb", FDB), await self._try(ctx, "qfdb", QFDB), base)
        if not (lldp or mndp or cdp or arp or fdb):
            return []
        return [ComponentSpec(kind=KIND, index="0", name="Neighbours",
                              attrs={"lldp": lldp, "mndp": mndp, "cdp": cdp, "arp": arp, "fdb": fdb})]
