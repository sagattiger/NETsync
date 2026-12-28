# WAN links

The internet links of a MikroTik router (RouterOS 7.1+) side by side: which one carries the traffic, latency, packet
loss, traffic, the history of failovers and outages, and alerts. NETsync only **reads** the router; the failover itself
is the router's job.

## Set it up

1. Add the router under **Proxies → Blocking on MikroTik** (its sign-in is reused) and as a normal device under
   **Devices**: graphs and alerts are kept on that device. It is found by the address in the router's URL.
2. Open **WAN links → Settings** and list the links, the main one first, one per line:

   ```
   pppoe-isp1 = Main fibre
   pppoe-isp2 = Backup
   ```
3. Add the **WAN links** widget to a dashboard if you want it there.

## Latency and loss: Netwatch

RouterOS measures them. A Netwatch check of type ICMP counts for a link when its host has a static `/32` route through
that link. The second route makes the check fail, instead of using another link, while this one is down:

```
/ip route add dst-address=192.0.2.1/32 gateway=pppoe-isp2 comment="check only through isp2"
/ip route add dst-address=192.0.2.1/32 blackhole distance=250 comment="check fails when isp2 is down"
/tool netwatch add host=192.0.2.1 type=icmp interval=10s timeout=1s packet-count=4 comment="isp2"
```

Use two or three public addresses per link that nothing else on the network needs. Without checks a link is only "down"
when its interface is.

## What it says

| | Main link | Backup link |
|---|---|---|
| Interface down, or every check fails | CRIT | WARN |
| Loss or latency over the limit in the settings | WARN | WARN |

- **In use**: the link of the active default route in the `main` table. A `0.0.0.0/1` route wins over it, since many
  failover scripts use a pair of `/1` routes.
- The services are `Internet link` (WARN while a backup carries the traffic) and `WAN <name>` for each link. In a
  notification rule they are the type *Internet links (failover, outage)*.
- **History** only holds what NETsync saw. After 15 minutes without a reading, a period ends at its last reading.

Customers and public pages never see the links; viewers don't see the public addresses.
