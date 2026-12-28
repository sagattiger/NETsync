# Server health

**Server health** in the menu has two views: the health of every server and router now, and what came back after an outage.
Users see their own devices only; customer accounts don't see the page.

## Checks

| Service | Needs the script | Warning | Critical |
|---|---|---|---|
| `Clock` | no | wrong by 30 s | wrong by 5 minutes |
| `Time sync` | yes | the clock is not synchronized | |
| `Last restart` | yes | restarted without a shutdown (power cut or crash), for 12 hours | |
| `Disk <model> …<serial>` | yes | unreadable, replaced or uncorrectable sectors, data errors, 90% worn | SMART says it is failing, no spare space left, or the disk is gone |
| `Health script` | yes | it did not run for an hour | |

- The clock is read over plain SNMP (`hrSystemDate`), so it works on Linux and MikroTik without changes. Devices that don't
  report a time zone, such as Cisco IOS, are left out. Change the limits in **Threshold rules** (check `clock`). When NETsync's
  own clock is not synchronized, no other clock is judged.
- LXC containers use the clock and disks of their host and are skipped.
- A guest that restarted because its Proxmox host did gives no alert of its own.
- Devices without the script still get "Device rebooted" on `Uptime`, for 20 minutes after a restart.

In notification rules these are *Server health (clock, time sync, disks)* and *Reboots / uptime*.

## Install the script on a Linux server

Copy `scripts/netsync-health` and `scripts/install-netsync-health.sh` to the server and run the second one as root, then
press **Rediscover** on the device. Disk health needs `smartmontools` (Proxmox has it).

A systemd timer runs the script as root every 10 minutes. It only reads, and writes the result to
`/run/netsync/health.txt`; `snmpd` shows that file and needs no extra rights. Models and serial numbers of the disks can then
be read by whoever knows the SNMP community. USB disks that don't report SMART are skipped.

Remove it: `systemctl disable --now netsync-health.timer`, delete the `extend netsync-health` line in
`/etc/snmp/snmpd.conf`, and restart `snmpd`.

## Outages

An outage is listed when three or more devices were not measured at the same time for more than 8 minutes, because they were
off or because NETsync was. It is worked out from the measurements, so it also covers the time NETsync itself had no power.

For each outage: when each device was last seen, when it started and when it was seen again (network first, then Proxmox
hosts, then the rest), problems that began during it or in the 24 hours after, and checks that have not been measured since,
such as a disk that is not mounted any more. A device counts as "kept running" when its own uptime is older than the outage.

Outages of the last 30 days are found at the first start; the list is kept for two years.
