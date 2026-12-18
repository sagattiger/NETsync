# Network topology

The **Topology** page (sidebar) draws the network as a live diagram for the NOC:

- **Who is connected to whom.** Devices are linked automatically from what they report over SNMP.
- **Live traffic on each link:** two lanes, one per direction. The moving dots go faster when the link is busier, the
  line gets thicker with more traffic, and the colour shows how much of the port speed is used (green, lime, yellow,
  red). A link whose port is down is red and dashed.
- **Each device** shows its icon with the vendor logo, its hostname and IP, a ring in its state colour (a pulse when
  critical), and red and yellow bubbles with the number of active critical and warning alerts (acknowledged ones
  aren't counted).
- **Proxmox hosts** show how many guests they run. Double-click a host (or **Show guests** in its details) to open
  its VMs and LXC containers; **Network** in the toolbar goes back.
- **Toolbar:**
  - search (Enter centres on the device);
  - turn the physical, logical and virtual layers on and off, and the rate labels;
  - **Auto layout**, **Fit** and **Full screen** for a wall screen.

The diagram reloads every 30 seconds. Link rates come from the interface polls.

## How links are found (no LLDP needed)

At each discovery the `neighbors` module reads these SNMP tables. Each one is optional: a device that doesn't have a
table is skipped.

| Source | MIB | Link |
|---|---|---|
| LLDP | LLDP-MIB `lldpRemTable` (+ management address) | physical, with both ports |
| MikroTik neighbours (MNDP, on by default in RouterOS) | MIKROTIK-MIB `mtxrNeighborTable` | physical |
| CDP | CISCO-CDP-MIB `cdpCacheTable` | physical |
| MAC address tables | BRIDGE-MIB / Q-BRIDGE-MIB `dot1dTpFdb`, `dot1qTpFdb` | physical |
| Subnets on the ports | IP-MIB (already discovered) | logical |
| ARP tables | IP-MIB `ipNetToMediaTable` / `ipNetToPhysicalTable` | logical |
| Proxmox guests | the host's process table (already discovered) | virtual |

Neighbours are matched to NETsync devices by IP address, then MAC address, then name. An ambiguous match (a MAC or
name shared by several devices) is left out rather than guessed. The best source wins:

1. **LLDP, CDP or MikroTik neighbours.**
2. **MAC address table:** a device is plugged into the switch port that learned its MAC with the fewest other MACs
   behind it, so the edge port wins over the uplinks. When two switches are equally close, nothing is drawn.
   - When two or more devices end up on the same port, there must be a switch NETsync doesn't see in between. The
     diagram draws an **unmanaged switch** node (dashed) on that port. Admins can rename it or change its icon.
   - A neighbour reported on a VLAN or bridge interface (MikroTik does this) is moved to the physical port the MAC
     table found for the same pair, and a bridge sharing its MAC with one network card resolves to that card.
3. **Subnets:**
   - two devices on the same subnet (/16 to /31) get a logical link;
   - three or more get a **network node** (a cloud) that they all join, so the diagram doesn't turn into a full mesh;
   - an ARP entry adds a device without a prefix of its own to the subnet it was seen in.
4. A logical link is left out when the same two devices already have a physical one.

Main view: everything except guests whose Proxmox host is known (they are in the host's view). Ignored devices and
virtual devices (probes, CrowdSec, proxies, IP Book) are never shown.

New devices and links appear after the device's next discovery (**Rediscover** on the device page, or the regular
discovery). Turning on LLDP or MNDP on your devices gives the most accurate physical links.

## Editing (admins)

Click **Edit**:

- **Move** devices by dragging them. Positions are saved at once, for everyone.
- **Draw a link:** drag from the cyan dot on a device onto another device, then pick the ports at both ends (a port
  gives the link its live traffic) and an optional label.
- **Delete:** select a link or a device and press Delete.
  - A link you drew is removed.
  - An automatic link or device is **hidden**, so later discoveries don't bring it back.
  - **Restore N deleted** shows them all again.
- **Add node:** for things NETsync doesn't monitor (an upstream provider, an unmanaged switch, a customer site),
  with an icon.
- **Display** (in the details panel): a display name and an icon instead of the automatic one.
- **Reset layout:** forget the saved positions so the view is laid out automatically again.

Viewers and operators see the same diagram read-only. Customer accounts don't have the page.

## Storage and API

Automatic links are not stored: they are built from the last discovery each time the page loads. Only what admins
change is stored:

- `topo_nodes`: positions, hidden devices, custom nodes, names and icons, per view (`main` or `host:<device id>`).
- `topo_links`: links drawn by hand, and automatic links that were deleted (kept hidden).

The neighbour tables of each device are kept on one `topo_nbrs` component: at most 3000 ARP entries and 6000 MAC
table entries per device.

Endpoints under `/api/plugins/topology`:

| Method and path | Who | What |
|---|---|---|
| `GET /view?view=main` | staff | nodes (state, alert counts, guests, icon, position) and links (ports, source, layer, TX/RX bit/s, use %, up) |
| `GET /ports/{device_id}` | staff | ports of a device, to pick link ends |
| `PUT /layout`, `DELETE /layout?view=` | admin | save or forget positions |
| `POST /links`, `DELETE /links?view=&key=` | admin | draw or delete (hide) a link |
| `POST /nodes`, `PATCH /nodes`, `DELETE /nodes?view=&key=` | admin | custom nodes, names and icons, delete (hide) |
| `POST /restore?view=` | admin | show the deleted automatic links and devices again |

## Icons

The device icons (router, switch, firewall, OLT, Proxmox host, server, VM, LXC, access point, network) were made with
Magnific and are stored in `frontend/src/assets/topology/` as SVG. They take the current colour, so they follow the
device state. The vendor logo in the corner comes from Simple Icons, like on the device pages.

## Next

A geographic view of POPs and data centres on OpenStreetMap, with the links between sites (phase 2).

## Map of sites

**Topology → Map** (`/topology/map`) puts your sites, POPs and data centers on an OpenStreetMap map.

- **Where the positions come from:** Settings → Sites. Give each site a type (Site, POP or Data center), a latitude
  and longitude, and pick its devices. A site without a position, or a device without a site, is counted in the note
  at the bottom left.
- **Markers** show the site's worst device state, a pulse when one is critical, and bubbles with the number of
  critical and warning alerts.
- **Lines between sites** are found by themselves: every diagram link whose two devices are at different sites is
  added to the line between those sites, with its traffic both ways and the busiest port's use. A line with a port
  down is red and dashed.
- **Click a site** to see its devices, its links to other sites, and **Open in the diagram**, which shows only that
  site's devices and what they connect to (`/topology?site=<id>`).
- **Admins** can draw a line to another site for links NETsync can't see, such as fibre between POPs or a carrier
  circuit. Drawn lines are violet and dotted.

Map tiles are loaded from tile.openstreetmap.org by each browser that opens the page; NETsync itself sends nothing
there.

