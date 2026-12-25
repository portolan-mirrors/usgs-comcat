# USGS ComCat global earthquake catalog: Portolan mirror

A [Portolan](https://www.portolan-sdi.org/) catalog of the [ANSS Comprehensive Earthquake Catalog](https://earthquake.usgs.gov/data/comcat/) (ComCat), the U.S. Geological Survey's global catalog of earthquakes and other seismic events. Every event the [FDSN event web service](https://earthquake.usgs.gov/fdsnws/event/1/) serves, of every event type and review status, from the earliest historical entries to the last daily sync: one Hilbert-sorted GeoParquet per year of origin time, map tiles of the events of M2.5 and larger with magnitude, depth and review-status styles, and a stac-geoparquet item index with checksums.

- Catalog: <https://data.source.coop/portolan-mirrors/usgs-comcat/catalog.json>
- Hosting page: <https://source.coop/portolan-mirrors/usgs-comcat>
- Data browser: <https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/catalog.json>
- Request: [portolan-data#113](https://github.com/portolan-sdi/portolan-data/issues/113)
- Contact: nissim@radiant.earth

| Collection | What a row is | Source |
|---|---|---|
| `events` | one ComCat event (earthquake, explosion, quarry blast, ice quake and other types) with its preferred origin and magnitude | `query` of the [FDSN event web service](https://earthquake.usgs.gov/fdsnws/event/1/), GeoJSON and CSV |

## Quick start

Magnitude 6 and larger earthquakes per year, over every partition, with DuckDB:

```sql
INSTALL httpfs; LOAD httpfs;
SET TimeZone = 'UTC';
SELECT year(time) AS year, count(*) AS m6_plus
FROM read_parquet('s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/events/*/*/*.parquet')
WHERE mag >= 6 AND type = 'earthquake'
GROUP BY ALL ORDER BY year;
```

Event types, review status, magnitude types, and how events are revised and deleted are explained in [the collection agent guide](catalog/events/AGENTS.md).

## License and credit

The [USGS copyrights and credits page](https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits) says: "USGS-authored or produced data and information are considered to be in the U.S. Public Domain." ComCat also carries events contributed by networks outside the USGS; the `net` and `sources` columns name them. The USGS asks for credit. Cite ComCat by its DOI:

> U.S. Geological Survey, Earthquake Hazards Program, 2017, Advanced National Seismic System (ANSS) Comprehensive Catalog of Earthquake Events and Products: Various, [doi:10.5066/F7MS3QZH](https://doi.org/10.5066/F7MS3QZH).

The STAC `license` is `other`, with a `license` link to the copyright page, a `cite-as` link to the DOI, and the citation in `attribution` and `sci:citation`.

The code in this repository is under the license in [LICENSE](LICENSE).

## How this mirror stays current

ComCat changes every day: new events arrive, automatic solutions are reviewed, and events are revised, merged and deleted. On 2026-12-25 a `count` with `updatedafter` found 47,807 events added or updated in the previous 90 days, and 64 deleted in the previous 7. The [Sync workflow](.github/workflows/sync.yml) runs every day at 06:17 UTC with no person or agent involved:

1. **Probe.** `tools/sync.py` sends one `count` request for events updated after the newest `updated` the mirror holds (`high_water` in [`tools/upstream.json`](tools/upstream.json)), deleted ones included. When the answer is 0 the run stops and uploads nothing.
2. **Re-pull.** It fetches every event updated in the last 90 days with `updatedafter` and `includedeleted=true`, in time windows sized with `count` to stay under the API's 20,000-event cap. Re-pulling 90 days, not only the last day, means a failed run or a late revision is caught by a later run, and applying the same changes twice gives the same rows.
3. **Apply.** It finds the year partitions that hold a revised, deleted or merged id (reading only the `id` column of the published partitions) or that receive a new event, downloads those, checks each against its `file:checksum`, removes deleted ids and ids merged into another event, writes the new versions of revised events, and rewrites only the partitions whose order-independent row hash changed. Its guards stop the run on an unknown `status`, an event without a time or position, or a partition that would be emptied.
4. **Publish.** The rewritten partitions, the M2.5+ map tiles and the item index are uploaded with the portolan-mirrors org OIDC role (no stored secrets), then the metadata; a separate job commits the metadata and state to `main`.

A manual run takes `force`, `window_days` (re-pull a longer window, for example after the schedule was off for more than 90 days) and `dry_run`. The mirror keeps the current state of ComCat only: it does not archive earlier versions of revised or deleted events. The [Docs check](.github/workflows/docs-check.yml) runs every documented query and claim check against the bucket each Saturday, runs rashid on the published catalog, compares the bucket with `main`, and opens an issue when any of them fails.

## Working on it

See [AGENTS.md](AGENTS.md) for the generators, the rebuild commands and the publish path, and [docs/conformance.md](docs/conformance.md) for the validator gate.
