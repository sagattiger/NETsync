"""Router configs plugin: secrets never kept, what counts as a change, when to save, and access."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from netsync.models import State
from netsync.plugins.builtin.configs import logic, service

EXPORT = r"""# 2026-01-01 10:00:00 by RouterOS 7.20.8
# software id = AAAA-BBBB
#
/interface pppoe-client
add add-default-route=yes disabled=no interface=ether1 name=pppoe-isp1 \
    user=demo@isp
/ip route
add dst-address=192.0.2.0/24 gateway=10.0.0.1
/snmp
set enabled=yes trap-community=topsecret1 trap-version=2
/snmp community
add addresses=10.0.0.0/8 name=topsecret2
"""


def test_clean_joins_lines_and_drops_the_time():
    a = logic.clean(EXPORT)
    b = logic.clean(EXPORT.replace("10:00:00", "22:13:14").replace("\n", "\r\n"))
    assert a == b and logic.digest(a) == logic.digest(b)
    assert "name=pppoe-isp1 user=demo@isp\n" in a and logic.version(a) == "7.20.8"
    assert "topsecret" not in a and "addresses=10.0.0.0/8" in a


@pytest.mark.parametrize("line", [
    "set password=hunter2x", 'set password="hunter2x and more"', "add ipsec-secret=hunter2x name=a",
    'add source=":local password \\"hunter2x\\"; :log info ok"', 'add source=":local apiToken hunter2x"',
    'add source="/tool fetch url=\\"https://x/?token=hunter2x\\""', 'add source="password=\\"hunter2x yes\\" b"',
    "add url=https://user:hunter2x@example.com/a", 'add source="http-header-field=\\"Authorization: Bearer hunter2xhunter2x\\""',
    "add wpa2-pre-shared-key=hunter2x", "set passphrase=hunter2x", "add private-key=\"hunter2x=\"",
])
def test_secrets_are_hidden(line):
    out = logic.hide(line)
    assert "hunter2x" not in out and logic.HIDDEN in out


@pytest.mark.parametrize("line", [
    "add action=mark-routing new-routing-mark=via-2 passthrough=no", 'add public-key="abc=" name=peer',
    'set password="" name=a', "add name=token-ring interface=ether1",
])
def test_normal_values_stay(line):
    assert logic.hide(line) == line


def test_a_secret_split_over_two_lines_is_hidden():
    raw = "/snmp\nset trap-community=\\\n    topsecret1 enabled=yes\n/ppp secret\nadd password=top\\\n    secret2 name=a\n"
    assert "secret1" not in logic.clean(raw) and "secret2" not in logic.clean(raw)


@pytest.mark.parametrize("raw", ["", "failure: not allowed", '/ip route\n#error exporting "/ip/dns" (timeout)\n'])
def test_incomplete_exports_are_refused(raw):
    with pytest.raises(logic.ExportError):
        logic.clean(raw)


def test_compare_names_the_section():
    old = logic.clean(EXPORT)
    new = old.replace("gateway=10.0.0.1", "gateway=10.0.0.2").replace("/snmp\n", "/ip dns\nset servers=10.0.0.3\n/snmp\n")
    changes = logic.compare(old, new)
    assert changes == [
        {"section": "/ip route", "lines": [["-", "add dst-address=192.0.2.0/24 gateway=10.0.0.1"],
                                           ["+", "add dst-address=192.0.2.0/24 gateway=10.0.0.2"]]},
        {"section": "/ip dns", "lines": [["+", "set servers=10.0.0.3"]]}]
    text = logic.describe(logic.summary(changes))
    assert text == "Configuration changed: /ip route, /ip dns (+2 -1 lines)" and "10.0.0" not in text
    assert logic.compare(old, old) == []


def test_same_line_in_another_section_is_a_change():
    assert logic.compare("/a\nset x\n/b\n", "/a\n/b\nset x\n") == [
        {"section": "/a", "lines": [["-", "set x"]]}, {"section": "/b", "lines": [["+", "set x"]]}]


def test_when_to_save_and_late():
    day, now = timedelta(hours=24), 1_000_000.0
    assert service.due({}, now, day) and not service.due({"tried": now - 3600 * 23}, now, day)
    assert service.due({"tried": now - 3700, "error": "timeout"}, now, day)  # a failed copy is tried again soon
    assert not service.due({"tried": now - 60, "error": "timeout"}, now, day)
    assert service.judge({"ok": now - 3600 * 30, "error": "timeout"}, now, day).state == State.OK
    late = service.judge({"ok": now - 3600 * 50, "error": "timeout"}, now, day)
    assert late.state == State.WARN and "timeout" in late.output
    assert service.judge({"error": "x"}, now, day).state == State.WARN


def _row(monkeypatch):
    import netsync.probing.secrets as sec

    monkeypatch.setattr(sec, "decrypt", lambda _: {"username": "u", "password": "s3cret"})
    return SimpleNamespace(id=1, name="gw", url="https://192.0.2.254", verify_tls=True, secrets_enc="x")


def test_fetch_only_exports(monkeypatch):
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, json={"ret": EXPORT})

    text = asyncio.run(service.fetch(_row(monkeypatch), httpx.MockTransport(handler)))
    assert "topsecret" not in text and len(seen) == 1
    assert seen[0].url.path == "/rest/execute" and json.loads(seen[0].content) == {"script": "/export", "as-string": ""}


def test_stored_text_is_encrypted():
    packed = service.pack("/ip route\nadd gateway=10.9.8.7\n")
    assert "10.9.8.7" not in packed
    assert service.unpack(SimpleNamespace(content_enc=packed)) == "/ip route\nadd gateway=10.9.8.7\n"


class FakeSession:
    """Just enough for save(): the newest version, added rows, no old ones."""

    def __init__(self, last=None):
        self.last, self.added = last, []

    async def scalar(self, _):
        return self.last

    async def scalars(self, _):
        return []

    def add(self, row):
        self.added.append(row)

    async def flush(self):
        pass


async def test_a_version_only_when_something_changed(monkeypatch):
    row, now, text = SimpleNamespace(id=1, name="gw"), datetime.now(UTC), logic.clean(EXPORT)
    first = FakeSession()
    assert await service.save(first, row, text, now, 100) is None  # the first copy is not a change
    v = first.added[0]
    same = FakeSession(v)
    later = now + timedelta(days=1)
    assert await service.save(same, row, text, later, 100) is None and not same.added and v.last_seen == later
    changed = FakeSession(v)
    change = await service.save(changed, row, text.replace("10.0.0.1", "10.0.0.2"), later, 100)
    assert change == {"added": 1, "removed": 1, "sections": ["/ip route"]} and changed.added[0].change == change


def test_admins_only_and_notification_type():
    from netsync.models import Role
    from netsync.notify_rules import problem_type
    from netsync.plugins.builtin.configs.api import router

    assert problem_type("config_backup") == "config"
    guard = router.dependencies[0].dependency
    with pytest.raises(Exception) as e:
        r = guard(SimpleNamespace(role=Role.OPERATOR))
        if asyncio.iscoroutine(r):
            asyncio.run(r)
    assert getattr(e.value, "status_code", None) == 403
