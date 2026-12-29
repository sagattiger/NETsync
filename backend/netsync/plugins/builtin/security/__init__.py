"""Security plugin: open ports of your devices and IP Book addresses (scanned by the nmap container plugin), signs of
abuse in the router's connections, findings and alerts. Built in because it writes services and alerts.
Docs: docs/SECURITY.md.
"""

from netsync.plugins.base import Plugin
from netsync.plugins.builtin.security.service import SecurityService

SETTINGS = [
    {"key": "scan", "label": "Scan ports every night", "type": "bool", "section": "Port scan",
     "help": "Needs the Nmap scanner from the Plugin store. Scans devices and live addresses inside your IP Book networks."},
    {"key": "scan_hour", "label": "Start at (hour, 0-23)", "type": "number", "min": 0, "max": 23, "section": "Port scan"},
    {"key": "scan_days", "label": "Every (days)", "type": "number", "min": 1, "max": 30, "section": "Port scan"},
    {"key": "ports", "label": "Ports", "type": "select", "section": "Port scan",
     "options": [["common", "The 1000 most used, plus risky ones"], ["all", "All 65535 (takes hours)"]]},
    {"key": "rate", "label": "Connections per second", "type": "number", "min": 10, "max": 2000, "section": "Port scan",
     "help": "Lower is gentler for small routers."},
    {"key": "exclude", "label": "Never scan", "type": "textarea", "section": "Port scan",
     "placeholder": "10.0.0.5\n10.0.9.0/24", "help": "One address or network per line."},
    {"key": "traffic", "label": "Watch the router's connections", "type": "bool", "section": "Traffic",
     "help": "Reads the open connections of a MikroTik router. Only addresses, ports and counters, never content."},
    {"key": "router", "label": "Router", "type": "text", "section": "Traffic",
     "help": "Name of a MikroTik router added under Proxies → Blocking on MikroTik (its sign-in is reused, only to read). "
             "Empty = the first one."},
    {"key": "interval_s", "label": "Read every (seconds)", "type": "number", "min": 30, "max": 600, "section": "Traffic"},
    {"key": "customers", "label": "Customer networks", "type": "textarea", "section": "Traffic",
     "placeholder": "10.0.50.0/24", "help": "One per line. Also warns when a machine there tries management ports of your "
                                            "other networks."},
    {"key": "flood_mbps", "label": "Flood from (Mbit/s)", "type": "number", "min": 5, "max": 100000, "section": "Traffic",
     "help": "One-way traffic from one machine to one outside address."},
    {"key": "lists", "label": "Compare with public threat lists", "type": "bool", "section": "Traffic",
     "help": "Downloads the Spamhaus DROP, abuse.ch botnet and Tor relay lists once a day. Nothing about your network is sent."},
    {"key": "alerts", "label": "Send alerts", "type": "bool", "section": "Alerts",
     "help": "Off: findings are only shown on the Security page. Notices never send alerts."},
    {"key": "keep_days", "label": "Keep closed findings (days)", "type": "number", "min": 1, "max": 365, "section": "Alerts"},
]
DEFAULTS = {"scan": True, "scan_hour": 3, "scan_days": 1, "ports": "common", "rate": 150, "exclude": "", "traffic": True,
            "router": "", "interval_s": 60, "customers": "", "flood_mbps": 50, "lists": True, "alerts": True,
            "keep_days": 90}


def _validate(cfg: dict) -> None:
    from netsync.plugins.builtin.security.targets import networks

    networks(cfg.get("exclude"))
    networks(cfg.get("customers"))


def _router():
    from netsync.plugins.builtin.security.api import router

    return router


plugin = Plugin(
    name="security",
    label="Security",
    version="1.0.0",
    description="Weak or forbidden services on your network, and machines that send spam, attack others or share files",
    services=[SecurityService()],
    router=_router(),
    settings=SETTINGS,
    defaults=DEFAULTS,
    validate=_validate,
    builtin=True,
)
