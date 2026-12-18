"""Network topology: who is connected to whom, with live traffic and alerts. Docs: docs/TOPOLOGY.md.

Discovery reads neighbour tables over SNMP (neighbors.py); logic.build turns them into links on every read of the
page; admins' edits are stored in topo_nodes and topo_links.
"""

from netsync.plugins.base import Plugin
from netsync.plugins.builtin.topology.neighbors import NeighborsModule


def _router():
    from netsync.plugins.builtin.topology.api import router

    return router


plugin = Plugin(
    name="topology",
    label="Topology",
    version="1.0.0",
    description="Network diagram built from LLDP, CDP, MikroTik neighbours, MAC address and ARP tables and subnets, "
                "with live traffic and alerts; admins can edit it",
    modules=[NeighborsModule()],
    router=_router(),
    builtin=True,
)
