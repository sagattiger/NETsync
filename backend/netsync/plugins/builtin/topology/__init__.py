"""Network topology: who is connected to whom, with live traffic and alerts. Docs: docs/TOPOLOGY.md.

Discovery reads neighbour tables over SNMP (neighbors.py); logic.build turns them into links on every read of the
page; admins' edits are stored in topo_nodes and topo_links.
"""

from netsync.plugins.base import Plugin
from netsync.plugins.builtin.topology.neighbors import NeighborsModule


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
    ],
    defaults={"auto_discovery": False},
    hooks={"settings_saved": [_rediscover]},
    router=_router(),
    builtin=True,
)
