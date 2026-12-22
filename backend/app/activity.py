"""Long-term activity counts: what was on the map, per category, hour by hour.

Every SNAPSHOT_SECONDS the recorder counts the current features of each
tracked layer by category (buses, trains, cargo ships, Watch and Act fires...)
and adds that to the hour's row in `activity_hourly`. That table is what the
Power BI export reads (see app/export_powerbi.py), and it outlives the 24 h
position history.

Two data-quality rules:
- A layer is only counted while its source is healthy (a successful run in the
  last few poll intervals) and on real data, not demo/sample data. A source
  outage leaves a gap (fewer samples) instead of recording false zeros.
- Every known category of a healthy layer gets a row in every snapshot, zeros
  included, so total/samples is a true hourly average for each category.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

log = logging.getLogger(__name__)

SNAPSHOT_SECONDS = 600
FIRST_SNAPSHOT_DELAY = 120  # let the pollers refresh the map after a restart


@dataclass(frozen=True)
class Category:
    id: int  # stable surrogate key for the BI category table; never reuse or renumber
    layer: str
    code: str  # value stored in activity_hourly.category
    label: str
    color: str  # same colour as on the map, so the dashboard matches the site


LAYERS: dict[str, tuple[str, str]] = {  # layer -> (label, unit)
    "transit": ("Public transport", "vehicles"),
    "flights": ("Flights", "aircraft"),
    "ships": ("Ships", "vessels"),
    "fires": ("Bushfire incidents", "incidents"),
}

CATEGORIES: list[Category] = [
    Category(101, "transit", "train", "Trains", "#f6891f"),
    Category(102, "transit", "metro", "Metro", "#168388"),
    Category(103, "transit", "lightrail", "Light rail", "#ee343f"),
    Category(104, "transit", "bus", "Buses", "#00a3e0"),
    Category(105, "transit", "ferry", "Ferries", "#5ab031"),
    Category(199, "transit", "other", "Other", "#868e96"),
    Category(201, "flights", "ground", "On ground", "#8a919c"),
    Category(202, "flights", "low", "Airborne below 10,000 ft", "#f59f00"),
    Category(203, "flights", "high", "Airborne 10,000 ft and above", "#d9480f"),
    Category(299, "flights", "unknown", "Airborne, altitude unknown", "#adb5bd"),
    Category(301, "ships", "Cargo", "Cargo", "#2f9e44"),
    Category(302, "ships", "Tanker", "Tanker", "#e03131"),
    Category(303, "ships", "Passenger", "Passenger", "#7048e8"),
    Category(304, "ships", "Fishing", "Fishing", "#b5651d"),
    Category(305, "ships", "Tug / service", "Tug / service", "#0c8599"),
    Category(306, "ships", "Sailing / pleasure", "Sailing / pleasure", "#d6336c"),
    Category(307, "ships", "High-speed craft", "High-speed craft", "#e8a200"),
    Category(308, "ships", "Military", "Military", "#495057"),
    Category(398, "ships", "Other", "Other", "#868e96"),
    Category(399, "ships", "Unknown", "Unknown type", "#4c5a6b"),
    Category(401, "fires", "Emergency Warning", "Emergency Warning", "#c92a2a"),
    Category(402, "fires", "Watch and Act", "Watch and Act", "#f76707"),
    Category(403, "fires", "Advice", "Advice", "#f2b705"),
    Category(404, "fires", "Not Applicable", "Not Applicable", "#8d6e63"),
]

# Where a value outside the known list is counted (e.g. a new mode TfNSW adds).
FALLBACK = {"transit": "other", "flights": "unknown", "ships": "Other", "fires": "Not Applicable"}

CATEGORY_BY_CODE = {(c.layer, c.code): c for c in CATEGORIES}

# One query for all tracked layers. Sample/demo features are never counted.
COUNT_SQL = """
SELECT layer,
       CASE layer
           WHEN 'flights' THEN CASE
               WHEN (properties ->> 'on_ground')::boolean THEN 'ground'
               WHEN properties ->> 'altitude_ft' IS NULL THEN 'unknown'
               WHEN (properties ->> 'altitude_ft')::numeric < 10000 THEN 'low'
               ELSE 'high' END
           WHEN 'ships'   THEN coalesce(properties ->> 'category', 'Unknown')
           WHEN 'transit' THEN properties ->> 'mode'
           WHEN 'fires'   THEN properties ->> 'alert_level'
       END AS category,
       count(*) AS n
FROM features_latest
WHERE layer = ANY($1::text[])
  AND coalesce(properties ->> 'sample', 'false') <> 'true'
GROUP BY 1, 2
"""

UPSERT_SQL = """
INSERT INTO activity_hourly (hour_utc, layer, category, samples, total_active, peak_active)
SELECT $1, t.layer, t.category, 1, t.n, t.n
FROM unnest($2::text[], $3::text[], $4::int[]) AS t(layer, category, n)
ON CONFLICT (hour_utc, layer, category) DO UPDATE SET
    samples      = activity_hourly.samples + 1,
    total_active = activity_hourly.total_active + EXCLUDED.total_active,
    peak_active  = greatest(activity_hourly.peak_active, EXCLUDED.peak_active)
"""


def complete_counts(layers: list[str], rows: list[tuple[str, str | None, int]]) -> dict[tuple[str, str], int]:
    """Zero-fill every known category of `layers` and fold unknown values into the fallback."""
    counts = {(c.layer, c.code): 0 for c in CATEGORIES if c.layer in layers}
    for layer, code, n in rows:
        key = (layer, code) if (layer, code) in counts else (layer, FALLBACK[layer])
        counts[key] += n
    return counts


class ActivityRecorder:
    """`live_layers()` returns {layer: max age in seconds of its last successful run}
    for the layers that are on real data right now (main.py builds it from the workers)."""

    def __init__(self, pool, live_layers: Callable[[], dict[str, int]]) -> None:
        self.pool = pool
        self.live_layers = live_layers
        self.last_snapshot: datetime | None = None

    async def snapshot(self, now: datetime | None = None) -> list[str]:
        """Take one snapshot; returns the layers that were counted."""
        now = now or datetime.now(UTC)
        candidates = {k: v for k, v in self.live_layers().items() if k in LAYERS}
        if not candidates:
            return []
        async with self.pool.acquire() as conn:
            last_ok = dict(
                await conn.fetch(
                    "SELECT layer, max(started_at) FROM connector_runs"
                    " WHERE ok AND layer = ANY($1::text[]) GROUP BY layer",
                    list(candidates),
                )
            )
            healthy = sorted(
                layer
                for layer, max_age in candidates.items()
                if layer in last_ok and now - last_ok[layer] <= timedelta(seconds=max_age)
            )
            if not healthy:
                return []
            rows = await conn.fetch(COUNT_SQL, healthy)
            counts = complete_counts(healthy, [(r["layer"], r["category"], r["n"]) for r in rows])
            hour = now.replace(minute=0, second=0, microsecond=0)
            await conn.execute(
                UPSERT_SQL,
                hour,
                [k[0] for k in counts],
                [k[1] for k in counts],
                list(counts.values()),
            )
        self.last_snapshot = now
        return healthy

    async def run_forever(self) -> None:
        await asyncio.sleep(FIRST_SNAPSHOT_DELAY)
        while True:
            try:
                await self.snapshot()
            except Exception:  # noqa: BLE001 - never let reporting take the app down
                log.exception("activity snapshot failed")
            await asyncio.sleep(SNAPSHOT_SECONDS)
