"""What the AI chat remembers: commands, limits, picking related facts, who sees them."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from netsync.models import AIMemory, Role
from netsync.plugins.builtin.ai import chat, memory


def fact(i, text, always=False, device_id=None, host=None):
    return AIMemory(id=i, text=text, always=always, device_id=device_id, created_by="a"), host


@pytest.mark.parametrize("text, want", [
    ("Remember that the fiber provider is Vivo", ("remember", "the fiber provider is Vivo")),
    ("please remember: backups run at 02:00", ("remember", "backups run at 02:00")),
    ("remember this router is in rack 3", ("remember", "this router is in rack 3")),
    ("Lembre que o link da Vivo é o principal", ("remember", "o link da Vivo é o principal")),
    ("lembre-se de que o backup roda às 2h", ("remember", "o backup roda às 2h")),
    ("What do you remember?", ("recall", "")),
    ("o que você lembra?", ("recall", "")),
    ("forget the fiber provider", ("forget", "")),
    ("Remember that outage last week?", None),
    ("Do you remember the CPU peak of pve002?", None),
    ("Any errors in syslog?", None),
])
def test_commands(text, want):
    assert memory.command(text) == want


def test_clean_rejects_secrets_and_long_text():
    assert memory.clean("  a \n b ") == "a b"
    for bad in ("the password is hunter2", "senha do roteador: abc", "SNMP community = public", "", "x" * 301):
        with pytest.raises(memory.MemoryRejected):
            memory.clean(bad)
    assert memory.clean("Passwords are kept in the IP Book")


def test_only_related_facts_are_sent():
    facts = [fact(1, "The fiber provider is Vivo"), fact(2, "Backups run at 02:00"),
             fact(3, "this router is in rack 3", device_id=9, host="rou001.example.net"), fact(4, "We are in UTC", always=True)]
    assert memory.relevant(facts, "who is our fiber provider?") == ["The fiber provider is Vivo"]
    assert memory.relevant(facts, "when does the backup run") == ["Backups run at 02:00"]
    assert memory.relevant(facts, "where is rou001?") == ["rou001.example.net: this router is in rack 3"]
    assert memory.relevant(facts, "where is it?", "rou001.example.net") == ["rou001.example.net: this router is in rack 3"]
    assert memory.relevant(facts, "any problems open?") == []
    assert memory.always(facts) == ["We are in UTC"]


def test_related_facts_stay_within_the_word_budget():
    facts = [fact(i, "backup " + "word " * 39) for i in range(1, 9)]
    assert sum(memory.count(t) for t in memory.relevant(facts, "backup")) <= memory.RELEVANT_WORDS
    assert memory.PERSONALITY_WORDS + memory.ALWAYS_WORDS + memory.RELEVANT_WORDS <= 300


def test_prompt_has_personality_and_notes_only_in_the_chat():
    cfg, now = {"personality": "Cheerful " * 200}, datetime(2026, 12, 16, tzinfo=UTC)
    p = chat.system_prompt(cfg, now, ["Vivo is the provider"])
    assert p.count("Cheerful") == memory.PERSONALITY_WORDS and "- Vivo is the provider" in p
    assert "Cheerful" not in chat.system_prompt(cfg, now)  # @replies are comments customers can read


class Rows(list):
    def all(self):
        return list(self)


class Db:
    """load() for a non-admin: facts, then allowed device ids, then every device."""

    def __init__(self, facts, allowed, devices):
        self.results, self.allowed = [Rows(facts), Rows(devices)], allowed

    async def execute(self, _q):
        return self.results.pop(0)

    async def scalars(self, _q):
        return self.allowed


def test_facts_about_devices_outside_the_users_groups_are_hidden():
    facts = [fact(1, "is in rack 3", device_id=2, host="sw2.lan"), fact(2, "sw2 will be replaced"),
             fact(3, "sw1 is new"), fact(4, "sw20 is planned")]
    user = SimpleNamespace(role=Role.OPERATOR, groups=[])
    got = asyncio.run(memory.load(Db(facts, [1], [(1, "sw1.lan"), (2, "sw2.lan")]), user))
    assert [f.id for f, _ in got] == [3, 4]
    admin = SimpleNamespace(role=Role.ADMIN, groups=[])
    assert len(asyncio.run(memory.load(Db(facts, [], []), admin))) == 4
    assert asyncio.run(memory.load(Db(facts, [], []), None)) == []


def test_viewers_cannot_save():
    viewer = SimpleNamespace(role=Role.VIEWER, username="v", groups=[])
    assert "Only operators" in asyncio.run(memory.run_command(None, viewer, ("remember", "x"), None))


def test_this_router_is_saved_for_the_device_on_screen(monkeypatch):
    saved = []

    async def add(_s, text, author, device_id=None, pinned=False):
        saved.append(device_id)
        return AIMemory(text=text)

    monkeypatch.setattr(memory, "add", add)
    op = SimpleNamespace(role=Role.OPERATOR, username="o", groups=[])
    out = asyncio.run(memory.run_command(None, op, ("remember", "this router is in rack 3"), (9, "rou001")))
    asyncio.run(memory.run_command(None, op, ("remember", "Vivo is the provider"), (9, "rou001")))
    assert saved == [9, None] and out == "Saved to memory: rou001: this router is in rack 3"


def test_only_real_hostnames_in_notes_count_as_devices():
    db = Db([], ["rou001.lan", "sw2.lan"], [])
    assert asyncio.run(memory.hosts_in(db, ["Vivo: the core router is rou001"])) == ["rou001.lan"]
    assert asyncio.run(memory.hosts_in(db, [])) == []


def test_general_questions_do_not_pull_notes():
    facts = [fact(1, "support phone is open 24/7")]
    assert memory.relevant(facts, "What problems are open right now?") == []
    assert memory.relevant(facts, "when is support open?")


def test_a_search_word_nobody_typed_is_dropped():
    schema = {"properties": {"query": {}, "only_problems": {}}}
    args = {"query": "Home", "only_problems": True}
    assert chat.guard_device(args, schema, "which devices have problems?", None) == {"only_problems": True}
    assert chat.guard_device({"query": "debian"}, schema, "list the debian servers", None) == {"query": "debian"}


def test_an_invented_device_number_is_dropped():
    schema = {"properties": {"device": {}, "limit": {}}}
    assert chat.guard_device({"device": "1234567890"}, schema, "what problems are open?", None) == {}
    assert chat.guard_device({"device": "12"}, schema, "problems on device 12?", None) == {"device": "12"}
