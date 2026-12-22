# Sydney Public Transport Activity: Power BI report

<!-- Replace every [bracket] with your real numbers once the report is built. -->

A one-page Power BI report on how much of Sydney's public transport network is
running, by mode, day and hour. It's built from data collected by
[OzWatch](../README.md), my live open-data map of Australia.

![Report](screenshots/report.png)

## Questions it answers

1. **Which transport mode grew fastest month on month?**
   [e.g. Metro vehicle-hours rose X% from January to February, the most of any mode.]
2. **How much of the network is buses, and does that change at weekends or peak times?**
   [e.g. Buses are X% of vehicle-hours on weekdays and Y% at weekends.]
3. **When is the network busiest?**
   [e.g. The busiest hour is weekdays 8:00, with about N vehicles in service.]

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

- **Period:** [first date] to [last date] ([N] days, [N] rows)
- **Known gaps:** [e.g. none / server outage on 3 Jan]
- **Export script:** [backend/app/export_powerbi.py](../backend/app/export_powerbi.py)
- **Column reference:** [docs/powerbi.md](../docs/powerbi.md)

## Data model

![Model](screenshots/model.png)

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
| `MoM %` | Month-on-month change in the daily average, so a part month doesn't look like a drop |
| `% of Total` | A category's share of the selected layer |
| `Avg In Service` / `Busiest Hour` | Average and highest hourly vehicles in service |

The DAX is in [build-guide.md](build-guide.md).

## Files

- `OzWatch-Transport.pbix`: the report (open with Power BI Desktop)
- `ozwatch-theme.json`: colour theme matching the OzWatch map
- `build-guide.md`: how the report was built, step by step
- `screenshots/`: report and model images
