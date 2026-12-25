#!/usr/bin/env python3
"""Generate the STAC metadata, styles, item index and READMEs under catalog/.

    python3 tools/make_catalog.py [--data-dir ../work/publish]

Inputs: tools/comcat.py (columns, URLs, credit), tools/build_report.json
(counts, extents, checksums; tools/build_data.py) and tools/upstream.json
(sync times; tools/sync.py).

Writes catalog/catalog.json, catalog/README.md, and for the `events`
collection collection.json, README.md, styles/*.json, one subcatalog per
decade plus `pre-1900` (<decade>/catalog.json, README.md, AGENTS.md) and one
item per partition (<decade>/<partition>/<partition>.json). With --data-dir
it also writes <data-dir>/events/items.parquet, the stac-geoparquet mirror of
the items, and records its size and checksum; without it the values already
in collection.json are kept. The root and collection AGENTS.md files are
hand-written and never touched.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import comcat  # noqa: E402
from build_data import COLL, TILE_LAYER, file_multihash  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "catalog"
REPORT = ROOT / "tools" / "build_report.json"
UPSTREAM = ROOT / "tools" / "upstream.json"

STAC = "1.1.0"
PORTOLAN = "https://schemas.portolan-sdi.org/portolan/v0.3.0/schema.json"
FILE_EXT = "https://stac-extensions.github.io/file/v2.1.0/schema.json"
TABLE_EXT = "https://stac-extensions.github.io/table/v1.2.0/schema.json"
WEB_MAP = "https://stac-extensions.github.io/web-map-links/v1.3.0/schema.json"
SCI_EXT = "https://stac-extensions.github.io/scientific/v1.0.0/schema.json"
PARQUET = "application/vnd.apache.parquet"
ROOT_TITLE = "USGS ComCat global earthquake catalog"
COLL_TITLE = "ANSS Comprehensive Earthquake Catalog (ComCat) events"
TYPE_NAMES = {"INTEGER": "int32", "VARCHAR": "string", "DOUBLE": "float64",
              "TIMESTAMPTZ": "timestamp", "VARCHAR[]": "list<string>"}
TILE_ATTRIBUTION = "USGS ANSS ComCat"

# Classes of the styles. Magnitude classes are this mirror's choice; the
# depth zones are the USGS's (comcat.DEPTH_PAGE).
MAG_CLASSES = [(None, "#ffe08a", "M2.5 to 4"), (4.0, "#fdae61", "M4 to 5"),
               (5.0, "#f46d43", "M5 to 6"), (6.0, "#d73027", "M6 to 7"),
               (7.0, "#7f0000", "M7 and larger")]
DEPTH_CLASSES = [(None, "#e6550d", "Shallow, 0 to 70 km"),
                 (70.0, "#31a354", "Intermediate, 70 to 300 km"),
                 (300.0, "#3182bd", "Deep, 300 km and deeper")]
STATUS_COLOURS = [("reviewed", "#2c7fb8", "Reviewed by a human"),
                  ("automatic", "#f03b20", "Automatic, not reviewed")]


def multihash(data: bytes) -> str:
    return "1220" + hashlib.sha256(data).hexdigest()


def dump(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, ensure_ascii=False) + "\n")


def link(rel: str, href: str, typ: str, title: str, **extra) -> dict:
    return {"rel": rel, "href": href, "type": typ, "title": title, **extra}


def nav_links(json_path: str, title: str) -> list[dict]:
    """The four navigation links of the catalog-navigation contract."""
    return [
        link("alternate", f"{comcat.BROWSER}/{json_path}", "text/html",
             f"{title} in the Portolan data browser"),
        link("vcs", comcat.REPO, "text/html", "Source repository"),
        link("issues", f"{comcat.REPO}/issues", "text/html", "Issue tracker"),
        link("about", comcat.HOSTING, "text/html", "Hosting page on Source Cooperative"),
    ]


def nav_markdown(json_path: str) -> str:
    return (f"[Open in data browser]({comcat.BROWSER}/{json_path}) · "
            f"[Source repository]({comcat.REPO}) · [Report a problem]({comcat.REPO}/issues) · "
            f"[Hosting repository]({comcat.HOSTING})")


def license_link() -> dict:
    return link("license", comcat.COPYRIGHT_PAGE, "text/html",
                "USGS copyrights and credits: USGS-authored data are in the U.S. public domain")


def cite_link() -> dict:
    return link("cite-as", comcat.DOI_URL, "text/html", "ANSS ComCat (DOI 10.5066/F7MS3QZH)")


def via_link() -> dict:
    return link("via", comcat.API_DOCS, "text/html",
                "USGS FDSN event web service (original source)")


def providers() -> list[dict]:
    return [
        {"name": "U.S. Geological Survey (USGS) Earthquake Hazards Program",
         "description": "Operates the Advanced National Seismic System (ANSS) Comprehensive "
                        "Earthquake Catalog (ComCat), which holds event parameters contributed "
                        "by seismic networks around the world, and serves the FDSN event web "
                        "service.",
         "roles": ["producer", "licensor"], "url": comcat.COMCAT_PAGE},
        {"name": "Portolan Mirrors",
         "description": "Pages the FDSN event API into year-partitioned GeoParquet, builds "
                        "M2.5+ map tiles, styles and documentation, syncs revisions and "
                        "deletions daily, and hosts the mirror on Source Cooperative. Values "
                        "are copied unchanged.",
         "roles": ["processor", "host"], "url": comcat.REPO, "email": comcat.CONTACT},
    ]


def columns_meta() -> list[dict]:
    cols = [{"name": n, "type": TYPE_NAMES[t], "description": d} for n, t, d in comcat.COLUMNS]
    cols.append({"name": "geometry", "type": "binary",
                 "description": "Epicenter as a 2D WKB point, longitude and latitude in WGS 84 "
                                "(OGC:CRS84). The depth is the `depth` column."})
    cols.append({"name": "bbox", "type": "struct",
                 "description": "Bounding box of the geometry (GeoParquet 1.1 covering), for "
                                "bbox-filtered reads."})
    return cols


# ------------------------------------------------------------------ styles

def step(prop: str, classes: list) -> list:
    expr = ["step", ["get", prop], classes[0][1]]
    for v, colour, _ in classes[1:]:
        expr += [v, colour]
    return expr


# Radius by magnitude, growing with zoom. Exponential in magnitude (base
# 1.6), so the few great earthquakes stand out and the many M2.5-M5 events
# stay small: at the world view the old radii (M6 at 2.5 px) merged every
# plate boundary into one solid band.
RADIUS = ["interpolate", ["linear"], ["zoom"],
          0, ["interpolate", ["exponential", 1.6], ["get", "mag"], 2.5, 0.4, 6, 1.4, 9, 6],
          6, ["interpolate", ["exponential", 1.6], ["get", "mag"], 2.5, 1.2, 6, 4, 9, 14],
          10, ["interpolate", ["exponential", 1.6], ["get", "mag"], 2.5, 3, 6, 9, 9, 24]]


def style(sid: str, title: str, description: str, colour) -> dict:
    return {
        "version": 8,
        "name": f"ComCat: {title}",
        "metadata": {"portolan:collection": COLL, "description": description},
        "sources": {TILE_LAYER: {"type": "vector", "url": "pmtiles://../events.pmtiles",
                                 "attribution": TILE_ATTRIBUTION}},
        "layers": [
            {"id": f"{sid}-circles", "type": "circle", "source": TILE_LAYER,
             "source-layer": TILE_LAYER,
             "layout": {"circle-sort-key": ["get", "mag"]},
             "paint": {"circle-color": colour, "circle-radius": RADIUS,
                       "circle-opacity": 0.7,
                       "circle-stroke-color": "rgba(40,40,40,0.6)",
                       # No outline up to zoom 4 (the world view), where it is most of a small
                       # dot; it grows to 0.4 px by zoom 6.
                       "circle-stroke-width": ["interpolate", ["linear"], ["zoom"],
                                               4, 0, 6, 0.4]}},
        ],
    }


def styles() -> list[tuple]:
    status = ["match", ["downcase", ["get", "status"]]]
    for v, c, _ in STATUS_COLOURS:
        status += [v, c]
    status.append("#bdbdbd")
    return [
        ("magnitude", "Magnitude", "Every event of M2.5 or larger, coloured and sized by its "
         "preferred magnitude; the largest events show from zoom 0, smaller ones as you zoom in.",
         step("mag", MAG_CLASSES), [c[2] for c in MAG_CLASSES], True),
        ("depth", "Depth zone", "Events of M2.5 or larger coloured by the USGS depth zones: "
         "shallow (0 to 70 km), intermediate (70 to 300 km) and deep (300 to 700 km); sized by "
         "magnitude.", step("depth", DEPTH_CLASSES), [c[2] for c in DEPTH_CLASSES], False),
        ("review-status", "Review status", "Events of M2.5 or larger by whether a human has "
         "reviewed them (`status`); sized by magnitude.", status,
         [c[2] for c in STATUS_COLOURS], False),
    ]


def style_asset(path: Path, title: str, description: str, default: bool) -> dict:
    data = path.read_bytes()
    return {"href": f"./styles/{path.name}", "type": "application/vnd.mapbox.style+json",
            "title": title, "description": description,
            "roles": ["style", "default"] if default else ["style"],
            "file:size": len(data), "file:checksum": multihash(data)}


def thumbnail_asset(cdir: Path) -> dict | None:
    thumb = cdir / "thumbnail.png"
    if not thumb.exists():
        return None
    data = thumb.read_bytes()
    return {"href": "./thumbnail.png", "type": "image/png",
            "title": "Magnitude style over a light basemap",
            "description": "Render of the default style (every event of M2.5 or larger) over a "
                           "light basemap, whole world.",
            "roles": ["thumbnail"], "file:size": len(data), "file:checksum": multihash(data)}


# ------------------------------------------------------------------ items

def bbox_polygon(b: list[float]) -> dict:
    w, s, e, n = b
    if w == e:
        e += 1e-6
    if s == n:
        n += 1e-6
    return {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}


def part_title(p: str) -> str:
    if p == comcat.EARLY_PARTITION:
        return f"ComCat events before {comcat.FIRST_YEAR}"
    return f"ComCat events of {p}"


def item(p: str, part: dict, synced: str) -> dict:
    title = part_title(p)
    dec = comcat.decade_of(p)
    return {
        "type": "Feature", "stac_version": STAC,
        "stac_extensions": [FILE_EXT, TABLE_EXT],
        "id": p, "collection": COLL,
        "geometry": bbox_polygon(part["bbox"]), "bbox": part["bbox"],
        "properties": {
            "title": title,
            "description": ("Every ComCat event with an origin time "
                            + (f"before {comcat.FIRST_YEAR}" if p == comcat.EARLY_PARTITION
                               else f"in {p}")
                            + f" (UTC): {part['first_time'][:10]} to {part['last_time'][:10]}."),
            "datetime": None,
            "start_datetime": part["first_time"],
            "end_datetime": part["last_time"],
            "table:row_count": part["rows"],
            "updated": synced,
        },
        "assets": {
            "data": {
                "href": f"./{p}.parquet", "type": PARQUET,
                "title": f"{title}, GeoParquet",
                "description": "One row per event, Hilbert-sorted; columns are described in "
                               "`table:columns` of the collection.",
                "roles": ["data"], "file:size": part["file:size"],
                "file:checksum": part["file:checksum"], "table:row_count": part["rows"],
                "table:primary_geometry": "geometry",
            },
        },
        "links": [
            link("root", "../../../catalog.json", "application/json", ROOT_TITLE),
            link("parent", "../catalog.json", "application/json", decade_title(dec)),
            link("collection", "../../collection.json", "application/json", COLL_TITLE),
            link("self", f"{comcat.PUBLIC}/{COLL}/{dec}/{p}/{p}.json", "application/json", title),
            via_link(),
        ],
    }


def decade_title(dec: str) -> str:
    if dec == comcat.EARLY_PARTITION:
        return f"ComCat events before {comcat.FIRST_YEAR}"
    return f"ComCat events of the {dec}"


def decade_catalog(dec: str, items: list[dict]) -> dict:
    title = decade_title(dec)
    what = (f"the events before {comcat.FIRST_YEAR}, in one partition"
            if dec == comcat.EARLY_PARTITION else f"the {dec}, one item per year")
    return {
        "type": "Catalog", "stac_version": STAC, "stac_extensions": [PORTOLAN],
        "id": f"{COLL}-{dec}", "title": title,
        "description": (f"The ComCat partitions of {what}; each item's `data` asset is a "
                        f"GeoParquet of the events. The columns, the recipes and the quirks are "
                        f"in the [collection agent guide](../AGENTS.md)."),
        "updated": max(i["properties"]["updated"] for i in items),
        "links": [
            link("root", "../../catalog.json", "application/json", ROOT_TITLE),
            link("parent", "../collection.json", "application/json", COLL_TITLE),
            link("self", f"{comcat.PUBLIC}/{COLL}/{dec}/catalog.json", "application/json", title),
            link("describedby", "./README.md", "text/markdown", f"{title} README"),
            link("agents", "./AGENTS.md", "text/markdown", f"{title} agent guide"),
            *[link("item", f"./{i['id']}/{i['id']}.json", "application/geo+json",
                   i["properties"]["title"]) for i in sorted(items, key=lambda i: i["id"])],
            *nav_links(f"{COLL}/{dec}/catalog.json", title),
        ],
    }


def decade_readme(dec: str, rep: dict) -> str:
    rows = "\n".join(
        f"| [{p}]({comcat.BROWSER}/{COLL}/{comcat.decade_of(p)}/{p}/{p}.json) | {q['rows']:,} | "
        f"{q['m6_plus']:,} | {q['first_time'][:10]} to {q['last_time'][:10]} | "
        f"{q['file:size'] / 1e6:.1f} MB |"
        for p, q in sorted(rep["partitions"].items()) if comcat.decade_of(p) == dec)
    return f"""# {decade_title(dec)}

{nav_markdown(f'{COLL}/{dec}/catalog.json')}

One STAC item per partition. Each item's `data` asset is the GeoParquet of the ComCat events whose origin time falls in it, one row per event. This page is generated by `tools/make_catalog.py` from the build report, and the counts change at every sync.

| Partition | Events | M6+ | Origin times | Size |
|---|---|---|---|---|
{rows}

The columns, the recipes and the known limitations are in the collection's [README](../README.md) and [AGENTS.md](../AGENTS.md). Cite as: {comcat.CREDIT_MD}
"""


def decade_agents(dec: str) -> str:
    return f"""# Agent guide: {decade_title(dec)}

Each item here is one partition, `{dec}/<partition>/<partition>.parquet` under the collection. Read the hrefs from the item, or from `../items.parquet`, which holds every partition item as one row; to read every partition at once, glob `*/*/*.parquet` under the collection through the S3 endpoint, as the collection guide shows.

Read the collection guide, [../AGENTS.md](../AGENTS.md), for the column meanings, the revision and deletion rules, and the tested queries. Nothing in this subcatalog differs from it. This file is generated by `tools/make_catalog.py`.
"""


def write_items_parquet(items: list[dict], dest: Path) -> dict:
    import rustac

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part.parquet")
    rustac.write_sync(str(tmp), sorted(items, key=lambda i: i["id"]))
    back = rustac.read_sync(str(tmp))["features"]
    if sorted(i["id"] for i in back) != sorted(i["id"] for i in items):
        raise SystemExit("items.parquet does not round-trip the items")
    tmp.replace(dest)
    return {"file:size": dest.stat().st_size, "file:checksum": file_multihash(dest)}


def keep(path: Path, key: str) -> dict:
    a = json.loads(path.read_text())["assets"].get(key) if path.exists() else None
    if not a or "file:size" not in a:
        raise SystemExit(f"no size and checksum for {key}: pass --data-dir with the built files")
    return {"file:size": a["file:size"], "file:checksum": a["file:checksum"]}


# ------------------------------------------------------------------ collection

def processing_notes(rep: dict) -> str:
    t = rep["tiles"]
    zooms = ", ".join(f"M{m:g}+ from zoom {z}" for z, m in t["mag_by_zoom"])
    return (
        f"tools/fetch.py pages the [FDSN event web service]({comcat.API_DOCS}) "
        f"(`{comcat.API}/query`) by windows of origin time. Each window is sized with the "
        f"`count` endpoint and split until it holds at most {comcat.TARGET_EVENTS:,} events, "
        f"under the API's {comcat.MAX_EVENTS:,}-event cap; three requests at a time, retries with "
        f"backoff, User-Agent `{comcat.USER_AGENT}`. Each window is fetched as GeoJSON and as CSV "
        f"(the CSV adds horizontalError, depthError, magError, magNst, locationSource and "
        f"magSource) and the two are joined on the event id. tools/build_data.py keeps one row per "
        f"id (newest `updated`), drops the API's `tz`, `url`, `detail` and `title` (constant, or "
        f"derived from other columns), turns `ids`, `sources` and `types` into lists, moves "
        f"longitude and latitude into a 2D point geometry (depth stays a column), checks every "
        f"status, time and coordinate, and writes GeoParquet 1.1 (zstd, bbox covering) per year of "
        f"origin time, Hilbert-sorted; events before {comcat.FIRST_YEAR} share one partition. "
        f"The PMTiles (tippecanoe, zoom 0 to {t['maxzoom']}) hold every event of M"
        f"{t['min_mag']:g} or larger, thinned by zoom: {zooms}. The daily sync (tools/sync.py) "
        f"re-pulls every event updated in the last 90 days with `updatedafter` and "
        f"`includedeleted=true`, removes deleted and merged ids, and rewrites only the partitions "
        f"whose rows changed.")


def collection(rep: dict, up: dict, mirror: dict, part_ids: list[str]) -> dict:
    cdir = CATALOG / COLL
    t = rep["tiles"]
    assets = {
        "items": {
            "href": "./items.parquet", "type": PARQUET,
            "title": "Item index (stac-geoparquet)",
            "description": "One row per partition item, with its assets and extents: the "
                           "stac-geoparquet mirror of the item JSON.",
            "roles": ["collection-mirror"], **mirror},
        "pmtiles": {
            "href": "./events.pmtiles", "type": "application/vnd.pmtiles",
            "title": f"Events of M{t['min_mag']:g} and larger, PMTiles (layer: {TILE_LAYER})",
            "description": (
                f"Vector tiles, zoom 0 to {t['maxzoom']}, of every event of magnitude "
                f"{t['min_mag']:g} or larger, all years. Small events appear only at higher "
                f"zooms: "
                + ", ".join(f"M{m:g}+ from zoom {z}" for z, m in t["mag_by_zoom"])
                + ". Carries " + ", ".join(f"`{c}`" for c in t["tile_columns"])
                + " (`time` as ISO text; `year` exists only in the tiles). Query the GeoParquet "
                  "for smaller events and the other columns."),
            "roles": ["visual", "overview"],
            "file:size": t["file:size"], "file:checksum": t["file:checksum"],
            "pmtiles:layers": [TILE_LAYER]},
    }
    for sid, title, desc, expr, classes, default in styles():
        path = cdir / "styles" / f"{sid}.json"
        dump(path, style(sid, title, desc, expr))
        assets[f"style-{sid}"] = style_asset(
            path, title, f"{desc} Classes: {', '.join(classes)}.", default)
    th = thumbnail_asset(cdir)
    if th:
        assets["thumbnail"] = th
    links = [
        link("root", "../catalog.json", "application/json", ROOT_TITLE),
        link("parent", "../catalog.json", "application/json", ROOT_TITLE),
        link("self", f"{comcat.PUBLIC}/{COLL}/collection.json", "application/json", COLL_TITLE),
        link("describedby", "./README.md", "text/markdown", "Collection README"),
        link("agents", "./AGENTS.md", "text/markdown", "Collection agent guide"),
        via_link(),
        link("describedby", comcat.EVENT_TERMS, "text/html",
             "ComCat event terms: the meaning of every field"),
        link("describedby", comcat.MAGNITUDE_TYPES_PAGE, "text/html",
             "USGS magnitude types: what each magType means and when it is authoritative"),
        link("describedby", comcat.COMCAT_PAGE, "text/html", "ComCat overview page"),
        license_link(),
        cite_link(),
        link("related", comcat.NCEI_EARTHQUAKES, "application/json",
             "NOAA NCEI Global Significant Earthquake Database (Portolan mirror): the "
             "earthquakes NCEI classes as significant, from 2150 BC, with deaths and damage"),
        link("pmtiles", "./events.pmtiles", "application/vnd.pmtiles",
             f"Events of M{t['min_mag']:g} and larger, PMTiles (layer: {TILE_LAYER})",
             **{"pmtiles:layers": [TILE_LAYER]}),
        *[link("child", f"./{dec}/catalog.json", "application/json", decade_title(dec))
          for dec in sorted({comcat.decade_of(p) for p in part_ids},
                            key=lambda d: "0" if d == comcat.EARLY_PARTITION else d)],
        *nav_links(f"{COLL}/collection.json", COLL_TITLE),
    ]
    return {
        "type": "Collection", "stac_version": STAC,
        "stac_extensions": [PORTOLAN, FILE_EXT, TABLE_EXT, WEB_MAP, SCI_EXT],
        "id": COLL, "title": COLL_TITLE,
        "description": (
            f"Every event in the [ANSS Comprehensive Earthquake Catalog]({comcat.COMCAT_PAGE}) "
            f"(ComCat), the USGS's global catalog of earthquakes and other seismic events "
            f"(explosions, quarry blasts, ice quakes and more), from the earliest historical "
            f"entries to the last daily sync: origin time, epicenter, depth, preferred magnitude and its "
            f"type, review status, the contributing networks and every associated event id. "
            f"Paged from the [FDSN event web service]({comcat.API_DOCS}) into one Hilbert-sorted "
            f"GeoParquet per year of origin time, with map tiles of the events of M2.5 and "
            f"larger, and synced daily, revisions and deletions included. Read the "
            f"[agent guide](AGENTS.md) before you compare magnitudes or count events."),
        "license": "other",
        "keywords": ["earthquakes", "seismicity", "seismology", "ComCat", "ANSS", "USGS",
                     "FDSN", "magnitude", "hazard", "global"],
        "providers": providers(),
        "attribution": comcat.CREDIT,
        "sci:doi": comcat.DOI,
        "sci:citation": comcat.CREDIT,
        "extent": {"spatial": {"bbox": [rep["bbox"]]},
                   "temporal": {"interval": [[rep["first_time"], None]]}},
        "updated": up["synced"],
        "comcat:high_water": up["high_water"],
        "processing_notes": processing_notes(rep),
        "assets": assets,
        "item_assets": {"data": {"type": PARQUET, "roles": ["data"],
                                 "title": "Partition, GeoParquet"}},
        "links": links,
        "table:columns": columns_meta(),
        "table:row_count": rep["rows"],
    }


# ------------------------------------------------------------------ READMEs

def column_table(cols: list[dict]) -> str:
    rows = ["| Column | Type | Description |", "|---|---|---|"]
    for c in cols:
        rows.append(f"| `{c['name']}` | {c['type']} | {c['description'].replace('|', '/')} |")
    return "\n".join(rows)


def collection_readme(coll: dict, rep: dict) -> str:
    decades = sorted({comcat.decade_of(p) for p in rep["partitions"]},
                     key=lambda d: "0" if d == comcat.EARLY_PARTITION else d)
    dec_rows = "\n".join(
        f"| [{d}]({comcat.BROWSER}/{COLL}/{d}/catalog.json) | "
        f"{sum(q['rows'] for p, q in rep['partitions'].items() if comcat.decade_of(p) == d):,} | "
        f"{sum(q['m6_plus'] for p, q in rep['partitions'].items() if comcat.decade_of(p) == d):,} |"
        for d in decades)
    sty = "\n".join(f"| {t}{' (default)' if d else ''} | `{s}` | {desc} Classes: "
                    f"{', '.join(c)}. |" for s, t, desc, _, c, d in styles())
    return f"""# {coll['title']}

{nav_markdown(f'{COLL}/collection.json')}

{coll['description']}

## What the data describes

ComCat "contains earthquake source parameters and related products contributed by seismic networks around the world" ([ComCat overview]({comcat.COMCAT_PAGE})). Each row is one event as the FDSN event web service reports it: its preferred origin (time, epicenter, depth) and preferred magnitude, chosen by ComCat from the solutions of the contributing networks (`net` is the preferred source, `sources` lists every contributor, `ids` every id the event carries).

At the last build the collection held {rep['rows']:,} events, from {rep['first_time'][:10]} to {rep['last_time'][:10]}. `table:row_count` in [collection.json](collection.json) is the current count, and the [agent guide](AGENTS.md) has the queries for counts by year, type and magnitude.

## Partitions

One item per year of origin time (UTC), grouped in one subcatalog per decade (`2020s/2026/2026.json`); every event before {comcat.FIRST_YEAR} is in the single `pre-1900` partition. [items.parquet]({comcat.PUBLIC}/{COLL}/items.parquet) indexes the items.

| Subcatalog | Events | M6+ |
|---|---|---|
{dec_rows}

## Quick start

Magnitude 6 and larger earthquakes per year since 2000, with DuckDB:

```sql
INSTALL httpfs; LOAD httpfs;
SET TimeZone = 'UTC';
SELECT year(time) AS year, count(*) AS m6_plus
FROM read_parquet('{comcat.S3_PUBLIC}/{COLL}/*/*/*.parquet')
WHERE mag >= 6 AND type = 'earthquake' AND time >= TIMESTAMPTZ '2000-01-01'
GROUP BY ALL ORDER BY year;
```

More recipes, and the semantics of event types, review status, magnitude types, revisions and deletions, are in [AGENTS.md](AGENTS.md).

## Columns

{column_table(coll['table:columns'])}

## Map styles

All three styles read [events.pmtiles]({comcat.PUBLIC}/{COLL}/events.pmtiles): every event of M2.5 or larger, all years, with the largest events visible from zoom 0. They draw circles, so the data browser shows no legend; the classes are listed here.

| Style | Id | What it shows |
|---|---|---|
{sty}

## Uses and limits

What it is for: counting and mapping seismicity, selecting events by time, place, depth and magnitude, and finding the ComCat event (and its USGS event page, for example [us6000jllz](https://earthquake.usgs.gov/earthquakes/eventpage/us6000jllz)) behind a date and place. The M6+ per-year counts match the API's own counts (see [AGENTS.md](AGENTS.md)).

Where it misleads:

- **Uncertainty is data, and it varies.** "The horizontal and vertical uncertainties in an event's location varies from about 100 m horizontally and 300 meters vertically for the best located events, those in the middle of densely spaced seismograph networks, to 10s of kilometers for global events in many parts of the world" ([event terms]({comcat.EVENT_TERMS})). Each event's own estimate is in `horizontalError`, `depthError` and `magError`, null when the network supplies none.
- **Detection follows the networks.** Small events are recorded where regional networks are dense and contribute to ComCat, and missing elsewhere; the share of small events by contributing network (`net`) shows it. Do not read the map of small events as a map of where small earthquakes happen, and choose a magnitude floor before you compare regions or decades.
- **Magnitudes mix types.** `mag` is the preferred magnitude of whatever `magType` ComCat chose, and "the various magnitude-types may have values that differ by more than a magnitude-unit for very large and very small earthquakes" ([event terms]({comcat.EVENT_TERMS})).
- **Depths can be defaults.** Depths of 5, 10 or 33 km are often fixed defaults where the depth was not resolved (event terms).
- **Not only earthquakes.** `type` includes explosions, quarry blasts, ice quakes and other events.
- **It moves.** Events are revised, merged and deleted after they appear; the mirror follows within a day and keeps no earlier versions.

## Related

- [NOAA NCEI Global Significant Earthquake Database]({comcat.NCEI_EARTHQUAKES}), mirrored in the [NCEI hazards catalog]({comcat.NCEI_HAZARDS}): the earthquakes NCEI classes as significant (deaths, damage, M7.5+, MMI X+ or a tsunami) since 2150 BC, with their effects: a much smaller, impact-focused list.

## License and citation

"USGS-authored or produced data and information are considered to be in the U.S. Public Domain" ([USGS copyrights and credits]({comcat.COPYRIGHT_PAGE})). ComCat also holds events contributed by networks outside the USGS (`net`, `sources`). The USGS asks for credit; cite the catalog by its DOI:

> {comcat.CREDIT_MD}

## Provenance

{coll['processing_notes']}
"""


def root_readme(rep: dict) -> str:
    return f"""# {ROOT_TITLE}

{nav_markdown('catalog.json')}

A Portolan mirror of the [ANSS Comprehensive Earthquake Catalog]({comcat.COMCAT_PAGE}) (ComCat), the USGS's global catalog of earthquakes and other seismic events, paged from the [FDSN event web service]({comcat.API_DOCS}). Every event the API serves is here as one queryable table, partitioned by year, so "how many M6+ earthquakes per year?" is one query instead of hundreds of API pages.

| Collection | Id | Events at the last build | Origin times |
|---|---|---|---|
| [{COLL_TITLE}]({comcat.BROWSER}/{COLL}/collection.json) ([README]({COLL}/README.md)) | `{COLL}` | {rep['rows']:,} | {rep['first_time'][:10]} to {rep['last_time'][:10]} |

The current count is `table:row_count` in the collection, regenerated at every sync. Start with the [agent guide](AGENTS.md).

## License

"USGS-authored or produced data and information are considered to be in the U.S. Public Domain" ([USGS copyrights and credits]({comcat.COPYRIGHT_PAGE})). Cite the catalog as:

> {comcat.CREDIT_MD}

## How this mirror stays current

A [scheduled workflow]({comcat.REPO}/blob/main/.github/workflows/sync.yml) runs every day. It asks the API whether any event changed since the newest update the mirror holds, re-pulls every event updated in the last 90 days (deleted ones included), applies the changes, and rewrites only the year partitions whose rows changed. See the [repository README]({comcat.REPO}#how-this-mirror-stays-current).
"""


# ------------------------------------------------------------------ main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--data-dir", type=Path)
    args = ap.parse_args(argv)
    rep = json.loads(REPORT.read_text())[COLL]
    up = json.loads(UPSTREAM.read_text())

    items = []
    for p, part in sorted(rep["partitions"].items()):
        # A partition never written by a sync was written by the full build,
        # whose time is `synced` until the first sync pins it (tools/sync.py).
        synced = up.get("partitions", {}).get(p, {}).get("synced", up["synced"])
        it = item(p, part, synced)
        dump(CATALOG / COLL / comcat.decade_of(p) / p / f"{p}.json", it)
        items.append(it)
    for d in (CATALOG / COLL).glob("*/*"):
        if d.is_dir() and d.parent.name != "styles" and d.name not in rep["partitions"]:
            raise SystemExit(f"{d} has no partition in the build report; remove it by hand")
    for dec in sorted({comcat.decade_of(i["id"]) for i in items}):
        ddir = CATALOG / COLL / dec
        dump(ddir / "catalog.json",
             decade_catalog(dec, [i for i in items if comcat.decade_of(i["id"]) == dec]))
        (ddir / "README.md").write_text(decade_readme(dec, rep))
        (ddir / "AGENTS.md").write_text(decade_agents(dec))
    cpath = CATALOG / COLL / "collection.json"
    if args.data_dir:
        mirror = write_items_parquet(items, args.data_dir / COLL / "items.parquet")
    else:
        mirror = keep(cpath, "items")
    coll = collection(rep, up, mirror, list(rep["partitions"]))
    dump(cpath, coll)
    (CATALOG / COLL / "README.md").write_text(collection_readme(coll, rep))

    root = {
        "type": "Catalog", "stac_version": STAC, "stac_extensions": [PORTOLAN],
        "id": comcat.SLUG, "title": ROOT_TITLE,
        "description": (
            f"Mirror of the USGS [ANSS Comprehensive Earthquake Catalog]({comcat.COMCAT_PAGE}) "
            "(ComCat): every earthquake and other seismic event the FDSN event API serves, with "
            "origin time, epicenter, depth, magnitude and type, review status and contributing "
            "networks, as year-partitioned GeoParquet with map tiles of the events of M2.5 and "
            "larger. Synced daily, revisions and deletions included. U.S. public domain; cite "
            "the ComCat DOI. Start with the [agent guide](AGENTS.md)."),
        "updated": up["synced"],
        "links": [
            link("root", "./catalog.json", "application/json", ROOT_TITLE),
            link("self", f"{comcat.PUBLIC}/catalog.json", "application/json", ROOT_TITLE),
            link("describedby", "./README.md", "text/markdown", "Catalog README"),
            link("agents", "./AGENTS.md", "text/markdown", "Catalog agent guide"),
            link("icon", "./_assets/icon.png", "image/png",
                 "Concentric magnitude circles (drawn for this mirror, not a USGS logo)"),
            via_link(),
            license_link(),
            cite_link(),
            link("related", comcat.NCEI_HAZARDS, "application/json",
                 "NOAA NCEI global historical hazard databases (Portolan mirror): significant "
                 "earthquakes, tsunamis and volcanic eruptions"),
            link("child", f"./{COLL}/collection.json", "application/json", COLL_TITLE),
            *nav_links("catalog.json", ROOT_TITLE),
        ],
    }
    dump(CATALOG / "catalog.json", root)
    (CATALOG / "README.md").write_text(root_readme(rep))
    print("catalog written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
