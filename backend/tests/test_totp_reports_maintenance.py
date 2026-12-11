"""Two-factor codes, the monthly availability numbers, and who gets maintenance notices."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

import pytest

from netsync import reports, totp
from netsync.api import maintenance
from netsync.models import State

RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # "12345678901234567890", the RFC 6238 test key


def test_totp_matches_rfc_6238():
    assert totp.code_at(RFC_SECRET, 59 // 30) == "287082"
    assert totp.code_at(RFC_SECRET, 1111111109 // 30) == "081804"


def test_totp_accepts_drift_and_refuses_replays():
    now = 1_700_000_000
    step = now // 30
    assert totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, step), now=now) == step
    assert totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, step - 1), now=now) == step - 1  # phone a bit behind
    assert totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, step - 3), now=now) is None
    assert totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, step), last_step=step, now=now) is None  # used already
    assert totp.verify(RFC_SECRET, "12 34 5", now=now) is None


def test_recovery_codes_work_once():
    codes = totp.new_recovery_codes()
    assert len(codes) == 8 and len(set(codes)) == 8
    hashes = [totp.hash_recovery(c) for c in codes]
    left = totp.use_recovery(hashes, codes[0].upper())
    assert left is not None and len(left) == 7
    assert totp.use_recovery(left, codes[0]) is None
    assert totp.use_recovery(hashes, "") is None


def test_setup_uri_and_qr():
    uri = totp.otpauth_uri("ABC", "ana smith")
    assert uri.startswith("otpauth://totp/NETsync%3Aana%20smith?secret=ABC&issuer=NETsync")
    assert totp.qr_svg(uri).startswith("data:image/svg+xml")


def test_month_bounds():
    tz = ZoneInfo("America/Sao_Paulo")
    start, end, label = reports.month_bounds(None, tz, now=datetime(2026, 1, 1, 12, tzinfo=UTC))
    assert (start.year, start.month, end.year, end.month, label) == (2025, 12, 2026, 1, "December 2025")
    start, end, _ = reports.month_bounds("2026-02", tz)
    assert (end - start) == timedelta(days=28)
    with pytest.raises(ValueError):
        reports.month_bounds("2026-13", tz)


T0 = datetime(2026, 11, 1, tzinfo=UTC)
END = datetime(2026, 12, 1, tzinfo=UTC)


def h(n):
    return T0 + timedelta(hours=n)


def test_down_intervals_from_state_changes():
    changes = [(h(10), State.CRIT), (h(12), State.OK), (h(20), State.WARN), (h(30), State.CRIT)]
    assert reports.down_intervals(State.OK, changes, T0, END) == [(h(10), h(12)), (h(30), END)]
    # down when the month started
    assert reports.down_intervals(State.CRIT, [(h(1), State.OK)], T0, END) == [(T0, h(1))]


def test_maintenance_is_not_down_time():
    down = [(h(10), h(14))]
    assert reports.subtract(down, [(h(11), h(12))]) == [(h(10), h(11)), (h(12), h(14))]
    assert reports.subtract(down, [(h(0), h(20))]) == []
    period = (END - T0).total_seconds() - 3600
    assert reports.availability(3 * 3600, period) == round(100 * (1 - 3 * 3600 / period), 3)
    assert reports.availability(0, 0) is None


def test_clean_addresses():
    assert reports.clean_addresses("a@x.com; b@y.org a@x.com") == "a@x.com, b@y.org"
    with pytest.raises(ValueError):
        reports.clean_addresses("a@x.com, nope")


def test_notices_list_only_the_customers_own_devices():
    device_groups = {1: {10}, 2: {20}, 3: {10, 20}}
    names = {1: "r1", 2: "r2", 3: "shared"}
    customers = [("ana@a.com", {10}), ("bob@b.com", {20}), ("cid@c.com", {30})]
    plan = maintenance.plan_notices(device_groups, customers, names)
    assert plan == {"ana@a.com": ["r1", "shared"], "bob@b.com": ["r2", "shared"]}


def test_notice_text_mentions_time_devices_and_message():
    subject, body = maintenance.notice_text("planned", h(2), h(4), "Firmware upgrade", ["r1"])
    assert subject.startswith("[NETsync] Scheduled maintenance") and "Firmware upgrade" in body and "- r1" in body
    subject, body = maintenance.notice_text("cancel", h(2), h(4), "Firmware upgrade", ["r1"])
    assert "cancelled" in subject.lower() and "Firmware upgrade" not in body


def test_maintenance_batches_group_downtimes():
    a = NS(id=1, batch="b1", device_id=5, service_id=None, start=h(1), end=h(2), comment="x", author="op", notify=True)
    b = NS(id=2, batch="b1", device_id=6, service_id=None, start=h(1), end=h(2), comment="x", author="op", notify=True)
    c = NS(id=3, batch=None, device_id=7, service_id=None, start=h(5), end=h(6), comment=None, author="op", notify=False)
    out = maintenance.batches([(a, "r5"), (b, "r6"), (c, "r7")])
    assert [m["id"] for m in out] == ["dt3", "b1"]
    assert [d["hostname"] for d in out[1]["devices"]] == ["r5", "r6"]


def test_report_html_escapes_names():
    r = {"group": {"id": 1, "name": "<Acme>"}, "period": {"label": "November 2026"},
         "summary": {"devices": 1, "problems": 0, "availability": 99.5, "crit_problems": 0},
         "devices": [{"name": "r<1>", "kind": "device", "availability": 99.5, "down_seconds": 3600,
                      "maintenance_seconds": 0, "services": [], "services_ok": 3}],
         "problems": [], "problems_cut": 0}
    out = reports.render_html(r, ZoneInfo("UTC"))
    assert "&lt;Acme&gt;" in out and "r&lt;1&gt;" in out and "<Acme>" not in out
    assert "99.5 %" in reports.render_text(r)
