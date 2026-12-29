"""Signs of abuse in the router's list of open connections. Pure: no database, no network.

Only addresses, ports, counters and whether the other side answered are looked at. The content of a connection is not
in the list, and connections that raise nothing are forgotten after WINDOW.
"""

from __future__ import annotations

import ipaddress
import json
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass

from netsync.plugins.builtin.security.rules import CRIT, NOTICE, WARN, Found

WINDOW = 600  # seconds of connections looked at together
MAX_FLOWS = 20_000  # remembered per machine
LOGIN_PORTS = {22: "SSH", 23: "Telnet", 2323: "Telnet", 135: "Windows RPC", 139: "Windows sharing", 445: "Windows sharing",
               1433: "SQL Server", 2375: "Docker", 3306: "MySQL", 3389: "remote desktop", 5432: "PostgreSQL", 5555: "Android",
               5900: "VNC", 6379: "Redis", 7547: "modem management", 8291: "MikroTik", 9200: "Elasticsearch",
               27017: "MongoDB"}
ADMIN_PORTS = {*LOGIN_PORTS, 21, 161, 2376, 5985, 8006, 8728, 10250}
SUBMIT_PORTS = {465, 587}
MINING_PORTS = {3333, 3334, 3335, 4444, 7777, 14433, 14444, 45560, 45700}
TORRENT_PORTS = {*range(6881, 7000), 51413}


@dataclass(frozen=True)
class Conn:
    id: str
    src: str
    sport: int
    dst: str
    dport: int
    proto: str
    replied: bool
    out: int
    back: int


class Networks:
    """Fast "is this address in one of these networks" for thousands of them. IPv4."""

    def __init__(self, nets=()):
        merged = sorted(ipaddress.collapse_addresses(ipaddress.ip_network(str(n), strict=False) for n in nets
                                                     if ":" not in str(n)))
        self.lo = [int(n.network_address) for n in merged]
        self.hi = [int(n.broadcast_address) for n in merged]

    def __contains__(self, ip: str) -> bool:
        v = int(ipaddress.IPv4Address(ip))
        i = bisect_right(self.lo, v) - 1
        return i >= 0 and v <= self.hi[i]

    def __bool__(self) -> bool:
        return bool(self.lo)


def _split(row: dict, side: str) -> tuple[str, int]:
    """RouterOS writes the port in its own field, older versions behind the address."""
    addr, _, port = str(row.get(f"{side}-address") or "").partition(":")
    port = str(row.get(f"{side}-port") or port)
    return addr, int(port) if port.isdigit() else 0


def parse(rows: list[dict]) -> list[Conn]:
    out = []
    for r in rows:
        (src, sport), (dst, dport) = _split(r, "src"), _split(r, "dst")
        try:
            ipaddress.IPv4Address(src), ipaddress.IPv4Address(dst)
        except ValueError:
            continue

        def n(*keys: str, r=r) -> int:
            return max((int(r[k]) for k in keys if str(r.get(k) or "").isdigit()), default=0)

        out.append(Conn(str(r.get(".id") or ""), src, sport, dst, dport, str(r.get("protocol") or ""),
                        str(r.get("seen-reply")) == "true", n("orig-bytes", "orig-fasttrack-bytes"),
                        n("repl-bytes", "repl-fasttrack-bytes")))
    return out


@dataclass
class Lists:
    """Public threat lists: networks run by criminals, botnet control servers, Tor relays."""

    drop: Networks
    botnet: frozenset[str]
    tor: frozenset[str]


NO_LISTS = Lists(Networks(), frozenset(), frozenset())


def is_external(ip: str) -> bool:
    a = ipaddress.IPv4Address(ip)
    return a.is_global and not a.is_multicast


def _some(items, n: int = 5) -> list:
    return sorted(items)[:n]


class Watch:
    """Remembers the last WINDOW seconds of connections started by the watched networks."""

    def __init__(self) -> None:
        self.flows: dict[str, dict[tuple, float]] = defaultdict(dict)  # machine -> (dst, proto, dport, sport, replied) -> time
        self.bytes: dict[str, tuple[int, int]] = {}
        self.at: float | None = None
        self.fast: dict[tuple[str, str], int] = {}  # readings in a row with a one-way flood
        self.open_now: dict[tuple[str, str], int] = {}
        self.rate: dict[tuple[str, str], list[int]] = {}
        self.seconds: float = 0

    def add(self, conns: list[Conn], now: float, watched: Networks, customers: Networks | None = None,
            own: frozenset[str] = frozenset(), flood_mbps: float = 50) -> None:
        """Takes one reading. Traffic between your own machines is only remembered for customers."""
        rate: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
        open_now: dict[tuple[str, str], int] = defaultdict(int)
        seconds = now - self.at if self.at is not None else 0
        new_bytes = {}
        for c in conns:
            if c.src not in watched or c.dst in own or not (is_external(c.dst) or customers and c.src in customers):
                continue
            flows = self.flows[c.src]
            if len(flows) < MAX_FLOWS:
                key = (c.dst, c.proto, c.dport, c.sport if c.proto == "udp" or c.sport in TORRENT_PORTS else 0)
                if c.replied:
                    flows.pop((*key, False), None)
                    flows[(*key, True)] = now
                elif (*key, True) not in flows:
                    flows[(*key, False)] = now
            if is_external(c.dst):
                open_now[(c.src, c.dst)] += 1
                new_bytes[c.id] = (c.out, c.back)
                old = self.bytes.get(c.id)
                if c.proto != "tcp" and old and c.out >= old[0] and c.back >= old[1]:
                    rate[(c.src, c.dst)][0] += c.out - old[0]
                    rate[(c.src, c.dst)][1] += c.back - old[1]
        self.bytes, self.at = new_bytes, now
        fast = {k: self.fast.get(k, 0) + 1 for k, (up, down) in rate.items()
                if 0 < seconds and up * 8 / seconds >= flood_mbps * 1e6 and down < up * 0.01}
        self.fast = fast
        for src in list(self.flows):
            self.flows[src] = {k: t for k, t in self.flows[src].items() if now - t <= WINDOW}
            if not self.flows[src]:
                del self.flows[src]
        self.open_now, self.rate, self.seconds = open_now, rate, seconds

    def judge(self, customers: Networks | None = None, lists: Lists = NO_LISTS) -> dict[str, list[Found]]:
        """Findings per source address."""
        customers, out = customers or Networks(), {}
        for src, flows in self.flows.items():
            found = self._outside(src, [k for k in flows if is_external(k[0])], lists)
            if src in customers:
                found += self._inside(src, [k for k in flows if not is_external(k[0]) and k[0] not in customers])
            if found:
                out[src] = found
        return out

    def _outside(self, src: str, flows: list[tuple], lists: Lists) -> list[Found]:
        out: list[Found] = []

        def add(rule: str, sev: int, title: str, dsts, **detail) -> None:
            out.append(Found(rule, "", sev, title, {"addresses": len(dsts), "examples": _some(dsts), **detail}))

        by_port: dict[int, set[str]] = defaultdict(set)
        silent: dict[int, set[str]] = defaultdict(set)  # tcp only: nobody answered
        ports_of: dict[str, set[int]] = defaultdict(set)
        peers: dict[int, set[tuple[str, int]]] = defaultdict(set)  # udp source port -> peers
        for dst, proto, dport, sport, replied in flows:
            if proto == "tcp":
                by_port[dport].add(dst)
                if not replied:
                    silent[dport].add(dst)
                    ports_of[dst].add(dport)
            elif proto == "udp" and sport:
                peers[sport].add((dst, dport))

        mail = by_port[25]
        if len(mail) >= 5:
            add("spam", CRIT if len(mail) >= 30 else WARN, f"Mail sent straight to {len(mail)} mail servers in 10 minutes", mail,
                ports=[25])
        submit = set().union(*(by_port[p] for p in SUBMIT_PORTS))
        if len(submit) >= 20:
            add("spam", WARN, f"Signs in to {len(submit)} mail servers in 10 minutes", submit, ports=sorted(SUBMIT_PORTS))
        tried = {p: d for p, d in by_port.items() if p in LOGIN_PORTS and len(d) >= 15}
        if tried:
            all_dst = set().union(*tried.values())
            names = ", ".join(dict.fromkeys(LOGIN_PORTS[p] for p in sorted(tried)))
            add("attack", CRIT if len(all_dst) >= 50 else WARN, f"Tries {names} on {len(all_dst)} outside addresses", all_dst,
                ports=sorted(tried))
        quiet = {d for p, ds in silent.items() if p not in tried and p != 25 for d in ds}
        wide = {d: ps for d, ps in ports_of.items() if len(ps) >= 30}
        if wide:
            dst, ps = max(wide.items(), key=lambda x: len(x[1]))
            add("port_scan", CRIT if len(ps) >= 200 else WARN, f"Tries {len(ps)} ports of one outside address", {dst},
                ports=_some(ps, 10))
        elif len(quiet) >= 60:
            add("port_scan", CRIT if len(quiet) >= 300 else WARN, f"Tries {len(quiet)} outside addresses that do not answer",
                quiet, ports=_some((p for p, d in silent.items() if d & quiet), 10))

        torrent = {d for d, _, dport, sport, _ in flows if dport in TORRENT_PORTS or sport in TORRENT_PORTS}
        many = max(peers.values(), key=len, default=set())
        crowd = {d for d, _ in many}
        if len(torrent) >= 3:
            add("torrent", WARN, f"File sharing (torrent) with {len(torrent)} addresses", torrent)
        elif len(crowd) >= 40 and len({p for _, p in many}) >= 20:
            add("p2p", WARN, f"Peer-to-peer traffic with {len(crowd)} addresses", crowd)
        mining = {d for d, proto, p, _, replied in flows if proto == "tcp" and replied and p in MINING_PORTS}
        if mining:
            add("mining", WARN, "Connected to a port used by mining pools", mining,
                ports=sorted({p for d, _, p, _, _ in flows if d in mining and p in MINING_PORTS}))
        dsts = {f[0] for f in flows}
        botnet, criminal, tor = dsts & lists.botnet, {d for d in dsts if d in lists.drop}, dsts & lists.tor
        if botnet or criminal:
            add("malware", CRIT if botnet else WARN,
                "Contacts a botnet control server" if botnet else "Contacts a network on the Spamhaus list of criminal networks",
                botnet or criminal)
        if len(tor) >= 3:
            add("tor", NOTICE, f"Uses the Tor network ({len(tor)} relays)", tor)
        busy = {d: n for (s, d), n in self.open_now.items() if s == src and n >= 300}
        flood = {d for (s, d), n in self.fast.items() if s == src and n >= 2}
        if flood:
            mbps = max(self.rate[(src, d)][0] * 8 / self.seconds / 1e6 for d in flood)
            add("flood", CRIT, f"One-way flood of {mbps:.0f} Mbit/s to one address", flood)
        elif busy:
            n = max(busy.values())
            add("flood", CRIT if n >= 1000 else WARN, f"{n} connections at once to one address", busy)
        return out

    @staticmethod
    def _inside(src: str, flows: list[tuple]) -> list[Found]:
        hits = {(d, p) for d, proto, p, _, _ in flows if proto == "tcp" and p in ADMIN_PORTS}
        if not hits:
            return []
        dsts = {d for d, _ in hits}
        return [Found("intrusion", "", CRIT if len(dsts) >= 5 else WARN,
                      f"Tries management ports of {len(dsts)} of your own machine{'s' if len(dsts) > 1 else ''}",
                      {"addresses": len(dsts), "examples": _some(dsts), "ports": sorted({p for _, p in hits})[:10]})]


def parse_drop(text: str) -> list[str]:
    """Spamhaus DROP: one JSON object per line."""
    out = []
    for line in text.splitlines():
        try:
            cidr = json.loads(line).get("cidr")
            net = ipaddress.ip_network(cidr)
        except (ValueError, AttributeError, TypeError):
            continue
        if net.prefixlen >= 8 and net.is_global:
            out.append(str(net))
    return out


def parse_ips(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        try:
            ip = ipaddress.IPv4Address(line.strip())
        except ValueError:
            continue
        if ip.is_global:
            out.append(str(ip))
    return out
