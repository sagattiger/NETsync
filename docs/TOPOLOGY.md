# Network topology

The **Topology** page (sidebar) draws the network as a live diagram for the NOC:

- **You choose what is on it.** The diagram starts empty: an admin adds devices and draws the links, or turns
  **Discovery** on and NETsync adds every device and the links it finds (see below). The guests of a Proxmox host are
  always found by themselves.
- **One link is one line.** The line shows what the cable is, and dots on it show the live traffic: white one way, cyan
  the other, faster when the link is busier. See *Links* below.
- **Each device** shows its icon with the vendor logo, its hostname and IP, a ring in its state colour (a pulse when
  critical), and red and yellow bubbles with the number of active critical and warning alerts (acknowledged ones
  aren't counted). Below it are the apps and services that run on it.
- **Proxmox hosts** show how many guests they run. Double-click a host (or **Show guests** in its details) to open
  its VMs and LXC containers; **Network** in the toolbar goes back.
- **Toolbar:**
  - search (Enter centres on the device);
  - turn the physical, logical and virtual layers on and off, the rate labels, and the port names and IP addresses;
  - **Auto layout**, **Fit** and **Full screen** for a wall screen.

The diagram reloads every 30 seconds. Link rates come from the interface polls.

## Links

| What you see | Meaning |
|---|---|
| Colour and thickness | speed of one cable: 10M, 100M, 1G, 2.5G, 5G, 10G, 25G, 40G, 100G, 400G (the legend lists them) |
| Plain line | copper |
| Bright core with a glow | fiber |
| Braided line | DAC / twinax |
| Dots | wireless |
| 2 or more parallel lines | a bond (LACP / LAG) of that many cables |
| Thin dashed / dotted | logical link / guest on its host |
| Red dashed | a port is down |

- **Shape:** straight, curved or right angles.
- **Automatic values:** the speed comes from the port. The cable type is guessed from the port name and type (SNMP
  doesn't report it), so correct it where the guess is wrong. Bonds come from IEEE8023-LAG-MIB or ifStackTable.
- **Bubbles on a link:** `HALF DUPLEX` (EtherLike-MIB), `ERR` and `DISC` with errors and discards per second.
- **`FRAG` bubble on a device:** it keeps splitting or joining IP packets (blue), or fails to (yellow). SNMP counts fragments per device, not
  per port, so it can't be shown on a link.

Duplex and bonds are read at discovery, so they appear after the device's next one.

## Discovery (off by default)

**Edit → Discovery** (or Settings → Plugins → Topology) turns it on for the whole diagram. While it is off, NETsync
doesn't read the neighbour, MAC address and ARP tables, and the diagram keeps only the devices you added or moved and
the links you drew. On the map, lines between sites then come from links drawn by hand.

### How links are found (no LLDP needed)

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

With discovery on, the main view has everything except guests whose Proxmox host is known (they are in the host's
view, and can be added to the main view by hand). Ignored devices and
virtual devices (probes, CrowdSec, proxies, IP Book) are never shown.

New devices and links appear after the device's next discovery (**Rediscover** on the device page, or the regular
discovery). Turning on LLDP or MNDP on your devices gives the most accurate physical links.

## Editing (admins)

Click **Edit**:

- **Add device:** pick monitored devices from the list. **Add other node** is for things NETsync doesn't monitor (an
  upstream provider, an unmanaged switch, a customer site).
- **Move** devices by dragging them. They snap to the 16 px grid and are saved at once, for everyone.
- **Draw a link:** drag from the cyan dot on a device onto another device, then pick the ports at both ends (a port
  gives the link its live traffic), the cable type, speed, shape, bonding and a label.
- **Change a link:** click it. Empty fields go back to the automatic value.
- **Delete:** click a device or a link, then **Remove from diagram**, **Delete link**, **Delete selected** or the
  Delete key.
  - A link or node you added by hand is removed for good.
  - An automatic link or a device is **hidden**, so later discoveries don't bring it back.
  - **Restore N deleted** shows them all again.

Admins can also change these in a device's details, without Edit:

- **Interfaces and VLANs:** the addresses NETsync learned, and those you add: interface, VLAN and IP address. They are
  shown at that port's end of the link.
- **Apps and services:** what runs on a VM, container or any device, with a logo. The device's main app comes from its
  own settings.
- **Display** (in the details panel): a display name and an icon instead of the automatic one.
- **Reset layout:** forget the saved positions so the view is laid out automatically again.

Viewers and operators see the same diagram read-only. Customer accounts don't have the page.

## Storage and API

Automatic links are not stored: they are built from the last discovery each time the page loads. Only what admins
change is stored:

- `topo_nodes`: positions, hidden devices, custom nodes, names and icons, per view (`main` or `host:<device id>`).
- `topo_links`: links drawn by hand, the look of any link, and automatic links that were deleted (kept hidden).
- `topo_meta`: apps and interface addresses of a device or node, the same in every view.

The neighbour tables of each device are kept on one `topo_nbrs` component: at most 3000 ARP entries and 6000 MAC
table entries per device.

Endpoints under `/api/plugins/topology`:

| Method and path | Who | What |
|---|---|---|
| `GET /view?view=main` | staff | nodes (state, alert counts, guests, icon, position) and links (ports, addresses, source, layer, cable, issues, TX/RX bit/s, use %, up) |
| `GET /ports/{device_id}` | staff | ports of a device, to pick link ends |
| `PUT /layout`, `DELETE /layout?view=` | admin | save or forget positions |
| `GET /devices`, `POST /devices` | admin | devices that aren't on the diagram; add some |
| `PUT /discovery` | admin | turn discovery on or off |
| `PUT /meta` | admin | apps and interface addresses of a device or node |
| `PATCH /links` | admin | change the look, label and ports of a link |
| `POST /links`, `DELETE /links?view=&key=` | admin | draw or delete (hide) a link |
| `POST /nodes`, `PATCH /nodes`, `DELETE /nodes?view=&key=` | admin | custom nodes, names and icons, delete (hide) |
| `GET /weather` | staff | forecast and risks per site, warnings, fires, disasters |
| `PUT /weather` | admin | turn the weather on the map on or off |
| `POST /restore?view=` | admin | show the deleted automatic links and devices again |

## Icons

The device icons (router, switch, firewall, OLT, Proxmox host, server, VM, LXC, access point, network) were made with
Magnific and are stored in `frontend/src/assets/topology/` as SVG. They take the current colour, so they follow the
device state. The vendor logo in the corner comes from Simple Icons, like on the device pages.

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

### Weather

**Map → Weather** shows what the weather is doing to your sites. It is off until an admin turns it on. Each person picks
the layers they want to see.

| Layer | Source | How fresh |
|---|---|---|
| Forecast, wind, rain and snow at each site | MET Norway | next 12 hours, renewed every 30 minutes or more |
| Official warnings (storms, heavy rain, wind…) | INMET, Brazil only | 10 minutes |
| Storm clouds | NASA GIBS: GOES and Himawari satellites (Americas, Asia and Pacific) | about 30-60 minutes |
| Rain | NASA GIBS: GPM IMERG satellite estimate, worldwide | several hours old: the menu shows how many |
| Snow cover | NASA GIBS: VIIRS | yesterday's picture |
| Floods and cyclones | GDACS, worldwide | 30 minutes |
| Fires | INPE, South America (last 3 hours); GDACS, large fires worldwide | 10 minutes |

Each site shows its weather now, and an icon with a yellow, orange or red border when there is a risk:

| Risk | Yellow | Orange | Red |
|---|---|---|---|
| Rain in one of the next 12 hours | 7 mm | 15 mm | 30 mm |
| Snow in the next 12 hours | 2 cm | 10 cm | 20 cm |
| Wind (10-minute average) | 45 km/h | 62 km/h | 90 km/h |
| Fire seen nearby | 25 km | 10 km | 3 km |
| INMET warning covering the site | Perigo Potencial | Perigo | Grande Perigo |
| GDACS event (flood 100 km, fire 50 km, cyclone 300 km) | green | orange | red |
| Power | - | its only device is unreachable | all its devices are unreachable |

**Power cuts:** there is no public feed of them, so NETsync looks at your own devices. When every monitored device of a
site is unreachable, the site is marked as a possible power cut or lost uplink. Warnings that mention power cuts say so.

These are hints on the map; they don't raise problems or send notifications.

**Privacy:** only MET Norway is told where your sites are, rounded to 2 decimals (about 1 km). The NETsync server asks for
the data and keeps it in Redis; the NASA pictures are loaded by each browser. MET Norway asks for a contact: you can set
one in Settings → Plugins → Topology.

## Alerts for sites

Settings → Plugins → Topology → **Alerts for sites** (needs *Weather on the map*). Every site with a position gets a
virtual device **"&lt;site&gt; (site)"** with seven services, checked every 10 minutes from the same data as the map
(`netsync/plugins/builtin/topology/site_alerts.py`):

| Service | From |
|---|---|
| Power | all the site's monitored devices unreachable (power cut or lost uplink), or an INMET warning that mentions power cuts |
| Rain and snow | MET Norway forecast, next 12 h: 7 / 15 / 30 mm/h (levels 1 / 2 / 3) |
| Wind | forecast wind 45 / 62 / 90 km/h, or a GDACS cyclone nearby |
| Thunderstorms | thunder in the forecast (level 1) |
| Weather warning | INMET warnings covering the site (potential danger / danger / great danger = 1 / 2 / 3) |
| Fire nearby | INPE fires within 25 km in the last 3 h (10 / 3 km = levels 2 / 3), GDACS wildfires |
| Flood | GDACS floods within 100 km |

Level 3 is CRIT; levels from **Alert from** up (default orange, level 2) are WARN; lower ones stay OK with their
text. Problems, notifications (problem type *Sites: power, weather, fires, floods*), downtimes and acknowledgements
work as for any other service. There is no free real-time feed of power cuts in Brazil, so a power cut is seen
through the site's own devices going dark or an official warning. Turning the setting off removes the site entries.
