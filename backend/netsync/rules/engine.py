"""Threshold rules -> service states (CheckMK style).

Rules are evaluated in priority order (lowest first); the first rule matching
check + device/group + item regex wins. If none matches, built-in defaults apply.
"""

import re
import time
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from netsync.models import State, ThresholdRule
from netsync.plugins.base import CheckResult


@dataclass(frozen=True)
class Levels:
    warn: float | None
    crit: float | None
    direction: str = "above"


DEFAULT_LEVELS: dict[str, Levels] = {
    "cpu_util": Levels(80, 90),
    "mem_used": Levels(80, 90),
    "storage_used": Levels(80, 90),
    "if": Levels(80, 95),  # port utilization %
    "ping_rtt": Levels(150, 300),
    "ping_loss": Levels(10, 50),
    "tls_days_left": Levels(21, 7, "below"),  # certificate expiry (probes)
    "tcp_retrans": Levels(5, 10),  # % of sent segments retransmitted
    "tcp_half_open": Levels(30, 500),  # connections a client opened and never completed (SYN flood)
    "udp_errors": Levels(5, 50),  # received datagrams dropped per second
    "proxy_errors": Levels(10, 30),  # % of requests a reverse proxy answered with 5xx
    "proxy_cert": Levels(14, 3, "below"),  # days until a reverse proxy's next certificate expires
    "clock": Levels(30, 300),  # seconds a clock is wrong
    "temperature": Levels(70, 85),  # sensor °C (LM-SENSORS-MIB)
}


class RuleSet:
    def __init__(self, rules: list[ThresholdRule]):
        self.rules = sorted((r for r in rules if r.enabled), key=lambda r: r.priority)
        self._regex = {r.id: re.compile(r.item_regex) for r in self.rules if r.item_regex}

    def match(self, check: str, device_id: int, group_ids: set[int], item: str) -> ThresholdRule | None:
        for r in self.rules:
            if r.check != check:
                continue
            if r.device_id is not None and r.device_id != device_id:
                continue
            if r.device_group_id is not None and r.device_group_id not in group_ids:
                continue
            if r.id in self._regex and not self._regex[r.id].search(item):
                continue
            return r
        return None

    def levels(self, check: str, device_id: int, group_ids: set[int], item: str) -> Levels | None:
        r = self.match(check, device_id, group_ids, item)
        return Levels(r.warn, r.crit, r.direction or "above") if r else DEFAULT_LEVELS.get(check)

    def confirm_checks(self, check: str, device_id: int, group_ids: set[int], item: str) -> int | None:
        """How many checks in a row the matching rule wants before a change counts (None: the setting)."""
        r = self.match(check, device_id, group_ids, item)
        return r.confirm_checks if r else None

    def evaluate(self, cr: CheckResult, device_id: int, group_ids: set[int]) -> tuple[int, str]:
        state = cr.state if cr.state is not None else State.OK
        output = cr.output
        if cr.value is None:
            return state, output
        lv = self.levels(cr.check, device_id, group_ids, cr.name)
        if lv:
            above = lv.direction == "above"

            def breached(limit):
                return limit is not None and (cr.value >= limit if above else cr.value <= limit)

            level_state = State.CRIT if breached(lv.crit) else State.WARN if breached(lv.warn) else State.OK
            if level_state > State.OK:
                op = ">=" if above else "<="
                limit = lv.crit if level_state == State.CRIT else lv.warn
                output += f" ({op} {limit:g}{cr.unit} {State(level_state).name})"
            state = max(state, level_state)
        return state, output


def confirm(old: int, new: int, pending: int | None, count: int, need: int, crit_now: bool) -> tuple[bool, int | None, int]:
    """Whether a check result changes the service's state now: (change, pending_state, pending_count).

    A new state counts once it was seen ``need`` times in a row, so a problem that is gone at the next check
    never alerts, and a recovery that does not last does not end the problem. Exceptions: the first result of a
    new service, and a new CRIT when ``crit_now`` (a device that is down should not wait)."""
    if new == old:
        return False, None, 0
    if need <= 1 or old == State.UNKNOWN or (crit_now and new == State.CRIT):
        return True, None, 0
    # from OK, any problem level continues the streak (a value swinging between WARN and CRIT is one problem)
    same = pending == new or (old == State.OK and pending not in (None, State.OK) and new != State.OK)
    count = count + 1 if same else 1
    if count >= need:
        return True, None, 0
    return False, new, count


_cache: tuple[float, RuleSet] | None = None


async def get_ruleset(session: AsyncSession, ttl: float = 60) -> RuleSet:
    global _cache
    if _cache and time.monotonic() - _cache[0] < ttl:
        return _cache[1]
    rules = list(await session.scalars(select(ThresholdRule)))
    rs = RuleSet(rules)
    _cache = (time.monotonic(), rs)
    return rs


def invalidate() -> None:
    global _cache
    _cache = None
