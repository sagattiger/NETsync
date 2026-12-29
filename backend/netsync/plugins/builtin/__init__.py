from netsync import general, housekeeping, probes, reports
from netsync.plugins.base import Plugin
from netsync.plugins.builtin import ai, backups, configs, crowdsec, health, ipbook, latency, proxies, security, topology, wan
from netsync.plugins.builtin.diskio import DiskIoModule
from netsync.plugins.builtin.docker import DockerModule
from netsync.plugins.builtin.host_resources import HostResourcesModule
from netsync.plugins.builtin.interfaces import InterfacesModule
from netsync.plugins.builtin.netstats import NetstatsModule
from netsync.plugins.builtin.notify import EmailChannel, TelegramChannel, WebhookChannel, WorkflowChannel
from netsync.plugins.builtin.proxmox import ProxmoxGuestsModule
from netsync.plugins.builtin.sensors import SensorsModule
from netsync.plugins.builtin.syslog import SyslogService
from netsync.plugins.builtin.system import SystemModule
from netsync.plugins.builtin.ucd import UcdModule
from netsync.tools import builtin as tool_builtin
from netsync.tools.remote import RemotePluginService

BUILTIN_PLUGINS = [
    Plugin(
        name="snmp_core",
        version="0.1.0",
        description="System, interfaces, CPU, memory, storage, sensors, disk I/O and the IP/TCP/UDP/SNMP stack "
                    "via standard MIBs; Proxmox guests and Docker containers",
        modules=[SystemModule(), InterfacesModule(), HostResourcesModule(), UcdModule(), NetstatsModule(),
                 SensorsModule(), DiskIoModule(), ProxmoxGuestsModule(), DockerModule()],
        builtin=True,
    ),
    Plugin(
        name="notifications",
        version="0.1.0",
        description="Email, Telegram, webhook and workflow (n8n, Make, Zapier…) notification channels",
        channels=[EmailChannel(), TelegramChannel(), WebhookChannel(), WorkflowChannel()],
        builtin=True,
    ),
    Plugin(
        name="syslog",
        version="0.1.0",
        description="Syslog receiver (UDP/TCP 514) linked to devices",
        services=[SyslogService()],
        builtin=True,
    ),
    latency.plugin,
    probes.plugin,
    crowdsec.plugin,
    backups.plugin,
    proxies.plugin,
    wan.plugin,
    configs.plugin,
    health.plugin,
    security.plugin,
    topology.plugin,
    ipbook.plugin,
    housekeeping.plugin,
    reports.plugin,
    general.plugin,
    Plugin(
        name="netsync",
        label="Tool hub (MCP)",
        version="1.0.0",
        description="NETsync's read-only AI tools, the MCP server, approvals and container plugins",
        tools=tool_builtin.TOOLS,
        services=[RemotePluginService()],
        builtin=True,
    ),
    ai.plugin,
]
