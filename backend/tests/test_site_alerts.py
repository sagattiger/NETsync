"""Site alerts: risk levels to service states, grouping, power hints and the notification type."""

from netsync import notify_rules
from netsync.models import VIRTUAL_DEVICE_TYPES, State
from netsync.plugins.builtin.topology import plugin, site_alerts


def risk(kind, level, text="x", start=None):
    return {"kind": kind, "level": level, "text": text, "start": start}


def by_name(checks):
    return {c.name: c for c in checks}


def test_nothing_expected_gives_all_ok():
    checks = site_alerts.site_checks([])
    assert [c.name for c in checks] == ["Power", "Rain and snow", "Wind", "Thunderstorms", "Weather warning",
                                         "Fire nearby", "Flood"]
    assert all(c.state == State.OK and c.value == 0 for c in checks)
    assert by_name(checks)["Rain and snow"].output == "No heavy rain or snow in the next 12 h"


def test_levels_to_states_with_the_alert_level():
    rs = [risk("rain", 1, "Heavy rain, 8 mm/h in 3 h"), risk("wind", 2, "Strong wind, 70 km/h"),
          risk("fire", 3, "Fire seen 2 km away")]
    c = by_name(site_alerts.site_checks(rs, 2))
    assert c["Rain and snow"].state == State.OK and c["Rain and snow"].output.endswith("(below the alert level)")
    assert c["Wind"].state == State.WARN and c["Fire nearby"].state == State.CRIT
    c = by_name(site_alerts.site_checks(rs, 1))
    assert c["Rain and snow"].state == State.WARN and c["Rain and snow"].output == "Heavy rain, 8 mm/h in 3 h"
    c = by_name(site_alerts.site_checks(rs, 3))
    assert c["Wind"].state == State.OK and c["Fire nearby"].state == State.CRIT


def test_worst_risk_of_a_group_wins_and_texts_join():
    c = by_name(site_alerts.site_checks([risk("snow", 1, "Snow, about 3 cm"), risk("rain", 3, "Heavy rain, 40 mm/h now"),
                                         risk("rain", 3, "Heavy rain, 40 mm/h now")]))["Rain and snow"]
    assert c.state == State.CRIT and c.value == 3
    assert c.output == "Heavy rain, 40 mm/h now; Snow, about 3 cm"


def test_power_cut_from_dark_site_and_from_a_warning():
    dark = risk("power", 3, "All 4 devices are unreachable: possible power cut or lost uplink")
    assert by_name(site_alerts.site_checks([dark]))["Power"].state == State.CRIT
    warn = risk("warning", 2, "INMET: Tempestade (Perigo); power cuts possible")
    c = by_name(site_alerts.site_checks([warn]))
    assert c["Power"].state == State.WARN and c["Power"].output == "Power cuts possible: INMET: Tempestade (Perigo)"
    assert c["Weather warning"].state == State.WARN
    plain = risk("warning", 2, "INMET: Chuvas intensas (Perigo)")
    assert by_name(site_alerts.site_checks([plain]))["Power"].state == State.OK


def test_site_devices_are_virtual_and_have_their_problem_type():
    assert "site" in VIRTUAL_DEVICE_TYPES
    assert {notify_rules.problem_type(c) for c in site_alerts.CHECKS} == {"site"}
    assert notify_rules.problem_type("proxy_attack") == "attack"


def test_settings_off_by_default():
    assert plugin.defaults["weather_alerts"] is False and plugin.defaults["weather_alert_level"] == "2"
    assert any(s.name == "site_alerts" for s in plugin.services)
