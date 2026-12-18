"""Pure: neighbour observations -> links and network nodes (no database, no SNMP).

The best source wins, in this order:
  1. LLDP, CDP, MikroTik neighbours (MNDP)    physical link, with ports when they can be found
  2. MAC address tables (FDB)                  physical link: a device's MAC on the switch port that learned the
                                               fewest MACs is the port it is plugged into
  3. Subnets on the ports (IP-MIB)             two devices: a logical link; three or more: a network node they join
  4. ARP tables                                add devices that have no prefix of their own to those subnets

A logical link is left out when the same two devices already have a physical one.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any

PRIORITY = {"manual": -1, "lldp": 0, "cdp": 1, "mndp": 2, "fdb": 3, "subnet": 4, "arp": 5, "proxmox": 6}
PHYSICAL = {"lldp", "cdp", "mndp", "fdb"}
MIN_PREFIX = 16  # wider networks are not drawn
BAD_MACS = {"00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"}
# interfaces that aren't a cable: VLANs, bridges, tunnels, loopback (IF-MIB ifType), or named like one
VIRTUAL_IF_TYPES = {24, 53, 131, 135, 136, 209}
VIRTUAL_NAME = re.compile(r"^(vlan|vmbr|br-|bridge|lo\d*$|tun|gre|wg|veth|tap|docker|virbr)|\.\d+$", re.I)


def is_virtual_port(p: dict) -> bool:
    return p.get("type") in VIRTUAL_IF_TYPES or bool(VIRTUAL_NAME.search(p.get("name") or ""))


def hub_key(sw: int, port: str) -> str:
    return f"hub:{sw}.{port}"


def dev_key(i: int) -> str:
    return f"dev:{i}"


def net_key(cidr: str) -> str:
    return f"net:{cidr}"


def link_key(a: str, ap: str | None, b: str, bp: str | None) -> str:
    """The same for both directions."""
    x, y = sorted([f"{a}#{ap or ''}", f"{b}#{bp or ''}"])
    return f"{x}|{y}"


def _labels(*names: str | None) -> set[str]:
    out = set()
    for n in names:
        n = (n or "").strip().lower().rstrip(".")
        if n:
            out.update({n, n.split(".")[0]})
    return out


def _addr(value: str | None) -> str | None:
    try:
        ip = ipaddress.ip_address((value or "").split("/")[0])
    except ValueError:
        return None
    return None if ip.is_loopback or ip.is_unspecified or ip.is_link_local or ip.version != 4 else str(ip)


class Index:
    """Find a device (and its port) by address, MAC or name."""

    def __init__(self, devices: list[dict], ports: dict[int, list[dict]]):
        self.ports = ports
        self.ip: dict[str, set[int]] = {}
        self.mac: dict[str, dict[int, list[str]]] = {}
        self.name: dict[str, set[int]] = {}
        for d in devices:
            for a in [d.get("ip"), *(d.get("ip_addresses") or [])]:
                if a2 := _addr(a):
                    self.ip.setdefault(a2, set()).add(d["id"])
            for n in _labels(d.get("hostname"), d.get("sys_name")):
                self.name.setdefault(n, set()).add(d["id"])
            for p in ports.get(d["id"], []):
                for a in p.get("ipv4") or []:
                    if a2 := _addr(a):
                        self.ip.setdefault(a2, set()).add(d["id"])
                m = (p.get("mac") or "").lower()
                if m and m not in BAD_MACS:
                    self.mac.setdefault(m, {}).setdefault(d["id"], []).append(p["index"])

    def by_ip(self, ip: str | None) -> int | None:
        s = self.ip.get(_addr(ip) or "")
        return next(iter(s)) if s and len(s) == 1 else None

    def by_mac(self, m: str | None) -> tuple[int, str | None] | None:
        owners = self.mac.get((m or "").lower())
        if not owners or len(owners) != 1:
            return None  # unknown, or shared by several devices (VRRP, clones)
        dev = next(iter(owners))
        return dev, self.port_of_mac(dev, m)

    def by_name(self, name: str | None) -> int | None:
        """The full name first, then its first label."""
        n = (name or "").strip().lower().rstrip(".")
        for k in dict.fromkeys([n, n.split(".")[0]]):
            hits = self.name.get(k, set())
            if hits:
                return next(iter(hits)) if len(hits) == 1 else None
        return None

    def find(self, ip=None, mac=None, name=None) -> tuple[int, str | None] | None:
        if (d := self.by_ip(ip)) is not None:
            return d, self.port_of_mac(d, mac)
        if hit := self.by_mac(mac):
            return hit
        if (d := self.by_name(name)) is not None:
            return d, None
        return None

    def port_of_mac(self, dev: int, m: str | None, strict: bool = False) -> str | None:
        """The port with this MAC; when a bridge or VLAN shares it with one physical port, that port (not when
        ``strict``: a neighbour seen on a bridge or VLAN could be behind any of its ports)."""
        idx = (self.mac.get((m or "").lower()) or {}).get(dev) or []
        if len(idx) > 1 and not strict:
            virtual = {p["index"] for p in self.ports.get(dev, []) if is_virtual_port(p)}
            idx = [i for i in idx if i not in virtual]
        return idx[0] if len(idx) == 1 else None

    def port_by_label(self, dev: int, *labels: str | None) -> str | None:
        for label in labels:
            if not label:
                continue
            idx = (self.mac.get(label.lower()) or {}).get(dev) or []
            if idx:  # a port ID that is a MAC: only when no other port (bridge, VLAN) shares it
                if len(idx) == 1:
                    return idx[0]
                continue
            low = label.lower()
            for p in self.ports.get(dev, []):
                if low in {(p.get("name") or "").lower(), (p.get("descr") or "").lower()}:
                    return p["index"]
        return None


class Links:
    """Links, merged when they are the same cable seen twice. A port that isn't a cable (a VLAN or bridge) gives way
    to the physical port found by another source."""

    def __init__(self, virtual: set[tuple[str, str]] | None = None):
        self.items: list[dict] = []
        self.virtual = virtual or set()

    def _fits(self, node: str, old: str | None, new: str | None) -> bool:
        return old is None or new is None or old == new or (node, old) in self.virtual or (node, new) in self.virtual

    def _pick(self, node: str, old: str | None, new: str | None) -> str | None:
        if old is None or ((node, old) in self.virtual and new is not None and (node, new) not in self.virtual):
            return new
        return old

    def add(self, a: str, ap: str | None, b: str, bp: str | None, source: str) -> None:
        if a == b:
            return
        layer = "physical" if source in PHYSICAL else "virtual" if source == "proxmox" else "logical"
        if a > b:
            a, ap, b, bp = b, bp, a, ap
        same = [x for x in self.items if x["a"] == a and x["b"] == b]
        if layer == "logical" and any(x["layer"] == "physical" for x in same):
            return
        for x in same:
            if x["layer"] != layer:
                continue
            if self._fits(a, x["a_port"], ap) and self._fits(b, x["b_port"], bp):
                x["a_port"], x["b_port"] = self._pick(a, x["a_port"], ap), self._pick(b, x["b_port"], bp)
                if PRIORITY[source] < PRIORITY[x["source"]]:
                    x["source"] = source
                return
        self.items.append({"a": a, "a_port": ap, "b": b, "b_port": bp, "source": source, "layer": layer})

    def done(self) -> list[dict]:
        for x in self.items:
            x["key"] = link_key(x["a"], x["a_port"], x["b"], x["b_port"])
        return self.items


def build(devices: list[dict], ports: dict[int, list[dict]], obs: dict[int, dict]) -> dict[str, Any]:
    """devices: [{id, hostname, sys_name, ip, ip_addresses}]; ports: {device id: [{index, name, descr, mac, ipv4}]};
    obs: {device id: the ``topo_nbrs`` attrs}.
    Returns {"links": [...], "networks": [{key, cidr, members}], "hubs": [{key, device, port, members}]}."""
    ix = Index(devices, ports)
    ids = {d["id"] for d in devices}
    links = Links({(dev_key(d), p["index"]) for d, ps in ports.items() for p in ps if is_virtual_port(p)})

    # 1. neighbour protocols
    for dev in sorted(obs):
        if dev not in ids:
            continue
        o = obs[dev] or {}
        for n in o.get("lldp") or []:
            hit = ix.find(ip=n.get("ip"), mac=n.get("chassis"), name=n.get("name"))
            if hit:
                rp = ix.port_by_label(hit[0], n.get("port_id"), n.get("port_desc"))  # the chassis MAC is no port
                links.add(dev_key(dev), n.get("if"), dev_key(hit[0]), rp, "lldp")
        for n in o.get("cdp") or []:
            hit = ix.find(ip=n.get("ip"), name=n.get("name"))
            if hit:
                links.add(dev_key(dev), n.get("if"), dev_key(hit[0]), ix.port_by_label(hit[0], n.get("port")), "cdp")
        for n in o.get("mndp") or []:
            hit = ix.find(ip=n.get("ip"), mac=n.get("mac"), name=n.get("name"))
            if hit:
                rp = ix.port_of_mac(hit[0], n.get("mac"), strict=True)
                links.add(dev_key(dev), n.get("if"), dev_key(hit[0]), rp, "mndp")

    # 2. MAC address tables: each device hangs off the port that learned the fewest MACs
    fdb = {dev: (obs[dev] or {}).get("fdb") or {} for dev in obs if dev in ids}
    found: dict[tuple[int, str], list[tuple[int, str | None]]] = {}
    for d in sorted(ids):
        macs = {(p.get("mac") or "").lower() for p in ports.get(d, [])} - BAD_MACS - {""}
        best: list[tuple[int, int, str, str]] = []
        for sw, table in fdb.items():
            if sw == d:
                continue
            for port, learned in table.items():
                hit = macs.intersection(learned)
                if hit:
                    best.append((len(learned), sw, port, sorted(hit)[0]))
        if not best:
            continue
        best.sort()
        if len(best) > 1 and best[1][0] == best[0][0] and best[1][1] != best[0][1]:
            continue  # two switches equally close: don't guess
        n, sw, port, m = best[0]
        found.setdefault((sw, port), []).append((d, ix.port_of_mac(d, m)))
    # several devices behind one switch port: there is a switch NETsync doesn't see in between
    hubs = []
    for (sw, port), behind in sorted(found.items()):
        direct = {x["b"] if x["a"] == dev_key(sw) else x["a"] for x in links.items
                  if x["layer"] == "physical" and dev_key(sw) in (x["a"], x["b"])}
        rest = [(d, p) for d, p in behind if dev_key(d) not in direct]
        if len(rest) < 2:
            rest = []
        for d, p in behind:
            if (d, p) not in rest:
                links.add(dev_key(sw), port, dev_key(d), p, "fdb")
        if rest:
            hub = hub_key(sw, port)
            hubs.append({"key": hub, "device": sw, "port": port, "members": sorted(d for d, _ in rest)})
            links.add(dev_key(sw), port, hub, None, "fdb")
            for d, p in rest:
                links.add(hub, None, dev_key(d), p, "fdb")

    # 3. subnets on the ports, 4. completed with ARP
    nets: dict[str, dict[int, tuple[str | None, str]]] = {}
    for d in sorted(ids):
        for p in ports.get(d, []):
            for a in p.get("ipv4") or []:
                if "/" not in a or not _addr(a):
                    continue
                net = ipaddress.ip_interface(a).network
                if MIN_PREFIX <= net.prefixlen <= 31:
                    nets.setdefault(str(net), {}).setdefault(d, (p["index"], "subnet"))
    for dev in sorted(obs):
        if dev not in ids:
            continue
        for e in (obs[dev] or {}).get("arp") or []:
            ip = _addr(e.get("ip"))
            if not ip:
                continue
            for cidr, members in nets.items():
                if dev in members and ipaddress.ip_address(ip) in ipaddress.ip_network(cidr):
                    hit = ix.find(ip=ip, mac=e.get("mac"))
                    if hit and hit[0] not in members:
                        members[hit[0]] = (hit[1], "arp")
                    break
    networks = []
    for cidr in sorted(nets, key=lambda c: ipaddress.ip_network(c)):
        members = nets[cidr]
        if len(members) == 2:
            (d1, (p1, s1)), (d2, (p2, s2)) = sorted(members.items())
            links.add(dev_key(d1), p1, dev_key(d2), p2, "arp" if "arp" in (s1, s2) else "subnet")
        elif len(members) > 2:
            networks.append({"key": net_key(cidr), "cidr": cidr, "members": sorted(members)})
            for d, (p, s) in sorted(members.items()):
                links.add(dev_key(d), p, net_key(cidr), None, s)
    return {"links": links.done(), "networks": networks, "hubs": hubs}


LAG_TYPE = 161
LAG_NAME = re.compile(r"^(bond|lag|ae|po|port-channel|bundle-ether|eth-trunk|trk)[-_ ]?\d", re.I)
WIRELESS = re.compile(r"^(wlan|wifi|wlp|ath|wl)", re.I)
# names that mean an optical slot: MikroTik sfp/qsfp, Cisco Te/Twe/Fo/Hu, Juniper xe/et, PON ports
FIBER = re.compile(r"sfp|gpon|epon|xpon|^(te|tengig|twe|twentyfive|fo|forty|hu|hundred)[a-z]*\d|^(xe|et)-\d", re.I)


def is_lag(p: dict | None) -> bool:
    return bool(p) and (p.get("type") == LAG_TYPE or bool(LAG_NAME.match(p.get("name") or "")))


def guess_media(ports: list[dict]) -> str | None:
    """copper, fiber or wireless from the port type and name; None when neither end is a real port."""
    real = [p for p in ports if not is_virtual_port(p) and not is_lag(p)]
    if any(p.get("type") == 71 or WIRELESS.match(p.get("name") or "") for p in real):
        return "wireless"
    if any(FIBER.search(p.get("name") or "") for p in real):
        return "fiber"
    return "copper" if real else None


def cable(pa: dict | None, pb: dict | None, style: dict | None = None) -> dict:
    """How a link is drawn (cable type, shape, speed of one cable, number of cables) and what is wrong on it.
    ``style`` holds an admin's choices; what they left empty is worked out from the ports at both ends."""
    style = style or {}
    ends = [p for p in (pa, pb) if p]
    lags = [p for p in ends if is_lag(p)]
    members = style.get("members") or (max([2, *(len(p.get("lag_members") or []) for p in lags)]) if lags else 1)
    speed = style.get("speed")
    if not speed:
        # a bond reports the speed of all its cables together
        each = [p["speed"] / members if is_lag(p) else p["speed"] for p in ends if p.get("speed")]
        speed = min(each) if each else None
    issues = []
    for end, p in (("a", pa), ("b", pb)):
        if not p:
            continue
        if p.get("duplex") == "half" and p.get("oper") == 1:
            issues.append({"kind": "half_duplex", "end": end, "rate": None})
        for kind in ("errors", "discards"):
            if rate := p.get(kind):
                issues.append({"kind": kind, "end": end, "rate": round(rate, 3)})
    return {"media": style.get("media") or guess_media(ends), "shape": style.get("shape") or "straight",
            "cable_speed": speed, "members": members, "issues": issues,
            "style": {k: style.get(k) for k in ("media", "shape", "speed", "members")}}


def fragments(v: dict) -> dict | None:
    """IP fragmentation of a device per second, from its netstat values. SNMP counts it per device, not per port."""
    def rate(*names: str) -> float:
        return sum(v.get(f"ip_{n}_rate", v.get(f"ipv4_{n}_rate")) or 0 for n in names)

    out = {"fragmented": round(rate("frag_oks"), 3), "reassembled": round(rate("reasm_reqds"), 3),
           "failed": round(rate("frag_fails", "reasm_fails"), 3)}
    return out if any(out.values()) else None


def guest_links(host: int, guests: list[int]) -> list[dict]:
    """A Proxmox host's view: one virtual link to each of its guests."""
    out = Links()
    for g in guests:
        out.add(dev_key(host), None, dev_key(g), None, "proxmox")
    return out.done()


def node_type(device: dict) -> str:
    """Which icon: router, switch, firewall, olt, proxmox, server, vm, lxc, docker, ap, other."""
    v = (device.get("virtualization") or "").lower()
    if v in ("lxc", "vm"):
        return v
    if device.get("guests"):
        return "proxmox"
    t = (device.get("device_type") or "").lower()
    text = " ".join(str(device.get(k) or "") for k in ("os", "hardware", "sys_descr", "vendor")).lower()
    if "olt" in t or " olt" in f" {text}" or "gpon" in text or "epon" in text:
        return "olt"
    if "proxmox" in text or "pve" in (device.get("kernel") or "").lower():
        return "proxmox"
    for k, words in (("firewall", ("firewall", "fortigate", "pfsense", "opnsense", "asa")),
                     ("router", ("router", "routeros", "mikrotik", "juniper", "vyos")),
                     ("switch", ("switch", "swos", "catalyst")),
                     ("ap", ("wireless", "access point", "unifi ap", "airos")),
                     ("docker", ("docker",)),
                     ("server", ("server", "linux", "windows", "freebsd", "host"))):
        if t in words or any(w in t for w in words):
            return k
    for k, words in (("firewall", ("fortigate", "pfsense", "opnsense")), ("switch", ("swos", "switch")),
                     ("router", ("routeros", "router")), ("server", ("linux", "windows", "freebsd"))):
        if any(w in text for w in words):
            return k
    return "other"
