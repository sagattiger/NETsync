"""Monthly availability report per device group: uptime % per device and service, and the problems of the month.

Availability counts the time a check was CRIT. Scheduled maintenance (downtimes) is left out of both the down time
and the period, so planned work doesn't count against the customer's numbers. A device's own availability comes from
its reachability check (Ping loss, else SNMP); a probe's from its heartbeats, which already skip maintenance.

Groups with "monthly report" on are emailed on the 1st of each month (server time zone) for the month before, to
their members with an email address plus the group's extra addresses.
"""

from __future__ import annotations

import asyncio
import html
import logging
import os
import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select, text

from netsync import mailer
from netsync.models import Device, DeviceGroup, Downtime, Probe, Service, State, User, device_group_members
from netsync.plugins.base import BackgroundService, Plugin

log = logging.getLogger(__name__)

REACHABILITY = ("ping_loss", "snmp")  # the check that says whether the device itself is up, in order of preference
MAX_PROBLEMS = 300
EMAIL = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")
SEND_HOUR = 7  # local time on the 1st

Interval = tuple[datetime, datetime]


# ------------------------------------------------------------------------------------------------ pure helpers

def local_tz() -> ZoneInfo:
    try:
        return ZoneInfo(os.environ.get("TZ") or "UTC")
    except Exception:  # noqa: BLE001 - unknown zone name
        return ZoneInfo("UTC")


def month_bounds(month: str | None, tz: ZoneInfo, now: datetime | None = None) -> tuple[datetime, datetime, str]:
    """[start, end) of ``month`` ("2026-11") in ``tz``, or of the month before ``now``; plus "November 2026"."""
    if month:
        m = re.fullmatch(r"(\d{4})-(\d{2})", month)
        if not m or not 1 <= int(m.group(2)) <= 12:
            raise ValueError("month must look like 2026-11")
        y, mo = int(m.group(1)), int(m.group(2))
    else:
        local = (now or datetime.now(UTC)).astimezone(tz)
        y, mo = (local.year, local.month - 1) if local.month > 1 else (local.year - 1, 12)
    start = datetime(y, mo, 1, tzinfo=tz)
    end = datetime(y + (mo == 12), mo % 12 + 1, 1, tzinfo=tz)
    return start, end, start.strftime("%B %Y")


def merge(intervals: list[Interval]) -> list[Interval]:
    out: list[Interval] = []
    for a, b in sorted(i for i in intervals if i[1] > i[0]):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def seconds(intervals: list[Interval]) -> float:
    return sum((b - a).total_seconds() for a, b in merge(intervals))


def subtract(intervals: list[Interval], minus: list[Interval]) -> list[Interval]:
    out: list[Interval] = []
    minus = merge(minus)
    for a, b in merge(intervals):
        cur = a
        for ma, mb in minus:
            if mb <= cur or ma >= b:
                continue
            if ma > cur:
                out.append((cur, ma))
            cur = max(cur, mb)
            if cur >= b:
                break
        if cur < b:
            out.append((cur, b))
    return out


def clip(intervals: list[Interval], start: datetime, end: datetime) -> list[Interval]:
    return [(max(a, start), min(b, end)) for a, b in intervals if b > start and a < end]


def down_intervals(initial: int, changes: list[tuple[datetime, int]], start: datetime, end: datetime) -> list[Interval]:
    """When a check was CRIT between start and end, from its state at start and its changes after."""
    out: list[Interval] = []
    state, since = initial, start
    for t, new in sorted(changes):
        if t < start:
            continue
        if t >= end:
            break
        if state == State.CRIT and new != State.CRIT:
            out.append((since, t))
        if new == State.CRIT and state != State.CRIT:
            since = t
        state = new
    if state == State.CRIT:
        out.append((since, end))
    return out


def availability(down: float, period: float) -> float | None:
    if period <= 0:
        return None
    return round(max(0.0, 100.0 * (1 - down / period)), 3)


def clean_addresses(value: str) -> str:
    """"a@x.com; b@y.com" -> "a@x.com, b@y.com"; ValueError on anything that isn't an address."""
    parts = [p.strip() for p in re.split(r"[,;\s]+", value or "") if p.strip()]
    bad = [p for p in parts if not EMAIL.match(p)]
    if bad:
        raise ValueError(f"Not an email address: {bad[0]}")
    return ", ".join(dict.fromkeys(parts))


def fmt_duration(sec: float) -> str:
    sec = int(round(sec))
    if sec < 60:
        return f"{sec}s"
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    d, h = divmod(h, 24)
    return " ".join(f"{v}{u}" for v, u in ((d, "d"), (h, "h"), (m, "m")) if v) or "0m"


# ------------------------------------------------------------------------------------------------ building it

async def build(session, group: DeviceGroup, start: datetime, end: datetime, label: str) -> dict:
    devices = list(await session.scalars(
        select(Device).join(device_group_members, device_group_members.c.device_id == Device.id)
        .where(device_group_members.c.group_id == group.id).order_by(Device.hostname)))
    ids = [d.id for d in devices]
    period_s = (end - start).total_seconds()
    probes = {p.device_id: p for p in await session.scalars(select(Probe).where(Probe.device_id.in_(ids or [0])))}
    services = list(await session.scalars(select(Service).where(Service.device_id.in_(ids or [0]))))
    by_service = {s.id: s for s in services}

    # maintenance: device-wide, or for one service
    maint_device: dict[int, list[Interval]] = {}
    maint_service: dict[int, list[Interval]] = {}
    for dt in await session.scalars(select(Downtime).where(Downtime.device_id.in_(ids or [0]),
                                                           Downtime.start < end, Downtime.end > start)):
        iv = (max(dt.start, start), min(dt.end, end))
        (maint_service.setdefault(dt.service_id, []) if dt.service_id else maint_device.setdefault(dt.device_id, [])).append(iv)

    # ignored devices: the time since they were ignored doesn't count (earlier problems do)
    for d in devices:
        if d.disabled:
            since = max(d.disabled_at or d.last_polled or start, start)
            if since < end:
                maint_device.setdefault(d.id, []).append((since, end))

    # state at the start of the month, and the changes during it
    before = {r.service_id: r.new_state for r in (await session.execute(text(
        "SELECT DISTINCT ON (service_id) service_id, new_state FROM state_changes "
        "WHERE device_id = ANY(:ids) AND time < :start ORDER BY service_id, time DESC"),
        {"ids": ids or [0], "start": start})).all()}
    changes: dict[int, list[tuple[datetime, int]]] = {}
    first_old: dict[int, int] = {}
    rows = (await session.execute(text(
        "SELECT service_id, time, old_state, new_state, output FROM state_changes "
        "WHERE device_id = ANY(:ids) AND time >= :start AND time < :end ORDER BY time"),
        {"ids": ids or [0], "start": start, "end": end})).all()
    for r in rows:
        changes.setdefault(r.service_id, []).append((r.time, r.new_state))
        first_old.setdefault(r.service_id, r.old_state)

    def initial(s: Service) -> int:
        if s.id in before:
            return before[s.id]
        if s.id in first_old:
            return first_old[s.id]
        return s.state if (s.last_change is None or s.last_change < end) else State.OK

    def service_numbers(s: Service) -> tuple[float, float]:
        excluded = merge(maint_device.get(s.device_id, []) + maint_service.get(s.id, []))
        down = subtract(down_intervals(initial(s), changes.get(s.id, []), start, end), excluded)
        return seconds(down), period_s - seconds(excluded)

    # probe heartbeats (maintenance already left out)
    beats: dict[int, tuple[float, float]] = {}
    if probes:
        for r in (await session.execute(text(
                "SELECT probe_id, sum(total) AS total, sum(up) AS up FROM probe_beats_hourly "
                "WHERE probe_id = ANY(:ids) AND bucket >= :start AND bucket < :end GROUP BY probe_id"),
                {"ids": [p.id for p in probes.values()], "start": start, "end": end})).all():
            beats[r.probe_id] = (float(r.total or 0), float(r.up or 0))

    out_devices = []
    for d in devices:
        own = [s for s in services if s.device_id == d.id]
        maint_s = seconds(maint_device.get(d.id, []))
        reach = next((s for c in REACHABILITY for s in own if s.check == c), None)
        if d.id in probes:
            total, up = beats.get(probes[d.id].id, (0.0, 0.0))
            avail = round(100.0 * up / total, 3) if total else None
            down_s = (total - up) / total * (period_s - maint_s) if total else 0.0
        elif reach:
            down_s, span = service_numbers(reach)
            avail = availability(down_s, span)
        else:
            avail, down_s = None, 0.0
        svc_rows = []
        for s in own:
            if s is reach:
                continue
            down, span = service_numbers(s)
            if down > 0:
                svc_rows.append({"name": s.name, "availability": availability(down, span), "down_seconds": round(down)})
        svc_rows.sort(key=lambda r: (r["availability"] if r["availability"] is not None else 101, r["name"]))
        out_devices.append({
            "id": d.id, "hostname": d.hostname, "kind": "probe" if d.id in probes else "device",
            "name": probes[d.id].name if d.id in probes else d.hostname,
            "availability": avail, "down_seconds": round(down_s), "maintenance_seconds": round(maint_s),
            "services": svc_rows, "services_ok": len(own) - len(svc_rows) - (1 if reach else 0),
        })

    # problems: changes to WARN/CRIT, how long they lasted, whether in maintenance
    host = {d.id: d.hostname for d in devices}
    problems = []
    for sid, ch in changes.items():
        s = by_service.get(sid)
        if not s:
            continue
        excluded = merge(maint_device.get(s.device_id, []) + maint_service.get(sid, []))
        for i, (t, new) in enumerate(ch):
            if new not in (State.WARN, State.CRIT):
                continue
            until = next((t2 for t2, n2 in ch[i + 1:] if n2 != new), None)
            problems.append({"time": t.isoformat(), "device": host.get(s.device_id, "?"), "service": s.name,
                             "state": State(new).name, "duration_seconds": round(((until or end) - t).total_seconds()),
                             "ongoing": until is None and s.state == new,
                             "maintenance": any(a <= t < b for a, b in excluded)})
    problems.sort(key=lambda p: p["time"], reverse=True)
    values = [d["availability"] for d in out_devices if d["availability"] is not None]
    return {
        "group": {"id": group.id, "name": group.name},
        "period": {"start": start.isoformat(), "end": end.isoformat(), "label": label},
        "summary": {"devices": len(out_devices), "problems": len(problems),
                    "availability": round(sum(values) / len(values), 3) if values else None,
                    "crit_problems": sum(1 for p in problems if p["state"] == "CRIT" and not p["maintenance"])},
        "devices": out_devices,
        "problems": problems[:MAX_PROBLEMS],
        "problems_cut": max(0, len(problems) - MAX_PROBLEMS),
    }


# ------------------------------------------------------------------------------------------------ email

def pct(v: float | None) -> str:
    return "no data" if v is None else f"{v:.3f}".rstrip("0").rstrip(".") + " %"


def color(v: float | None) -> str:
    return "#888" if v is None else "#1a7f37" if v >= 99.9 else "#9a6700" if v >= 99 else "#cf222e"


def render_html(r: dict, tz: ZoneInfo, link: str = "") -> str:
    e = html.escape
    td = 'style="padding:6px 10px;border-bottom:1px solid #eee;text-align:left"'
    rows = []
    for d in r["devices"]:
        rows.append(f'<tr><td {td}><b>{e(d["name"])}</b>{" (probe)" if d["kind"] == "probe" else ""}</td>'
                    f'<td {td}><span style="color:{color(d["availability"])};font-weight:600">{pct(d["availability"])}</span></td>'
                    f'<td {td}>{fmt_duration(d["down_seconds"]) if d["down_seconds"] else "-"}</td>'
                    f'<td {td}>{fmt_duration(d["maintenance_seconds"]) if d["maintenance_seconds"] else "-"}</td></tr>')
        for s in d["services"]:
            rows.append(f'<tr><td {td} style="padding:4px 10px 4px 26px;color:#555">{e(s["name"])}</td>'
                        f'<td {td}><span style="color:{color(s["availability"])}">{pct(s["availability"])}</span></td>'
                        f'<td {td}>{fmt_duration(s["down_seconds"])}</td><td {td}></td></tr>')
    probs = "".join(
        f'<tr><td {td}>{datetime.fromisoformat(p["time"]).astimezone(tz):%d %b %H:%M}</td><td {td}>{e(p["device"])}</td>'
        f'<td {td}>{e(p["service"])}</td><td {td} style="color:{"#cf222e" if p["state"] == "CRIT" else "#9a6700"}">{p["state"]}</td>'
        f'<td {td}>{fmt_duration(p["duration_seconds"])}{" (ongoing)" if p["ongoing"] else ""}'
        f'{" · maintenance" if p["maintenance"] else ""}</td></tr>' for p in r["problems"])
    s = r["summary"]
    th = 'style="padding:6px 10px;text-align:left;background:#f6f8fa;border-bottom:1px solid #ddd"'
    return f"""<!doctype html><html><body style="font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;color:#1f2328;max-width:820px;margin:auto">
<h2 style="margin-bottom:4px">Availability report · {e(r["group"]["name"])}</h2>
<div style="color:#666">{e(r["period"]["label"])} · {s["devices"]} devices · average availability
<b style="color:{color(s["availability"])}">{pct(s["availability"])}</b> · {s["problems"]} problems</div>
<p style="color:#666;font-size:13px">Scheduled maintenance is not counted as down time.</p>
<table style="border-collapse:collapse;width:100%;font-size:14px"><tr><th {th}>Device / service</th><th {th}>Availability</th>
<th {th}>Down</th><th {th}>Maintenance</th></tr>{"".join(rows) or f'<tr><td {td} colspan=4>No devices in this group.</td></tr>'}</table>
<h3>Problems</h3>
<table style="border-collapse:collapse;width:100%;font-size:13px"><tr><th {th}>When</th><th {th}>Device</th><th {th}>Check</th>
<th {th}>State</th><th {th}>Lasted</th></tr>{probs or f'<tr><td {td} colspan=5>No problems this month.</td></tr>'}</table>
{f'<p style="color:#666;font-size:13px">… and {r["problems_cut"]} more.</p>' if r["problems_cut"] else ""}
{f'<p style="font-size:13px"><a href="{e(link)}">Open NETsync</a></p>' if link else ""}
<p style="color:#999;font-size:12px">Sent by NETsync.</p></body></html>"""


def render_text(r: dict) -> str:
    s = r["summary"]
    lines = [f"Availability report - {r['group']['name']} - {r['period']['label']}",
             f"{s['devices']} devices, average availability {pct(s['availability'])}, {s['problems']} problems.",
             "Scheduled maintenance is not counted as down time.", ""]
    for d in r["devices"]:
        lines.append(f"{d['name']}: {pct(d['availability'])}" + (f", down {fmt_duration(d['down_seconds'])}" if d["down_seconds"] else ""))
        lines += [f"    {x['name']}: {pct(x['availability'])}, down {fmt_duration(x['down_seconds'])}" for x in d["services"]]
    lines += ["", "Problems:"] + [f"  {p['time'][:16].replace('T', ' ')}  {p['device']} / {p['service']}  {p['state']}  "
                                    f"{fmt_duration(p['duration_seconds'])}" for p in r["problems"][:100]]
    return "\n".join(lines) + "\n"


async def recipients(session, group: DeviceGroup) -> list[str]:
    members = await session.scalars(select(User).where(User.is_active.is_(True), User.groups.any(DeviceGroup.id == group.id)))
    out = [u.email.strip() for u in members if u.email and EMAIL.match(u.email.strip())]
    out += [a.strip() for a in (group.report_to or "").split(",") if a.strip()]
    return list(dict.fromkeys(out))


async def send_report(session, group: DeviceGroup, month: str | None = None) -> dict:
    from netsync import general

    tz = local_tz()
    start, end, label = month_bounds(month, tz)
    report = await build(session, group, start, end, label)
    to = await recipients(session, group)
    if not to:
        raise ValueError("Nobody to send it to: give the group's members an email address, or add addresses to the report")
    await general.get()
    await mailer.send(to, f"[NETsync] Availability report {label} · {group.name}", render_text(report),
                      render_html(report, tz, general.public_url()))
    return {"sent_to": to, "period": label}


class ReportService(BackgroundService):
    """Sends the monthly reports on the 1st, once per group and month (a Redis key remembers what was sent)."""

    name = "monthly-reports"

    async def run(self, stop: asyncio.Event) -> None:
        from netsync.alerting import redis
        from netsync.db import SessionLocal

        while not stop.is_set():
            try:
                now = datetime.now(local_tz())
                if now.day == 1 and now.hour >= SEND_HOUR and mailer.configured():
                    start, _, _ = month_bounds(None, local_tz(), now)
                    key_month = start.strftime("%Y-%m")
                    async with SessionLocal() as session:
                        for g in await session.scalars(select(DeviceGroup).where(DeviceGroup.report_monthly.is_(True))):
                            key = f"netsync:report:{g.id}:{key_month}"
                            if not await redis().set(key, "1", nx=True, ex=40 * 86400):
                                continue
                            try:
                                r = await send_report(session, g, key_month)
                                log.info("monthly report for %s sent to %d recipients", g.name, len(r["sent_to"]))
                            except Exception as e:  # noqa: BLE001 - one group's failure must not stop the others
                                log.warning("monthly report for %s failed: %s", g.name, e)
            except Exception:
                log.exception("monthly reports")
            try:
                await asyncio.wait_for(stop.wait(), timeout=timedelta(minutes=30).total_seconds())
            except TimeoutError:
                pass


plugin = Plugin(
    name="reports",
    label="Customer reports",
    version="1.0.0",
    description="Monthly availability report per group, emailed on the 1st",
    services=[ReportService()],
    builtin=True,
)
