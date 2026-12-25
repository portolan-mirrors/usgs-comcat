#!/usr/bin/env python3
"""Download ComCat events from the FDSN event API, politely, in time windows.

    python3 tools/fetch.py --out DIR [--start ISO] [--end ISO]
        [--updated-after ISO] [--workers 3]

The API answers at most 20,000 events per query (comcat.MAX_EVENTS). Each
window of origin time is sized with the `count` endpoint first: a window that
holds more than comcat.TARGET_EVENTS is split into equal sub-windows, and each
is counted again, until every window fits. Each window is then fetched twice,
as GeoJSON (ids, sources, types, felt, cdi, mmi, alert, tsunami, sig) and as
CSV (horizontalError, depthError, magError, magNst, locationSource,
magSource), and the two are joined on the event id.

Without --updated-after (the full build) the initial windows are the pre-1900
period and one per year: a count over decades of the modern catalog fails
upstream (HTTP 503, "table is full"). With --updated-after (the sync) the
query adds `updatedafter` and `includedeleted=true`, so deleted events come
back with `status` "deleted" (or null, for an id merged into another event),
and the initial window is the whole catalog, split as the counts require.

Each window is written to `<out>/<start>_<end>.parquet` (the normalized rows,
no geometry yet) with a sidecar `.json` (count, rows, fetch time). A window
whose parquet exists is skipped, so a run can be resumed. Requests are made
by --workers threads (default 3), with retries and a growing pause, and a
generic User-Agent.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import datetime as dt
import gzip
import http.client
import io
import json
import math
import random
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))

import comcat  # noqa: E402

TRIES = 6
TIMEOUT = 300
UTC = dt.timezone.utc

GEOJSON_FIELDS = ["mag", "magType", "place", "type", "status", "net", "code", "nst",
                  "gap", "dmin", "rms", "felt", "cdi", "mmi", "alert", "tsunami", "sig"]
CSV_FIELDS = ["horizontalError", "depthError", "magError", "magNst", "locationSource",
              "magSource"]
INT_FIELDS = {"nst", "felt", "tsunami", "sig", "magNst"}
LIST_FIELDS = ("ids", "sources", "types")

SCHEMA = pa.schema([
    ("id", pa.string()), ("time", pa.timestamp("ms", tz="UTC")),
    ("updated", pa.timestamp("ms", tz="UTC")),
    ("longitude", pa.float64()), ("latitude", pa.float64()), ("depth", pa.float64()),
    *[(f, pa.int32() if f in INT_FIELDS else
       pa.string() if f in {"magType", "place", "type", "status", "net", "code", "alert"}
       else pa.float64()) for f in GEOJSON_FIELDS],
    *[(f, pa.list_(pa.string())) for f in LIST_FIELDS],
    *[(f, pa.int32() if f in INT_FIELDS else
       pa.string() if f.endswith("Source") else pa.float64()) for f in CSV_FIELDS],
])

_log_lock = threading.Lock()


def log(msg: str) -> None:
    with _log_lock:
        print(msg, file=sys.stderr, flush=True)


class TooBig(Exception):
    """The API refused the window as too large, or could not count it."""


def iso(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3]


def to_ms(value: dt.datetime) -> int:
    return int(value.timestamp() * 1000)


def parse_iso(text: str) -> dt.datetime:
    d = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def get(endpoint: str, params: dict) -> bytes:
    """GET with retries. Raises TooBig on the API's size refusals."""
    url = f"{comcat.API}/{endpoint}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": comcat.USER_AGENT,
                                               "Accept-Encoding": "gzip"})
    err: Exception | None = None
    full_table = 0
    for attempt in range(TRIES):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                body = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return body
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")
            if exc.code == 400 and "exceeds search limit" in text:
                raise TooBig(text[:200]) from exc
            if exc.code == 503 and "is full" in text:
                # Upstream's temporary table overflows on very large windows.
                full_table += 1
                if full_table >= 2:
                    raise TooBig(text[:200]) from exc
            elif exc.code < 500 and exc.code != 429:
                raise SystemExit(f"{url}: HTTP {exc.code}: {text[:500]}")
            err = exc
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError,
                ConnectionError) as exc:
            err = exc
        pause = min(300, 2 ** attempt * 5 + random.random() * 5)
        log(f"retry {endpoint} {params.get('starttime')} in {pause:.0f}s ({err})")
        time.sleep(pause)
    raise SystemExit(f"{url}: gave up after {TRIES} tries ({err})")


def base_params(start: int, end: int, updated_after: str | None) -> dict:
    # starttime and endtime are both inclusive upstream; end - 1 ms keeps the
    # windows disjoint (times have millisecond precision).
    p = {"starttime": iso(start), "endtime": iso(end - 1)}
    if updated_after:
        p["updatedafter"] = updated_after
        p["includedeleted"] = "true"
    return p


def count(start: int, end: int, updated_after: str | None) -> int:
    body = get("count", {**base_params(start, end, updated_after), "format": "geojson"})
    return int(json.loads(body)["count"])


def _list(text: str | None) -> list[str] | None:
    if text is None:
        return None
    return [x for x in text.split(",") if x]


def _num(value: str, field: str):
    if value == "":
        return None
    return int(float(value)) if field in INT_FIELDS else float(value)


def fetch_window(start: int, end: int, updated_after: str | None) -> tuple[pa.Table, dict]:
    params = {**base_params(start, end, updated_after), "orderby": "time-asc"}
    gj = json.loads(get("query", {**params, "format": "geojson"}))
    feats = gj["features"]
    raw_csv = get("query", {**params, "format": "csv"}).decode("utf-8")
    extras = {}
    for row in csv.DictReader(io.StringIO(raw_csv)):
        extras[row["id"]] = {f: (row[f] or None) if f.endswith("Source") else _num(row[f], f)
                             for f in CSV_FIELDS}
    cols: dict[str, list] = {name: [] for name in SCHEMA.names}
    missing = 0
    for f in feats:
        p = f["properties"]
        coords = (f.get("geometry") or {}).get("coordinates") or [None, None, None]
        coords = list(coords) + [None] * (3 - len(coords))
        cols["id"].append(f["id"])
        cols["time"].append(p.get("time"))
        cols["updated"].append(p.get("updated"))
        cols["longitude"].append(coords[0])
        cols["latitude"].append(coords[1])
        cols["depth"].append(coords[2])
        for k in GEOJSON_FIELDS:
            v = p.get(k)
            if v is not None and k in INT_FIELDS:
                v = int(v)
            elif v is not None and SCHEMA.field(k).type == pa.float64():
                v = float(v)
            cols[k].append(v)
        for k in LIST_FIELDS:
            cols[k].append(_list(p.get(k)))
        ex = extras.get(f["id"])
        if ex is None and (p.get("status") or "deleted").lower() != "deleted":
            missing += 1
        for k in CSV_FIELDS:
            cols[k].append(None if ex is None else ex[k])
    table = pa.table(cols, schema=SCHEMA)
    meta = {"geojson_rows": len(feats), "csv_rows": len(extras), "csv_missing": missing}
    return table, meta


def run_window(start: int, end: int, out: Path, updated_after: str | None,
               known: int | None = None) -> list[dict]:
    """Count, split if needed, fetch. Returns the sidecars of the windows written."""
    name = f"{iso(start).replace(':', '')}_{iso(end).replace(':', '')}"
    dest = out / f"{name}.parquet"
    side = out / f"{name}.json"
    if dest.exists() and side.exists():
        return [json.loads(side.read_text())]
    n = known
    if n is None:
        try:
            n = count(start, end, updated_after)
        except TooBig:
            n = None
    if n is not None and n == 0:
        return []
    if n is None or n > comcat.TARGET_EVENTS:
        if end - start <= 1000:
            raise SystemExit(f"window {name} holds {n} events within one second")
        k = 4 if n is None else math.ceil(n / comcat.TARGET_EVENTS)
        step = math.ceil((end - start) / k)
        bounds = [start + i * step for i in range(k)] + [end]
        log(f"split {name} ({n} events) into {k}")
        done = []
        for a, b in zip(bounds, bounds[1:]):
            if a < b:
                done += run_window(a, b, out, updated_after)
        return done
    for attempt in range(3):
        try:
            table, meta = fetch_window(start, end, updated_after)
        except TooBig:
            # Events arrived between the count and the query.
            return run_window(start, end, out, updated_after, known=comcat.MAX_EVENTS + 1)
        # GeoJSON and CSV answers come from two requests; an event added or
        # changed between them leaves a gap. Retry, then accept a gap of at
        # most a few events (only possible in windows that are still live).
        if meta["csv_missing"] <= max(2, len(table) // 1000):
            break
        log(f"{name}: {meta['csv_missing']} events lack CSV fields, refetching")
    else:
        raise SystemExit(f"{name}: GeoJSON and CSV answers disagree on "
                         f"{meta['csv_missing']} events after 3 tries")
    if abs(len(table) - n) > max(5, n // 200):
        log(f"warning {name}: counted {n}, fetched {len(table)}")
    tmp = dest.with_name(dest.name + ".tmp")
    pq.write_table(table, tmp, compression="zstd")
    tmp.replace(dest)
    meta.update({"window": name, "start": iso(start), "end": iso(end), "count": n,
                 "updated_after": updated_after,
                 "fetched_at": dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")})
    side.write_text(json.dumps(meta) + "\n")
    log(f"{name}: {len(table)} events")
    return [meta]


def initial_windows(start: dt.datetime, end: dt.datetime, incremental: bool) -> list[tuple[int, int]]:
    s, e = to_ms(start), to_ms(end)
    if incremental:
        return [(s, e)]
    cuts = [s]
    for y in range(comcat.FIRST_YEAR, end.year + 1):
        c = to_ms(dt.datetime(y, 1, 1, tzinfo=UTC))
        if s < c < e:
            cuts.append(c)
    cuts.append(e)
    return list(zip(cuts, cuts[1:]))


def fetch(out: Path, start: dt.datetime, end: dt.datetime, updated_after: str | None,
          workers: int = 3) -> list[dict]:
    out.mkdir(parents=True, exist_ok=True)
    windows = initial_windows(start, end, updated_after is not None)
    # Newest first: the busiest years take longest, so they start early.
    windows.reverse()
    metas: list[dict] = []
    with cf.ThreadPoolExecutor(workers) as pool:
        for got in pool.map(lambda w: run_window(w[0], w[1], out, updated_after), windows):
            metas += got
    return metas


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--start", default=comcat.EARLIEST.isoformat())
    ap.add_argument("--end", help="default: the start of next year, UTC")
    ap.add_argument("--updated-after", help="ISO time; adds updatedafter and includedeleted")
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args(argv)
    now = dt.datetime.now(UTC)
    end = parse_iso(args.end) if args.end else dt.datetime(now.year + 1, 1, 1, tzinfo=UTC)
    metas = fetch(args.out, parse_iso(args.start), end, args.updated_after, args.workers)
    total = sum(m["geojson_rows"] for m in metas)
    print(f"fetched {len(metas)} windows, {total} events")
    return 0


if __name__ == "__main__":
    sys.exit(main())
