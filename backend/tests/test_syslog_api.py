"""The Syslog page: which server sent a message, and the filters."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from netsync.api import syslog as api
from netsync.models import Role, SyslogMessage

ADMIN = SimpleNamespace(role=Role.ADMIN, groups=[])
VIEWER = SimpleNamespace(role=Role.VIEWER, groups=[SimpleNamespace(id=7)])


def sql(query):
    return str(query.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


class Result(list):
    def all(self):
        return list(self)


class FakeSession:
    """Answers each query in turn and keeps its SQL."""

    def __init__(self, *answers):
        self.answers, self.seen = list(answers), []

    async def execute(self, query):
        self.seen.append(sql(query))
        return Result(self.answers.pop(0))

    scalars = execute


def test_filters_narrow_the_query():
    text = sql(api.filtered(select(SyslogMessage), device_id=3, program="sshd", severity=4, hours=24, q="50%"))
    for part in ("device_id = 3", "program = 'sshd'", "severity = 4", "time >"):
        assert part in text
    assert "50/%" in text  # a typed % is a plain character


def test_sender_without_a_device_is_matched_by_address():
    text = sql(api.filtered(select(SyslogMessage), source_ip="192.0.2.5"))
    assert "source_ip = '192.0.2.5'" in text and "device_id IS NULL" in text


def test_one_entry_per_device_and_one_per_unknown_address():
    s = FakeSession([(1, "web.example.com", "192.0.2.1", "web", 5), (1, "web.example.com", "198.51.100.1", "web", 2),
                     (None, None, "192.0.2.9", "app9", 4), (None, None, "192.0.2.9", None, 1)], [("sshd", 8)])
    r = asyncio.run(api.filters(ADMIN, s, hours=24, device_id=None, source_ip=None))
    assert r["senders"] == [
        {"device_id": None, "source_ip": "192.0.2.9", "name": "app9", "count": 5},
        {"device_id": 1, "source_ip": None, "name": "web.example.com", "count": 7}]
    assert r["programs"] == [{"name": "sshd", "count": 8}]


def test_viewers_only_get_filters_for_their_own_devices():
    s = FakeSession([], [])
    asyncio.run(api.filters(VIEWER, s, hours=24, device_id=None, source_ip=None))
    assert len(s.seen) == 2 and all("group_id IN (7)" in q and "device_id IS NOT NULL" in q for q in s.seen)


def test_messages_carry_the_device_name():
    m = dict(time=datetime.now(UTC), source_ip="192.0.2.1", facility=1, severity=4, hostname="web", program="sshd", message="x")
    s = FakeSession([SyslogMessage(id=1, device_id=1, **m), SyslogMessage(id=2, device_id=None, **m)], [(1, "web.example.com")], [])
    rows = asyncio.run(api.search(ADMIN, s, hours=None))
    assert [r.device_name for r in rows] == ["web.example.com", None]
