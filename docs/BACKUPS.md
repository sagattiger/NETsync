# Backups plugin

Shows the backup status of every Proxmox VE guest (VM and container) and raises a problem when a guest's newest
backup is late. It reads the cluster API with a **read-only API token**: it can never start, change or delete a
backup. Page: **Backups** in the sidebar (staff only).

## What it reads

Every *Read every* seconds (default 15 minutes), from any node of the cluster:

- `GET /cluster/resources?type=vm`: the guests, their node and whether they run (templates are left out);
- `GET /cluster/backup`: the backup jobs (`vmid` list, `all` + `exclude`, or `pool`; a job tied to a node only
  backs up guests on that node);
- `GET /nodes`, then on every online node `GET /nodes/{node}/storage?content=backup&enabled=1` and, for each active
  storage, `GET /nodes/{node}/storage/{storage}/content?content=backup`. Shared storages (NFS, Proxmox Backup
  Server) are read once. A storage that can't be read is skipped and named on the page.

## The state of a guest

The newest backup on **any** storage counts, copies included (a copy made by a script to a second storage keeps a
guest safe while its job is broken). Storages that are not a job's target are shown as **copies**.

| State | When |
|---|---|
| OK | newest backup younger than *Warning* hours (default 26) |
| WARN | older than *Warning*; or backups exist but no job covers the guest any more; or the newest backup's verification (Proxmox Backup Server) failed |
| CRIT | older than *Critical* hours (default 50); or a job but no backup yet; or no job and no backup |

Each alerted guest gets a **Backup** service (check `backup_age`, value = hours since the newest backup) on its own
device, or **Backup &lt;name&gt;** on its Proxmox host's device when NETsync does not monitor the guest. Problems,
notifications, acknowledgements, downtimes, "alert after N checks" and threshold rules (check *Backup age*) work as
for any other service. A rule can only make the state worse, never better.

Guests that are shown but **never alerted** (plugin settings, section *Which guests alert*):

- *No backup needed (VMIDs)*: guests left out of backups on purpose, e.g. `100, 116, 900-999`;
- *Alert only for VMIDs below*: e.g. `3000` when guests from 3000 up belong to customers who handle their own;
- stopped guests, unless *Alert for stopped guests* is on.

## Set up

1. On any Proxmox node, create a user and a read-only token for it (privilege separation off, so the token has the
   user's rights):

   ```sh
   pveum user add netsync@pve --comment "NETsync backup status (read-only)"
   pveum acl modify / --users netsync@pve --roles PVEAuditor
   pveum user token add netsync@pve backups --privsep 0
   ```

   The last command prints the token secret once. `PVEAuditor` can read guests, jobs and storage contents but change
   nothing.
2. In NETsync: **Backups → Settings** (or Settings → Plugins → Backups): *Proxmox address*
   (`https://<node>:8006`), *API token ID* (`netsync@pve!backups`) and *API token secret*. Leave *Check the TLS
   certificate* off for Proxmox's own self-signed certificate.
3. **Read now** on the Backups page. The page says when the last read happened, or why it failed (`HTTP 401`: wrong
   token; `HTTP 403`: the token lacks a permission).

The token secret is stored with the other plugin settings, is never shown again in the UI (masked) and is never
written to a log or an error message.
