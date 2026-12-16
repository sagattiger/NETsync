"""An ignored device (devices.disabled) isn't a problem anywhere, and its ignored time isn't downtime."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy.dialects import postgresql

from netsync import alerting
from netsync.api import devices as api
from netsync.api.schemas import DeviceOut
from netsync.models import Device, Downtime, ignored_services
from netsync.plugins.base import AlertEvent


class Added(list):
    def add(self, obj):
        self.append(obj)


def test_ignoring_then_monitoring_again_records_the_time_as_maintenance():
    s, d = Added(), Device(id=5, hostname="a", disabled=False)
    api.set_ignored(s, d, True, "ana")
    assert d.disabled and d.disabled_at and not s
    since = d.disabled_at = d.disabled_at - timedelta(days=2)
    api.set_ignored(s, d, True, "ana")  # again: keeps the first date
    assert d.disabled_at == since
    api.set_ignored(s, d, False, "ana")
    assert not d.disabled and d.disabled_at is None
    [dt] = s
    assert isinstance(dt, Downtime) and dt.device_id == 5 and dt.start == since and dt.end > since and dt.service_id is None
    api.set_ignored(s, d, False, "ana")
    assert len(s) == 1


def out(**kw):
    base = {k: None for k in DeviceOut.model_fields}
    return DeviceOut.model_validate({**base, "id": 1, "hostname": "a", "snmp_version": "2c", "snmp_port": 161,
                                     "ip_addresses": [], "groups": [], "terminal_access": "none", **kw})


def test_ignored_device_has_no_state():
    assert out(status=2, disabled=True, status_reason="SNMP unreachable").status == 3
    d = out(status=2, disabled=False, status_reason="SNMP unreachable")
    assert d.status == 2 and d.status_reason == "SNMP unreachable"


def test_ignored_services_query():
    sql = str(ignored_services().compile(dialect=postgresql.dialect()))
    assert "devices.disabled IS true" in sql


def test_no_notification_for_an_ignored_device(monkeypatch):
    sent = []

    class Channel:
        async def send(self, ev, _cfg):
            sent.append(ev.device_id)

    class Db:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def scalars(self, _q):
            return [SimpleNamespace(id=1, name="r", channel="c", config={}, device_group_id=None, min_state=1,
                                    notify_recovery=True, problem_types=None)]

        async def get(self, model, pk):
            if model is Device:
                return SimpleNamespace(id=pk, disabled=pk == 1, groups=[])
            return SimpleNamespace(check="snmp", acknowledged=False)

        async def execute(self, _q):
            pass

        async def commit(self):
            pass

    async def nothing(*_a, **_k):
        return {} if not _a else None

    monkeypatch.setattr(alerting, "SessionLocal", Db)
    monkeypatch.setattr(alerting, "publish", nothing)
    monkeypatch.setattr(alerting, "registry", SimpleNamespace(channels={"c": Channel()}, run_hooks=nothing))
    from netsync import general

    async def cfg():
        return {"alert_skip_downtime": False}

    monkeypatch.setattr(general, "get", cfg)
    fields = AlertEvent.__dataclass_fields__
    now = datetime.now(UTC)

    def ev(device_id):
        known = {"device_id": device_id, "old_state": 0, "new_state": 2, "time": now}
        return AlertEvent(**{k: known.get(k, "x") for k in fields})

    asyncio.run(alerting.dispatch([(10, ev(1)), (11, ev(2))]))
    assert sent == [2]
