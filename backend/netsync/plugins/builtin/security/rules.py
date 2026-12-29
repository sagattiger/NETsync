"""What counts as a finding, and how serious it is. Pure: no database, no network.

Everything here is a technical sign, not a verdict. NETsync sees ports and connections, never their content, so a person
decides what a finding means.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

NOTICE, WARN, CRIT = 0, 1, 2

# rule -> (why it matters, what to do, law it can touch in Brazil)
INVASION = "Breaking into devices: Código Penal art. 154-A (Lei 12.737/2012); Budapest Convention (Decreto 11.491/2023)"
OUTAGE = "Disrupting an online service: Código Penal art. 266 §1º; Budapest Convention (Decreto 11.491/2023)"
RULES: dict[str, dict[str, str]] = {
    "no_password": {"why": "Anyone who reaches this port can read or change the data, no password needed.",
                    "todo": "Turn on authentication, or let only the machines that need it reach the port."},
    "open_proxy": {"why": "Anyone can send traffic through this machine, so abuse by others looks like it came from you.",
                   "todo": "Require a password or close the port."},
    "cleartext": {"why": "Passwords travel unencrypted and can be read on the way.",
                  "todo": "Use SSH or SFTP instead and turn this service off."},
    "exposed": {"why": "This kind of service is attacked around the clock when the internet can reach it.",
                "todo": "Remove the port forward on the router and use the VPN instead."},
    "sensitive": {"why": "A database or management service answers on the network. Fine when intended, but every machine "
                         "that can reach it can try to sign in.",
                  "todo": "Limit it to the machines that need it, with a firewall or by listening on localhost."},
    "old_version": {"why": "This version has publicly known security holes. Linux distributions sometimes fix them without "
                           "changing the number, so check before worrying.",
                    "todo": "Update the software."},
    "backdoor": {"why": "This program is made to control machines remotely without their owner noticing.",
                 "todo": "Isolate the machine and look into it now.", "law": INVASION},
    "torrent": {"why": "Signs of file sharing (BitTorrent). The protocol is legal; sharing protected films, music or "
                       "software is not.",
                "todo": "Ask the customer what it is for and point to the terms of use.",
                "law": "Copyright: Código Penal art. 184 and Lei 9.610/1998"},
    "p2p": {"why": "One program talks to many unrelated addresses at once, as BitTorrent, blockchain nodes and some video "
                   "call or VPN programs do.",
            "todo": "Find out which program it is."},
    "mining": {"why": "Signs of cryptocurrency mining. It uses up the server, and often a break-in put it there.",
               "todo": "Check the CPU use, and ask the owner whether they installed it."},
    "tor": {"why": "Signs of the Tor network. Using Tor is legal; an exit makes other people's abuse look like yours.",
            "todo": "Ask what it is for. Do not allow exits."},
    "spam": {"why": "The machine sends mail straight to many mail servers. That gets your public address blocked and is how "
                    "phishing is sent.",
             "todo": "Block outgoing port 25 for this machine and look for the program or stolen account sending it.",
             "law": "When used for phishing: Código Penal art. 171 §2º-A"},
    "attack": {"why": "The machine tries sign-in ports of many outside addresses, as a bot does when it looks for victims.",
               "todo": "Isolate the machine. It is probably infected, or its user is attacking others.", "law": INVASION},
    "port_scan": {"why": "The machine tries many ports or addresses that do not answer: it looks for a way in.",
                  "todo": "Ask the owner. If they don't know about it, treat the machine as infected.", "law": INVASION},
    "flood": {"why": "Far more traffic or connections to one address than normal use needs, as in a denial of service attack.",
              "todo": "Check what is running, and limit or stop the machine if it is an attack.", "law": OUTAGE},
    "malware": {"why": "The machine contacts a network on a public list of criminal networks or botnet control servers.",
                "todo": "Isolate the machine and look for malware.", "law": INVASION},
    "intrusion": {"why": "A customer machine tries sign-in or management ports of machines in your other networks.",
                  "todo": "Ask the customer, and block their network from reaching yours.", "law": INVASION},
}


@dataclass
class Found:
    rule: str
    key: str  # tells findings of the same rule on one host apart
    severity: int
    title: str
    detail: dict = field(default_factory=dict)


# ports whose number alone says enough, even when nmap could not recognise the service
SENSITIVE: dict[int, tuple[str, int]] = {  # port -> (name, severity when the internet reaches it)
    135: ("Windows RPC", CRIT), 139: ("Windows file sharing", CRIT), 445: ("Windows file sharing (SMB)", CRIT),
    873: ("rsync", WARN), 1433: ("SQL Server", CRIT), 1521: ("Oracle database", CRIT), 2049: ("NFS file sharing", CRIT),
    2375: ("Docker control", CRIT), 2376: ("Docker control", CRIT), 2379: ("etcd", CRIT), 3306: ("MySQL/MariaDB", CRIT),
    3389: ("Windows remote desktop", WARN), 5432: ("PostgreSQL", CRIT), 5900: ("VNC remote desktop", WARN),
    5985: ("Windows remote management", CRIT), 6379: ("Redis", CRIT), 6443: ("Kubernetes control", WARN),
    8006: ("Proxmox", WARN), 8291: ("MikroTik Winbox", WARN), 8728: ("MikroTik API", CRIT), 9200: ("Elasticsearch", CRIT),
    10250: ("Kubernetes node", CRIT), 11211: ("Memcached", CRIT), 27017: ("MongoDB", CRIT),
}
BY_SERVICE = {"mysql": 3306, "postgresql": 5432, "redis": 6379, "mongodb": 27017, "ms-sql-s": 1433, "vnc": 5900,
              "ms-wbt-server": 3389, "memcached": 11211, "microsoft-ds": 445, "netbios-ssn": 139, "rsync": 873,
              "oracle-tns": 1521, "docker": 2375}
PROGRAMS: list[tuple[str, int, str, re.Pattern]] = [
    ("torrent", WARN, "Torrent program", re.compile(r"transmission|qbittorrent|\bdeluge|rtorrent|bittorrent|utorrent", re.I)),
    ("mining", WARN, "Mining program", re.compile(r"xmrig|\bstratum\b|cpuminer|nicehash|cgminer", re.I)),
    ("tor", WARN, "Tor service", re.compile(r"^tor-|\btor (?:socks|orport|control)|\btor\b.*\bproxy", re.I)),
    ("backdoor", CRIT, "Remote control tool used by attackers",
     re.compile(r"cobalt ?strike|metasploit|meterpreter|backdoor|bindshell", re.I)),
]


def version_tuple(text: str) -> tuple[int, ...]:
    m = re.match(r"\D*(\d+(?:\.\d+)*)", text or "")
    return tuple(int(x) for x in m[1].split(".")) if m else ()


OLD: list[tuple[str, tuple[int, ...], str]] = [  # product, fixed in, name
    ("openssh", (8, 0), "OpenSSH"), ("exim smtpd", (4, 98), "Exim"), ("proftpd", (1, 3, 6), "ProFTPD"),
    ("vsftpd", (3, 0), "vsftpd"), ("apache httpd", (2, 4, 51), "Apache"), ("samba smbd", (4, 0), "Samba"),
]


def no_password(p: dict) -> str | None:
    """The service that a script proved to be open without a password."""
    s = p.get("scripts") or {}
    redis, mongo, docker = s.get("redis-info", ""), s.get("mongodb-databases", ""), s.get("docker-version", "")
    if re.search(r"\bversion\b", redis, re.I) and "error" not in redis.lower():
        return "Redis"
    if "totalSize" in mongo and "errmsg" not in mongo:
        return "MongoDB"
    if re.search(r"\bversion\b", docker, re.I) and "error" not in docker.lower():
        return "Docker control"
    if re.search(r"authentication:?\s*no\b", s.get("memcached-info", ""), re.I):
        return "Memcached"
    if re.search(r"\bNone \(1\)", s.get("vnc-info", "")):
        return "VNC remote desktop"
    if "anonymous ftp login allowed" in s.get("ftp-anon", "").lower():
        return "FTP"
    if "elasticsearch rest api" in p.get("product", "").lower():
        return "Elasticsearch"
    return None


def judge_port(p: dict, exposed: bool) -> list[Found]:
    """Findings for one open port. ``exposed``: a port forward on the router leads to it."""
    port, name, product = p["port"], p.get("service") or "", p.get("product") or ""
    scripts, where = p.get("scripts") or {}, "open to the internet" if exposed else "open on the network"
    out: list[Found] = []

    def add(rule: str, severity: int, title: str) -> None:
        out.append(Found(rule, str(port), severity, title, {"port": port, "exposed": exposed}))

    open_service = no_password(p)
    if open_service:
        add("no_password", CRIT if exposed else WARN, f"{open_service} without a password on port {port}, {where}")
    if "potentially open proxy" in scripts.get("http-open-proxy", "").lower() or \
            re.search(r"status:\s*open", scripts.get("socks-open-proxy", ""), re.I):
        add("open_proxy", CRIT if exposed else WARN, f"Open proxy on port {port}, {where}")
    seen = " ".join((name if p.get("probed") else "", product, scripts.get("http-title", "")))
    for rule, sev, label, rx in PROGRAMS:
        if rx.search(name if rule == "tor" and p.get("probed") else seen):
            add(rule, sev, f"{label} on port {port}")
            break
    if name == "telnet" and (p.get("probed") or port == 23):
        add("cleartext", CRIT if exposed else WARN, f"Telnet on port {port}, {where}")
    elif name == "ftp" and p.get("probed") and not p.get("tls"):
        add("cleartext", WARN if exposed else NOTICE, f"FTP on port {port}, {where}")
    kind = BY_SERVICE.get(name) if p.get("probed") else None
    kind = kind or (port if port in SENSITIVE and not (p.get("probed") and name in ("http", "ssh")
                                                       and port not in (8006, 9200)) else None)
    if kind and not open_service:
        label, severity = SENSITIVE[kind]
        add("exposed" if exposed else "sensitive", severity if exposed else NOTICE, f"{label} on port {port}, {where}")
    have = version_tuple(p.get("version") or "")
    for prod, fixed, label in OLD:
        # "2.0.8 or later" only says how old it is at most, not that it is old
        if have and prod in product.lower() and have < fixed and "or later" not in p["version"]:
            add("old_version", WARN if exposed else NOTICE, f"Old {label} {p['version'].split()[0]} on port {port}, {where}")
    return out


def judge_host(ports: list[dict]) -> list[Found]:
    """All findings of a machine. The same port on two of its addresses is one finding, the worse of both."""
    best: dict[tuple[str, str], Found] = {}
    for p in ports:
        for f in judge_port(p, bool(p.get("exposed"))):
            old = best.get((f.rule, f.key))
            ips = sorted({*(old.detail["ips"] if old else []), *([p["ip"]] if p.get("ip") else [])})
            if old is None or f.severity > old.severity:
                best[(f.rule, f.key)] = old = f
            old.detail["ips"] = ips
    if any(k[0] == "exposed" for k in best):  # said once, with the worse wording
        best = {k: f for k, f in best.items() if not (k[0] == "sensitive" and ("exposed", k[1]) in best)}
    return sorted(best.values(), key=lambda f: (-f.severity, f.detail["port"]))


def forwards(rules: list[dict]) -> set[tuple[str, int]]:
    """(private address, port) reachable from the internet through the router's port forwards (TCP)."""
    out: set[tuple[str, int]] = set()
    for r in rules:
        if r.get("chain") != "dstnat" or r.get("action") not in ("dst-nat", "netmap") or r.get("disabled") == "true":
            continue
        if r.get("protocol") not in (None, "", "tcp") or not r.get("to-addresses"):
            continue
        ports = r.get("to-ports") or r.get("dst-port") or ""
        for part in str(ports).split(","):
            lo, _, hi = part.partition("-")
            if lo.isdigit() and (not hi or hi.isdigit()):
                for n in range(int(lo), min(int(hi or lo), int(lo) + 2000) + 1):
                    out.add((r["to-addresses"].split("-")[0].split("/")[0], n))
    return out
