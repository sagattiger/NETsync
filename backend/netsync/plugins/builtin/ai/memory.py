"""What the AI remembers between chats: short facts people save, and a personality from the settings.

Kept small on purpose, because every word is read by the model before it answers: "always" facts go into the
cached system prompt, the rest are only added to a question they share words (or a device) with. Memory is used in
the sidebar chat only: analyses and @replies are posted as comments, which customers can read.
"""

from __future__ import annotations

import re

from sqlalchemy import select

from netsync.models import AIMemory, Device, Role

MAX_FACTS = 200
MAX_CHARS = 300  # one fact
ALWAYS_WORDS = 110  # all "always" facts together
RELEVANT_WORDS = 110  # facts picked for one question
PERSONALITY_WORDS = 80

STOP = set("""a an and any are as at be been by can could did do does for from had has have how i if in into is it its
me my no not of on or our please show so tell than that the their them then there these they this to us was we were
what when where which who why will with you your device devices
open now right current currently problem problems alert alerts happen happened last today yesterday week month
ao aos as com como da das de do dos e ela ele em essa esse esta este eu foi isso isto mais mas me meu minha na nas
no nos não o os ou para pela pelo por qual quais quando que quem se sem ser seu sua são tem um uma""".split())

_REMEMBER = re.compile(
    r"^\s*(?:please[, ]+|por favor[, ]+)?(?:remember|memori[sz]e|lembre(?:-se)?|memorize|guarde)"
    r"(?:\s*:\s*|\s+(?:that|de que|que)\b[\s:,]*|\s+(?=(?:this|este|esta|esse|essa)\s+\w))(.+)$", re.I | re.S)
_RECALL = re.compile(r"^\s*(?:what do you (?:remember|know about (?:me|us))|what(?:'s| is) in your memory|"
                     r"o que (?:você|voce) (?:lembra|se lembra))\b[^?]{0,20}\??\s*$", re.I)
_FORGET = re.compile(r"^\s*(?:please\s+)?(?:forget|esqueça|esqueca)\b", re.I)
_SECRET = re.compile(r"\b(?:password|passwd|pwd|passphrase|senha|secret|token|api[ _-]?key|community)\b"
                     r"(?:\s+\w+){0,4}?\s*(?:\bis\b|é|=|:)\s*\S+", re.I)


class MemoryRejected(ValueError):
    """A fact that can't be saved; the message is shown to the user."""


def command(text: str) -> tuple[str, str] | None:
    """("remember", fact), ("recall", "") or ("forget", "") when the message is about the memory itself.

    Read here rather than by the model: small models say "I'll remember" and save nothing."""
    if _RECALL.match(text):
        return "recall", ""
    if _FORGET.match(text):
        return "forget", ""
    m = _REMEMBER.match(text)
    if m and not text.rstrip().endswith("?"):  # "remember that outage last week?" is a question
        return "remember", m.group(1)
    return None


def clean(text: str) -> str:
    """One line, not too long, and no credentials (everyone with the chat can read the memory)."""
    out = " ".join((text or "").split())
    if not out:
        raise MemoryRejected("Write what to remember")
    if len(out) > MAX_CHARS:
        raise MemoryRejected(f"Too long: keep a fact under {MAX_CHARS} characters, or split it in two")
    if _SECRET.search(out):
        raise MemoryRejected("That looks like a password or key. Keep those in the IP Book, not in the AI's memory")
    return out


def words(text: str) -> set[str]:
    found = re.findall(r"[^\W_]+(?:[.\-][^\W_]+)*", text.lower())
    out = set()
    for w in found:
        out.add(w)
        out.update(re.split(r"[.\-]", w))
    # a plain plural matches its singular
    return {w[:-1] if len(w) > 4 and w.endswith("s") else w for w in out if len(w) > 1 and w not in STOP}


def line(text: str, host: str | None) -> str:
    return f"{host}: {text}" if host and host.lower() not in text.lower() else text


def count(text: str) -> int:
    return len(text.split())


def trim(text: str, limit: int) -> str:
    parts = (text or "").split()
    return " ".join(parts[:limit])


def always(facts: list[tuple[AIMemory, str | None]]) -> list[str]:
    return [line(f.text, host) for f, host in facts if f.always]


def relevant(facts: list[tuple[AIMemory, str | None]], question: str, page_host: str | None = None) -> list[str]:
    """The facts that share a device or words with the question, best first, within RELEVANT_WORDS."""
    asked = words(question)
    scored = []
    for f, host in facts:
        if f.always:
            continue
        score = float(len(asked & words(f.text)))
        if host and (host == page_host or asked & {host.lower(), host.lower().split(".")[0]}):
            score += 3
        if score:
            scored.append((score, f.id or 0, line(f.text, host)))
    out, used = [], 0
    for _, _, text in sorted(scored, key=lambda s: (-s[0], -s[1])):
        if used + count(text) <= RELEVANT_WORDS:
            out.append(text)
            used += count(text)
    return out


def may_edit(user) -> bool:
    return user is not None and user.role in (Role.ADMIN, Role.OPERATOR)


def mentions(text: str, hidden: set[str]) -> bool:
    low = text.lower()
    return any(re.search(rf"(?<![\w-]){re.escape(h)}(?![\w-])", low) for h in hidden)


async def load(session, user) -> list[tuple[AIMemory, str | None]]:
    """Every fact this user may read, with its device's hostname. Facts about devices outside the user's groups
    are left out, whether linked to the device or only naming it."""
    if user is None:
        return []
    rows = (await session.execute(select(AIMemory, Device.hostname).outerjoin(Device, Device.id == AIMemory.device_id)
                                  .order_by(AIMemory.always.desc(), AIMemory.id.desc()))).all()
    facts = [(f, host) for f, host in rows]
    if user.role == Role.ADMIN or not facts:
        return facts
    from netsync.api.deps import device_scope

    seen = set(await session.scalars(device_scope(select(Device.id), user)))
    hidden: set[str] = set()
    for did, host in (await session.execute(select(Device.id, Device.hostname))).all():
        if did not in seen:
            hidden |= {n for n in (host.lower(), host.lower().split(".")[0]) if len(n) >= 3}
    return [(f, host) for f, host in facts
            if (f.device_id is None or f.device_id in seen) and not mentions(f.text, hidden)]


async def hosts_in(session, notes: list[str]) -> list[str]:
    """Real hostnames the notes mention: the only words of a note the model may use as a device name."""
    if not notes:
        return []
    text = " ".join(notes)
    return [h for h in await session.scalars(select(Device.hostname))
            if mentions(text, {n for n in (h.lower(), h.lower().split(".")[0]) if len(n) >= 3})]


async def check_always(session, text: str, skip_id: int | None = None) -> None:
    rows = await session.scalars(select(AIMemory).where(AIMemory.always.is_(True)))
    used = sum(count(f.text) for f in rows if f.id != skip_id)
    if used + count(text) > ALWAYS_WORDS:
        raise MemoryRejected(f"The facts sent with every question are limited to {ALWAYS_WORDS} words, to keep answers "
                           "fast. Unpin one first")


async def add(session, text: str, author: str, device_id: int | None = None, pinned: bool = False) -> AIMemory:
    text = clean(text)
    existing = list(await session.scalars(select(AIMemory)))
    if any(f.text.lower() == text.lower() and f.device_id == device_id for f in existing):
        raise MemoryRejected("I already have that in memory")
    if len(existing) >= MAX_FACTS:
        raise MemoryRejected(f"The memory is full ({MAX_FACTS} facts). Delete some first")
    if pinned:
        await check_always(session, text)
    fact = AIMemory(text=text, always=pinned, device_id=device_id, created_by=author)
    session.add(fact)
    await session.commit()
    return fact


async def run_command(session, user, cmd: tuple[str, str], page_device: tuple[int, str] | None) -> str:
    kind, text = cmd
    if kind == "forget":
        return "To make me forget something, open **Memory** at the top of this chat and delete it there."
    if kind == "recall":
        facts = await load(session, user)
        if not facts:
            return "Nothing yet. Tell me with \"remember that …\"."
        shown = "\n".join(f"- {line(f.text, host)}" for f, host in facts[:20])
        more = f"\n\n…and {len(facts) - 20} more in **Memory**." if len(facts) > 20 else ""
        return f"I remember:\n\n{shown}{more}"
    if not may_edit(user):
        return "Only operators and admins can add to my memory."
    # "remember that this router is in rack 3" on a device page belongs to that device
    here = page_device if page_device and re.match(r"(?:this|it|est[ea]|ess[ea])\b", text.strip(), re.I) else None
    try:
        fact = await add(session, text, user.username, here[0] if here else None)
    except MemoryRejected as e:
        return f"Not saved: {e}."
    return f"Saved to memory: {line(fact.text, here[1] if here else None)}"
