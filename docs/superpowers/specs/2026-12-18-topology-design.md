# Network topology: design

## Why

NOC teams need to see the network, not a list: what is connected to what, how much traffic flows on each link right
now, and where the problems are. This is a page that stays open on a NOC screen.

## Goals

1. A live diagram of the physical and logical network. Clicking a Proxmox node opens its virtual machines and LXC
   containers.
2. Every link shows the traffic right now (TX and RX, animated in each direction). Every device shows its hostname, IP
   address, state, and a bubble with the number of active critical and warning alerts.
3. Device icons: router, switch, firewall, server, OLT, Proxmox node, VM, LXC, Docker, plus a generic one. One
   consistent set made with Magnific, with the vendor logo NETsync detects over SNMP inside each icon.
4. A grid background with thin grey lines.
5. NETsync detects devices and links and builds the topology automatically. Admins can edit it, draw.io style: move,
   add and remove devices, add and delete links. Their edits survive every rediscovery.
6. A clean, minimal, professional, futuristic dark NOC look.
7. Phase 2: a geographic map of POPs and data centers on OpenStreetMap.

## Non-goals

- No configuration is ever pushed to devices: SNMP stays read-only.
- No live packet capture or NetFlow.
- LLDP doesn't have to be turned on: none of the devices has it today, so discovery must work without it.

## How links are found

At each discovery, a new `neighbors` module reads these SNMP tables (each one is optional; a device that doesn't
answer one is skipped quietly):

| Source | MIB | Gives | Kind of link |
|---|---|---|---|
| LLDP | LLDP-MIB `lldpRemTable` | neighbour name, port, chassis MAC | physical |
| MikroTik neighbours (MNDP, on by default) | MIKROTIK-MIB `mtxrNeighborTable` | neighbour IP, MAC, identity, local interface | physical |
| CDP | CISCO-CDP-MIB `cdpCacheTable` | neighbour name, IP, port | physical |
| MAC address table | BRIDGE-MIB / Q-BRIDGE-MIB `dot1dTpFdb`, `dot1qTpFdb` | which switch port a MAC is seen on | physical (edge ports only) |
| ARP table | IP-MIB `ipNetToMediaTable` / `ipNetToPhysicalTable` | IP and MAC seen on each interface | logical |
| Interface addresses | already discovered (port `ipv4` with prefix) | which subnets each device is on | logical |

Each neighbour (IP, MAC or name) is matched to a NETsync device through its addresses, port MACs and hostnames.

A pure function `build()` turns the observations into links, with the best source winning:

1. LLDP, CDP or MikroTik neighbour: a physical link with both ports.
2. A MAC address table entry: device B's MAC is the only one learned on switch A's port X, so it's a physical link
   A:X–B.
3. A point-to-point subnet (/30, /31, or /32 pairs) shared by two devices: a logical link between those two ports.
4. ARP and shared LAN subnets: each subnet with three or more members becomes a **network node** (a subnet cloud)
   that its members connect to. Without it the diagram would turn into a full mesh.
5. Proxmox guests are children of their host, through `hypervisor_id`, which NETsync already knows.

Every link records its source (`lldp`, `mndp`, `cdp`, `fdb`, `subnet`, `arp`, `proxmox`, `manual`), shown in its
details.

## Storage (new tables, through `create_all`)

- Raw observations: kept on one `topo_nbrs` component per device (built: the existing component machinery replaces a
  separate `topo_neighbors` table; automatic links are built on every read, never stored).
- `topo_links`: one row per link: both ends (device and optional port), `source`, `auto` or `manual`, `hidden` (an
  admin deleted an auto link, so it stays deleted), and a label.
- `topo_nodes`: node layout and custom nodes: device (or none for a custom node such as "ISP upstream" or a device
  without SNMP), x and y, `hidden`, icon override, label, and which view it belongs to (main, or a Proxmox host's
  view).

Edits by admins always win over discovery. Discovery only adds or updates auto links and never brings back a hidden
one.

## API (plugin `topology`, built-in)

- `GET /topology?view=main|host:<id>` (staff, limited to the devices they may see through `device_scope`; customer accounts are refused):
  - nodes: id, device, hostname, IP, type and icon, vendor, state, critical and warning alert counts, guest count,
    x and y;
  - links: both ends with port names, source, oper state, TX and RX in bits per second, and use in percent of the port
    speed, from the latest interface poll.
- `PUT /topology/layout` (admin): save node positions.
- `POST` and `DELETE /topology/links` and `/topology/nodes` (admin): add and remove links and nodes. Deleting an auto
  link hides it.
- `POST /topology/restore` (admin): show deleted automatic links and nodes again. (No rebuild endpoint is needed:
  links are built on every read.)

The page refreshes the live numbers every 30 seconds (link rates come from the interface polls).

## Page

- A new **Topology** item in the sidebar. Diagram with `@xyflow/react` (React Flow, MIT); automatic first layout with
  `@dagrejs/dagre` (MIT).
- **Node**: Magnific icon (SVG, in `frontend/src/assets/topology/`), the vendor logo (existing `VendorLogo`) in a
  corner badge, hostname, IP, a ring in the state colour with a soft glow when CRIT, and red and yellow bubbles with
  the alert counts. Proxmox nodes show their guest count; double-clicking opens the host's view (breadcrumb back).
- **Link**: two lanes with dots moving in each direction (TX and RX). Width follows the traffic (log scale) and colour
  follows the use (green, yellow, red). A down link is red and dashed. Hovering shows ports, rates, use and source.
- **Background**: line grid in thin grey.
- **Toolbar**: search, layer filters (physical, logical, virtual), auto-layout, fit to screen, full screen, minimap.
  For admins, an **Edit** switch: drag to connect ports, Delete key, add a device from a list, add a custom node, save.
- Dark NOC theme, readable from a distance.

## Phase 2: geographic map

Leaflet (BSD) with OpenStreetMap tiles. Sites (POP, data center) from the existing **Sites** with their positions, a
state ring and alert bubbles, and links between sites built from device links that cross sites, with the live traffic.
Clicking a site opens the topology filtered to it.

## Checks

- Unit tests: each SNMP table parser with fake walks, `build()` (every source, priority, network nodes, hidden links
  that stay hidden, manual links), and the API (roles, customer scope, edits).
- The browser with fake data: layout, animations, bubbles, editing, drill-down.
- After deploy, a real discovery: report how many links each source found.

## Left to the builder

The exact colours and animation speeds, the dagre settings, and the OIDs of the MikroTik neighbour columns, checked
against MIKROTIK-MIB before use.
