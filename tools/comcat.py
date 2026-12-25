"""Constants shared by the ComCat tools: the API, the columns, the partitions.

Every column description below is taken from the USGS "ComCat
Documentation - Event Terms" page (EVENT_TERMS) unless it says otherwise.
"""
from __future__ import annotations

import datetime as dt

API = "https://earthquake.usgs.gov/fdsnws/event/1"
API_DOCS = "https://earthquake.usgs.gov/fdsnws/event/1/"
EVENT_TERMS = "https://earthquake.usgs.gov/data/comcat/data-eventterms.php"
COMCAT_PAGE = "https://earthquake.usgs.gov/data/comcat/"
MAGNITUDE_TYPES_PAGE = "https://www.usgs.gov/programs/earthquake-hazards/magnitude-types"
CONTRIBUTORS_PAGE = "https://earthquake.usgs.gov/data/comcat/contributor/"
COPYRIGHT_PAGE = "https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits"
DOI = "10.5066/F7MS3QZH"
DOI_URL = "https://doi.org/10.5066/F7MS3QZH"

# Generic, no personal details (BRIEF: be polite, no contact data in requests).
USER_AGENT = "Mozilla/5.0 (compatible; portolan-mirror/1.0)"

# The API refuses a query that matches more than this many events.
MAX_EVENTS = 20000
# Windows are split until each holds at most this many, leaving headroom for
# events added between the count and the query.
TARGET_EVENTS = 15000

# Every event before this year goes into one partition; ComCat holds a few
# hundred of them, spread over centuries.
FIRST_YEAR = 1900
EARLY_PARTITION = "pre-1900"
EARLIEST = dt.datetime(1000, 1, 1, tzinfo=dt.timezone.utc)

# Map tiles hold events of at least this magnitude.
TILE_MIN_MAG = 2.5

CREDIT_MD = ("U.S. Geological Survey, Earthquake Hazards Program, 2017, Advanced National "
             "Seismic System (ANSS) Comprehensive Catalog of Earthquake Events and Products: "
             "Various, [doi:10.5066/F7MS3QZH](https://doi.org/10.5066/F7MS3QZH).")
CREDIT = ("U.S. Geological Survey, Earthquake Hazards Program, 2017, Advanced National "
          "Seismic System (ANSS) Comprehensive Catalog of Earthquake Events and Products: "
          "Various, https://doi.org/10.5066/F7MS3QZH.")

# The values `status` takes in the API's answers, compared in lower case: the
# API also returns `REVIEWED`, `AUTOMATIC`, `MANUAL` and `manual` for a few
# thousand older events, which the mirror keeps unchanged.
# tools/build_data.py stops on any other value.
STATUSES = ("automatic", "reviewed", "manual")

# (name, parquet/duckdb type, description). Order is the column order of the
# GeoParquet; `geometry` and `bbox` follow.
COLUMNS = [
    ("id", "VARCHAR",
     "Preferred event id: the network code followed by the network's event code "
     "(for example `us7000abcd`). The id of an event can change when ComCat associates "
     "it with a solution from another network; every id it has carried is in `ids`. "
     "The USGS event page is `eventpage/<id>` under earthquake.usgs.gov/earthquakes."),
    ("time", "TIMESTAMPTZ",
     "Origin time of the event, UTC, to the millisecond (API `time`)."),
    ("updated", "TIMESTAMPTZ",
     "Time the event was most recently updated in ComCat, UTC (API `updated`)."),
    ("mag", "DOUBLE",
     "Magnitude of the event, of the type in `magType`. ComCat reports the preferred "
     "magnitude, which can be any of the magnitude types; magnitudes of different types "
     "are not strictly comparable. Null when no magnitude was computed."),
    ("magType", "VARCHAR",
     "Method or algorithm used to calculate the preferred magnitude (for example `mww`, "
     "`mb`, `ml`, `md`). See the agent guide for the common types."),
    ("depth", "DOUBLE",
     "Depth of the event in kilometers, where the rupture begins. Per the event terms "
     "page it may be relative to the WGS84 geoid, mean sea level, or the average elevation "
     "of the stations, depending on the network; it can be negative. Poorly constrained "
     "depths are often fixed at a default (33 km, or 5 or 10 km)."),
    ("place", "VARCHAR",
     "Textual description of the named geographic region near the event: a city name "
     "or a Flinn-Engdahl region name. A label, not a stable key."),
    ("type", "VARCHAR",
     "Type of seismic event (`earthquake`, `quarry blast`, `explosion`, `ice quake`, "
     "`other event` and others). Filter on it to keep only earthquakes."),
    ("status", "VARCHAR",
     "Whether a human has reviewed the event: `automatic` (posted directly by automatic "
     "processing systems, not verified or altered by a human) or `reviewed` (looked at by "
     "a human; the review can range from a quick validity check to a careful reanalysis). "
     "Copied unchanged: a few thousand older events carry `REVIEWED`, `AUTOMATIC`, `manual` "
     "or `MANUAL`, so compare with `lower(status)`."),
    ("net", "VARCHAR",
     "ID of the data contributor that is the preferred information source for the event."),
    ("code", "VARCHAR",
     "Identifying code assigned by, and unique within, the preferred source (`net`)."),
    ("ids", "VARCHAR[]",
     "Every event id associated with the event, preferred and others (the API's "
     "comma-wrapped `ids` string, as a list). Find an event by any of its ids with "
     "`list_contains(ids, '...')`."),
    ("sources", "VARCHAR[]",
     "Network contributors whose data are associated with the event, as a list "
     "(API `sources`)."),
    ("types", "VARCHAR[]",
     "Product types associated with the event, as a list (API `types`, for example "
     "`origin`, `phase-data`, `moment-tensor`, `shakemap`, `dyfi`)."),
    ("nst", "INTEGER",
     "Total number of seismic stations used to determine the earthquake location."),
    ("gap", "DOUBLE",
     "Largest azimuthal gap between azimuthally adjacent stations, in degrees. Smaller "
     "numbers mean a more reliable horizontal position; over 180 degrees typically means "
     "large location and depth uncertainty."),
    ("dmin", "DOUBLE",
     "Horizontal distance from the epicenter to the nearest station, in degrees "
     "(1 degree is about 111.2 km)."),
    ("rms", "DOUBLE",
     "Root-mean-square travel time residual of the location, in seconds."),
    ("horizontalError", "DOUBLE",
     "Uncertainty of the reported location, in kilometers: the largest projection of the "
     "three principal errors on a horizontal plane (from the API's CSV format)."),
    ("depthError", "DOUBLE",
     "Uncertainty of the reported depth, in kilometers (from the API's CSV format)."),
    ("magError", "DOUBLE",
     "Uncertainty of the reported magnitude: the estimated standard error of the "
     "magnitude, for the magnitude type reported (from the API's CSV format)."),
    ("magNst", "INTEGER",
     "Number of seismic stations used to calculate the magnitude (from the API's CSV "
     "format)."),
    ("locationSource", "VARCHAR",
     "Network that originally authored the reported location (from the API's CSV format)."),
    ("magSource", "VARCHAR",
     "Network that originally authored the reported magnitude (from the API's CSV format)."),
    ("felt", "INTEGER",
     "Number of felt reports submitted to the Did You Feel It? (DYFI) system."),
    ("cdi", "DOUBLE",
     "Maximum reported intensity for the event, computed by Did You Feel It? (DYFI), "
     "as the decimal equivalent of the roman-numeral intensity (0 to 10)."),
    ("mmi", "DOUBLE",
     "Maximum estimated instrumental intensity for the event, computed by ShakeMap, as "
     "the decimal equivalent of the roman-numeral intensity (0 to 10)."),
    ("alert", "VARCHAR",
     "PAGER alert level: `green`, `yellow`, `orange` or `red`. Null when PAGER did not "
     "run."),
    ("tsunami", "INTEGER",
     "1 for large events in oceanic regions, 0 otherwise. The existence or value of this "
     "flag does not indicate whether a tsunami actually did or will exist."),
    ("sig", "INTEGER",
     "How significant the event is (typical values 0 to 1,000); larger is more "
     "significant. Determined from magnitude, maximum MMI, felt reports and estimated "
     "impact."),
]
COLUMN_NAMES = [c[0] for c in COLUMNS]


def partition_of(year: int) -> str:
    return EARLY_PARTITION if year < FIRST_YEAR else str(year)


def decade_of(partition: str) -> str:
    """Subcatalog id for a partition: `pre-1900` stays itself; 1987 -> `1980s`."""
    if partition == EARLY_PARTITION:
        return EARLY_PARTITION
    return f"{int(partition) // 10 * 10}s"


def partitions_until(year: int) -> list[str]:
    return [EARLY_PARTITION] + [str(y) for y in range(FIRST_YEAR, year + 1)]


def partition_bounds(partition: str) -> tuple[dt.datetime, dt.datetime]:
    """Half-open [start, end) origin-time interval of a partition."""
    if partition == EARLY_PARTITION:
        return EARLIEST, dt.datetime(FIRST_YEAR, 1, 1, tzinfo=dt.timezone.utc)
    y = int(partition)
    return (dt.datetime(y, 1, 1, tzinfo=dt.timezone.utc),
            dt.datetime(y + 1, 1, 1, tzinfo=dt.timezone.utc))

# The mirror.
SLUG = "usgs-comcat"
REPO = "https://github.com/portolan-mirrors/usgs-comcat"
HOSTING = "https://source.coop/portolan-mirrors/usgs-comcat"
PUBLIC = "https://data.source.coop/portolan-mirrors/usgs-comcat"
S3_PUBLIC = "s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat"
BROWSER = "https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/usgs-comcat"
CONTACT = "nissim@radiant.earth"
REQUEST = "https://github.com/portolan-sdi/portolan-data/issues/113"
NCEI_HAZARDS = "https://data.source.coop/portolan-mirrors/ncei-hazards/catalog.json"
NCEI_EARTHQUAKES = "https://data.source.coop/portolan-mirrors/ncei-hazards/earthquakes/collection.json"
DEPTH_PAGE = "https://www.usgs.gov/programs/earthquake-hazards/determining-depth-earthquake"
SEARCH_PAGE = "https://earthquake.usgs.gov/earthquakes/search/"
