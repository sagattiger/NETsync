"""Router configurations, the pure part: clean an export, hide secrets, compare two versions."""

from __future__ import annotations

import hashlib
import re
from difflib import SequenceMatcher

HIDDEN = "***hidden***"
# RouterOS leaves passwords out of an export by itself. This is the second net: what it does show (SNMP communities)
# and what people write into scripts, comments and addresses.
_WORDS = (r"[\w-]*(?:password|passwd|passphrase|secret|private-key|pre-?shared-key|authentication-key|encryption-key"
          r"|trap-community|api-?key|token)")
_VALUE = r'(?:\\"(?:(?!\\").)*\\"|"(?:\\.|[^"\\])*"|[^\s";\\]+)'
_PAIR = re.compile(rf"(?i)\b({_WORDS})(\s*=\s*)(?!\\?\"\\?\"|(?:yes|no)\b){_VALUE}")
_VARIABLE = re.compile(rf"(?i)(:(?:local|global|set)\s+\\?\"?{_WORDS}\\?\"?\s+){_VALUE}")
_BEARER = re.compile(r"(?i)\b(bearer\s+|basic\s+)[A-Za-z0-9+/._~=-]{8,}")
_USERINFO = re.compile(r"(://[^/\s:@\"]+:)[^@/\s\"]+@")
_COMMUNITY = re.compile(rf"\bname={_VALUE}")


class ExportError(ValueError):
    pass


def clean(raw: str) -> str:
    """An export as NETsync keeps it: long lines joined, no export time, no secrets. ExportError when incomplete."""
    text = re.sub(r"\\\r?\n[ \t]*", "", raw or "").replace("\r\n", "\n")
    lines = [ln.rstrip() for ln in text.split("\n")]
    if not any(ln.startswith("/") for ln in lines):
        raise ExportError("the router sent no configuration")
    if any(ln.lower().startswith("#error exporting") for ln in lines):
        raise ExportError("the router could not export all of its configuration")
    out, section = [], ""
    for ln in lines:
        ln = re.sub(r"^# .*? by (RouterOS )", r"# \1", ln)  # the time of the export is not a change
        if ln.startswith("/"):
            section = ln
        elif section == "/snmp community":
            ln = _COMMUNITY.sub(f"name={HIDDEN}", ln)
        out.append(hide(ln))
    return "\n".join(out).strip("\n") + "\n"


def hide(line: str) -> str:
    line = _PAIR.sub(rf"\1\2{HIDDEN}", line)
    line = _VARIABLE.sub(rf"\1{HIDDEN}", line)
    line = _BEARER.sub(rf"\1{HIDDEN}", line)
    return _USERINFO.sub(rf"\1{HIDDEN}@", line)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def version(text: str) -> str | None:
    m = re.search(r"^# RouterOS (\S+)", text, re.M)
    return m.group(1) if m else None


def _rows(text: str) -> list[tuple[str, str]]:
    """(section, line) of every line, without the section headers themselves."""
    out, section = [], ""
    for ln in text.splitlines():
        if ln.startswith("/"):
            section = ln
        elif ln.strip() and ln != "#":
            out.append((section or "General", ln))
    return out


def compare(old: str, new: str) -> list[dict]:
    """What changed, by section: [{"section": "/ip route", "lines": [["-", "add ..."], ["+", "add ..."]]}]."""
    a, b = _rows(old), _rows(new)
    start = 0
    while start < min(len(a), len(b)) and a[start] == b[start]:
        start += 1
    end = 0
    while end < min(len(a), len(b)) - start and a[-1 - end] == b[-1 - end]:
        end += 1
    a, b = a[start:len(a) - end], b[start:len(b) - end]
    out: dict[str, list[list[str]]] = {}
    for op, a1, a2, b1, b2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "equal":
            for section, ln in a[a1:a2]:
                out.setdefault(section, []).append(["-", ln])
            for section, ln in b[b1:b2]:
                out.setdefault(section, []).append(["+", ln])
    return [{"section": s, "lines": lines} for s, lines in out.items()]


def summary(changes: list[dict]) -> dict:
    signs = [sign for c in changes for sign, _ in c["lines"]]
    return {"added": signs.count("+"), "removed": signs.count("-"), "sections": [c["section"][:80] for c in changes][:30]}


def describe(s: dict) -> str:
    """"Changed: /ip route, /tool netwatch (+3 -1 lines)": the parts, never their content."""
    names = s["sections"]
    more = f" and {len(names) - 4} more" if len(names) > 4 else ""
    return f"Configuration changed: {', '.join(names[:4])}{more} (+{s['added']} -{s['removed']} lines)"
