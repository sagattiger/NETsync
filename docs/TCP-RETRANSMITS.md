# TCP retransmissions by type

Standard SNMP only has the total number of retransmitted TCP segments. A total can't tell a port scanner that never
answers from a connection that is losing data. With one small script on a Linux host or LXC container, NETsync splits it.

## Set up a host

On the host, as root:

```bash
curl -fsSL https://raw.githubusercontent.com/sagattiger/NETsync/main/agents/netsync-tcp -o /usr/local/bin/netsync-tcp && chmod 755 /usr/local/bin/netsync-tcp && /usr/local/bin/netsync-tcp
```

It prints `# netsync-tcp 2` and about nine counters. Then let snmpd run it:

```bash
grep -q '^extend netsync-tcp ' /etc/snmp/snmpd.conf || echo 'extend netsync-tcp /usr/local/bin/netsync-tcp' >> /etc/snmp/snmpd.conf; systemctl restart snmpd
```

Open the device in NETsync and press **Rediscover**. The charts start after two polls. If they don't appear, the snmpd
`view` probably leaves out the extend MIB: add `view systemonly included .1.3.6.1.4.1.8072.1.3` (use your view's name)
and restart snmpd.

The script only reads `/proc/net`. It prints counters and, from 30 half-open connections on, the ports they went to and
the networks they came from (never single addresses). A Docker container with its own network has its
own counters, which the host's don't include.

## Reading the charts

**TCP retransmissions by type** (the parts add up to the total):

| Series | Kernel counter | Meaning |
|---|---|---|
| connection attempts (SYN) | `TCPSynRetrans` | Nobody answered a connection attempt. No data is lost |
| lost data, fast retransmit | `TCPFastRetrans` | Packets lost on a connection that keeps flowing |
| lost data, after a timeout | `TCPSlowStartRetrans` | More data sent again after a timeout: heavier loss |
| timeout or tail probe | the rest of `RetransSegs` | First segment after a timeout, or a probe for a missing last answer |

**TCP data loss** shows all data sent again, `TCPLostRetransmit` (the resent packet was lost too: the clearest sign of a bad
path) and `TCPTimeouts`. Linux also counts unanswered connection attempts in `TCPTimeouts`, so scanners raise it: it only
points to data loss when *data sent again* rises with it.

**TCP connections waiting for an answer** shows the direction of the connection attempts, at the moment of each poll:

- **incoming**: a client sent a SYN and never completed the connection. Normal for a public host (port scanners).
- **outgoing**: this host calls a server that doesn't answer. On a reverse proxy, check that its backends are up.

## SYN flood alert

**Half-open connections** counts clients that opened a connection and never completed it: warning from 30, critical from
500. Change the levels on the Rules page. The text names the ports, how many different addresses and the networks most of
them come from. It is in the notification type "Attacks (floods, DDoS)". A version 1 script gives the count only: run the
set-up command again to update it.

The sender addresses of a SYN flood are often forged, so a network named here is not proof of who sent it, and may be the
real target: your server's answers go there. `sysctl net.ipv4.tcp_synack_retries` (default 5) is how many times an answer
is repeated. With a lower value each fake connection also ends sooner, so the count is lower for the same flood.

## Alerts

With the script in place, the **TCP** service (5 % warning, 10 % critical) judges lost data only. Connection attempts are
still in its text and charts, but no longer raise it. Hosts without the script are judged on the total, as before.
