# Building the report, step by step

This guide builds a one-page Power BI report from the CSVs that
`python -m app.export_powerbi` writes. See [../docs/powerbi.md](../docs/powerbi.md)
for what every column means and how to export the files.

**Before you start:** Power BI Desktop is free but runs only on Windows. On a
Mac, use a Windows PC (a uni computer lab works) or a Windows virtual machine.
Alternatively, use the Power BI website (app.powerbi.com); it can upload CSVs
and build reports, but it needs a work or school email address to sign in.

## 1. Load the data (about 10 minutes)

1. Open Power BI Desktop and click **Get data → Text/CSV**. Pick `fact_activity.csv`, then click **Transform data**.
2. In Power Query, check the type icon on each column header and fix any that are wrong:

   | Column | Type |
   |---|---|
   | `date` | Date |
   | `datetime_local` | Date/Time |
   | `active_hours` | Decimal number |
   | `hour`, `category_id`, `peak_active`, `samples` | Whole number |

3. **New source → Text/CSV** for `dim_date.csv`, `dim_category.csv` and `dim_hour.csv`. In `dim_date`, set `date` and `week_start` to Date. Everything else is detected correctly.
4. **Close & Apply.**

## 2. Build the star schema (about 5 minutes)

1. Go to **Model view** (the third icon on the left). Delete any relationships Power BI guessed, then drag to create these. Each one is many-to-one, single direction:
   - `fact_activity[date]` → `dim_date[date]`
   - `fact_activity[category_id]` → `dim_category[category_id]`
   - `fact_activity[hour]` → `dim_hour[hour]`
2. Right-click `dim_date` → **Mark as date table** → choose `date`.
3. Set the sort order. In **Table view**, select each column, then click **Column tools → Sort by column**:

   | Column | Sort by |
   |---|---|
   | `dim_date[month_name]` | `month_number` |
   | `dim_date[day_name]` | `day_of_week_number` |
   | `dim_category[category]` | `sort_order` |
   | `dim_hour[time_band]` | `time_band_order` |

4. Hide the key columns that people shouldn't drag onto visuals: right-click → **Hide in report view**. That's the fact table's `category_id`, `hour` and `date`, plus `sort_order`, `time_band_order` and `color_hex`. Visuals should use the dimension columns instead.
5. Arrange the diagram as a star: fact table in the middle, the three dimensions around it. **Screenshot it**, because recruiters like seeing the model.

## 3. Measures

Click **Home → Enter data** and create an empty table called `_Measures` to hold the measures. Then add each one with **New measure**.

The first three are the core measures from your plan:

```DAX
Total Active Hours = SUM ( fact_activity[active_hours] )
```

```DAX
MoM % =
VAR CurDaily  = DIVIDE ( [Total Active Hours], DISTINCTCOUNT ( fact_activity[date] ) )
VAR PrevDaily =
    CALCULATE (
        DIVIDE ( [Total Active Hours], DISTINCTCOUNT ( fact_activity[date] ) ),
        DATEADD ( dim_date[date], -1, MONTH )
    )
RETURN DIVIDE ( CurDaily - PrevDaily, PrevDaily )
```

```DAX
% of Total =
DIVIDE (
    [Total Active Hours],
    CALCULATE ( [Total Active Hours], ALLSELECTED ( dim_category[category] ) )
)
```

These four helpers are for the KPI cards and the title:

```DAX
Avg In Service =
DIVIDE ( [Total Active Hours], DISTINCTCOUNT ( fact_activity[datetime_local] ) )
```

```DAX
Busiest Hour =
MAXX ( VALUES ( fact_activity[datetime_local] ), [Total Active Hours] )
```

```DAX
WoW % =
VAR Cur  = [Total Active Hours]
VAR Prev = CALCULATE ( [Total Active Hours], DATEADD ( dim_date[date], -7, DAY ) )
RETURN DIVIDE ( Cur - Prev, Prev )
```

```DAX
Data Range =
"Data: " & FORMAT ( MIN ( fact_activity[date] ), "d mmm yyyy" )
    & " – " & FORMAT ( MAX ( fact_activity[date] ), "d mmm yyyy" )
```

- **Avg In Service:** how many were active in an average hour.
- **Busiest Hour:** the highest hourly total in the selection.
- **WoW %:** use it in place of MoM % until you have two full months of data.

Formatting: set `MoM %`, `WoW %` and `% of Total` to **Percentage** with 1 decimal place. Set the others to **Whole number** with a thousands separator.

## 4. Theme

Go to **View → Themes → Browse for themes** and pick `ozwatch-theme.json`. It gives you the site's colours, a light grey page and white rounded cards.

## 5. The report page

Set the page to 16:9: **Format page → Canvas settings → 16:9**.

```
┌───────────────────────────────────────────────────────────────────────┐
│ Sydney Public Transport Activity            [Layer ▾] [Date range]    │
│ Data: 22 Dec 2026 – ...                     [Day type] [Time band]    │
├────────────────┬────────────────┬────────────────┬────────────────────┤
│ Total Active   │ MoM % (WoW %)  │ Avg In Service │ Busiest Hour       │
│ Hours (card)   │ (card)         │ (card)         │ (card)             │
├────────────────┴────────────────┴─────┬──────────┴────────────────────┤
│ Trend: Total Active Hours by date,    │ By category: Total Active     │
│ one line per category (line chart)    │ Hours, sorted (bar chart)     │
├───────────────────────────────────────┴───────────────────────────────┤
│ Optional: day-of-week x hour heatmap (matrix with background colours) │
└───────────────────────────────────────────────────────────────────────┘
```

1. **Title:** add a text box reading "Sydney Public Transport Activity". Under it, add a **Card** showing `Data Range`, with the category label turned off and the text in grey.
2. **Slicers:**
   - **Layer:** `dim_category[layer]` as a **dropdown**. Turn on **Single select** and pick *Public transport*. This keeps buses from being added to aircraft.
   - **Date range:** `dim_date[date]`, style **Between**.
   - **Day type:** `dim_date[day_type]` as **Tile**.
   - **Time band:** `dim_hour[time_band]` as a **dropdown**.
3. **KPI cards:** one Card each for `Total Active Hours`, `MoM %`, `Avg In Service` and `Busiest Hour`. Rename each card's field so it reads well:
   - "Vehicle-hours"
   - "Month on month"
   - "Avg vehicles in service"
   - "Busiest hour (vehicles)"

   Until two months of data exist, MoM % is blank. To handle that, set **Show blank as "n/a"**, or temporarily swap the card to `WoW %`.
4. **Trend (line chart):**
   - **X-axis:** `dim_date[date]`. Switch it to `dim_date[year_month]` once you have several months.
   - **Y-axis:** `Total Active Hours`
   - **Legend:** `dim_category[category]`

   Set each line's colour under **Format → Lines → Colors** using the hex codes in `dim_category.csv`, so they match the map. For example, Buses is `#00a3e0` and Trains is `#f6891f`.
5. **By category (bar chart):**
   - **Y-axis:** `dim_category[category]`
   - **X-axis:** `Total Active Hours`
   - **Tooltips:** `% of Total`

   Sort by `Total Active Hours`, descending. Then go to **Format → Bars → Colors → fx**, set Format style to **Field value**, and pick the `color_hex` column (summarised as First). Each bar now uses its map colour.
6. **Optional heatmap (matrix):**
   - **Rows:** `dim_date[day_name]`
   - **Columns:** `dim_hour[hour_label]`
   - **Values:** `Avg In Service`

   Then go to **Format → Cell elements → Background color → on**. It shows at a glance when Sydney's network is busiest, which answers business question 2.

## 6. Check your numbers

Before taking screenshots, do a quick sanity check:
- **Avg In Service for Buses at 8 am on a weekday:** it should be in the hundreds to a couple of thousand. A number like 50,000 means a relationship is wrong.
- **% of Total across all categories:** it should add up to 100%.
- **Clicking a bar:** the line chart and cards should filter. If they don't, open **Format → Edit interactions**.

## 7. Save and screenshot

1. **File → Save as** `OzWatch-Transport.pbix` into this `powerbi/` folder. The file is small: a few months of data is only a few MB.
2. Take screenshots and save them in `powerbi/screenshots/`:
   - `report.png`: the full page.
   - `report-weekend.png`: the same page with Day type set to Weekend, to show the slicers working.
   - `model.png`: the star schema from step 2.
3. Fill in the `[brackets]` in [README.md](README.md) with your real dates and findings. Then commit the `.pbix`, the screenshots and the README.
