# NETsync

Self-hosted SNMP network monitoring. It combines Observium's device-first pages (every device and
its components on one page with tabs) with CheckMK's monitoring model (OK / WARN / CRIT / UNKNOWN
service states, threshold rules, problem views, acknowledgements, downtimes and notifications).

> Status: **milestone 1, early development.** The architecture and core features are in place,
> but they haven't been tested against real devices yet.

## Features (milestone 1)

- **SNMP v1 / v2c / v3** discovery and polling (async, 64 devices in parallel by default)
- **Vendor / OS detection**: Cisco IOS/IOS-XE/NX-OS/ASA, MikroTik, Fortinet, Palo Alto, Juniper,
  Arista, Aruba/HPE, Ubiquiti, VMware ESXi, pfSense/OPNsense, Windows, Linux, Proxmox, FreeBSD
- **Device pages**: Overview, Ports (traffic, packets, errors, utilization), Health (processor, memory,
  storage, disk I/O, temperature, fan speed), Graphs, Services, Latency, Syslog, Events, Settings
- **Linux host metrics** over plain SNMP: CPU model and cores, load, detailed memory and swap, sensors,
  disk I/O, IP/TCP/UDP/SNMP statistics, see [docs/HOST-METRICS.md](docs/HOST-METRICS.md). Intel Optane swap
  detection: [docs/OPTANE-SWAP.md](docs/OPTANE-SWAP.md). TCP retransmissions by type:
  [docs/TCP-RETRANSMITS.md](docs/TCP-RETRANSMITS.md)
- **Reverse proxies** (Zoraxy, Traefik): sites, backends, requests, certificates, attack detection, see [docs/PROXIES.md](docs/PROXIES.md)
- **WAN links**: the internet links of a MikroTik router side by side, failover history and alerts, see [docs/WAN.md](docs/WAN.md)
- **Server health**: wrong clocks, failing disks, restarts after a power cut or crash, and what came back after an
  outage, see [docs/SERVER-HEALTH.md](docs/SERVER-HEALTH.md)
- **Security**: nightly port scan with nmap, and signs of spam, attacks, torrents or malware in a MikroTik router's
  connections, see [docs/SECURITY.md](docs/SECURITY.md)
- **Router configs**: daily encrypted copies of MikroTik configurations, what changed, and alerts, see
  [docs/ROUTER-CONFIGS.md](docs/ROUTER-CONFIGS.md)
- **Network topology**: a live diagram built without LLDP (MikroTik neighbours, MAC address and ARP tables,
  subnets, Proxmox guests), traffic on every link, alert bubbles, editable by admins, see [docs/TOPOLOGY.md](docs/TOPOLOGY.md)
- **Housekeeping**: every poll for 30 days, hourly averages for 1 year, daily averages for 5 years,
  compression, and adjustable retention for graphs, syslog and events (Setup → Housekeeping)
- **Service states and threshold rules** in the CheckMK style (per check, device group and item regex,
  with priorities), plus a problems dashboard and live updates over websocket
- **Alerts**: email, Telegram, webhook; acknowledgements; scheduled downtimes
- **Outside alert**: a signal every minute to a service outside your network, which warns you when NETsync itself is
  down, see [docs/OUTSIDE-ALERT.md](docs/OUTSIDE-ALERT.md)
- **IP Book**: networks, IPs and what uses each one, learned from discovery, pinged, with optional alerts,
  encrypted admin-only passwords and a spreadsheet import, see [docs/IPBOOK.md](docs/IPBOOK.md)
- **Syslog receiver** (UDP/TCP 514, RFC 3164 + RFC 5424) that links messages to devices
- **SmokePing-style latency**: RTT min/avg/max, jitter, packet loss
- **Users, roles** (admin / operator / viewer) and **device groups** that limit what each user sees; **customer accounts** with their own dashboards and Home page ([docs/USERS.md](docs/USERS.md))
- **SSH terminal** in the browser: each user gets their own account on each Linux server, with rights from their
  groups (read-only, read and write, full), removed from every server when the user is removed, see
  [docs/TERMINAL.md](docs/TERMINAL.md)
- **Plugin store**: install container plugins with one click (Setup → Plugin store), see
  [docs/PLUGIN-PROTOCOL.md](docs/PLUGIN-PROTOCOL.md)
- **Plugin system**: everything above is a plugin, see [docs/PLUGINS.md](docs/PLUGINS.md)
- **Cluster ready**: every poller is a *node*. Today one node runs next to the panel; later many
  nodes can report to one central panel.

## Stack

| Part | Tech |
|---|---|
| API | Python 3.12, FastAPI, SQLAlchemy (async) |
| Poller / collectors | asyncio, pysnmp 7, icmplib |
| Storage | PostgreSQL 16 + TimescaleDB (metrics, syslog and state history as hypertables with retention) |
| Queue / live events | Redis |
| UI | React 18, TypeScript, Tailwind, ECharts |

Metrics go into a TimescaleDB hypertable instead of RRD files. Retention is configurable
(metrics 90 days, syslog 30 days and state history 1 year by default), and backups are a plain
`pg_dump`.

## Quick start (Docker)

```bash
git clone https://github.com/sagattiger/NETsync.git
cd NETsync
cp .env.example .env        # set POSTGRES_PASSWORD and NETSYNC_SECRET_KEY
. scripts/version.sh       # version and commit for the About page
docker compose up -d --build
docker compose logs api | grep "initial user"   # one-time admin password
```

Open `http://<host>:8080`, log in as `admin`, add a device, and the first discovery runs immediately.

For deploying to a Proxmox LXC container, see [docs/DEPLOY-LXC.md](docs/DEPLOY-LXC.md). Updating is a button on the
About page, or `sh scripts/update.sh` ([details](docs/DEPLOY-LXC.md#updating)).

## Layout

```
backend/netsync/
  api/            REST API + websocket
  plugins/        plugin API, registry, built-in plugins
    builtin/      system, interfaces, host_resources, syslog, latency, notify
  poller/         discovery/poll pipeline + node worker
  rules/          threshold engine
  snmp/           pysnmp wrapper + vendor profiles
  alerting.py     downtimes, acks, notification dispatch
frontend/         React UI
mibs/             vendor MIB folders
docs/             architecture, plugins, deployment
```

## Development

```bash
# backend
cd backend && python -m venv .venv && . .venv/bin/activate && pip install -e .[dev]
docker compose up -d db redis
NETSYNC_DATABASE_URL=postgresql+asyncpg://netsync:<pw>@localhost:5432/netsync netsync-api
netsync-worker
pytest

# frontend (proxies /api to localhost:8000)
cd frontend && npm install && npm run dev
```

## Roadmap

- **M2**: YAML vendor definitions (CPU/memory/sensors per vendor), ENTITY-SENSOR / vendor health
  sensors, MIB compiler + SNMP browser, SNMP traps, database migrations (Alembic)
- **M3**: NetFlow / sFlow / IPFIX collector, config backups (RANCID/Oxidized style), Docker container monitoring
- **M4**: Cluster mode: remote nodes, central panel, node-to-panel API with tokens
