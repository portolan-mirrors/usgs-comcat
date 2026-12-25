# AGENTS.md: USGS ComCat global earthquake catalog

Guidance for AI agents and automated clients working with this catalog, published at <https://data.source.coop/portolan-mirrors/usgs-comcat/catalog.json>. Every claim here is either quoted from a USGS source or measured from the data.

## What this catalog holds

One collection, [`events`](events/collection.json): every event the USGS [FDSN event web service](https://earthquake.usgs.gov/fdsnws/event/1/) serves from the [ANSS Comprehensive Earthquake Catalog](https://earthquake.usgs.gov/data/comcat/) (ComCat). One row per event (earthquakes and other seismic events such as explosions, quarry blasts and ice quakes) with origin time, epicenter, depth, preferred magnitude and its type, review status, the contributing networks and every associated event id. One GeoParquet per year of origin time, events before 1900 in one `pre-1900` partition, an item index ([items.parquet](https://data.source.coop/portolan-mirrors/usgs-comcat/events/items.parquet)), and map tiles of the events of M2.5 and larger. Synced daily from the API, revisions and deletions included.

Read the collection guide, [events/AGENTS.md](events/AGENTS.md), before you query: it explains event types, review status, magnitude types, depth defaults and how events are revised and deleted, with tested queries.

## How to read it

Every partition at once, with DuckDB (no credentials):

```sql
INSTALL httpfs; LOAD httpfs;
SELECT count(*) AS events, count(*) FILTER (WHERE mag >= 6 AND type = 'earthquake') AS m6_earthquakes
FROM read_parquet('s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/events/*/*/*.parquet');
```

One year over HTTPS: `https://data.source.coop/portolan-mirrors/usgs-comcat/events/<decade>/<year>/<year>.parquet`, for example `events/2020s/2024/2024.parquet`.

## Join keys

`id` is unique across the collection, but it is "the current preferred id for the event, and may change over time" ([event terms](https://earthquake.usgs.gov/data/comcat/data-eventterms.php)); `ids` lists every id an event has carried. No other collection here joins to it. The NOAA NCEI significant-earthquake mirror shares no key; [events/AGENTS.md](events/AGENTS.md) has a time-and-distance match.

## Quirks that produce silently wrong answers

- Non-earthquakes are included: filter `type = 'earthquake'` before counting seismicity.
- Magnitudes of different `magType` are not strictly comparable, and `mag = -9.99` is a placeholder on some `mh` events.
- `status`, `type` and `magType` are copied unchanged and vary in case: compare with `lower()`.
- Depths of exactly 5, 10 or 33 km are often defaults, not measurements.
- Counts change as ComCat revises and deletes events; the mirror keeps only the current state.

## Structure

Assets and structural links resolve relative to the object that carries them. The root, the collection, the decade subcatalogs and the items carry absolute `self` links under `https://data.source.coop/portolan-mirrors/usgs-comcat/`.
