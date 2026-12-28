"""Router configs plugin: a daily copy of every MikroTik router's configuration, what changed between two copies, and
an alert when something changed or a copy is late. Built in because it writes services and alerts.
Docs: docs/ROUTER-CONFIGS.md.
"""

from netsync.plugins.base import Plugin
from netsync.plugins.builtin.configs.service import ConfigsService

SETTINGS = [
    {"key": "interval_h", "label": "Save every (hours)", "type": "number", "min": 1, "max": 168, "section": "Copies",
     "help": "A new version is kept only when the configuration changed."},
    {"key": "keep", "label": "Versions kept per router", "type": "number", "min": 10, "max": 1000, "section": "Copies"},
    {"key": "alert_change", "label": "Alert when a configuration changed", "type": "bool", "section": "Alerts",
     "help": "One notification per change, with the parts that changed (never their values)."},
]
DEFAULTS = {"interval_h": 24, "keep": 100, "alert_change": True}


def _router():
    from netsync.plugins.builtin.configs.api import router

    return router


plugin = Plugin(
    name="configs",
    label="Router configs",
    version="1.0.0",
    description="Daily copy of the configuration of MikroTik routers, with the changes between versions and alerts",
    services=[ConfigsService()],
    router=_router(),
    settings=SETTINGS,
    defaults=DEFAULTS,
    actions=[{"id": "run", "label": "Save now", "method": "POST", "path": "/run"}],
    builtin=True,
)
