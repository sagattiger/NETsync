"""Server health plugin: clocks, the health script, disks, restarts, and grouping gaps into outages."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS

import pytest

from netsync.models import State
from netsync.plugins.base import DeviceContext
from netsync.plugins.builtin.health import checks, outages
from netsync.snmp.client import SnmpError

NOW = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)
RAW = """netsync-health 1
at 90000
sync yes
restart unclean
disk sda|ABC1234|TEST SSD 500|ok|realloc=0 pending=0 hours=8585
disk nvme0n1|XYZ9876|TEST NVME|ok|spare=100 spare_min=10 used=2 media=0
"""


def date(dt, zone=(43, 0, 0)):
    return bytes([dt.year // 256, dt.year % 256, dt.month, dt.day, dt.hour, dt.minute, dt.second, 0, *zone])


def test_clock_with_a_time_zone():
    assert checks.parse_date(date(NOW)) == NOW
    assert checks.parse_date(date(NOW.replace(hour=9), (45, 3, 0))) == NOW
    assert checks.parse_date(date(NOW)[:8]) is None  # no zone: can't be judged
    assert checks.parse_date(None) is None and checks.parse_date(b"\0" * 11) is None


def test_wrong_clock_is_measured_and_judged():
    from netsync.rules.engine import RuleSet

    def state(seconds):
        c = checks.clock_check(NOW + timedelta(seconds=seconds), NOW)
        return RuleSet([]).evaluate(c, 1, set())[0], c.output

    assert state(2) == (State.OK, "Clock is right")
    assert state(-45)[0] == State.WARN and "45 s behind" in state(-45)[1]
    assert state(86400 * 250)[0] == State.CRIT and "250 days ahead" in state(86400 * 250)[1]


def test_script_output():
    d = checks.parse_health(RAW)
    assert (d["at"], d["sync"], d["restart"]) == (90000, "yes", "unclean")
    assert checks.disk_name(d["disks"]["ABC1234"]) == "Disk TEST SSD 500 …1234"
    assert checks.parse_health("") is None and checks.parse_health("cat: no such file") is None


@pytest.mark.parametrize(("extra", "state"), [
    ({}, State.OK), ({"pending": 3}, State.WARN), ({"uncorrectable": 1}, State.WARN), ({"used": 95}, State.WARN),
    ({"used": 40}, State.OK), ({"health": "failed"}, State.CRIT), ({"critical": 1}, State.CRIT),
    ({"spare": 5, "spare_min": 10}, State.CRIT), ({"spare": 100, "spare_min": 0}, State.OK),
])
def test_disks(extra, state):
    assert checks.judge_disk({"dev": "sda", "health": "ok", "hours": 8760, **extra})[0] == state


def test_restart_cause():
    assert checks.restart_check("unclean", 3600, False).state == State.WARN
    assert checks.restart_check("unclean", 13 * 3600, False).state == State.OK  # old news
    assert checks.restart_check("unclean", 3600, True).state == State.OK  # its host tells it
    assert checks.restart_check("clean", 60, False).state == State.OK


class Snmp:
    def __init__(self, raw, clock=None):
        self.raw, self.clock = raw, clock

    async def get(self, *oids):
        return {o: self.clock if o == checks.HR_SYSTEM_DATE else self.raw for o in oids}


def ctx(raw, up=90300, installed=True, disks=("ABC1234", "XYZ9876")):
    comps = [NS(kind=checks.SCRIPT, index="0", name="s", enabled=True, deleted=False)] if installed else []
    comps += [NS(kind=checks.DISK, index=i, name=f"Disk {i}", enabled=True, deleted=False) for i in disks]
    return DeviceContext(NS(uptime=up, sys_descr="Linux x", virtualization=None), Snmp(raw, date(datetime.now(UTC))), comps, NOW)


async def poll(*a, **k):
    return {c.name: c for c in (await checks.HealthModule().poll(ctx(*a, **k))).checks}


async def test_poll():
    got = await poll(RAW.encode())
    assert set(got) == {"Clock", "Health script", "Last restart", "Time sync", "Disk ABC1234", "Disk XYZ9876"}
    assert got["Time sync"].state == State.OK and got["Disk ABC1234"].output.startswith("sda: healthy")


async def test_a_disk_that_vanished_is_critical():
    assert (await poll(RAW.encode(), disks=("ABC1234", "GONE")))["Disk GONE"].state == State.CRIT


async def test_silent_or_old_script_is_a_warning_but_not_right_after_a_start():
    for raw, up in ((b"", 90300), (None, 90300), (RAW.encode(), 90000 + 7200)):
        got = await poll(raw, up=up)
        assert got["Health script"].state == State.WARN and "Disk ABC1234" not in got
    assert set(await poll(b"", up=300)) == {"Clock"}


async def test_without_the_script_only_the_clock():
    assert set(await poll(None, installed=False, disks=())) == {"Clock"}
    assert not checks.HealthModule().applies_to(NS(virtualization="lxc"))


async def test_discovery_keeps_the_disks_while_the_script_is_silent():
    m = checks.HealthModule()
    assert [s.index for s in await m.discover(ctx(RAW.encode()))] == ["0", "ABC1234", "XYZ9876"]
    assert await m.discover(ctx(None)) == []
    with pytest.raises(SnmpError):
        await m.discover(ctx(b""))


def test_guest_restarted_with_its_host():
    def with_host(guest_up, host_up, host_polled=NOW):
        c = DeviceContext(NS(uptime=guest_up), None, [], NOW)
        c.host = NS(uptime=host_up, last_polled=host_polled)
        return c.restarted_with_host

    assert with_host(600, 700)
    assert not with_host(600, 86400)  # only the guest restarted
    assert with_host(600, 86400, NOW - timedelta(minutes=30))  # host not measured since: wait
    assert DeviceContext(NS(uptime=600), None, [], NOW).restarted_with_host is False


def gap(dev, start, end, booted=None):
    t = lambda m: None if m is None else NOW + timedelta(minutes=m)  # noqa: E731
    return outages.Gap(dev, t(start), t(end), t(booted))


def test_overlapping_gaps_are_one_outage():
    later = NOW + timedelta(hours=9)
    first = [gap(1, 0, 30, 25), gap(2, 2, 40, -500), gap(3, 5, 20, 15)]
    second = [gap(i, 200, 220) for i in (1, 2, 3)]
    out = outages.group([*second, *first, gap(1, 100, 120)], later)  # one device alone is no outage
    assert [o.start for o in out] == [NOW + timedelta(minutes=200), NOW]
    assert out[1].end == NOW + timedelta(minutes=40) and out[1].restarted == 2


def test_an_outage_goes_on_while_a_device_is_gone():
    out = outages.group([gap(1, 0, 30), gap(2, 0, None), gap(3, 0, 20)], NOW + timedelta(hours=2))
    assert len(out) == 1 and out[0].end is None


def test_notification_types():
    from netsync.notify_rules import problem_type

    assert problem_type("disk_health") == problem_type("clock") == "health" and problem_type("restart") == "reboot"
