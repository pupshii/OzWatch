# Power BI export

OzWatch keeps hourly activity counts long-term and exports them as a clean
star schema (four CSVs) for Power BI.

## Why a separate table

The live tables are built for the map, not for reporting:

| Table | One row per | Kept for | Use for BI? |
|---|---|---|---|
| `features_latest` | thing on the map now (layer + id) | while it's on the map | No: no history |
| `features_history` | position report (flights, ships) | 24 hours | No: too short for monthly trends, and it holds IDs |
| `connector_runs` | poll of a source | 24 hours | No: one total per poll, no categories |
| **`activity_hourly`** | **UTC hour × layer × category** | **indefinitely** | **Yes** |

Every 10 minutes the app counts what's on the map by category, for example
how many buses are reporting a position. It adds the count to the current
hour's row in `activity_hourly`, so each hour ends up with about six
snapshots. A layer is only counted while its source is healthy and serving
real data, not sample data. That way an outage shows up as a gap rather than
as fake zeros. The table holds counts only, no vehicle or aircraft IDs, so it
contains no personal data. At most 576 rows a day (24 categories × 24 hours), it stays small.

**Collection starts the day this version is deployed.** You need about two
full calendar months of data before month-on-month comparisons mean
anything. Until then, compare week on week (see the DAX below).

## Exported tables

Run `python -m app.export_powerbi --out powerbi_export` (how to run it on the
server is under "Exporting from the server" below). Files are UTF-8 CSVs
with plain column names, ISO dates and Sydney local time. Only complete
hours are exported. The export refuses to write anything if it finds blanks,
duplicate keys or keys missing from a lookup table.

### `fact_activity.csv`: fact table, one row per Sydney hour × category

| Column | Type | Meaning |
|---|---|---|
| `date` | Date | Sydney local date. **Main date**, joins to `dim_date[date]` |
| `hour` | Whole number (0–23) | Sydney local hour, joins to `dim_hour[hour]` |
| `datetime_local` | Date/time | Start of the hour, for hourly line charts |
| `category_id` | Whole number | Joins to `dim_category[category_id]` |
| `active_hours` | Decimal | Average number active during the hour. Because each row covers one hour, this is also **"vehicle-hours" (or aircraft-, vessel- or incident-hours)**, so it can be summed over any period. **Main measure** |
| `peak_active` | Whole number | Highest count in any snapshot that hour. Use MAX, not SUM |
| `samples` | Whole number | Snapshots behind the row (normally 6). A low value means the source was partly down that hour |

### `dim_category.csv`: category lookup (24 rows)

| Column | Type | Meaning |
|---|---|---|
| `category_id` | Whole number | Key (stable: 1xx transit, 2xx flights, 3xx ships, 4xx fires) |
| `layer` | Text | Public transport, Flights, Ships, Bushfire incidents |
| `category` | Text | **Best category to group by**, e.g. Buses, Trains, Metro, Ferries, Light rail; Cargo, Tanker; Watch and Act |
| `unit` | Text | vehicles, aircraft, vessels or incidents |
| `sort_order` | Whole number | Use as "Sort by column" for `category` |
| `color_hex` | Text | The category's colour on the OzWatch map (e.g. Buses `#00a3e0`), for bar colours via conditional formatting |

Categories by layer:
- **Public transport:** the vehicle mode.
- **Flights:** flight phase (on ground, below 10,000 ft, 10,000 ft and above).
- **Ships:** AIS vessel type.
- **Bushfire incidents:** the NSW RFS alert level.

### `dim_date.csv`: date table (whole months, no gaps)

`date`, `year`, `quarter` (Q1–Q4), `month_number`, `month_name` (Jan),
`year_month` (2027-01), `week_start` (the Monday), `day_of_month`,
`day_of_week_number` (1 = Monday), `day_name` (Mon), `day_type`
(Weekday/Weekend).

### `dim_hour.csv`: hour-of-day lookup (24 rows)

`hour`, `hour_label` (08:00), `time_band` (Overnight 0–5, Morning peak 6–9,
Daytime 10–14, Afternoon peak 15–18, Evening 19–23), `time_band_order`.

## Power BI model

The full click-by-click build (model, measures, theme, page layout) is in
the [sydney-transport-powerbi](https://github.com/pupshii/sydney-transport-powerbi)
repo's [build-guide.md](https://github.com/pupshii/sydney-transport-powerbi/blob/main/build-guide.md).

- **Relationships:** each one is single-direction and one-to-many, from the dimension to `fact_activity`.
  - `dim_date[date]` 1→* `fact_activity[date]`
  - `dim_category[category_id]` 1→* `fact_activity[category_id]`
  - `dim_hour[hour]` 1→* `fact_activity[hour]`
- **Mark as date table:** `dim_date`, using the `date` column.
- **Sort by column:**
  - `month_name` by `month_number`
  - `day_name` by `day_of_week_number`
  - `category` by `sort_order`
  - `time_band` by `time_band_order`
- **Don't add different layers together.** Buses and aircraft don't sum to
  anything meaningful. Put a single-select `layer` slicer on the page,
  defaulting to Public transport.

### DAX measures

```DAX
Total Active Hours = SUM ( fact_activity[active_hours] )

-- Month on month, compared on the daily average so a part month
-- (e.g. the month collection started) doesn't look like a drop.
MoM % =
VAR CurDaily  = DIVIDE ( [Total Active Hours], DISTINCTCOUNT ( fact_activity[date] ) )
VAR PrevDaily =
    CALCULATE (
        DIVIDE ( [Total Active Hours], DISTINCTCOUNT ( fact_activity[date] ) ),
        DATEADD ( dim_date[date], -1, MONTH )
    )
RETURN DIVIDE ( CurDaily - PrevDaily, PrevDaily )

-- Share of the layer selected in the slicer (e.g. buses as % of all public transport).
% of Total =
DIVIDE (
    [Total Active Hours],
    CALCULATE ( [Total Active Hours], ALLSELECTED ( dim_category[category] ) )
)
```

Until two months of data exist, a week-on-week version is the same pattern
with `DATEADD ( dim_date[date], -7, DAY )`, used on a visual grouped by
`dim_date[week_start]`.

## Exporting from the server

On the VM, from the `OzWatch` folder:

```bash
docker compose exec api python -m app.export_powerbi --out /tmp/powerbi
docker cp "$(docker compose ps -q api)":/tmp/powerbi ./powerbi_export
ls powerbi_export
```

To get the files onto your laptop, use the SSH-in-browser window's
**Download file** button, once per file. Each file's full path looks like
`/home/<you>/OzWatch/powerbi_export/fact_activity.csv`. `powerbi_export/` is
listed in `.gitignore`.
