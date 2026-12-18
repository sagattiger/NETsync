# Reverse proxies (Zoraxy, Traefik)

The **Proxies** page shows what your reverse proxies know: which sites and backends are down, requests, server errors,
response times and certificates. NETsync only reads; it never changes a proxy. Admins can move a proxy up or down
with the arrows on its card.

## Add Zoraxy

**Proxies → Add proxy → Zoraxy**, with the address of its management page (usually port 8000), user name and password.

Zoraxy has no read-only access or API keys, so this is its admin sign-in. NETsync stores it encrypted, never shows it
again, and only uses it to read. Each sign-in appears in Zoraxy's log. A refused password is tried again after 15
minutes, not at every read. Prefer an address on your internal network: over `http://` the password is not encrypted on
the way.

Status codes, blocked requests and response times need a recent Zoraxy (3.3.3 doesn't have them yet). Older versions
give requests and failures only. Whether a backend is up comes from Zoraxy's own uptime monitor, so a site with the
monitor turned off shows *not checked*.

## Add Traefik

Traefik's API and metrics are off by default. In its static configuration (`traefik.yml`):

```yaml
api:
  insecure: true      # answers on port 8080 without a password: only on an internal network
metrics:
  prometheus: {}      # requests, errors, response times, certificates
```

Restart Traefik, then **Proxies → Add proxy → Traefik** with `http://<traefik>:8080`. If the API is behind a router with
basic auth, use that address with its user name and password. Without `metrics` you still get sites and backends.

Traefik only knows that a backend is down when the service has a
[health check](https://doc.traefik.io/traefik/reference/routing-configuration/http/load-balancing/service/). Without one
NETsync shows *not checked* instead of claiming it is up. HTTP services are read; TCP and UDP services are not.

## Problems

| Service | State |
|---|---|
| API | CRIT when the proxy can't be read |
| Site *name* | WARN when some of its backends are down, CRIT when all are |
| Server errors | share of 5xx answers since the last read: WARN 10 %, CRIT 30 %, from 20 requests on |
| Certificates | days until the next one expires: WARN 14, CRIT 3. Expired for over 30 days counts as not in use |
| Configuration | WARN when Traefik refuses a router or service |
| Attack detection | WARN during an unusual flood of requests, CRIT when it is distributed, very large or does harm |

Change the limits in **Threshold rules** (checks `proxy_errors`, `proxy_cert`). Notification rules have the type
*Reverse proxies*; attacks have their own type, *Attacks (floods, DDoS)*.

## Attack detection

NETsync learns how many requests each proxy normally serves (the 95th percentile of the last 7 days) and raises a
problem when a read shows far more: by default over 8 times that peak and at least 20 requests per second. A single read
is enough, because it already covers one or two minutes. A new proxy needs 24 hours to learn; until then only a flood
over 60 requests per second counts.

It is a warning first, and critical when one of these is true:

- the requests come from far more addresses than normal, none of them sending half of it (a possible DDoS attack)
- it is 5 times over the limit
- it does harm: 20 % of the requests fail, answers get slow, sites go down, or the proxy stops answering

During an attack the proxy is read every 30 seconds. The Proxies page shows what kind of flood it is, the site that gets
most of it and the busiest addresses, and alerts add how many addresses CrowdSec banned in the last 15 minutes. It ends
after 5 calm minutes. The last 20 attacks stay listed on the proxy's card.

Change the limits, or turn it off, in **Proxies → Settings**. Raise them before a load test or a product launch: a
sudden success looks like a flood.

What it can't do:

- **Stop an attack.** It tells you; blocking is the work of CrowdSec, your firewall or your provider.
- **See a flood that fills the internet line.** Those packets never reach the proxy. Watch the traffic of the WAN port.
- **Count addresses on Traefik**, which has no per-visitor numbers: there a flood is critical by its size or harm. Traefik
  needs `metrics: prometheus: {}`, otherwise there is nothing to judge.

## TCP retransmissions

Neither proxy reports TCP retransmissions: the Linux kernel counts them. Choose the server the proxy **runs on** and its
TCP charts appear under the proxy. With [netsync-tcp](TCP-RETRANSMITS.md) on that server they are split by type: when
outgoing connection attempts go unanswered, look for a backend that is down on the same page. That server's device
page also shows a **Reverse proxy** card with the proxy's state, sites and requests.

## Top origins (Zoraxy)

Under each Zoraxy proxy, **Top origins** lists today's busiest visitor addresses (Zoraxy's counters start again at
midnight) with their reverse-DNS name and country, and the share of requests per country. The country comes from
Zoraxy's own GeoIP database and is kept a day; names are kept 12 hours. Addresses Zoraxy flags as bots or scripts are
marked. Traefik's API has no per-visitor numbers, so Traefik proxies don't have this list.

## Privacy

Zoraxy's statistics include visitors' IP addresses, the URLs they opened and their browsers. NETsync keeps only
totals and today's 20 busiest addresses, and never stores or shows URLs or browsers. During an attack it also keeps the 10
busiest addresses of that attack, until it is over; alerts never contain visitors' addresses. Visitor and backend addresses are
for operators and admins (viewers see countries only), the proxy's own address for admins. Customer accounts don't see the page.
