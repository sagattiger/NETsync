"""Reverse proxies plugin: sites, backends, requests, errors and certificates of Zoraxy and Traefik, read-only.

Built in like CrowdSec, because it stores time series and raises problems. Docs: docs/PROXIES.md.
"""

from netsync.plugins.base import Plugin
from netsync.plugins.builtin.proxies.service import ProxyService

SETTINGS = [
    {"key": "interval_s", "label": "Read every (seconds)", "type": "number", "min": 60, "max": 3600,
     "help": "How often each proxy is asked for its status."},
    {"key": "timeout_s", "label": "Timeout (seconds)", "type": "number", "min": 3, "max": 30},
]
DEFAULTS = {"interval_s": 120, "timeout_s": 10}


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
