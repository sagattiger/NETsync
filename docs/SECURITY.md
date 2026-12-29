# Security

Finds weak or forbidden services on your network, and machines that send spam, attack others, mine or share files.
Admins only: **Security** in the menu.

It works in two ways:

| | Port scan | Traffic watch |
|---|---|---|
| Looks at | open ports and the programs behind them | connections started by your machines |
| How | [nmap](https://nmap.org) in its own container (Alpine) | the connection table of a MikroTik router, read only |
| When | every night at 3:00 | every minute |
| Needs | **Nmap scanner** from the Plugin store | a router under **Proxies → Blocking on MikroTik** |

## Set up

1. **Setup → Plugin store → Nmap scanner → Install.**
2. **Security → Settings:** fill in *Customer networks*, and *Never scan* if something must be left alone.
3. **Scan now**, then go through the findings. Use **Mark as expected** for what is meant to be there: it sends no more
   alerts, unless it gets more serious.

The **Security** widget shows the open findings and ports on a dashboard. Only admins see its content; public pages leave it
out.

To review a first scan in peace, turn *Send alerts* off before it and on afterwards.

## Port scan

Scans devices and live addresses **inside the networks of your IP books**. The scanner itself refuses any address that is
not private. It makes normal TCP connections at a limited speed, reads what each service tells everyone, and never guesses
passwords or changes anything. To the scanned machine it still looks like a port scan, so a machine that bans scanners
needs NETsync's address on its allowlist.

A port counts as *open to the internet* when a port forward on the router leads to it. Websites published through a reverse
proxy are not marked.

| Finding | Inside | Open to the internet |
|---|---|---|
| Database, Docker, VNC, Redis… **without a password** | warning | critical |
| Open proxy, Telnet | warning | critical |
| Torrent, mining or Tor program | warning | warning |
| Remote control tool used by attackers | critical | critical |
| Database or management service, with a password or unknown | notice | critical or warning |
| Old version with known holes (a short list) | notice | warning |

This is not a full vulnerability scanner: it does not compare every program with a list of all known holes. UDP is not
scanned.

## Traffic watch

Counts per machine, over 10 minutes. Critical starts at the second number.

| Finding | Sign |
|---|---|
| Spam | mail sent straight to 5 / 30 mail servers, or sign-ins to 20 |
| Attacks others | sign-in ports (SSH, RDP, databases…) of 15 / 50 outside addresses |
| Port scan | 60 / 300 outside addresses that don't answer, or 30 / 200 ports of one |
| Flood | one-way traffic above the limit in the settings, or 300 / 1000 connections to one address |
| Malware | contact with a [Spamhaus DROP](https://www.spamhaus.org/drop/) network, or an [abuse.ch](https://feodotracker.abuse.ch) botnet server (critical) |
| Torrent, peer-to-peer | BitTorrent ports, or one program talking to 40 or more addresses on many ports |
| Mining | a connection to a port used by mining pools |
| Tor | three or more Tor relays (notice) |
| Reaches into your networks | a customer machine tries management ports of 1 / 5 machines in your other networks |

A finding closes after 30 minutes without the sign.

**What it can't see:** IPv6, traffic that doesn't pass the router (two machines in the same network), and activity that is
over between two readings. Torrents and mining over port 443 or a VPN look like any other encrypted traffic.

## Law and privacy

NETsync shows *signs*. It can't see the content of a connection, so it can't tell legal from illegal use, and it can't find
illegal content. The law named next to a finding says which rules that kind of behaviour can touch in Brazil; it is not
legal advice, and a finding is not proof.

Connections are kept in memory for 10 minutes. Only findings are saved, with up to 5 example addresses, and closed findings
are deleted after 90 days (setting). In Brazil the Marco Civil da Internet (Lei 12.965/2014) and the LGPD (Lei 13.709/2018)
limit what may be recorded about customers: say in your terms of use that the network is monitored for abuse, and ask a
lawyer before keeping more.

Before acting against a customer: check the finding, save it (screenshot with date), ask them, then follow your terms.
