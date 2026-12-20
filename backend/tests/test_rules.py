from netsync.models import State, ThresholdRule
from netsync.plugins.base import CheckResult
from netsync.rules.engine import RuleSet

DEVICE_ID, GROUPS = 1, {10}


def test_defaults_apply():
    rs = RuleSet([])
    cr = CheckResult("cpu_util", "CPU utilization", value=95, unit="%", output="95%")
    state, out = rs.evaluate(cr, DEVICE_ID, GROUPS)
    assert state == State.CRIT
    assert "CRIT" in out


def test_explicit_state_wins_over_ok_level():
    rs = RuleSet([])
    cr = CheckResult("if", "Interface Gi0/1", state=State.CRIT, value=1, output="down")
    assert rs.evaluate(cr, DEVICE_ID, GROUPS)[0] == State.CRIT


def test_rule_priority_and_regex():
    rules = [
        ThresholdRule(id=1, name="generic", check="storage_used", warn=80, crit=90, priority=100, enabled=True),
        ThresholdRule(id=2, name="backups", check="storage_used", warn=95, crit=98, item_regex="/backup",
                      priority=10, enabled=True),
    ]
    rs = RuleSet(rules)
    assert rs.evaluate(CheckResult("storage_used", "Filesystem /backup", value=92), DEVICE_ID, GROUPS)[0] == State.OK
    assert rs.evaluate(CheckResult("storage_used", "Filesystem /", value=92), DEVICE_ID, GROUPS)[0] == State.CRIT


def test_group_scoped_rule():
    rules = [ThresholdRule(id=1, name="core", check="cpu_util", warn=50, crit=60, device_group_id=10,
                           priority=1, enabled=True)]
    rs = RuleSet(rules)
    cr = CheckResult("cpu_util", "CPU utilization", value=55)
    assert rs.evaluate(cr, DEVICE_ID, {10})[0] == State.WARN
    assert rs.evaluate(cr, DEVICE_ID, set())[0] == State.OK  # falls back to defaults (80/90)


def test_below_direction():
    rules = [ThresholdRule(id=1, name="x", check="signal", warn=-70, crit=-80, direction="below",
                           priority=1, enabled=True)]
    rs = RuleSet(rules)
    assert rs.evaluate(CheckResult("signal", "Signal", value=-85), DEVICE_ID, GROUPS)[0] == State.CRIT
    assert rs.evaluate(CheckResult("signal", "Signal", value=-60), DEVICE_ID, GROUPS)[0] == State.OK


# --------------------------------------------------------------------------- checks in a row before a change counts

from netsync.rules.engine import confirm  # noqa: E402

OK, WARN, CRIT, UNKNOWN = State.OK, State.WARN, State.CRIT, State.UNKNOWN


def run(states, need=2, crit_now=True, start=OK):
    """Shown state after each result."""
    shown, pending, count, out = start, None, 0, []
    for s in states:
        change, pending, count = confirm(shown, s, pending, count, need, crit_now)
        shown = s if change else shown
        out.append(shown)
    return out


def test_a_one_check_spike_never_counts():
    assert run([WARN, OK, WARN, OK, OK]) == [OK, OK, OK, OK, OK]  # the lxc101 TCP flapping


def test_a_lasting_problem_counts_at_the_second_check_and_so_does_its_end():
    assert run([WARN, WARN, WARN, OK, WARN, OK, OK]) == [OK, WARN, WARN, WARN, WARN, WARN, OK]


def test_critical_counts_at_once_unless_turned_off():
    assert run([CRIT, OK, OK]) == [CRIT, CRIT, OK]
    assert run([CRIT, CRIT], crit_now=False) == [OK, CRIT]


def test_warn_and_crit_mixed_is_still_one_problem():
    assert run([WARN, CRIT, WARN], crit_now=False) == [OK, CRIT, CRIT]


def test_one_means_at_once_and_new_services_are_not_held():
    assert run([WARN, OK], need=1) == [WARN, OK]
    assert run([WARN], start=UNKNOWN) == [WARN]
    assert run([WARN, WARN, WARN], need=3) == [OK, OK, WARN]


def test_rule_sets_its_own_number():
    rules = [ThresholdRule(id=1, name="tcp", check="tcp_retrans", warn=5, crit=10, priority=1, enabled=True,
                           confirm_checks=3),
             ThresholdRule(id=2, name="cpu", check="cpu_util", warn=5, crit=10, priority=1, enabled=True)]
    rs = RuleSet(rules)
    assert rs.confirm_checks("tcp_retrans", DEVICE_ID, GROUPS, "TCP") == 3
    assert rs.confirm_checks("cpu_util", DEVICE_ID, GROUPS, "CPU") is None  # the setting
    assert rs.confirm_checks("if", DEVICE_ID, GROUPS, "Port 1") is None
