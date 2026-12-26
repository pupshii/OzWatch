# Sydney Public Transport Activity: Power BI report

> **Status: in progress.** Data collection started in December 2026. The report file,
> screenshots and findings will be added when the first version is finished.

A one-page Power BI report on how much of Sydney's public transport network is
running, by mode, day and hour. It's built from data collected by
[OzWatch](../README.md), my live open-data map of Australia.

## Questions it answers

1. How does activity by transport mode change week on week?
2. How much of the network is buses, and does that change at weekends or peak times?
3. When is the network busiest?

## Data

The data comes from OzWatch, which combines official public feeds:
Transport for NSW real-time vehicle positions, NSW Rural Fire Service
incidents, ADS-B flight data and AIS ship positions. Every 10 minutes the app
counted what was active in each category (buses, trains, cargo ships, fires
at each alert level, and so on) and stored the counts in PostgreSQL, one row
per hour. A source was only counted while it was online, so outages appear as
gaps rather than false zeros. A Python script converted the data to Sydney
local time, checked it for blanks, duplicates and unmatched keys, and
exported it as a star schema. The dataset holds counts only, with no vehicle,
aircraft or personal identifiers.

- **Export script:** [backend/app/export_powerbi.py](../backend/app/export_powerbi.py)
- **Column reference:** [docs/powerbi.md](../docs/powerbi.md)

## Data model

```mermaid
erDiagram
    dim_date ||--o{ fact_activity : date
    dim_category ||--o{ fact_activity : category_id
    dim_hour ||--o{ fact_activity : hour
    fact_activity {
        date date
        int hour
        datetime datetime_local
        int category_id
        decimal active_hours
        int peak_active
        int samples
    }
    dim_category {
        int category_id
        text layer
        text category
        text unit
        text color_hex
    }
    dim_date {
        date date
        text year_month
        text day_name
        text day_type
    }
    dim_hour {
        int hour
        text time_band
    }
```

The **grain** is one row per Sydney local hour per category. `active_hours` is
the average number active during that hour. That makes it "vehicle-hours",
which adds up correctly over any period.

## Measures

| Measure | What it shows |
|---|---|
| `Total Active Hours` | `SUM(active_hours)`: vehicle-hours in the selection |
| `WoW %` | Week-on-week change (month on month will follow once there are two full months of data) |
| `% of Total` | A category's share of the selected layer |
| `Avg In Service` / `Busiest Hour` | Average and highest hourly vehicles in service |

The DAX is in [build-guide.md](build-guide.md).

## Files

- `ozwatch-theme.json`: colour theme matching the OzWatch map
- `build-guide.md`: build steps and DAX
