"""Export OzWatch activity data as clean CSVs for Power BI (a star schema).

    python -m app.export_powerbi --out powerbi_export

Writes four files:
  fact_activity.csv  one row per Sydney-local hour x category
  dim_date.csv       one row per day, whole months, no gaps (mark it as the date table)
  dim_category.csv   one row per category (e.g. Buses), with its layer and unit
  dim_hour.csv       one row per hour of the day, with a time band (morning peak...)

Times are converted from UTC to Sydney local time. Only complete hours are
exported. Before writing, the data is checked: no blanks, no duplicate keys,
every key present in its lookup table.

Reads DATABASE_URL (same as the app) unless --database-url is given.
"""

from __future__ import annotations

import argparse
import asyncio
import calendar
import csv
import logging
import sys
from datetime import date, timedelta
from pathlib import Path

from app.activity import CATEGORIES, CATEGORY_BY_CODE, LAYERS

log = logging.getLogger("ozwatch.export")

TIMEZONE = "Australia/Sydney"

# Average per UTC hour first, then group into local hours. On the night daylight
# saving ends, two UTC hours become the same local hour (02:00 happens twice);
# summing their averages keeps that row correct as "activity hours" and keeps
# (date, hour, category) unique.
FACT_SQL = f"""
WITH per_hour AS (
    SELECT hour_utc, layer, category, samples, peak_active,
           total_active::numeric / samples AS avg_active
    FROM activity_hourly
    WHERE samples > 0
      AND hour_utc < date_trunc('hour', now())   -- complete hours only
      AND ($1::date IS NULL OR hour_utc >= $1::date)
)
SELECT (hour_utc AT TIME ZONE '{TIMEZONE}')::date                AS local_date,
       extract(hour FROM hour_utc AT TIME ZONE '{TIMEZONE}')::int AS local_hour,
       layer,
       category,
       round(sum(avg_active), 2) AS active_hours,
       max(peak_active)          AS peak_active,
       sum(samples)::int         AS samples
FROM per_hour
GROUP BY 1, 2, 3, 4
ORDER BY 1, 2, 3, 4
"""

FACT_COLUMNS = ["date", "hour", "datetime_local", "category_id", "active_hours", "peak_active", "samples"]
DATE_COLUMNS = [
    "date", "year", "quarter", "month_number", "month_name", "year_month",
    "week_start", "day_of_month", "day_of_week_number", "day_name", "day_type",
]  # fmt: skip
CATEGORY_COLUMNS = ["category_id", "layer", "category", "unit", "sort_order", "color_hex"]
HOUR_COLUMNS = ["hour", "hour_label", "time_band", "time_band_order"]

TIME_BANDS = [  # (first hour, last hour, label)
    (0, 5, "Overnight"),
    (6, 9, "Morning peak"),
    (10, 14, "Daytime"),
    (15, 18, "Afternoon peak"),
    (19, 23, "Evening"),
]


def build_dim_category() -> list[dict]:
    return [
        {
            "category_id": c.id,
            "layer": LAYERS[c.layer][0],
            "category": c.label,
            "unit": LAYERS[c.layer][1],
            "sort_order": i,
            "color_hex": c.color,
        }
        for i, c in enumerate(CATEGORIES, start=1)
    ]


def build_dim_hour() -> list[dict]:
    rows = []
    for order, (first, last, label) in enumerate(TIME_BANDS, start=1):
        for h in range(first, last + 1):
            rows.append(
                {"hour": h, "hour_label": f"{h:02d}:00", "time_band": label, "time_band_order": order}
            )
    return rows


def build_dim_date(first: date, last: date) -> list[dict]:
    """Whole calendar months from `first` to `last`, so DAX time intelligence
    (DATEADD, month-on-month) always has the complete months it expects."""
    start = first.replace(day=1)
    end = last.replace(day=calendar.monthrange(last.year, last.month)[1])
    rows, d = [], start
    while d <= end:
        rows.append(
            {
                "date": d.isoformat(),
                "year": d.year,
                "quarter": f"Q{(d.month - 1) // 3 + 1}",
                "month_number": d.month,
                "month_name": calendar.month_abbr[d.month],
                "year_month": f"{d.year}-{d.month:02d}",
                "week_start": (d - timedelta(days=d.weekday())).isoformat(),
                "day_of_month": d.day,
                "day_of_week_number": d.isoweekday(),  # 1 = Monday
                "day_name": calendar.day_abbr[d.weekday()],
                "day_type": "Weekend" if d.weekday() >= 5 else "Weekday",
            }
        )
        d += timedelta(days=1)
    return rows


def shape_fact(rows) -> tuple[list[dict], int]:
    """DB rows -> fact rows keyed by category_id. Returns (rows, skipped unknown categories)."""
    out, skipped = [], 0
    for r in rows:
        cat = CATEGORY_BY_CODE.get((r["layer"], r["category"]))
        if cat is None:  # the recorder only writes known codes, so this means a renamed category
            skipped += 1
            continue
        d, h = r["local_date"], r["local_hour"]
        out.append(
            {
                "date": d.isoformat(),
                "hour": h,
                "datetime_local": f"{d.isoformat()} {h:02d}:00:00",
                "category_id": cat.id,
                "active_hours": f"{float(r['active_hours']):.2f}",
                "peak_active": r["peak_active"],
                "samples": r["samples"],
            }
        )
    return out, skipped


def validate(fact: list[dict], dim_date: list[dict], dim_category: list[dict], dim_hour: list[dict]) -> None:
    """Fail loudly rather than hand Power BI a broken model."""
    problems = []
    for name, rows, cols in [
        ("fact_activity", fact, FACT_COLUMNS),
        ("dim_date", dim_date, DATE_COLUMNS),
        ("dim_category", dim_category, CATEGORY_COLUMNS),
        ("dim_hour", dim_hour, HOUR_COLUMNS),
    ]:
        blanks = sum(1 for r in rows for c in cols if r.get(c) is None or r.get(c) == "")
        if blanks:
            problems.append(f"{name}: {blanks} blank values")

    keys = [(r["date"], r["hour"], r["category_id"]) for r in fact]
    if len(keys) != len(set(keys)):
        problems.append(
            f"fact_activity: {len(keys) - len(set(keys))} duplicate (date, hour, category_id) rows"
        )
    for name, rows, key in [
        ("dim_date", dim_date, "date"),
        ("dim_category", dim_category, "category_id"),
        ("dim_hour", dim_hour, "hour"),
    ]:
        values = [r[key] for r in rows]
        if len(values) != len(set(values)):
            problems.append(f"{name}: duplicate {key}")

    for col, dim, key in [("date", dim_date, "date"), ("category_id", dim_category, "category_id"),
                          ("hour", dim_hour, "hour")]:  # fmt: skip
        missing = {r[col] for r in fact} - {r[key] for r in dim}
        if missing:
            problems.append(f"fact_activity.{col}: {len(missing)} values not in the lookup table")
    complete = [r for r in fact if all(r.get(c) not in (None, "") for c in FACT_COLUMNS)]
    if any(float(r["active_hours"]) < 0 or r["peak_active"] < 0 or r["samples"] <= 0 for r in complete):
        problems.append("fact_activity: negative counts or empty samples")
    if problems:
        raise ValueError("export failed validation:\n  " + "\n  ".join(problems))


def write_csv(path: Path, rows: list[dict], columns: list[str]) -> None:
    # utf-8-sig: the BOM makes Excel open it correctly too; Power BI handles both.
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)


async def export(pool, out_dir: Path, since: date | None = None) -> dict[str, int]:
    """Query, check and write the CSVs. Returns {file name: data rows}."""
    rows = await pool.fetch(FACT_SQL, since)
    fact, skipped = shape_fact(rows)
    if skipped:
        log.warning("skipped %d rows with an unknown category", skipped)
    if not fact:
        raise ValueError("no complete hours in activity_hourly yet: let the app run for a while first")
    dates = [date.fromisoformat(r["date"]) for r in fact]
    tables = {
        "fact_activity.csv": (fact, FACT_COLUMNS),
        "dim_date.csv": (build_dim_date(min(dates), max(dates)), DATE_COLUMNS),
        "dim_category.csv": (build_dim_category(), CATEGORY_COLUMNS),
        "dim_hour.csv": (build_dim_hour(), HOUR_COLUMNS),
    }
    validate(*(t[0] for t in tables.values()))
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, (data, cols) in tables.items():
        write_csv(out_dir / name, data, cols)
    return {name: len(data) for name, (data, _) in tables.items()}


async def _main(args) -> int:
    import asyncpg

    from app.config import get_settings

    dsn = args.database_url or get_settings().database_url
    if not dsn:
        print("Set DATABASE_URL or pass --database-url", file=sys.stderr)
        return 2
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=2)
    try:
        counts = await export(pool, Path(args.out), args.since)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    finally:
        await pool.close()
    for name, n in counts.items():
        print(f"{n:>8,} rows  {Path(args.out) / name}")
    return 0


def main() -> None:
    p = argparse.ArgumentParser(description="Export OzWatch activity data as CSVs for Power BI.")
    p.add_argument("--out", default="powerbi_export", help="output folder (default: powerbi_export)")
    p.add_argument("--since", type=date.fromisoformat, help="only export from this date (YYYY-MM-DD, UTC)")
    p.add_argument("--database-url", help="defaults to DATABASE_URL")
    sys.exit(asyncio.run(_main(p.parse_args())))


if __name__ == "__main__":
    main()
