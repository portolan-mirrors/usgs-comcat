# ANSS Comprehensive Earthquake Catalog (ComCat) events

[Open in data browser](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/events/collection.json) · [Source repository](https://github.com/portolan-mirrors/usgs-comcat) · [Report a problem](https://github.com/portolan-mirrors/usgs-comcat/issues) · [Hosting repository](https://source.coop/portolan-mirrors/usgs-comcat)

Every event in the [ANSS Comprehensive Earthquake Catalog](https://earthquake.usgs.gov/data/comcat/) (ComCat), the USGS's global catalog of earthquakes and other seismic events (explosions, quarry blasts, ice quakes and more), from the earliest historical entries to the last daily sync: origin time, epicenter, depth, preferred magnitude and its type, review status, the contributing networks and every associated event id. Paged from the [FDSN event web service](https://earthquake.usgs.gov/fdsnws/event/1/) into one Hilbert-sorted GeoParquet per year of origin time, with map tiles of the events of M2.5 and larger, and synced daily, revisions and deletions included. Read the [agent guide](AGENTS.md) before you compare magnitudes or count events.

## What the data describes

ComCat "contains earthquake source parameters and related products contributed by seismic networks around the world" ([ComCat overview](https://earthquake.usgs.gov/data/comcat/)). Each row is one event as the FDSN event web service reports it: its preferred origin (time, epicenter, depth) and preferred magnitude, chosen by ComCat from the solutions of the contributing networks (`net` is the preferred source, `sources` lists every contributor, `ids` every id the event carries).

At the last build the collection held 4,936,256 events, from 1568-01-01 to 2026-12-25. `table:row_count` in [collection.json](collection.json) is the current count, and the [agent guide](AGENTS.md) has the queries for counts by year, type and magnitude.

## Partitions

One item per year of origin time (UTC), grouped in one subcatalog per decade (`2020s/2026/2026.json`); every event before 1900 is in the single `pre-1900` partition. [items.parquet](https://data.source.coop/portolan-mirrors/usgs-comcat/events/items.parquet) indexes the items.

| Subcatalog | Events | M6+ |
|---|---|---|
| [pre-1900](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/events/pre-1900/catalog.json) | 642 | 157 |
| [1900s](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/events/1900s/catalog.json) | 638 | 350 |
| [1910s](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/events/1910s/catalog.json) | 1,161 | 684 |
| [1920s](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/events/1920s/catalog.json) | 2,423 | 966 |
| [1930s](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/events/1930s/catalog.json) | 7,920 | 1,073 |
| [1940s](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/events/1940s/catalog.json) | 7,416 | 964 |
| [1950s](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/events/1950s/catalog.json) | 9,570 | 1,300 |
| [1960s](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/events/1960s/catalog.json) | 21,692 | 1,267 |
| [1970s](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/events/1970s/catalog.json) | 153,607 | 1,127 |
| [1980s](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/events/1980s/catalog.json) | 508,782 | 1,287 |
| [1990s](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/events/1990s/catalog.json) | 723,960 | 1,535 |
| [2000s](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/events/2000s/catalog.json) | 1,021,790 | 1,585 |
| [2010s](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/events/2010s/catalog.json) | 1,373,794 | 1,494 |
| [2020s](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/events/2020s/catalog.json) | 1,102,861 | 933 |

## Quick start

Magnitude 6 and larger earthquakes per year since 2000, with DuckDB:

```sql
INSTALL httpfs; LOAD httpfs;
SET TimeZone = 'UTC';
SELECT year(time) AS year, count(*) AS m6_plus
FROM read_parquet('s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/events/*/*/*.parquet')
WHERE mag >= 6 AND type = 'earthquake' AND time >= TIMESTAMPTZ '2000-01-01'
GROUP BY ALL ORDER BY year;
```

More recipes, and the semantics of event types, review status, magnitude types, revisions and deletions, are in [AGENTS.md](AGENTS.md).

## Columns

| Column | Type | Description |
|---|---|---|
| `id` | string | Preferred event id: the network code followed by the network's event code (for example `us7000abcd`). The id of an event can change when ComCat associates it with a solution from another network; every id it has carried is in `ids`. The USGS event page is `eventpage/<id>` under earthquake.usgs.gov/earthquakes. |
| `time` | timestamp | Origin time of the event, UTC, to the millisecond (API `time`). |
| `updated` | timestamp | Time the event was most recently updated in ComCat, UTC (API `updated`). |
| `mag` | float64 | Magnitude of the event, of the type in `magType`. ComCat reports the preferred magnitude, which can be any of the magnitude types; magnitudes of different types are not strictly comparable. Null when no magnitude was computed. |
| `magType` | string | Method or algorithm used to calculate the preferred magnitude (for example `mww`, `mb`, `ml`, `md`). See the agent guide for the common types. |
| `depth` | float64 | Depth of the event in kilometers, where the rupture begins. Per the event terms page it may be relative to the WGS84 geoid, mean sea level, or the average elevation of the stations, depending on the network; it can be negative. Poorly constrained depths are often fixed at a default (33 km, or 5 or 10 km). |
| `place` | string | Textual description of the named geographic region near the event: a city name or a Flinn-Engdahl region name. A label, not a stable key. |
| `type` | string | Type of seismic event (`earthquake`, `quarry blast`, `explosion`, `ice quake`, `other event` and others). Filter on it to keep only earthquakes. |
| `status` | string | Whether a human has reviewed the event: `automatic` (posted directly by automatic processing systems, not verified or altered by a human) or `reviewed` (looked at by a human; the review can range from a quick validity check to a careful reanalysis). Copied unchanged: a few thousand older events carry `REVIEWED`, `AUTOMATIC`, `manual` or `MANUAL`, so compare with `lower(status)`. |
| `net` | string | ID of the data contributor that is the preferred information source for the event. |
| `code` | string | Identifying code assigned by, and unique within, the preferred source (`net`). |
| `ids` | list<string> | Every event id associated with the event, preferred and others (the API's comma-wrapped `ids` string, as a list). Find an event by any of its ids with `list_contains(ids, '...')`. |
| `sources` | list<string> | Network contributors whose data are associated with the event, as a list (API `sources`). |
| `types` | list<string> | Product types associated with the event, as a list (API `types`, for example `origin`, `phase-data`, `moment-tensor`, `shakemap`, `dyfi`). |
| `nst` | int32 | Total number of seismic stations used to determine the earthquake location. |
| `gap` | float64 | Largest azimuthal gap between azimuthally adjacent stations, in degrees. Smaller numbers mean a more reliable horizontal position; over 180 degrees typically means large location and depth uncertainty. |
| `dmin` | float64 | Horizontal distance from the epicenter to the nearest station, in degrees (1 degree is about 111.2 km). |
| `rms` | float64 | Root-mean-square travel time residual of the location, in seconds. |
| `horizontalError` | float64 | Uncertainty of the reported location, in kilometers: the largest projection of the three principal errors on a horizontal plane (from the API's CSV format). |
| `depthError` | float64 | Uncertainty of the reported depth, in kilometers (from the API's CSV format). |
| `magError` | float64 | Uncertainty of the reported magnitude: the estimated standard error of the magnitude, for the magnitude type reported (from the API's CSV format). |
| `magNst` | int32 | Number of seismic stations used to calculate the magnitude (from the API's CSV format). |
| `locationSource` | string | Network that originally authored the reported location (from the API's CSV format). |
| `magSource` | string | Network that originally authored the reported magnitude (from the API's CSV format). |
| `felt` | int32 | Number of felt reports submitted to the Did You Feel It? (DYFI) system. |
| `cdi` | float64 | Maximum reported intensity for the event, computed by Did You Feel It? (DYFI), as the decimal equivalent of the roman-numeral intensity (0 to 10). |
| `mmi` | float64 | Maximum estimated instrumental intensity for the event, computed by ShakeMap, as the decimal equivalent of the roman-numeral intensity (0 to 10). |
| `alert` | string | PAGER alert level: `green`, `yellow`, `orange` or `red`. Null when PAGER did not run. |
| `tsunami` | int32 | 1 for large events in oceanic regions, 0 otherwise. The existence or value of this flag does not indicate whether a tsunami actually did or will exist. |
| `sig` | int32 | How significant the event is (typical values 0 to 1,000); larger is more significant. Determined from magnitude, maximum MMI, felt reports and estimated impact. |
| `geometry` | binary | Epicenter as a 2D WKB point, longitude and latitude in WGS 84 (OGC:CRS84). The depth is the `depth` column. |
| `bbox` | struct | Bounding box of the geometry (GeoParquet 1.1 covering), for bbox-filtered reads. |

## Map styles

All three styles read [events.pmtiles](https://data.source.coop/portolan-mirrors/usgs-comcat/events/events.pmtiles): every event of M2.5 or larger, all years, with the largest events visible from zoom 0. They draw circles, so the data browser shows no legend; the classes are listed here.

| Style | Id | What it shows |
|---|---|---|
| Magnitude (default) | `magnitude` | Every event of M2.5 or larger, coloured and sized by its preferred magnitude; the largest events show from zoom 0, smaller ones as you zoom in. Classes: M2.5 to 4, M4 to 5, M5 to 6, M6 to 7, M7 and larger. |
| Depth zone | `depth` | Events of M2.5 or larger coloured by the USGS depth zones: shallow (0 to 70 km), intermediate (70 to 300 km) and deep (300 to 700 km); sized by magnitude. Classes: Shallow, 0 to 70 km, Intermediate, 70 to 300 km, Deep, 300 km and deeper. |
| Review status | `review-status` | Events of M2.5 or larger by whether a human has reviewed them (`status`); sized by magnitude. Classes: Reviewed by a human, Automatic, not reviewed. |

## Uses and limits

What it is for: counting and mapping seismicity, selecting events by time, place, depth and magnitude, and finding the ComCat event (and its USGS event page, for example [us6000jllz](https://earthquake.usgs.gov/earthquakes/eventpage/us6000jllz)) behind a date and place. The M6+ per-year counts match the API's own counts (see [AGENTS.md](AGENTS.md)).

Where it misleads:

- **Uncertainty is data, and it varies.** "The horizontal and vertical uncertainties in an event's location varies from about 100 m horizontally and 300 meters vertically for the best located events, those in the middle of densely spaced seismograph networks, to 10s of kilometers for global events in many parts of the world" ([event terms](https://earthquake.usgs.gov/data/comcat/data-eventterms.php)). Each event's own estimate is in `horizontalError`, `depthError` and `magError`, null when the network supplies none.
- **Detection follows the networks.** Small events are recorded where regional networks are dense and contribute to ComCat, and missing elsewhere; the share of small events by contributing network (`net`) shows it. Do not read the map of small events as a map of where small earthquakes happen, and choose a magnitude floor before you compare regions or decades.
- **Magnitudes mix types.** `mag` is the preferred magnitude of whatever `magType` ComCat chose, and "the various magnitude-types may have values that differ by more than a magnitude-unit for very large and very small earthquakes" ([event terms](https://earthquake.usgs.gov/data/comcat/data-eventterms.php)).
- **Depths can be defaults.** Depths of 5, 10 or 33 km are often fixed defaults where the depth was not resolved (event terms).
- **Not only earthquakes.** `type` includes explosions, quarry blasts, ice quakes and other events.
- **It moves.** Events are revised, merged and deleted after they appear; the mirror follows within a day and keeps no earlier versions.

## Related

- [NOAA NCEI Global Significant Earthquake Database](https://data.source.coop/portolan-mirrors/ncei-hazards/earthquakes/collection.json), mirrored in the [NCEI hazards catalog](https://data.source.coop/portolan-mirrors/ncei-hazards/catalog.json): the earthquakes NCEI classes as significant (deaths, damage, M7.5+, MMI X+ or a tsunami) since 2150 BC, with their effects: a much smaller, impact-focused list.

## License and citation

"USGS-authored or produced data and information are considered to be in the U.S. Public Domain" ([USGS copyrights and credits](https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits)). ComCat also holds events contributed by networks outside the USGS (`net`, `sources`). The USGS asks for credit; cite the catalog by its DOI:

> U.S. Geological Survey, Earthquake Hazards Program, 2017, Advanced National Seismic System (ANSS) Comprehensive Catalog of Earthquake Events and Products: Various, [doi:10.5066/F7MS3QZH](https://doi.org/10.5066/F7MS3QZH).

## Provenance

tools/fetch.py pages the [FDSN event web service](https://earthquake.usgs.gov/fdsnws/event/1/) (`https://earthquake.usgs.gov/fdsnws/event/1/query`) by windows of origin time. Each window is sized with the `count` endpoint and split until it holds at most 15,000 events, under the API's 20,000-event cap; three requests at a time, retries with backoff, User-Agent `Mozilla/5.0 (compatible; portolan-mirror/1.0)`. Each window is fetched as GeoJSON and as CSV (the CSV adds horizontalError, depthError, magError, magNst, locationSource and magSource) and the two are joined on the event id. tools/build_data.py keeps one row per id (newest `updated`), drops the API's `tz`, `url`, `detail` and `title` (constant, or derived from other columns), turns `ids`, `sources` and `types` into lists, moves longitude and latitude into a 2D point geometry (depth stays a column), checks every status, time and coordinate, and writes GeoParquet 1.1 (zstd, bbox covering) per year of origin time, Hilbert-sorted; events before 1900 share one partition. The PMTiles (tippecanoe, zoom 0 to 10) hold every event of M2.5 or larger, thinned by zoom: M6+ from zoom 0, M5.5+ from zoom 2, M5+ from zoom 3, M4.5+ from zoom 4, M4+ from zoom 5, M3.5+ from zoom 6, M3+ from zoom 7, M2.5+ from zoom 8. The daily sync (tools/sync.py) re-pulls every event updated in the last 90 days with `updatedafter` and `includedeleted=true`, removes deleted and merged ids, and rewrites only the partitions whose rows changed.
