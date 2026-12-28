# Router configs

NETsync saves the configuration of every MikroTik router (RouterOS 7.1+) once a day, keeps a new version when something
changed, shows what changed, and alerts. Only administrators can open it.

## Set it up

Add the router under **Proxies → Blocking on MikroTik**. Its sign-in is reused, also when blocking is switched off for
that router. Add it under **Devices** too: the alerts are kept on that device. **Router configs → Settings** sets how often
copies are made, how many versions are kept and whether a change gives an alert.

The router's user needs the policies `read` and `rest-api`, and should **not** have `sensitive`: RouterOS then leaves
passwords and keys out of the export. NETsync only runs `/export` and changes nothing.

## What is stored

- The text of `/export`, encrypted in the database with a key made from `NETSYNC_SECRET_KEY`. After that key changes, old
  versions can't be read.
- Passwords and keys are not in it. NETsync also hides what an export does show: SNMP communities, and passwords or
  tokens written into scripts and addresses. This is pattern matching, so don't write secrets into comments.
- A change of only a password is therefore not seen.

## Alerts

| Service on the router's device | When |
|---|---|
| `Config backup` WARN | No copy for two intervals and an hour. A failed copy is tried again every hour |
| One notice "Configuration changed: /ip route …" | A new version was saved. It names the parts, never the values |

In a notification rule both are the type *Router configuration (changed, copy late)*. The notice has no "recovered" message.

## Restore

Download a version and use it on a router with `/import file=...`, best part by part, then enter the passwords again.
It does not replace RouterOS's own encrypted backup file (`/system backup save password=...`), which holds everything,
and it lives on the same server as NETsync: keep a copy of both somewhere else.
