# USGS ComCat global earthquake catalog

[Open in data browser](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/catalog.json) · [Source repository](https://github.com/portolan-mirrors/usgs-comcat) · [Report a problem](https://github.com/portolan-mirrors/usgs-comcat/issues) · [Hosting repository](https://source.coop/portolan-mirrors/usgs-comcat)

A Portolan mirror of the [ANSS Comprehensive Earthquake Catalog](https://earthquake.usgs.gov/data/comcat/) (ComCat), the USGS's global catalog of earthquakes and other seismic events, paged from the [FDSN event web service](https://earthquake.usgs.gov/fdsnws/event/1/). Every event the API serves is here as one queryable table, partitioned by year, so "how many M6+ earthquakes per year?" is one query instead of hundreds of API pages.

| Collection | Id | Events at the last build | Origin times |
|---|---|---|---|
| [ANSS Comprehensive Earthquake Catalog (ComCat) events](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat/events/collection.json) ([README](events/README.md)) | `events` | 4,936,256 | 1568-01-01 to 2026-12-25 |

The current count is `table:row_count` in the collection, regenerated at every sync. Start with the [agent guide](AGENTS.md).

## License

"USGS-authored or produced data and information are considered to be in the U.S. Public Domain" ([USGS copyrights and credits](https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits)). Cite the catalog as:

> U.S. Geological Survey, Earthquake Hazards Program, 2017, Advanced National Seismic System (ANSS) Comprehensive Catalog of Earthquake Events and Products: Various, [doi:10.5066/F7MS3QZH](https://doi.org/10.5066/F7MS3QZH).

## How this mirror stays current

A [scheduled workflow](https://github.com/portolan-mirrors/usgs-comcat/blob/main/.github/workflows/sync.yml) runs every day. It asks the API whether any event changed since the newest update the mirror holds, re-pulls every event updated in the last 90 days (deleted ones included), applies the changes, and rewrites only the year partitions whose rows changed. See the [repository README](https://github.com/portolan-mirrors/usgs-comcat#how-this-mirror-stays-current).
