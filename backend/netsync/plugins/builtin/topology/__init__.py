"""Network topology: who is connected to whom, with live traffic and alerts. Docs: docs/TOPOLOGY.md.

Discovery reads neighbour tables over SNMP (neighbors.py); logic.build turns them into links on every read of the
page; admins' edits are stored in topo_nodes and topo_links.
"""

from netsync.plugins.base import Plugin
from netsync.plugins.builtin.topology.neighbors import NeighborsModule
from netsync.plugins.builtin.topology.site_alerts import SiteAlertsService


def _router():
    from netsync.plugins.builtin.topology.api import router

    return router


async def _rediscover(session, config) -> str | None:
    """Discovery was turned on: read the neighbour tables now instead of at the next regular discovery."""
    if not config.get("auto_discovery"):
        return None
    from sqlalchemy import select

    from netsync.models import Device, monitored, real_device
    from netsync.poller.worker import enqueue_job

    ids = list(await session.scalars(select(Device.id).where(real_device(), monitored())))
    for i in ids:
        await enqueue_job(i, "discover")
    return f"Rediscovering {len(ids)} devices"


plugin = Plugin(
    name="topology",
    label="Topology",
    version="1.0.0",
    description="Network diagram built from LLDP, CDP, MikroTik neighbours, MAC address and ARP tables and subnets, "
                "with live traffic and alerts; admins can edit it",
    modules=[NeighborsModule()],
    settings=[
        {"key": "auto_discovery", "label": "Discover devices and links", "type": "bool",
         "help": "Put every monitored device on the diagram and find the links between them (LLDP, CDP, MikroTik "
                 "neighbours, MAC and ARP tables, subnets). Off: the diagram holds the devices an admin adds. The "
                 "guests of a Proxmox host are always found."},
        {"key": "weather", "label": "Weather on the map", "type": "bool",
         "help": "Forecast, warnings, fires and floods around your sites. The position of each site, rounded to about "
                 "1 km, is sent to MET Norway for its forecast."},
        {"key": "weather_contact", "label": "Contact for the weather service", "type": "text",
         "help": "Optional: your website or a company email. MET Norway asks for one, so it can warn you instead of "
                 "blocking you if something goes wrong. Sent with each forecast request."},
        {"key": "weather_alerts", "label": "Alerts for sites", "type": "bool",
         "help": "Problems and notifications for what can hurt a site: power cuts (all its devices unreachable, or a "
                 "warning of power cuts), heavy rain, wind, thunderstorms, official warnings, fires and floods. Needs "
                 "Weather on the map. Each site with a position gets a '<site> (site)' entry with these services."},
        {"key": "weather_alert_level", "label": "Alert from", "type": "select",
         "options": [["1", "Yellow (level 1): moderate rain, thunderstorms, potential danger"],
                     ["2", "Orange (level 2): heavy rain, strong wind, danger"],
                     ["3", "Red (level 3) only: very heavy rain, great danger, power cut"]],
         "help": "Red is always critical; the levels from this one up are warnings."},
    ],
    defaults={"auto_discovery": False, "weather": False, "weather_contact": "", "weather_alerts": False,
              "weather_alert_level": "2"},
    services=[SiteAlertsService()],
    hooks={"settings_saved": [_rediscover]},
    router=_router(),
    builtin=True,
)
