"""Reverse proxies plugin: sites, backends, requests, errors and certificates of Zoraxy and Traefik, read-only.

Built in like CrowdSec, because it stores time series and raises problems. Docs: docs/PROXIES.md.
"""

from netsync.plugins.base import Plugin
from netsync.plugins.builtin.proxies.service import ProxyService

SETTINGS = [
    {"key": "interval_s", "label": "Read every (seconds)", "type": "number", "min": 60, "max": 3600,
     "help": "How often each proxy is asked for its status."},
    {"key": "timeout_s", "label": "Timeout (seconds)", "type": "number", "min": 3, "max": 30},
    {"key": "attack_detection", "label": "Detect attacks", "type": "bool",
     "help": "Raise a problem when a proxy gets far more requests than it normally does. Needs request numbers: "
             "for Traefik, turn its Prometheus metrics on."},
    {"key": "attack_factor", "label": "Attack from this many times the normal peak", "type": "number", "min": 2, "max": 100,
     "help": "The normal peak is learned from the last 7 days."},
    {"key": "attack_min_rps", "label": "But never below (requests per second)", "type": "number", "min": 1, "max": 100000,
     "help": "Keeps a quiet proxy from raising an alarm for a few visitors. Raise it before a load test or a launch."},
    {"key": "block_auto", "label": "Block attackers automatically", "type": "bool",
     "help": "During an attack, on the MikroTik routers added on the Proxies page. Without a router nothing is blocked."},
    {"key": "block_ip_rps", "label": "Block an address from (requests per second)", "type": "number", "min": 2, "max": 100000,
     "help": "Average of one address since the last read. Many people behind one address (an office, a mobile network) add up."},
    {"key": "block_minutes", "label": "Block for (minutes)", "type": "number", "min": 5, "max": 10080,
     "help": "The router removes the block by itself after this time."},
    {"key": "block_max", "label": "Most addresses blocked at once", "type": "number", "min": 1, "max": 5000},
    {"key": "block_allow", "label": "Never block", "type": "textarea", "placeholder": "203.0.113.0/24",
     "help": "One IPv4 address or network per line: offices, customers, monitoring, a CDN in front of the proxy. Private "
             "addresses, the router's networks and everything in NETsync and IP Book are never blocked anyway."},
]
DEFAULTS = {"interval_s": 120, "timeout_s": 10, "attack_detection": True, "attack_factor": 8, "attack_min_rps": 20,
            "block_auto": True, "block_ip_rps": 10, "block_minutes": 60, "block_max": 200, "block_allow": ""}


def _router():
    from netsync.plugins.builtin.proxies.api import router

    return router


plugin = Plugin(
    name="proxies",
    label="Reverse proxies",
    version="1.0.0",
    description="Zoraxy and Traefik through their APIs (read-only): sites, backends that are down, requests, "
                "server errors, response times and certificates",
    services=[ProxyService()],
    router=_router(),
    settings=SETTINGS,
    defaults=DEFAULTS,
    builtin=True,
)
