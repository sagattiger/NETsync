"""Pure backup logic: which job covers which guest, the newest backup and its copies, and the state of each guest.

Input is what the Proxmox VE API returns: guests from /cluster/resources?type=vm, jobs from /cluster/backup and
backup files from /nodes/{node}/storage/{storage}/content?content=backup. Nothing here talks to the network.
"""

from __future__ import annotations

import re
from typing import Any

from netsync.models import State


def parse_ids(value: Any) -> set[int]:
    """VMIDs from "101,102 103", "101-103" ranges, a list or None."""
    if value is None:
        return set()
    if isinstance(value, int):
        return {value}
    if isinstance(value, list | tuple | set):
        value = ",".join(str(v) for v in value)
    out: set[int] = set()
    for part in re.split(r"[\s,;]+", str(value)):
        if not part:
            continue
        if m := re.fullmatch(r"(\d+)-(\d+)", part):
            a, b = int(m[1]), int(m[2])
            if 0 <= b - a <= 10000:
                out.update(range(a, b + 1))
        elif part.isdigit():
            out.add(int(part))
    return out


def covers(job: dict, guest: dict) -> bool:
    """Does this backup job back up this guest? A job tied to a node only runs there; a guest moved to another node
    is not backed up by it any more."""
    if not int(job.get("enabled", 1) or 0):
        return False
    if job.get("node") and job["node"] != guest.get("node"):
        return False
    vmid = guest.get("vmid")
    if job.get("vmid") not in (None, ""):
        return vmid in parse_ids(job["vmid"])
    if int(job.get("all", 0) or 0):
        return vmid not in parse_ids(job.get("exclude"))
    if job.get("pool"):
        return guest.get("pool") == job["pool"]
    return False


def storage_of(volid: str) -> str:
    return (volid or "").split(":", 1)[0]


def human_size(n: float | None) -> str:
    if not n:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def human_age(seconds: float) -> str:
    h = seconds / 3600
    if h < 1:
        return f"{max(0, int(seconds // 60))} min"
    if h < 48:
        return f"{h:.0f} h"
    return f"{h / 24:.0f} days"


def locations(files: list[dict], vmid: int) -> list[dict]:
    """Per storage: how many backups of this guest, the newest one, its size and its verification."""
    by: dict[str, dict] = {}
    for f in files:
        if f.get("vmid") != vmid or not f.get("ctime"):
            continue
        s = storage_of(f.get("volid", ""))
        loc = by.setdefault(s, {"storage": s, "count": 0, "newest": 0, "size": 0, "verify": None})
        loc["count"] += 1
        if f["ctime"] > loc["newest"]:
            loc["newest"], loc["size"] = int(f["ctime"]), int(f.get("size") or 0)
            loc["verify"] = (f.get("verification") or {}).get("state")
    return sorted(by.values(), key=lambda x: -x["newest"])


def judge(row: dict, warn_h: float, crit_h: float, now: float) -> tuple[int, str, float | None]:
    """(state, output, age in hours) of one guest. The newest backup on any storage counts; a backup only on
    copy storages (not a job's) still counts as a backup, so a copy keeps a guest safe while its job is broken."""
    locs, jobs = row["locations"], row["jobs"]
    newest = locs[0] if locs else None
    age_h = (now - newest["newest"]) / 3600 if newest else None
    main = {j["storage"] for j in jobs}
    copies = [x for x in locs if x["storage"] not in main] if main else []
    parts = []
    if newest:
        parts.append(f"newest backup {human_age(now - newest['newest'])} ago on {newest['storage']} "
                     f"({human_size(newest['size'])}), {sum(x['count'] for x in locs)} kept")
    if copies:
        parts.append(f"copy {human_age(now - copies[0]['newest'])} ago on {copies[0]['storage']}")
    tail = "; ".join(parts)
    if not jobs and not newest:
        return State.CRIT, "No backup job and no backup", None
    if not newest:
        return State.CRIT, f"No backup yet (job on {', '.join(sorted(main))})", None
    if not jobs:
        return State.WARN, f"Not in any backup job; {tail}", age_h
    if newest.get("verify") == "failed":
        return State.WARN, f"Verification of the newest backup failed; {tail}", age_h
    if age_h >= crit_h:
        return State.CRIT, f"Backup late: {tail} (critical after {crit_h:g} h)", age_h
    if age_h >= warn_h:
        return State.WARN, f"Backup late: {tail} (warning after {warn_h:g} h)", age_h
    return State.OK, tail[0].upper() + tail[1:], age_h


def summarize(guests: list[dict], jobs: list[dict], files: list[dict], cfg: dict, now: float) -> list[dict]:
    """One row per guest (templates left out), with its jobs, backup locations, state and whether it is watched.

    Not watched (no alert, the page still shows the state): VMIDs in "No backup needed", VMIDs from
    "Alert only below VMID" up, and stopped guests unless "Alert for stopped guests" is on."""
    skip = parse_ids(cfg.get("skip_vmids"))
    below = int(cfg.get("alert_below_vmid") or 0)
    stopped_too = bool(cfg.get("alert_stopped"))
    warn_h = float(cfg.get("warn_hours") or 26)
    crit_h = max(float(cfg.get("crit_hours") or 50), warn_h)
    rows = []
    for g in guests:
        if int(g.get("template", 0) or 0) or not isinstance(g.get("vmid"), int):
            continue
        row = {"vmid": g["vmid"], "name": g.get("name") or f"{g.get('type')} {g['vmid']}", "type": g.get("type"),
               "node": g.get("node"), "status": g.get("status"),
               "jobs": [{"id": j.get("id"), "storage": j.get("storage"), "schedule": j.get("schedule"),
                         "comment": j.get("comment"), "next_run": j.get("next-run")}
                        for j in jobs if covers(j, g)],
               "locations": locations(files, g["vmid"])}
        state, output, age = judge(row, warn_h, crit_h, now)
        if g["vmid"] in skip:
            row.update(state=None, output="No backup needed (plugin settings)", watched=False, reason="skip")
        else:
            reason = ("vmid" if below and g["vmid"] >= below
                      else "stopped" if g.get("status") != "running" and not stopped_too else None)
            row.update(state=state, output=output, watched=reason is None, reason=reason)
        row["age_h"] = round(age, 2) if age is not None else None
        rows.append(row)
    return sorted(rows, key=lambda r: r["vmid"])
