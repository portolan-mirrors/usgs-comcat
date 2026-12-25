# Agent guide: ComCat events

Every event the USGS [FDSN event web service](https://earthquake.usgs.gov/fdsnws/event/1/) serves from the [ANSS Comprehensive Earthquake Catalog](https://earthquake.usgs.gov/data/comcat/) (ComCat), one row per event, in one GeoParquet per year of origin time. Column meanings are in `table:columns` of [collection.json](collection.json) and in the [README](README.md); they come from the USGS [ComCat event terms](https://earthquake.usgs.gov/data/comcat/data-eventterms.php) page, which is the reference for every field.

## Where the files are

- One partition per year of origin time (UTC): `<decade>/<year>/<year>.parquet` under this collection, for example `2020s/2024/2024.parquet`. Every event before 1900 is in `pre-1900/pre-1900/pre-1900.parquet`.
- Every partition at once: the S3 glob `s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/events/*/*/*.parquet` (anonymous, no credentials). The HTTPS host `https://data.source.coop/portolan-mirrors/usgs-comcat/events/` serves the same files but cannot be globbed.
- [items.parquet](https://data.source.coop/portolan-mirrors/usgs-comcat/events/items.parquet): one stac-geoparquet row per partition, with its href, size, checksum, row count and time range.
- `events.pmtiles` is for maps only: events of M2.5 and larger, with a few columns. Query the GeoParquet.

Coordinates are WGS 84 longitude and latitude (OGC:CRS84) in a 2D point `geometry`; `depth` is a separate column in kilometers. Times are UTC `TIMESTAMP WITH TIME ZONE`; DuckDB prints them in the session time zone, so `SET TimeZone = 'UTC'` before you read them. Every partition is sorted on a Hilbert curve and has a `bbox` covering column, so a bbox filter skips most row groups.

## Recipes

Every query here was run against the published files.

Magnitude 6 and larger earthquakes per year, the query the [mirror request](https://github.com/portolan-sdi/portolan-data/issues/113) asked for. When the mirror was first built, its count for every partition equalled the API's `count?minmagnitude=6&eventtype=earthquake` for the same year.

```sql
INSTALL httpfs; LOAD httpfs;
SET TimeZone = 'UTC';
SELECT year(time) AS year, count(*) AS m6_plus
FROM read_parquet('s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/events/*/*/*.parquet')
WHERE mag >= 6 AND type = 'earthquake'
GROUP BY ALL ORDER BY year;
```

To compare one year with the API yourself: `https://earthquake.usgs.gov/fdsnws/event/1/count?starttime=2024-01-01&endtime=2024-12-31T23:59:59.999&minmagnitude=6&eventtype=earthquake`. The API's default `starttime` is 30 days ago, so always pass it.

Events in a box (central California, M3 and larger, 2024), using the bbox covering:

```sql
INSTALL httpfs; LOAD httpfs;
SET TimeZone = 'UTC';
SELECT id, time, mag, magType, depth, place, status
FROM read_parquet('https://data.source.coop/portolan-mirrors/usgs-comcat/events/2020s/2024/2024.parquet')
WHERE bbox.xmin BETWEEN -122.5 AND -119.0 AND bbox.ymin BETWEEN 35.0 AND 38.0 AND mag >= 3
ORDER BY time;
```

Find an event by any id it has carried, not only its preferred `id`:

```sql
INSTALL httpfs; LOAD httpfs;
SELECT id, ids, sources, net, time, mag, magType
FROM read_parquet('s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/events/*/*/*.parquet')
WHERE list_contains(ids, 'usp000hacb');
```

Counts by event type (non-earthquakes included):

```sql
INSTALL httpfs; LOAD httpfs;
SELECT type, count(*) AS events
FROM read_parquet('s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/events/*/*/*.parquet')
GROUP BY ALL ORDER BY events DESC;
```

Where small events come from: the events below M2.5 by preferred network. Regional networks with dense stations (for example `ci`, `nc`, `ak`) hold most of them, so a map of small events shows mostly where those networks record:

```sql
INSTALL httpfs; LOAD httpfs;
SELECT net, count(*) FILTER (WHERE mag < 2.5) AS below_m25, count(*) AS events
FROM read_parquet('s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/events/*/*/*.parquet')
GROUP BY ALL ORDER BY below_m25 DESC LIMIT 10;
```

ComCat events matched to the deadliest recent earthquakes in the [NOAA NCEI Global Significant Earthquake Database](https://data.source.coop/portolan-mirrors/ncei-hazards/earthquakes/collection.json) (another Portolan mirror). There is no shared key: match on origin time within two minutes and epicenters within 100 km.

```sql
INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs;
SET geometry_always_xy = true;
SELECT n.year, n.locationName, n.deathsTotal, c.id AS comcat_id, c.mag, c.magType
FROM read_parquet('https://data.source.coop/portolan-mirrors/ncei-hazards/earthquakes/earthquakes.parquet') n
JOIN read_parquet('s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/events/*/*/*.parquet') c
  ON c.time BETWEEN make_timestamptz(n.year, n.month, n.day, n.hour, n.minute, coalesce(n.second, 0)) - INTERVAL 2 MINUTE
               AND make_timestamptz(n.year, n.month, n.day, n.hour, n.minute, coalesce(n.second, 0)) + INTERVAL 2 MINUTE
 AND ST_Distance_Sphere(n.geometry, c.geometry) < 100000
WHERE n.year >= 2023 AND n.hour IS NOT NULL AND n.minute IS NOT NULL
  AND c.mag >= 4 AND c.time >= TIMESTAMPTZ '2023-01-01'
ORDER BY n.deathsTotal DESC NULLS LAST LIMIT 10;
```

## Event types (`type`)

`type` is the "Type of seismic event" (event terms). Most rows are `earthquake`; the others include `quarry blast`, `explosion`, `ice quake`, `mining explosion`, `nuclear explosion`, `sonic boom`, `landslide` and more, as the type count above shows. The API's `eventtype=earthquake` "will filter non-earthquake events" ([API docs](https://earthquake.usgs.gov/fdsnws/event/1/)); `type = 'earthquake'` is the same filter here.

- Filter on `type` before counting seismicity; the type count above shows how many rows are explosions, blasts and other non-earthquakes.
- The values are copied unchanged, and a few spellings vary in case or form (`ice quake` and `Ice Quake`, `landslide` and `Landslide`, `sonic boom` and `sonicboom`). Compare with `lower(type)`, and check the type count above for variants before you filter on a non-earthquake type.

<!-- claim: no type outside these spellings of the earthquake type exists that lower() would turn into 'earthquake'
SELECT DISTINCT type FROM read_parquet('s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/events/*/*/*.parquet') WHERE lower(type) = 'earthquake' AND type <> 'earthquake'
-->

## Review status (`status`)

The event terms page: "Status is either automatic or reviewed. Automatic events are directly posted by automatic processing systems and have not been verified or altered by a human. Reviewed events have been looked at by a human. The level of review can range from a quick validity check to a careful reanalysis of the event."

- A status can change from `automatic` to `reviewed`, and the location or magnitude with it; the daily sync picks up such changes (see below).
- Older events also carry `REVIEWED`, `AUTOMATIC`, `manual` and `MANUAL`, copied unchanged. Use `lower(status)`; `manual` is not explained on the event terms page.
- `deleted` is also a status upstream, but deleted events are removed from this mirror, so it never appears here.

<!-- claim: no deleted status in the mirror, and every status is one of the three known values in some case
SELECT DISTINCT status FROM read_parquet('s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/events/*/*/*.parquet') WHERE status IS NULL OR lower(status) NOT IN ('automatic', 'reviewed', 'manual')
-->

```sql
INSTALL httpfs; LOAD httpfs;
SELECT lower(status) AS status, count(*) AS events
FROM read_parquet('s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/events/*/*/*.parquet')
GROUP BY ALL ORDER BY events DESC;
```

## Magnitude and magnitude types (`mag`, `magType`)

`mag` is the preferred magnitude: "The magnitude reported is that which the U.S. Geological Survey considers official for this earthquake" (event terms). `magType` is "The method or algorithm used to calculate the preferred magnitude". The magnitude types differ: "the various magnitude-types may have values that differ by more than a magnitude-unit for very large and very small earthquakes" (event terms). So a threshold such as `mag >= 6` mixes types; for large modern events the preferred type is usually a moment magnitude ("For large earthquakes of the present era, the magnitude that is ultimately selected as the preferred magnitude ... is commonly a moment magnitude").

The common types, from the USGS [magnitude types](https://www.usgs.gov/programs/earthquake-hazards/magnitude-types) table (typical magnitude range in brackets):

| `magType` | Name | Notes from the USGS table |
|---|---|---|
| `mww` | Moment W-phase (~5.0 and larger) | "Authoritative USGS magnitude if computed." |
| `mwc` | Moment, centroid (~5.5 and larger) | "Only authoritative if Mww is not computed" |
| `mwb` | Moment, body wave (~5.5 to ~7.0) | "Only authoritative if Mww and Mwc are not computed." |
| `mwr` | Moment, regional (~4.0 to ~6.5) | "Authoritative for <M5.0." |
| `mw` | Moment magnitude, generic notation | `mww` is listed as "generic notation Mw" |
| `ms`, `ms_20` | 20 s surface wave (~5.0 to ~8.5) | "rarely used as authoritative"; "tends to saturate at about M8.3 or larger" |
| `mb` | Short-period body wave (~4.0 to ~6.5) | "Mb tends to saturate at about M 6.5 or larger." |
| `ml` | Local, Richter (~2.0 to ~6.5) | "Only authoritative for smaller events, typically M<4.0" |
| `mb_lg`, `mblg`, `mlg` | Short-period surface wave (~3.5 to ~7.0) | regional events in the central and eastern United States |
| `md` | Duration (~4 or smaller) | "Sometimes the only magnitude available for very small events" |
| `mfa` | Felt-area magnitude | for widely felt earthquakes before seismographs |
| `mint` | Intensity magnitude | from the maximum reported intensity, typically before instruments |
| `mi`, `mwp` | Integrated P wave (~5.0 to ~8.0) | from broadband P waves |
| `me` | Energy (~3.5 and larger) | from radiated seismic energy |
| `mh` | Non-standard | "Generally used when standard methods will not work. Sometimes use as a temporary designation until the magnitude is finalized." |

- The values are copied unchanged, so case varies (`md` and `Md`, `ml` and `Ml`); group on `lower(magType)`. Network-specific types (`mc`, `mdl`, `ma`, `ml(texnet)`, `m`, `mun` and others) are not in the USGS table.
- `mag` is null for events with no magnitude, and some are negative: very small local events have magnitudes below 0.
- `mag = -9.99` is used on some `mh` events. It is a placeholder, not a measured magnitude; exclude it before averaging.

<!-- claim: the -9.99 placeholder occurs on magType mh alone
SELECT DISTINCT magType FROM read_parquet('s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/events/*/*/*.parquet') WHERE mag = -9.99 AND magType <> 'mh'
-->

```sql
INSTALL httpfs; LOAD httpfs;
SELECT lower(magType) AS mag_type, count(*) AS events, min(mag) AS min_mag, max(mag) AS max_mag
FROM read_parquet('s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/events/*/*/*.parquet')
GROUP BY ALL ORDER BY events DESC;
```

## Depth

The event terms page: the depth "may be relative to the WGS84 geoid, mean sea-level, or the average elevation of the seismic stations"; "The depth is the least-constrained parameter in the earthquake location"; and "33 km is often used as a default depth for earthquakes determined to be shallow, but whose depth is not satisfactorily determined by the data, whereas default depths of 5 or 10 km are often used in mid-continental areas and on mid-ocean ridges". Counts of events at exactly 5, 10 or 33 km are inflated by those defaults; negative depths (above the reference) exist. The depth style uses the USGS zones: "Shallow earthquakes are between 0 and 70 km deep; intermediate earthquakes, 70 - 300 km deep; and deep earthquakes, 300 - 700 km deep" ([Determining the depth of an earthquake](https://www.usgs.gov/programs/earthquake-hazards/determining-depth-earthquake)).

## Contributing networks (`net`, `sources`, `ids`)

`net` "Identifies the network considered to be the preferred source of information for this event"; `sources` is "A comma-separated list of network contributors" (a list here); `ids` is "A comma-separated list of event ids that are associated to an event" (a list here); `locationSource` and `magSource` name "The network that originally authored the reported location" and the magnitude. The ComCat [catalogs page](https://earthquake.usgs.gov/data/comcat/catalog/) lists "the authoritative and historical catalogs that contribute events to ComCat" (ComCat overview) and the [contributors page](https://earthquake.usgs.gov/data/comcat/contributor/) the real-time networks; use them to decode a `net` or `sources` code.

`id` is "the current preferred id for the event, and may change over time" (event terms). Do not store it as a permanent key without also storing `ids`.

- A few events that the API serves as events of their own also appear in the `ids` list of another event. They are kept, because the API returns both; this query lists them, so check for them before you join on `ids`:

```sql
INSTALL httpfs; LOAD httpfs;
WITH e AS (SELECT id, ids FROM read_parquet('s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/events/*/*/*.parquet'))
SELECT a.id AS listed_in, b.id AS also_served
FROM (SELECT id, unnest(ids) AS other FROM e) a JOIN e b ON b.id = a.other
WHERE a.other <> a.id
ORDER BY 1;
```

`id` is unique across all partitions:

<!-- claim: id is unique across the partitions
SELECT id FROM read_parquet('s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/events/*/*/*.parquet') GROUP BY id HAVING count(*) > 1
-->

## Revisions and deletions

ComCat is a live catalog. Events are added, reviewed, re-located, re-magnituded, merged with solutions from other networks (the preferred `id` can change; the old ids stay in `ids`) and deleted. Revisions reach old events too: `https://earthquake.usgs.gov/fdsnws/event/1/count?starttime=1000-01-01&endtime=1979-12-31T23:59:59&updatedafter=<a date 90 days ago>` counts the events before 1980 updated since that date. `updated` is the "Time when the event was most recently updated".

- The API reports a deleted event only when asked with `includedeleted`: "Deleted events otherwise return the HTTP status 409 Conflict" ([API docs](https://earthquake.usgs.gov/fdsnws/event/1/)). An id merged into another event comes back from the same query with no `status`.
- The daily sync re-pulls every event updated in the last 90 days (`updatedafter`, `includedeleted=true`), removes deleted and merged ids, replaces revised events, and rewrites only the year partitions whose rows changed. Old years change too, as that count shows. The newest update the mirror holds is `comcat:high_water` in [collection.json](collection.json), and `updated` on each item is the last sync that rewrote it.
- The mirror keeps only the current state. Earlier versions of a revised event, and deleted events, are not kept; a count you made last month can differ today, as it would on the API.
- An event's year can change when its origin time is revised across midnight on 31 December; the sync moves it to its new partition.

<!-- claim: every row sits in the partition of its origin year
SELECT filename FROM read_parquet('s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/events/*/*/*.parquet', filename = true) WHERE NOT (filename LIKE '%/pre-1900.parquet' AND year(time AT TIME ZONE 'UTC') < 1900) AND NOT filename LIKE '%/' || year(time AT TIME ZONE 'UTC')::VARCHAR || '.parquet'
-->

## Columns not carried

The API's `tz` (time zone offset), `url` (the event page, `eventpage/<id>` under earthquake.usgs.gov/earthquakes, for example [us6000jllz](https://earthquake.usgs.gov/earthquakes/eventpage/us6000jllz)), `detail` (the GeoJSON detail feed, `query?eventid=<id>&format=geojson` on the API, for example [us6000jllz](https://earthquake.usgs.gov/fdsnws/event/1/query?eventid=us6000jllz&format=geojson)) and `title` (`M <mag> - <place>`) are not carried. Products such as ShakeMaps, moment tensors and DYFI reports are not mirrored; `types` lists which exist for an event, and the detail feed links them.

## Credit

U.S. public domain. Cite: U.S. Geological Survey, Earthquake Hazards Program, 2017, Advanced National Seismic System (ANSS) Comprehensive Catalog of Earthquake Events and Products: Various, [doi:10.5066/F7MS3QZH](https://doi.org/10.5066/F7MS3QZH).
