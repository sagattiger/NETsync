"""Outages seen in the measurements: periods in which several devices were not measured at the same time, because they
were off or because NETsync itself was. A small table keeps the gap of each device, so the history survives longer than the
raw measurements and the page does not have to search them."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import text as sql

from netsync.plugins.base import BackgroundService

log = logging.getLogger(__name__)

EVERY = 300
GAP = timedelta(minutes=8)  # devices are polled every 5 minutes
RESCAN = timedelta(days=2)
FULL_SCAN = timedelta(days=30)  # at the start and every 6 hours: also finds a device that was gone for days
FULL_EVERY = 72
MIN_DEVICES = 3  # fewer is a problem of that device, not an outage
KEEP = timedelta(days=730)

SCAN = sql("""
INSERT INTO device_gaps (device_id, gone_at, back_at, booted_at)
SELECT g.device_id, g.gone, g.back, (SELECT g.back - u.value * interval '1 second' FROM metrics u
    WHERE u.device_id = g.device_id AND u.component_id = 0 AND u.name = 'uptime' AND u.time = g.back LIMIT 1)
FROM (SELECT device_id, time AS back, lag(time) OVER (PARTITION BY device_id ORDER BY time) AS gone FROM metrics
      WHERE name = 'available' AND component_id = 0 AND value > 0 AND time > now() - make_interval(secs => :window)) g
JOIN devices d ON d.id = g.device_id
WHERE g.back - g.gone > make_interval(secs => :gap)
ON CONFLICT (device_id, back_at) DO NOTHING
""")


@dataclass
class Gap:
    device_id: int
    gone: datetime
    back: datetime | None  # None: still gone
    booted: datetime | None = None

    @property
    def restarted(self) -> bool | None:
        """True when the device itself started again during the gap. A minute of slack for the measurement itself."""
        return None if self.booted is None else self.booted > self.gone - timedelta(minutes=1)


@dataclass
class Outage:
    gaps: list[Gap] = field(default_factory=list)

    @property
    def start(self) -> datetime:
        return min(g.gone for g in self.gaps)

    @property
    def end(self) -> datetime | None:
        return None if any(g.back is None for g in self.gaps) else max(g.back for g in self.gaps)

    @property
    def restarted(self) -> int:
        return len({g.device_id for g in self.gaps if g.restarted})


def group(gaps: list[Gap], now: datetime, least: int = MIN_DEVICES) -> list[Outage]:
    """Gaps that overlap belong to one outage. Newest first."""
    out: list[tuple[Outage, datetime]] = []
    for g in sorted(gaps, key=lambda g: g.gone):
        end = g.back or now
        if out and g.gone < out[-1][1]:
            out[-1][0].gaps.append(g)
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((Outage([g]), end))
    return [o for o, _ in reversed(out) if len({g.device_id for g in o.gaps}) >= least]


async def scan(session, window: timedelta) -> None:
    await session.execute(SCAN, {"window": window.total_seconds(), "gap": GAP.total_seconds()})
    await session.execute(sql("DELETE FROM device_gaps WHERE back_at < now() - make_interval(secs => :keep)"),
                          {"keep": KEEP.total_seconds()})


class OutagesService(BackgroundService):
    name = "outages"

    async def run(self, stop: asyncio.Event) -> None:
        from netsync.db import SessionLocal

        runs = 0
        while not stop.is_set():
            started = time.monotonic()
            try:
                async with SessionLocal() as s:
                    await scan(s, RESCAN if runs % FULL_EVERY else FULL_SCAN)
                    await s.commit()
                runs += 1
            except Exception:
                log.exception("looking for outages failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=max(30, EVERY - (time.monotonic() - started)))
            except TimeoutError:
                pass
