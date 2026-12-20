"""Backups plugin: the backup status of every Proxmox VE guest, from the cluster API (read-only API token).

Per guest: the backup jobs that cover it, its newest backup on every storage (copies included) and a "Backup"
service that warns when the newest backup is late. Built in because it writes services and alerts.
Docs: docs/BACKUPS.md.
"""

from netsync.plugins.base import Plugin
from netsync.plugins.builtin.backups.service import BackupsService

SETTINGS = [
    {"key": "url", "label": "Proxmox address", "type": "text", "section": "Connection",
     "help": "Any node of the cluster, e.g. https://pve1.example.net:8006"},
    {"key": "token_id", "label": "API token ID", "type": "text", "section": "Connection",
     "help": "user@realm!name of a read-only token (role PVEAuditor on /). See docs/BACKUPS.md."},
    {"key": "token_secret", "label": "API token secret", "type": "secret", "section": "Connection"},
    {"key": "verify_tls", "label": "Check the TLS certificate", "type": "bool", "section": "Connection",
     "help": "Off for Proxmox's own self-signed certificate."},
    {"key": "interval_s", "label": "Read every (seconds)", "type": "number", "min": 300, "max": 86400,
     "section": "Connection"},
    {"key": "warn_hours", "label": "Warning when the newest backup is older than (hours)", "type": "number",
     "min": 1, "max": 2160, "section": "When a backup is late"},
    {"key": "crit_hours", "label": "Critical when older than (hours)", "type": "number", "min": 1, "max": 2160,
     "section": "When a backup is late"},
    {"key": "skip_vmids", "label": "No backup needed (VMIDs)", "type": "text", "section": "Which guests alert",
     "help": "Comma separated, ranges allowed (e.g. 100, 116, 900-999). Shown on the page, never alerted."},
    {"key": "alert_below_vmid", "label": "Alert only for VMIDs below", "type": "number", "min": 0, "max": 999999999,
     "section": "Which guests alert", "help": "0 = every VMID. Guests from this VMID up are shown but never alerted."},
    {"key": "alert_stopped", "label": "Alert for stopped guests", "type": "bool", "section": "Which guests alert"},
]
DEFAULTS = {"url": "", "token_id": "", "token_secret": "", "verify_tls": False, "interval_s": 900,
            "timeout_s": 20, "warn_hours": 26, "crit_hours": 50, "skip_vmids": "", "alert_below_vmid": 0,
            "alert_stopped": False}


def _validate(cfg: dict) -> None:
    from netsync.plugins.builtin.backups.logic import parse_ids
    from netsync.probing.checkers.http import validate_url

    if cfg.get("url"):
        validate_url(str(cfg["url"]))
    tid = str(cfg.get("token_id") or "").strip()
    if tid and ("@" not in tid or "!" not in tid):
        raise ValueError("API token ID looks like user@pve!netsync")
    if float(cfg.get("crit_hours") or 0) < float(cfg.get("warn_hours") or 0):
        raise ValueError("Critical must be at least the warning hours")
    if str(cfg.get("skip_vmids") or "").strip() and not parse_ids(cfg["skip_vmids"]):
        raise ValueError("No backup needed: list VMIDs like 100, 116, 900-999")


def _router():
    from netsync.plugins.builtin.backups.api import router

    return router


plugin = Plugin(
    name="backups",
    label="Backups",
    version="1.0.0",
    description="Backup status of every Proxmox VE guest (jobs, newest backup, copies) with an alert when late",
    services=[BackupsService()],
    router=_router(),
    settings=SETTINGS,
    defaults=DEFAULTS,
    validate=_validate,
    actions=[{"id": "run", "label": "Read now", "method": "POST", "path": "/run"}],
    builtin=True,
)
