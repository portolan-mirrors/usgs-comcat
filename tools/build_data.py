#!/usr/bin/env python3
"""Build the year-partitioned GeoParquet and the M2.5+ PMTiles from fetched windows.

    python3 tools/build_data.py --work ../work --raw ../work/raw            # full build
    python3 tools/build_data.py --work ../work --raw DIR --base-dir DIR     # apply a sync

`--raw` is a directory of windows written by tools/fetch.py. Rows are
deduplicated on `id`, keeping the newest `updated`.

Full build (no --base-dir): every fetched event goes into the partition of its
origin year (comcat.partition_of). Apply (--base-dir, the sync): the fetched
rows are changes. An event with status `automatic`, `reviewed` or `manual`
(in any case) is an upsert; any other status (`deleted`, or null for an id that ComCat merged into another
event) is a removal. The rows to remove from the published partitions are the
removals and the upserted ids (their old rows). An id listed in another
event's `ids` is not removed on that ground: the API still serves a few such
events as events of their own. Only the
partitions that hold a removed id or receive an upsert are rebuilt, from
`<base-dir>/events/<decade>/<partition>/<partition>.parquet` (the published
files, which tools/sync.py downloads and checks), and a rebuilt partition
whose order-independent row hash did not change is left as it was.

Guards (each stops the run): every id unique after deduplication; every
status known; every origin time present; longitude in [-180, 180] and
latitude in [-90, 90]; the rows of a partition inside its year; after the
build, the row count of each written file read back equals the rows built.

Writes `<work>/publish/events/<decade>/<partition>/<partition>.parquet`
(GeoParquet 1.1, zstd, bbox covering, Hilbert-sorted, checked with `gpio
check all`), `<work>/publish/events/events.pmtiles` (tippecanoe; events of
magnitude 2.5 or more), and records counts, extents, hashes and checksums in
tools/build_report.json.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent))

import comcat  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "tools" / "build_report.json"
COLL = "events"
TILE_LAYER = "events"
TILE_MAXZOOM = 10
TILE_COLUMNS = ["id", "time", "mag", "magType", "depth", "type", "status", "net", "place"]
# The smallest magnitude drawn at each zoom: big events from zoom 0, the
# M2.5 floor from zoom 8 (a tippecanoe feature filter on $zoom).
TILE_MAG_BY_ZOOM = [(0, 6.0), (2, 5.5), (3, 5.0), (4, 4.5), (5, 4.0), (6, 3.5), (7, 3.0),
                    (8, comcat.TILE_MIN_MAG)]
ROW_GROUP = 16384


def lit(value) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"guard failed: {msg}")


def file_multihash(path: Path) -> str:
    """sha2-256 multihash of a file, as file:checksum holds it."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return "1220" + h.hexdigest()


def part_rel(partition: str) -> str:
    return f"{comcat.decade_of(partition)}/{partition}/{partition}.parquet"


def connect(memory: str = "12GB"):
    con = duckdb.connect()
    con.execute(f"SET memory_limit={lit(memory)}")
    con.execute("SET TimeZone = 'UTC'")
    con.execute("INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs")
    con.execute("SET geometry_always_xy = true")
    return con


SELECT_COLS = ", ".join(f'"{c}"' for c in comcat.COLUMN_NAMES)
PARTITION_SQL = (f"CASE WHEN year(time) < {comcat.FIRST_YEAR} THEN {lit(comcat.EARLY_PARTITION)}"
                 f" ELSE year(time)::VARCHAR END")


def load_fetched(con, raw: Path) -> dict:
    """Table `fetched`: one row per id, the newest `updated` wins."""
    files = sorted(raw.glob("*.parquet"))
    check(bool(files), f"no fetched windows in {raw}")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE fetched AS
        SELECT * FROM read_parquet([{', '.join(lit(f) for f in files)}], union_by_name = true)
        QUALIFY row_number() OVER (PARTITION BY id ORDER BY updated DESC NULLS LAST) = 1""")
    known = ", ".join(lit(s) for s in comcat.STATUSES)
    bad = con.execute(f"""SELECT DISTINCT status FROM fetched
        WHERE status IS NOT NULL AND lower(status) NOT IN ({known}, 'deleted')""").fetchall()
    check(not bad, f"unknown status values {bad}")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE upserts AS
        SELECT * FROM fetched WHERE lower(status) IN ({known})""")
    n_null_time, n_bad_xy = con.execute("""SELECT count(*) FILTER (WHERE time IS NULL),
        count(*) FILTER (WHERE longitude IS NULL OR latitude IS NULL
                         OR longitude NOT BETWEEN -180 AND 180
                         OR latitude NOT BETWEEN -90 AND 90) FROM upserts""").fetchone()
    check(n_null_time == 0, f"{n_null_time} events have no origin time")
    check(n_bad_xy == 0, f"{n_bad_xy} events have no valid longitude/latitude")
    # Ids to drop from the published rows: removals (deleted, or merged into
    # another event: the API reports those with a null status) and the old
    # rows of upserts.
    con.execute(f"""CREATE OR REPLACE TEMP TABLE removed_ids AS
        SELECT id FROM fetched WHERE status IS NULL OR lower(status) NOT IN ({known})
        UNION SELECT id FROM upserts""")
    # Ids listed in the `ids` of another upserted event. The API still serves
    # a few such events as events of their own, so they are kept and only
    # counted (see the agent guide).
    con.execute("""CREATE OR REPLACE TEMP TABLE secondary_ids AS
        SELECT DISTINCT sid AS id FROM (SELECT id, unnest(ids) AS sid FROM upserts)
        WHERE sid <> id""")
    merged = con.execute("""SELECT count(*) FROM upserts
        WHERE id IN (SELECT id FROM secondary_ids)""").fetchone()[0]
    return {
        "fetched": con.execute("SELECT count(*) FROM fetched").fetchone()[0],
        "upserts": con.execute("SELECT count(*) FROM upserts").fetchone()[0],
        "removals": con.execute(f"""SELECT count(*) FROM fetched
            WHERE status IS NULL OR lower(status) NOT IN ({known})""").fetchone()[0],
        "listed_in_another": merged,
    }


def row_hash(con, relation: str) -> str:
    """Order-independent hash of every column of the rows, plus the count."""
    return con.execute(f"""SELECT coalesce(sum(hash(t)::HUGEINT), 0)::VARCHAR || ':' || count(*)
        FROM (SELECT {SELECT_COLS}, longitude, latitude FROM {relation}) t""").fetchone()[0]


def geo_metadata(bbox: list[float]) -> str:
    return json.dumps({
        "version": "1.1.0", "primary_column": "geometry",
        "columns": {"geometry": {
            "encoding": "WKB", "geometry_types": ["Point"], "bbox": bbox, "crs": None,
            "covering": {"bbox": {k: ["bbox", k] for k in ("xmin", "ymin", "xmax", "ymax")}}}}})


def write_partition(con, partition: str, relation: str, dest: Path) -> dict:
    """COPY the rows to GeoParquet 1.1, Hilbert-sorted, with a bbox covering."""
    start, end = comcat.partition_bounds(partition)
    rows, outside, w, s, e, n, t0, t1, m6 = con.execute(f"""SELECT count(*),
        count(*) FILTER (WHERE time < {lit(start.isoformat())}::TIMESTAMPTZ
                         OR time >= {lit(end.isoformat())}::TIMESTAMPTZ),
        min(longitude), min(latitude), max(longitude), max(latitude), min(time), max(time),
        count(*) FILTER (WHERE mag >= 6) FROM {relation}""").fetchone()
    check(outside == 0, f"{partition}: {outside} rows outside the partition's years")
    check(rows > 0, f"{partition}: no rows")
    bbox = [float(w), float(s), float(e), float(n)]
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    # crs null in the geo metadata would mean "unknown"; omitting it means
    # OGC:CRS84, which is what the API's longitude/latitude are.
    meta = json.loads(geo_metadata(bbox))
    del meta["columns"]["geometry"]["crs"]
    con.execute(f"""
        COPY (SELECT {SELECT_COLS}, ST_AsWKB(ST_Point(longitude, latitude)) AS geometry,
                     struct_pack(xmin := longitude, ymin := latitude,
                                 xmax := longitude, ymax := latitude) AS bbox
              FROM {relation}
              ORDER BY ST_Hilbert(ST_Point(longitude, latitude),
                                  {{'min_x': -180, 'min_y': -90, 'max_x': 180, 'max_y': 90}}::BOX_2D),
                       time, id)
        TO {lit(tmp)} (FORMAT parquet, COMPRESSION zstd, COMPRESSION_LEVEL 9,
                       ROW_GROUP_SIZE {ROW_GROUP}, GEOPARQUET_VERSION 'NONE',
                       KV_METADATA {{geo: {lit(json.dumps(meta))}}})""")
    back = con.execute(f"SELECT count(*) FROM read_parquet({lit(tmp)})").fetchone()[0]
    check(back == rows, f"{partition}: wrote {back} rows of {rows}")
    os.replace(tmp, dest)
    gpio_check(dest)
    return {"rows": rows, "bbox": bbox, "first_time": iso(t0), "last_time": iso(t1),
            "m6_plus": m6, "hash": row_hash(con, relation),
            "file:size": dest.stat().st_size, "file:checksum": file_multihash(dest)}


def iso(t) -> str:
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def gpio_check(path: Path) -> None:
    res = subprocess.run(["gpio", "check", "all", str(path)], capture_output=True, text=True)
    check(res.returncode == 0, f"gpio check failed on {path}:\n{res.stdout}{res.stderr}")


def head_size(url: str, tries: int = 5) -> int | None:
    """Content-Length of a published file, or None if it is not there.
    Retries 429, 5xx and network errors with a growing pause."""
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": comcat.USER_AGENT})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return int(r.headers["Content-Length"])
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            if exc.code != 429 and exc.code < 500 or attempt == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
            if attempt == tries - 1:
                raise
        time.sleep(2 ** attempt)
    raise AssertionError("unreachable")


def partitions_holding(con, sources: dict[str, str]) -> set[str]:
    """Partitions whose published rows include an id in removed_ids (reads only `id`)."""
    if not sources:
        return set()
    files = ", ".join(lit(v) for v in sources.values())
    by_file = {v: k for k, v in sources.items()}
    hits = con.execute(f"""SELECT DISTINCT filename FROM read_parquet([{files}], filename = true)
        WHERE id IN (SELECT id FROM removed_ids)""").fetchall()
    return {by_file[h[0]] for h in hits}


def tile_filter() -> str:
    clauses = []
    zooms = TILE_MAG_BY_ZOOM + [(TILE_MAXZOOM + 1, None)]
    for (z, mag), (znext, _) in zip(zooms, zooms[1:]):
        clauses.append(["all", [">=", "$zoom", z], ["<", "$zoom", znext], [">=", "mag", mag]])
    return json.dumps({"*": ["any", *clauses]})


def build_tiles(con, sources: list[str], dest: Path, memory_tmp: Path) -> dict:
    """PMTiles of every event of magnitude 2.5 or more, from the partitions."""
    fgb = memory_tmp / "tiles.fgb"
    fgb.parent.mkdir(parents=True, exist_ok=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    files = ", ".join(lit(s) for s in sources)
    cols = ", ".join(
        "strftime(time, '%Y-%m-%dT%H:%M:%SZ') AS time" if c == "time" else f'"{c}"'
        for c in TILE_COLUMNS)
    rel = f"""(SELECT {cols}, year(time)::INTEGER AS year, geometry
               FROM read_parquet([{files}]) WHERE mag >= {comcat.TILE_MIN_MAG})"""
    rows, mags = con.execute(f"SELECT count(*), max(mag) FROM {rel}").fetchone()
    # Largest last, so they draw on top within a tile.
    con.execute(f"""COPY (SELECT * EXCLUDE (geometry), geometry FROM {rel} ORDER BY mag, id)
                    TO {lit(fgb)} (FORMAT gdal, DRIVER 'FlatGeobuf', SRS 'EPSG:4326')""")
    tmp = dest.with_name(dest.stem + ".tmp.pmtiles")
    subprocess.run(["tippecanoe", "-o", str(tmp), "--force", "-q", "-l", TILE_LAYER,
                    "-Z0", f"-z{TILE_MAXZOOM}", "-r1", "-j", tile_filter(),
                    "--drop-densest-as-needed", "--preserve-input-order",
                    "-t", str(memory_tmp), str(fgb)], check=True)
    fgb.unlink()
    os.replace(tmp, dest)
    return {"rows": rows, "max_mag": mags, "maxzoom": TILE_MAXZOOM, "layer": TILE_LAYER,
            "min_mag": comcat.TILE_MIN_MAG, "tile_columns": TILE_COLUMNS + ["year"],
            "mag_by_zoom": TILE_MAG_BY_ZOOM,
            "file:size": dest.stat().st_size, "file:checksum": file_multihash(dest)}


def summarize(rep: dict) -> None:
    parts = rep["partitions"]
    rep["rows"] = sum(p["rows"] for p in parts.values())
    rep["first_time"] = min(p["first_time"] for p in parts.values())
    rep["last_time"] = max(p["last_time"] for p in parts.values())
    bb = [p["bbox"] for p in parts.values()]
    rep["bbox"] = [min(b[0] for b in bb), min(b[1] for b in bb),
                   max(b[2] for b in bb), max(b[3] for b in bb)]


def build(work: Path, raw: Path, base_dir: Path | None, public_base: str | None = None,
          memory: str = "12GB", tiles: bool = True,
          fetch_base: Callable[[str, Path], None] | None = None,
          refetch: Callable[[str], Path] | None = None,
          published_size: Callable[[str], int | None] | None = None) -> tuple[dict, list[str]]:
    """Returns the report and the partitions whose file was (re)written.

    fetch_base(partition, dest) downloads a published partition that a sync
    must rebuild and that is not in base_dir, or whose copy there does not
    match the recorded checksum (tools/sync.py). If the downloaded file does
    not match either (a run that uploaded data and failed before its commit
    reached git), refetch(partition) fetches the whole partition again from
    the API into a directory of windows, and the partition is rebuilt from
    it; without refetch the run stops.

    published_size(url) returns the size of a published file (HTTP HEAD by
    default), checked for every recorded partition when public_base is set.
    A partition whose published size differs from the report is rewritten
    even when no changed event points at it and its rows match the record,
    from whichever copy above matches the record: that is how a failed run
    whose only change there was a removal, or whose upload failed, is caught."""
    old = json.loads(REPORT.read_text()) if REPORT.exists() else {}
    rep = old.get(COLL, {"partitions": {}}) if base_dir else {"partitions": {}}
    work = work.resolve()
    out = work / "publish" / COLL
    con = connect(memory)
    con.execute(f"SET temp_directory = {lit(work / 'duckdb-tmp')}")
    stats = load_fetched(con, raw)
    written: list[str] = []
    if base_dir is None:
        con.execute(f"""CREATE OR REPLACE TEMP TABLE events AS SELECT *, {PARTITION_SQL} AS part
            FROM upserts""")
        targets = [r[0] for r in con.execute(
            "SELECT DISTINCT part FROM events ORDER BY 1").fetchall()]
        for p in targets:
            rep["partitions"][p] = write_partition(
                con, p, f"(SELECT * FROM events WHERE part = {lit(p)})", out / part_rel(p))
            written.append(p)
            print(f"{p}: {rep['partitions'][p]['rows']} rows", flush=True)
    else:
        con.execute(f"""CREATE OR REPLACE TEMP TABLE incoming AS
            SELECT *, {PARTITION_SQL} AS part FROM upserts""")
        published = {p: str(base_dir / COLL / part_rel(p)) for p in rep["partitions"]}
        # A local copy that is not the recorded version is not used, even to
        # look up ids.
        missing = [p for p, f in published.items()
                   if not Path(f).exists()
                   or file_multihash(Path(f)) != rep["partitions"][p]["file:checksum"]]
        drifted: set[str] = set()
        if public_base:
            # The bucket is checked for every partition, whether or not a
            # good local copy exists: a run that failed after rewriting a
            # file locally, or after uploading it, leaves the two apart.
            size_of = published_size or head_size
            urls = {p: f"{public_base}/{COLL}/{part_rel(p)}" for p in rep["partitions"]}
            with ThreadPoolExecutor(16) as pool:
                sizes = dict(zip(urls, pool.map(size_of, urls.values())))
            drifted = {p for p, n in sizes.items()
                       if n != rep["partitions"][p]["file:size"]}
            for p in sorted(drifted):
                print(f"{p}: published size {sizes[p]} is not the recorded "
                      f"{rep['partitions'][p]['file:size']}; rewriting it", flush=True)
            # Only the id column is read; the partitions to rebuild are then
            # downloaded by tools/sync.py.
            for p in missing:
                published[p] = urls[p]
        targets = sorted(partitions_holding(con, published) | drifted | {
            r[0] for r in con.execute("SELECT DISTINCT part FROM incoming").fetchall()})
        stats["targets"] = targets
        # Base files checked against the report; only these feed the tiles.
        verified = {p for p in rep["partitions"] if p not in missing}
        if drifted:
            stats["drifted"] = sorted(drifted)
        for p in targets:
            src = base_dir / COLL / part_rel(p)
            if p in rep["partitions"]:
                want = rep["partitions"][p]["file:checksum"]
                if fetch_base and (not src.exists() or file_multihash(src) != want):
                    if src.exists():
                        src.unlink()
                    fetch_base(p, src)
                if src.exists() and file_multihash(src) == want:
                    verified.add(p)
                    base_rel = (f"(SELECT {SELECT_COLS}, ST_X(geometry) AS longitude, "
                                f"ST_Y(geometry) AS latitude FROM read_parquet({lit(src)}))")
                else:
                    check(refetch is not None,
                          f"{p}: base partition {src} is missing or does not match its "
                          f"recorded checksum")
                    print(f"{p}: published file is not the recorded version; "
                          f"refetching the partition from the API", flush=True)
                    whole = refetch(p)
                    stats.setdefault("refetched", []).append(p)
                    base_rel = (f"(SELECT {SELECT_COLS}, longitude, latitude "
                                f"FROM read_parquet({lit(str(whole) + '/*.parquet')}) "
                                f"WHERE lower(status) IN ({', '.join(lit(x) for x in comcat.STATUSES)}) "
                                f"QUALIFY row_number() OVER (PARTITION BY id ORDER BY updated DESC) = 1)")
            else:
                base_rel = f"(SELECT {SELECT_COLS}, longitude, latitude FROM upserts LIMIT 0)"
            con.execute(f"""CREATE OR REPLACE TEMP TABLE part_rows AS
                SELECT * FROM {base_rel} b WHERE id NOT IN (SELECT id FROM removed_ids)
                UNION ALL BY NAME
                SELECT {SELECT_COLS}, longitude, latitude FROM incoming WHERE part = {lit(p)}""")
            dup = con.execute("SELECT count(*) - count(DISTINCT id) FROM part_rows").fetchone()[0]
            check(dup == 0, f"{p}: {dup} duplicate ids after applying the changes")
            n = con.execute("SELECT count(*) FROM part_rows").fetchone()[0]
            if n == 0:
                check(False, f"{p}: every row would be removed; investigate before deleting")
            # A partition whose published file is not the recorded one is
            # rewritten even if its rows match the record.
            if (p in rep["partitions"] and p in verified and p not in drifted
                    and row_hash(con, "part_rows") == rep["partitions"][p]["hash"]):
                print(f"{p}: unchanged", flush=True)
                continue
            rep["partitions"][p] = write_partition(con, p, "part_rows", out / part_rel(p))
            written.append(p)
            print(f"{p}: {n} rows (rewritten)", flush=True)
    dup = con.execute("SELECT count(*) FROM upserts").fetchone()[0]
    check(dup == stats["upserts"], "upserts changed while building")
    if base_dir is None:
        verified = set()
    if tiles and (written or base_dir is None):
        sources = []
        for p in sorted(rep["partitions"]):
            local = out / part_rel(p)
            if local.exists() and (base_dir is None or p in written):
                sources.append(str(local))
            elif base_dir and p in verified:
                sources.append(str(base_dir / COLL / part_rel(p)))
            else:
                check(public_base is not None, f"{p}: no local file for the tiles")
                sources.append(f"{public_base}/{COLL}/{part_rel(p)}")
        rep["tiles"] = build_tiles(con, sources, out / "events.pmtiles", work / "tiles-tmp")
        print(f"tiles: {rep['tiles']['rows']} events, {rep['tiles']['file:size'] / 1e6:.1f} MB")
    summarize(rep)
    rep["last_build"] = stats
    REPORT.write_text(json.dumps({COLL: rep}, indent=1, sort_keys=True) + "\n")
    return rep, written


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--raw", type=Path, required=True)
    ap.add_argument("--base-dir", type=Path)
    ap.add_argument("--public-base")
    ap.add_argument("--no-tiles", action="store_true")
    ap.add_argument("--memory", default="12GB")
    a = ap.parse_args(argv)
    rep, written = build(a.work, a.raw, a.base_dir, a.public_base, a.memory, not a.no_tiles)
    print(f"{rep['rows']} rows in {len(rep['partitions'])} partitions; wrote {len(written)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
