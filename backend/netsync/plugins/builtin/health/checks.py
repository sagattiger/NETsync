"""Health checks of a device during a poll.

The clock comes from standard SNMP (hrSystemDate), so it works on every server and router that reports it. Time sync, the
cause of the last restart and disk health come from an optional ``netsync-health`` extend (scripts/netsync-health).
Containers use the clock and the disks of their host and are skipped.
"""

from __future__ import annotations

import ctypes
import sys
from datetime import UTC, datetime, timedelta, timezone

from netsync.models import State
from netsync.plugins.base import CheckResult, ComponentSpec, DeviceContext, MetricSample, Module, PollResult
from netsync.plugins.builtin.ucd import EXTEND_OUTPUT
from netsync.snmp.client import SnmpError, text

HR_SYSTEM_DATE = "1.3.6.1.2.1.25.1.2.0"
EXTEND = "netsync-health"
EXTEND_OID = f"{EXTEND_OUTPUT}.{len(EXTEND)}." + ".".join(str(b) for b in EXTEND.encode())
SCRIPT, DISK = "health", "smart_disk"
STALE_S = 3600  # the script runs every 10 minutes
BOOT_GRACE_S = 900  # after a start the script and the time service need a moment
UNCLEAN_FOR_S = 12 * 3600  # how long a restart after a power cut or crash stays a warning
WORN_PCT = 90


def parse_date(value) -> datetime | None:
    """SNMP DateAndTime with its time zone. Without a zone (8 bytes) the clock can't be judged."""
    if not isinstance(value, (bytes, bytearray)) or len(value) != 11 or value[8:9] not in (b"+", b"-"):
        return None
    tz = timedelta(hours=value[9], minutes=value[10]) * (1 if value[8:9] == b"+" else -1)
    try:
        return datetime(value[0] * 256 + value[1], value[2], value[3], value[4], value[5], min(value[6], 59),
                        value[7] * 100_000, timezone(tz)).astimezone(UTC)
    except ValueError:
        return None


def own_clock_ok() -> bool:
    """False when the kernel says NETsync's own clock is not synchronized: then nobody else's clock is judged by it."""
    if not sys.platform.startswith("linux"):
        return True
    try:
        return ctypes.CDLL(None).adjtimex(ctypes.create_string_buffer(512)) != 5  # TIME_ERROR
    except (OSError, AttributeError):
        return True


def fmt_offset(seconds: float) -> str:
    s = abs(seconds)
    if s < 120:
        n, unit = s, "s"
    elif s < 7200:
        n, unit = s / 60, "min"
    elif s < 172800:
        n, unit = s / 3600, "hours"
    else:
        n, unit = s / 86400, "days"
    return f"{n:.0f} {unit}"


def clock_check(clock: datetime, now: datetime) -> CheckResult:
    offset = (clock - now).total_seconds()
    text_ = "Clock is right" if abs(offset) < 5 else f"Clock is {fmt_offset(offset)} {'ahead' if offset > 0 else 'behind'}"
    return CheckResult("clock", "Clock", output=text_, state=State.OK, value=round(abs(offset), 1), unit="s",
                       perf={"offset": round(offset, 1)})


def parse_health(raw: str) -> dict | None:
    """The script's output, or None when it is not there: {"at", "sync", "restart", "disks": {key: {...}}}."""
    lines = (raw or "").splitlines()
    if not lines or not lines[0].startswith("netsync-health "):
        return None
    out: dict = {"at": None, "sync": "unknown", "restart": "unknown", "disks": {}}
    for ln in lines[1:]:
        word, _, rest = ln.partition(" ")
        if word == "at" and rest.strip().isdigit():
            out["at"] = int(rest)
        elif word in ("sync", "restart"):
            out[word] = rest.strip()
        elif word == "disk" and rest.count("|") == 4:
            dev, serial, model, health, values = rest.split("|")
            nums = {k: int(v) for k, _, v in (p.partition("=") for p in values.split()) if v.isdigit()}
            out["disks"][serial or dev] = {"dev": dev, "serial": serial, "model": model.strip() or dev,
                                           "health": health, **nums}
    return out


def disk_name(d: dict) -> str:
    """Named by model and serial: sda and sdb can swap places after a restart."""
    return f"Disk {d['model']}" + (f" …{d['serial'][-4:]}" if d.get("serial") else "")


def judge_disk(d: dict) -> tuple[int, str]:
    bad, warn = [], []
    if d["health"] != "ok":
        bad.append("SMART says it is failing")
    if d.get("critical"):
        bad.append("critical warning")
    if "spare" in d and d["spare"] < d.get("spare_min", 0):
        bad.append(f"spare space {d['spare']}%")
    for key, label in (("pending", "unreadable sectors"), ("uncorrectable", "uncorrectable sectors"),
                       ("realloc", "replaced sectors"), ("media", "data errors")):
        if d.get(key):
            warn.append(f"{d[key]} {label}")
    if d.get("used", 0) >= WORN_PCT:
        warn.append(f"{d['used']}% of its life used")
    tail = [f"{d['used']}% worn"] if 0 < d.get("used", 0) < WORN_PCT else []
    if "hours" in d:
        tail.append(f"on for {d['hours'] / 8760:.1f} years" if d["hours"] >= 8760 else f"on for {d['hours'] / 24:.0f} days")
    state = State.CRIT if bad else State.WARN if warn else State.OK
    return state, ", ".join([f"{d['dev']}: " + (", ".join(bad + warn) or "healthy"), *tail])


def restart_check(restart: str, uptime: int, with_host: bool) -> CheckResult:
    up = f"up {uptime // 3600} h" if uptime < 172800 else f"up {uptime // 86400} days"
    if restart == "unclean":
        fresh = uptime < UNCLEAN_FOR_S and not with_host
        cause = "Restarted together with its host" if with_host else "Restarted without a shutdown (power cut or crash)"
        return CheckResult("restart", "Last restart", output=f"{cause}, {up}", state=State.WARN if fresh else State.OK)
    return CheckResult("restart", "Last restart", state=State.OK,
                       output=f"{'Normal restart' if restart == 'clean' else 'Cause not known'}, {up}")


class HealthModule(Module):
    name = "health"
    kinds = (SCRIPT, DISK)
    order = 5  # after the system module, which sets the uptime

    def applies_to(self, device) -> bool:
        return getattr(device, "virtualization", None) != "lxc"

    async def discover(self, ctx: DeviceContext):
        if not (ctx.device.sys_descr or "").startswith("Linux"):
            return []
        raw = (await ctx.snmp.get(EXTEND_OID)).get(EXTEND_OID)
        if raw is None:
            return []  # not installed, or removed
        data = parse_health(text(raw) or "")
        if data is None:
            # installed but silent for the moment: an error keeps the known disks
            raise SnmpError("netsync-health has no data yet")
        return [ComponentSpec(SCRIPT, "0", "Health script"),
                *(ComponentSpec(DISK, key, disk_name(d), descr=d["dev"], attrs={"model": d["model"]})
                  for key, d in data["disks"].items())]

    async def poll(self, ctx: DeviceContext):
        res = PollResult()
        installed = bool(ctx.components(SCRIPT))
        oids = [HR_SYSTEM_DATE, *([EXTEND_OID] if installed else [])]
        started = datetime.now(UTC)
        got = await ctx.snmp.get(*oids)
        asked = started + (datetime.now(UTC) - started) / 2
        clock = parse_date(got.get(HR_SYSTEM_DATE))
        if clock and own_clock_ok():
            c = clock_check(clock, asked)
            res.checks.append(c)
            res.metrics.append(MetricSample("clock_offset", c.perf["offset"]))
        if installed:
            self.script(ctx, text(got.get(EXTEND_OID)) or "", res)
        return res

    @staticmethod
    def script(ctx: DeviceContext, raw: str, res: PollResult) -> None:
        up, data = int(ctx.device.uptime or 0), parse_health(raw)
        age = None if data is None or data["at"] is None else up - data["at"]
        if age is None or age > STALE_S:
            if up > BOOT_GRACE_S:
                res.checks.append(CheckResult("health_script", "Health script", state=State.WARN, output=(
                    "No answer" if age is None else f"Last ran {age // 3600} h ago")
                    + ": disks and time sync are not checked"))
            return
        res.checks.append(CheckResult("health_script", "Health script", output="Running", state=State.OK))
        res.checks.append(restart_check(data["restart"], up, bool(getattr(ctx, "restarted_with_host", False))))
        if data["sync"] in ("yes", "no") and (data["sync"] == "yes" or up > BOOT_GRACE_S):
            ok = data["sync"] == "yes"
            res.checks.append(CheckResult("time_sync", "Time sync", state=State.OK if ok else State.WARN,
                                          output="Synchronized" if ok else "Not synchronized: the clock will drift"))
        for c in ctx.components(DISK):
            d = data["disks"].get(c.index)
            state, output = judge_disk(d) if d else (State.CRIT, "Not found any more: failed, or removed")
            res.checks.append(CheckResult("disk_health", c.name, output=output, state=state, kind=DISK, index=c.index))
            if d:
                res.values[(DISK, c.index)] = {k: v for k, v in d.items() if k != "serial"}
