"""Server health plugin: wrong clocks, time sync, failing disks, restarts after a power cut or crash, and what came back
after an outage. Docs: docs/SERVER-HEALTH.md.
"""

from netsync.plugins.base import Plugin
from netsync.plugins.builtin.health.checks import HealthModule
from netsync.plugins.builtin.health.outages import OutagesService


def _router():
    from netsync.plugins.builtin.health.api import router

    return router


plugin = Plugin(
    name="health",
    label="Server health",
    version="1.0.0",
    description="Clocks, time sync, disk health and restarts of servers and routers, and what came back after an outage",
    modules=[HealthModule()],
    services=[OutagesService()],
    router=_router(),
    builtin=True,
)
