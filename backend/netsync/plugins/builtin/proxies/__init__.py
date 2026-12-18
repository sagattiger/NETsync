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
]
DEFAULTS = {"interval_s": 120, "timeout_s": 10, "attack_detection": True, "attack_factor": 8, "attack_min_rps": 20}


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
