"""Activity categories and the Power BI export's lookup tables and checks (no database)."""

from datetime import date

import pytest

from app.activity import CATEGORIES, FALLBACK, LAYERS, complete_counts
from app.export_powerbi import (
    build_dim_category,
    build_dim_date,
    build_dim_hour,
    shape_fact,
    validate,
)

# ---------- pure functions ----------


def test_category_ids_and_codes_are_unique_and_fallbacks_exist():
    assert len({c.id for c in CATEGORIES}) == len(CATEGORIES)
    assert len({(c.layer, c.code) for c in CATEGORIES}) == len(CATEGORIES)
    codes = {(c.layer, c.code) for c in CATEGORIES}
    assert set(FALLBACK) == set(LAYERS)
    assert all((layer, code) in codes for layer, code in FALLBACK.items())


def test_complete_counts_zero_fills_and_folds_unknown_values():
    counts = complete_counts(["transit"], [("transit", "bus", 900), ("transit", "monorail", 2)])
    assert counts[("transit", "bus")] == 900
    assert counts[("transit", "ferry")] == 0  # zero recorded, not missing
    assert counts[("transit", "other")] == 2
    assert all(layer == "transit" for layer, _ in counts)


def test_dim_date_covers_whole_months_without_gaps():
    rows = build_dim_date(date(2026, 12, 22), date(2027, 2, 3))
    assert rows[0]["date"] == "2026-12-01" and rows[-1]["date"] == "2027-02-28"
    assert len(rows) == 31 + 31 + 28
    jan1 = next(r for r in rows if r["date"] == "2027-01-01")
    assert jan1 == {
        "date": "2027-01-01",
        "year": 2027,
        "quarter": "Q1",
        "month_number": 1,
        "month_name": "Jan",
        "year_month": "2027-01",
        "week_start": "2026-12-28",
        "day_of_month": 1,
        "day_of_week_number": 5,
        "day_name": "Fri",
        "day_type": "Weekday",
    }


def test_dim_hour_has_every_hour_once():
    rows = build_dim_hour()
    assert [r["hour"] for r in rows] == list(range(24))
    assert rows[8]["time_band"] == "Morning peak" and rows[8]["hour_label"] == "08:00"


def test_validate_catches_duplicates_blanks_and_orphans():
    dims = (build_dim_date(date(2027, 1, 1), date(2027, 1, 1)), build_dim_category(), build_dim_hour())
    row = {
        "date": "2027-01-01",
        "hour": 8,
        "datetime_local": "2027-01-01 08:00:00",
        "category_id": 104,
        "active_hours": "10.00",
        "peak_active": 12,
        "samples": 6,
    }
    validate([row], *dims)
    with pytest.raises(ValueError, match="duplicate"):
        validate([row, dict(row)], *dims)
    with pytest.raises(ValueError, match="blank"):
        validate([row | {"active_hours": ""}], *dims)
    with pytest.raises(ValueError, match="not in the lookup"):
        validate([row | {"category_id": 999}], *dims)


def test_shape_fact_skips_unknown_categories():
    r = {
        "local_date": date(2027, 1, 1),
        "local_hour": 7,
        "layer": "transit",
        "category": "bus",
        "active_hours": 812.5,
        "peak_active": 830,
        "samples": 6,
    }
    rows, skipped = shape_fact([r, r | {"category": "hovercraft"}])
    assert skipped == 1
    assert rows == [
        {
            "date": "2027-01-01",
            "hour": 7,
            "datetime_local": "2027-01-01 07:00:00",
            "category_id": 104,
            "active_hours": "812.50",
            "peak_active": 830,
            "samples": 6,
        }
    ]


def test_every_category_has_a_hex_colour():
    assert all(len(c.color) == 7 and c.color.startswith("#") for c in CATEGORIES)
    assert build_dim_category()[3] == {
        "category_id": 104,
        "layer": "Public transport",
        "category": "Buses",
        "unit": "vehicles",
        "sort_order": 4,
        "color_hex": "#00a3e0",
    }
