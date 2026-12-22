"""Activity recorder and Power BI export against a real PostGIS database.

Skipped unless TEST_DATABASE_URL is set (see test_store_postgres.py).
"""

import csv
import os
from datetime import UTC, datetime, timedelta

import pytest

from app.activity import CATEGORIES, ActivityRecorder
from app.export_powerbi import export
from app.schema import Feature
from app.store import PostgresStore

DSN = os.environ.get("TEST_DATABASE_URL")
pytestmark = [pytest.mark.postgres, pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL not set")]

T0 = datetime(2026, 12, 21, 21, 5, tzinfo=UTC)  # 08:05 Tuesday 22 Dec in Sydney (AEDT, UTC+11)


@pytest.fixture
async def store():
    s = PostgresStore(DSN)
    await s.init()
    async with s.pool.acquire() as c:
        await c.execute("TRUNCATE features_latest, features_history, connector_runs, activity_hourly")
    yield s
    await s.close()


def vehicle(fid, mode, sample=False):
    return Feature(
        id=fid,
        layer="transit",
        lat=-33.87,
        lon=151.2,
        timestamp=T0,
        properties={"mode": mode, "sample": sample},
    )


def plane(fid, on_ground, alt):
    return Feature(
        id=fid,
        layer="flights",
        lat=-33.9,
        lon=151.1,
        timestamp=T0,
        properties={"on_ground": on_ground, "altitude_ft": alt},
    )


async def test_snapshot_counts_healthy_layers_and_averages_per_hour(store):
    await store.upsert(
        "transit",
        [
            vehicle("a", "bus"),
            vehicle("b", "bus"),
            vehicle("c", "train"),
            vehicle("demo", "ferry", sample=True),
        ],
        seen_at=T0,
    )
    await store.upsert(
        "flights",
        [
            plane("p1", True, None),
            plane("p2", False, 3000),
            plane("p3", False, 36000),
            plane("p4", False, None),
        ],
        seen_at=T0,
    )
    await store.record_run("transit", T0 - timedelta(minutes=1), T0, True, 3, None)
    await store.record_run("flights", T0 - timedelta(hours=2), T0, True, 4, None)  # stale

    rec = ActivityRecorder(store.pool, lambda: {"transit": 900, "flights": 900, "cameras": 900})
    assert await rec.snapshot(T0) == ["transit"]  # flights is stale, cameras isn't tracked

    # second snapshot in the same hour: one bus fewer, flights now healthy
    async with store.pool.acquire() as c:
        await c.execute("DELETE FROM features_latest WHERE id = 'b'")
    await store.record_run("flights", T0, T0 + timedelta(minutes=10), True, 4, None)
    assert await rec.snapshot(T0 + timedelta(minutes=10)) == ["flights", "transit"]

    rows = {
        (r["layer"], r["category"]): r
        for r in await store.pool.fetch(
            "SELECT * FROM activity_hourly WHERE hour_utc = $1", T0.replace(minute=0)
        )
    }
    bus = rows[("transit", "bus")]
    assert (bus["samples"], bus["total_active"], bus["peak_active"]) == (2, 3, 2)
    assert rows[("transit", "ferry")]["total_active"] == 0  # the sample ferry is not counted
    assert rows[("transit", "metro")]["samples"] == 2  # zero-filled every snapshot
    assert {k[1]: r["total_active"] for k, r in rows.items() if k[0] == "flights"} == {
        "ground": 1,
        "low": 1,
        "high": 1,
        "unknown": 1,
    }
    assert rows[("flights", "high")]["samples"] == 1


async def test_export_writes_clean_star_schema_in_sydney_time(store, tmp_path):
    rows = [
        # 21:00 UTC 21 Dec = 08:00 Tue 22 Dec in Sydney (AEDT)
        (datetime(2026, 12, 21, 21, tzinfo=UTC), "transit", "bus", 6, 4800, 830),
        (datetime(2026, 12, 21, 21, tzinfo=UTC), "transit", "train", 6, 900, 152),
        # Daylight saving ends 3am Sun 5 Apr 2026: 15:00 and 16:00 UTC are both 02:00 local
        (datetime(2026, 4, 4, 15, tzinfo=UTC), "transit", "bus", 6, 600, 110),
        (datetime(2026, 4, 4, 16, tzinfo=UTC), "transit", "bus", 3, 270, 95),
        (datetime(2026, 12, 21, 21, tzinfo=UTC), "ships", "Hovercraft", 6, 6, 1),  # unknown code
        (
            datetime.now(UTC).replace(minute=0, second=0, microsecond=0),
            "transit",
            "bus",
            2,
            10,
            5,
        ),  # in progress
    ]
    await store.pool.executemany("INSERT INTO activity_hourly VALUES ($1, $2, $3, $4, $5, $6)", rows)

    counts = await export(store.pool, tmp_path)

    def read(name):
        with (tmp_path / name).open(encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))

    fact = read("fact_activity.csv")
    assert counts["fact_activity.csv"] == len(fact) == 3  # unknown and in-progress rows left out
    assert fact[0] == {
        "date": "2026-04-05",
        "hour": "2",
        "datetime_local": "2026-04-05 02:00:00",
        "category_id": "104",
        "active_hours": "190.00",
        "peak_active": "110",
        "samples": "9",
    }  # 600/6 + 270/3 = 190 vehicle-hours
    assert fact[1]["date"] == "2026-12-22" and fact[1]["hour"] == "8"
    assert fact[1]["active_hours"] == "800.00"
    dim_date = read("dim_date.csv")
    assert dim_date[0]["date"] == "2026-04-01" and dim_date[-1]["date"] == "2026-12-31"
    assert len(read("dim_category.csv")) == len(CATEGORIES) and len(read("dim_hour.csv")) == 24
    assert list(read("dim_category.csv")[0]) == ["category_id", "layer", "category", "unit", "sort_order"]


async def test_export_with_no_data_says_so(store, tmp_path):
    with pytest.raises(ValueError, match="no complete hours"):
        await export(store.pool, tmp_path)
