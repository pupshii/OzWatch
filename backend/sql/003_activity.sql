-- Long-term hourly activity counts, for trend reporting and the Power BI export.
--
-- The map's history table only keeps 24 h of positions. This table keeps
-- *counts* instead, indefinitely: every 10 minutes the app counts what is on
-- the map per (layer, category), e.g. how many buses are reporting a position,
-- and folds that into the current hour's row. Aggregates only, no vehicle or
-- aircraft IDs, so it stays small (at most 576 rows a day: 24 categories x
-- 24 hours) and holds no personal data.
--
-- Average active in an hour = total_active / samples.
CREATE TABLE IF NOT EXISTS activity_hourly (
    hour_utc      timestamptz NOT NULL,  -- start of the hour, UTC
    layer         text        NOT NULL,  -- transit | flights | ships | fires
    category      text        NOT NULL,  -- e.g. bus, Cargo, Watch and Act (see app/activity.py)
    samples       integer     NOT NULL,  -- snapshots taken this hour while the source was healthy
    total_active  bigint      NOT NULL,  -- sum of the counts over those snapshots
    peak_active   integer     NOT NULL,  -- highest count in any one snapshot
    PRIMARY KEY (hour_utc, layer, category)
);
