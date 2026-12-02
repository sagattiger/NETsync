# Integration API (read-only monitoring)

For a **trusted** application that shows NETsync's monitoring next to its own admin, for example the
Paymenter admin **Network** page and dashboard control centre (QsyncAdmin extension). It replaces reading
Observium's database.

- Token: **Setup → API tokens → New token → Access: Monitoring (read-only)**. It looks like `nsr_…`
  (40 characters after the prefix), is shown once and only its SHA-256 hash is stored.
- Accepted **only** by `/api/integration/*`. That router accepts nothing else: no login (JWT), no public
  `nst_` tokens. Every other endpoint rejects `nsr_` tokens with `401`.
- Read-only (`GET` only). 120 requests per minute per token (`429` with `Retry-After` beyond).
- Answers include hostnames and device details (it is for an admin page), but never SNMP communities or
  v3 keys, IP address lists, syslog text, notes, comments or users. Probe and CrowdSec virtual devices and
  disabled devices are left out. `Cache-Control: private, max-age=30`.

States are `ok`, `warn`, `crit`, `unknown`. Times are UTC ISO 8601.

| Endpoint | Returns |
|---|---|
| `GET /api/integration/summary` | `{devices, up, down, ports: {total, up, down}, problems, unhandled, at}` |
| `GET /api/integration/devices?limit=200` | `[{id, hostname, sys_name, type, os, hardware, version, location, status, status_reason, uptime, last_polled, cpu, mem, app, services: {ok: n, crit: n…}}]`, worst first |
| `GET /api/integration/problems?limit=50` | open problems: `[{device_id, hostname, service, check, state, output, since, acknowledged}]` |
| `GET /api/integration/ports/top?limit=10` | busiest ports now: `[{id, device_id, hostname, name, alias, speed, oper, in_bps, out_bps, util}]` |
| `GET /api/integration/events?limit=15&days=7` | latest state changes: `[{at, device_id, hostname, service, from, to, message}]` |

`cpu` is the average processor load (%), `mem` the highest memory pool use (%); `null` when the device has none.
A device page in NETsync is `<NETsync address>/devices/<id>`.

```bash
curl -s -H "Authorization: Bearer $NSR_TOKEN" http://<netsync-address>/api/integration/summary
```
