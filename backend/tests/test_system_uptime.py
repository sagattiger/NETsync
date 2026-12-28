"""Only a restart of the device is a reboot, not a restart of its SNMP service."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS

import pytest

from netsync.models import State
from netsync.plugins.builtin import system
from netsync.snmp.client import SnmpError, SnmpTimeout

DAY = 86400


class FakeSnmp:
    def __init__(self, service, host=None, v1=False, timeout=False):
        self.values = {system.SYS_UPTIME: service * 100, system.HR_UPTIME: None if host is None else host * 100}
        self.v1, self.timeout = v1, timeout

    async def get(self, *oids):
        if self.timeout:
            raise SnmpTimeout("timeout")
        if self.v1 and any(self.values[o] is None for o in oids):
            raise SnmpError("noSuchName")
        return {o: self.values[o] for o in oids}


async def check(previous, snmp):
    device = NS(uptime=previous)
    result = await system.SystemModule().poll(NS(device=device, snmp=snmp, components=lambda kind: []))
    return result.checks[0], device.uptime


async def test_restart_of_the_snmp_service_is_no_reboot():
    c, saved = await check(5 * DAY, FakeSnmp(service=90, host=5 * DAY + 300))
    assert c.state == State.OK and "rebooted" not in c.output
    assert saved == 5 * DAY + 300


async def test_restart_of_the_device_is_a_reboot():
    c, saved = await check(5 * DAY, FakeSnmp(service=60, host=90))
    assert c.state == State.WARN and c.output == "Device rebooted, up 0d 0h 1m" and saved == 90


@pytest.mark.parametrize("v1", [False, True])
async def test_device_without_a_host_uptime_uses_the_service_uptime(v1):
    c, saved = await check(5 * DAY, FakeSnmp(service=60, v1=v1))
    assert c.state == State.WARN and saved == 60
    c, saved = await check(60, FakeSnmp(service=360, v1=v1))
    assert c.state == State.OK and saved == 360


async def test_counter_that_starts_over_after_497_days_is_no_reboot():
    c, _ = await check(2**32 // 100 - 200, FakeSnmp(service=100, host=100))
    assert c.state == State.OK


async def test_no_answer_still_marks_the_device_down():
    with pytest.raises(SnmpTimeout):
        await check(DAY, FakeSnmp(service=0, timeout=True))


async def test_a_reboot_stays_a_warning_long_enough_for_an_alert():
    now = datetime.now(UTC)

    async def at(uptime, previous, age=timedelta(days=9), **ctx):
        device = NS(uptime=previous, created_at=now - age)
        ctx = {"components": lambda kind: [], "now": now, **ctx}
        r = await system.SystemModule().poll(NS(device=device, snmp=FakeSnmp(uptime, uptime), **ctx))
        return r.checks[0]

    assert (await at(400, 100)).state == State.WARN  # the second poll after the restart
    assert (await at(1300, 1000)).state == State.OK
    assert (await at(400, 100, age=timedelta(seconds=200))).state == State.OK  # just added to NETsync
    with_host = await at(100, 5 * DAY, restarted_with_host=True)
    assert with_host.state == State.OK and "rebooted" in with_host.output
    assert (await at(100, 5 * DAY, components=lambda kind: [1])).state == State.OK  # "Last restart" tells it
