"""Housekeeping: settings rules, policy parsing and which data tier a graph reads."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from netsync.housekeeping import DEFAULTS, RETENTION, SETTINGS, _days_of, align, validate
from netsync.metrics_query import RANGES, source_for


def test_defaults_are_valid_and_complete():
    validate(DEFAULTS)
    keys = {f["key"] for f in SETTINGS}
    assert keys == set(DEFAULTS)
    assert set(RETENTION.values()) <= keys
    for f in SETTINGS:
        assert f["min"] <= DEFAULTS[f["key"]] <= f["max"], f["key"]


@pytest.mark.parametrize(("change", "message"), [
    ({"metrics_raw_days": 400, "metrics_hourly_days": 365}, "every poll"),
    ({"metrics_hourly_days": 2000, "metrics_daily_days": 1825}, "every poll"),
    ({"compress_after_days": 30}, "Compression"),
    ({"probe_beats_days": 500, "probe_hourly_days": 400}, "Probe"),
])
def test_invalid_combinations(change, message):
    with pytest.raises(ValueError, match=message):
        validate({**DEFAULTS, **change})


@pytest.mark.parametrize(("text", "days"), [
    ("30 days", 30), ("90 days", 90), ("1 mon", 30), ("1 year", 365), ("5 years", 1825), ("", None), (None, None),
])
def test_days_of_timescale_intervals(text, days):
    assert _days_of(text) == days


def test_graph_ranges_pick_the_right_tier():
    tiers = {name: source_for(bucket) for name, (_, bucket) in RANGES.items()}
    assert tiers == {"1h": "metrics", "6h": "metrics", "24h": "metrics", "7d": "metrics",
                     "30d": "metrics_hourly", "1y": "metrics_daily"}
    assert source_for(timedelta(days=1)) == "metrics_daily"  # daily uptime override


def test_raw_retention_covers_raw_graphs():
    """Graphs up to 7 days read raw data: the shortest allowed raw retention must cover them."""
    lo = next(f["min"] for f in SETTINGS if f["key"] == "metrics_raw_days")
    longest_raw = max(span for span, bucket in RANGES.values() if source_for(bucket) == "metrics")
    assert timedelta(days=lo) >= longest_raw


def test_refresh_windows_start_on_bucket_boundaries():
    t = datetime(2026, 10, 19, 8, 33, 17, tzinfo=UTC)
    assert align(t, timedelta(days=1)) == datetime(2026, 10, 19, tzinfo=UTC)
    assert align(t, timedelta(hours=1)) == datetime(2026, 10, 19, 8, tzinfo=UTC)
    # a 7-day window from an aligned start ends on a boundary too, so no day is ever cut in two
    start = align(t, timedelta(days=1))
    assert (start + timedelta(days=7)).hour == 0
    # local times are converted to UTC first (the rollups bucket in UTC)
    brt = datetime(2026, 10, 19, 22, 0, tzinfo=timezone(timedelta(hours=-3)))
    assert align(brt, timedelta(days=1)) == datetime(2026, 10, 20, tzinfo=UTC)


class FakeSession:
    """Answers purge()'s lookups and records each statement with the transaction it ran in."""

    def __init__(self, devices, components):
        self.devices, self.components = devices, components
        self.ran, self.tx = [], 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def execute(self, sql, params=None):
        sql = str(sql)
        self.ran.append((self.tx, sql))
        rows = []
        if sql.startswith("SELECT id FROM deleted_devices"):
            rows = [(i,) for i in self.devices]
        elif sql.startswith("SELECT id FROM components"):
            rows = [(i,) for i in self.components]
        return FakeResult(rows)

    async def commit(self):
        self.tx += 1


class FakeResult(list):
    rowcount = 1

    def first(self):
        return None


async def test_deleting_readings_lifts_the_decompression_limit(monkeypatch):
    """Old readings are compressed, and TimescaleDB refuses to delete over 100,000 of them at once by default.
    SET LOCAL ends with its transaction, so each one that deletes readings needs its own."""
    from netsync import housekeeping

    s = FakeSession(devices=[1], components=[7, 8])
    monkeypatch.setattr(housekeeping, "SessionLocal", lambda: s)
    await housekeeping.purge(DEFAULTS)
    deletes = [(i, tx) for i, (tx, sql) in enumerate(s.ran) if sql.startswith("DELETE FROM metrics ")]
    assert len({tx for _, tx in deletes}) == 2  # deleted devices, removed components
    for i, tx in deletes:
        assert any(t == tx and "SET LOCAL timescaledb.max_tuples_decompressed_per_dml_transaction = 0" in sql
                   for t, sql in s.ran[:i])
