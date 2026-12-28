"""WAN links plugin: the internet links of a MikroTik router side by side (state, active link, latency, loss, traffic),
the history of failovers and outages, and alerts. Built in because it writes services, metrics and alerts.
Docs: docs/WAN.md.
"""

from netsync.plugins.base import Plugin
from netsync.plugins.builtin.wan.service import WanService

SETTINGS = [
    {"key": "links", "label": "Links", "type": "textarea", "section": "Links",
     "placeholder": "pppoe-isp1 = Main fibre\nether2 = Backup",
     "help": "One per line: the router's interface = a name. The first is the main link, the others are backups."},
    {"key": "router", "label": "Router", "type": "text", "section": "Links",
     "help": "Name of a MikroTik router added under Proxies → Blocking on MikroTik (its sign-in is reused, only to read). "
             "Empty = the first one."},
    {"key": "interval_s", "label": "Read every (seconds)", "type": "number", "min": 30, "max": 600, "section": "Links"},
    {"key": "warn_loss", "label": "Warning from packet loss (%)", "type": "number", "min": 0, "max": 100,
     "section": "Alerts", "help": "0 = never. Needs Netwatch checks on the router, see docs/WAN.md."},
    {"key": "warn_rtt", "label": "Warning from latency (ms)", "type": "number", "min": 0, "max": 10000,
     "section": "Alerts", "help": "0 = never."},
]
DEFAULTS = {"links": "", "router": "", "interval_s": 30, "warn_loss": 20, "warn_rtt": 0}


def _validate(cfg: dict) -> None:
    from netsync.plugins.builtin.wan.logic import parse_links

    parse_links(cfg.get("links"))


def _router():
    from netsync.plugins.builtin.wan.api import router

    return router


plugin = Plugin(
    name="wan",
    label="WAN links",
    version="1.0.0",
    description="Internet links of a MikroTik router: active link, latency, loss, traffic, failover history and alerts",
    services=[WanService()],
    router=_router(),
    settings=SETTINGS,
    defaults=DEFAULTS,
    validate=_validate,
    actions=[{"id": "run", "label": "Read now", "method": "POST", "path": "/run"}],
    builtin=True,
)
