#!/usr/bin/env python3
"""tools/build_data.py on synthetic fetched windows: a full build, then a sync.

Checks: rows go to the partition of their origin year (pre-1900 together);
duplicates keep the newest `updated`; a sync applies a revision, a deletion,
a merge (the API's null-status record of an id merged into another event) and a move across a
year boundary, rewrites only the partitions that changed, and leaves an
unchanged partition alone; a run with nothing new rewrites nothing; an
unknown status stops the build.

Skips (exit 0) when gpio is not on PATH, which the light CI job lacks.

    python3 tests/test_build.py
"""
from __future__ import annotations

import datetime as dt
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

if shutil.which("gpio") is None:
    print("skip  gpio is not installed")
    raise SystemExit(0)

import duckdb  # noqa: E402
import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

import build_data  # noqa: E402
import fetch  # noqa: E402

failures = []


def ok(cond: bool, msg: str) -> None:
    print(("ok    " if cond else "FAIL  ") + msg)
    if not cond:
        failures.append(msg)


def ms(y, m=1, d=1, h=0) -> int:
    return int(dt.datetime(y, m, d, h, tzinfo=dt.timezone.utc).timestamp() * 1000)


def ev(id_, t, upd, status="reviewed", mag=3.0, ids=None, lon=10.0):
    row = {n: None for n in fetch.SCHEMA.names}
    row.update(id=id_, time=t, updated=upd, longitude=lon, latitude=20.0, depth=10.0,
               mag=mag, magType="ml", type="earthquake", status=status, net=id_[:2],
               code=id_[2:], ids=ids or [id_], sources=[id_[:2]], types=["origin"])
    return row


def window(d: Path, name: str, rows: list[dict]) -> None:
    d.mkdir(parents=True, exist_ok=True)
    cols = {n: [r[n] for r in rows] for n in fetch.SCHEMA.names}
    pq.write_table(pa.table(cols, schema=fetch.SCHEMA), d / f"{name}.parquet")


def rows_of(work: Path, part: str) -> dict:
    f = work / "publish" / "events" / build_data.part_rel(part)
    con = duckdb.connect()
    return {r[0]: r[1:] for r in con.execute(
        f"SELECT id, mag, status, ids FROM read_parquet('{f}')").fetchall()}


with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    build_data.REPORT = tmp / "build_report.json"
    work = tmp / "work"
    raw = tmp / "raw"
    window(raw, "a", [
        ev("us1", ms(1880), ms(2000)), ev("us2", ms(1700), ms(2000)),
        ev("us3", ms(2020, 6), ms(2021)), ev("ci4", ms(2020, 7), ms(2021)),
        ev("ci5", ms(2020, 12, 31, 23), ms(2021)), ev("nc6", ms(2021, 3), ms(2022)),
        ev("ak7", ms(1999, 5), ms(2001)),
        # Both served by the API, one listing the other's id: both kept.
        ev("ci9", ms(1999, 6), ms(2001)), ev("us10", ms(1999, 6), ms(2001), ids=["us10", "ci9"]),
    ])
    # A duplicate across windows: the newer one (mag 4.0) wins.
    window(raw, "b", [ev("us3", ms(2020, 6), ms(2022), mag=4.0)])
    rep, written = build_data.build(work, raw, None, tiles=False)
    ok(sorted(rep["partitions"]) == ["1999", "2020", "2021", "pre-1900"],
       f"full build partitions {sorted(rep['partitions'])}")
    ok(rep["partitions"]["pre-1900"]["rows"] == 2, "events before 1900 share one partition")
    ok(rows_of(work, "2020")["us3"][0] == 4.0, "a duplicate id keeps the newest update")
    ok(rep["rows"] == 9, f"9 events in all, got {rep['rows']}")
    ok({"ci9", "us10"} <= set(rows_of(work, "1999")),
       "an event listed in another event's ids is kept while the API serves it")
    checks = {p: q["file:checksum"] for p, q in rep["partitions"].items()}

    # The sync: us3 revised, ci4 deleted, nc6 merged into us8 (new, 2021),
    # ci5 moved from 2020-12-31 to 2021-01-01; 1999 and pre-1900 untouched.
    inc = tmp / "inc"
    window(inc, "c", [
        ev("us3", ms(2020, 6), ms(2026), mag=4.5),
        ev("ci4", ms(2020, 7), ms(2026), status="deleted"),
        ev("us8", ms(2021, 3), ms(2026), ids=["us8", "nc6"]),
        ev("nc6", None, None, status=None),  # merged: the API's null-status record
        ev("ci5", ms(2021, 1, 1, 1), ms(2026)),
        ev("ak7", ms(1999, 5), ms(2001)),  # re-pulled, unchanged
    ])
    base = work / "publish"
    rep, written = build_data.build(work, inc, base, tiles=False)
    ok(sorted(written) == ["2020", "2021"], f"sync rewrote {sorted(written)}")
    r20, r21 = rows_of(work, "2020"), rows_of(work, "2021")
    ok(r20.get("us3", [None])[0] == 4.5, "the revision is applied")
    ok("ci4" not in r20, "the deleted event is gone")
    ok("ci5" not in r20 and "ci5" in r21, "the event that moved year is in its new partition")
    ok("nc6" not in r21 and "us8" in r21, "the merged id is replaced by the event it joined")
    ok(rep["rows"] == 8, f"8 events after the sync, got {rep['rows']}")
    ok(rep["partitions"]["1999"]["file:checksum"] == checks["1999"],
       "an untouched partition keeps its file")

    rep, written = build_data.build(work, inc, base, tiles=False)
    ok(written == [], f"re-applying the same changes rewrites nothing ({written})")

    # A run that uploaded 2021 and failed before its commit: the published
    # file no longer matches the report. Without a refetch the run stops;
    # with one, the partition is rebuilt from the API's full answer.
    import shutil as sh
    stale = tmp / "stale"
    sh.copy(work / "publish" / "events" / build_data.part_rel("2020"), stale)
    rep_saved = build_data.REPORT.read_text()
    f21 = base / "events" / build_data.part_rel("2021")
    sh.copy(stale, f21)  # wrong bytes where 2021 should be
    inc2 = tmp / "inc2"
    window(inc2, "e", [ev("us11", ms(2021, 5), ms(2027))])
    try:
        build_data.build(work, inc2, base, tiles=False)
        ok(False, "a base partition that matches no record stops the run without a refetch")
    except SystemExit as exc:
        ok("does not match" in str(exc), "a base partition that matches no record stops the run")
    build_data.REPORT.write_text(rep_saved)
    full = tmp / "full2021"
    window(full, "f", [ev("ci5", ms(2021, 1, 1, 1), ms(2026)), ev("us8", ms(2021, 3), ms(2026)),
                       ev("ci12", ms(2021, 8), ms(2026, 6))])
    downloads = []
    rep, written = build_data.build(
        work, inc2, base, tiles=False,
        fetch_base=lambda p, dest: (downloads.append(p), sh.copy(stale, dest)),
        refetch=lambda p: full)
    r21 = rows_of(work, "2021")
    ok(downloads == ["2021"] and rep["last_build"].get("refetched") == ["2021"],
       f"the mismatched copy is downloaded again, then refetched ({downloads})")
    ok(sorted(r21) == ["ci12", "ci5", "us11", "us8"],
       f"the refetched partition plus the new event ({sorted(r21)})")

    # A failed run whose only change to 1999 was a removal: no incoming event
    # points at 1999, but the published file's size is not the recorded one.
    pub = tmp / "pub"
    sh.copytree(work / "publish", pub)
    sh.copy(stale, pub / "events" / build_data.part_rel("1999"))
    empty = tmp / "emptybase"
    (empty / "events").mkdir(parents=True)
    full99 = tmp / "full1999"
    window(full99, "g", [ev("ci99", ms(1999, 6), ms(2026))])
    inc3 = tmp / "inc3"
    window(inc3, "h", [ev("us12", ms(2021, 9), ms(2027))])
    downloads = []
    rep, written = build_data.build(
        work, inc3, empty, public_base=str(pub), tiles=False,
        fetch_base=lambda p, dest: (downloads.append(p), dest.parent.mkdir(parents=True, exist_ok=True),
                                    sh.copy(pub / "events" / build_data.part_rel(p), dest)),
        refetch=lambda p: full99,
        published_size=lambda url: os.path.getsize(url))
    ok(rep["last_build"].get("drifted") == ["1999"] and "1999" in written,
       f"a published partition of the wrong size is rebuilt ({rep['last_build'].get('drifted')}, {written})")
    ok(sorted(rows_of(work, "1999")) == ["ci99"], "it is rebuilt from the API's answer")

    # A local sync rewrote 1999 and its upload failed: the local copy matches
    # the report, the bucket holds the old file. 1999 is rewritten (and so
    # staged) from the good local copy, without a refetch.
    local = tmp / "localbase"
    sh.copytree(work / "publish", local)
    pub2 = tmp / "pub2"
    sh.copytree(work / "publish", pub2)
    sh.copy(stale, pub2 / "events" / build_data.part_rel("1999"))
    inc4 = tmp / "inc4"
    window(inc4, "i", [ev("us13", ms(2021, 10), ms(2027))])
    rep, written = build_data.build(
        work, inc4, local, public_base=str(pub2), tiles=False,
        refetch=lambda p: (_ for _ in ()).throw(AssertionError("no refetch expected")),
        published_size=lambda url: os.path.getsize(url))
    ok(rep["last_build"].get("drifted") == ["1999"] and "1999" in written,
       f"a good local copy does not hide a stale bucket object ({written})")
    ok(sorted(rows_of(work, "1999")) == ["ci99"], "it is rewritten from the local copy")

    # head_size retries a transient error.
    import urllib.error as ue
    import urllib.request as ur
    calls = []

    class Resp:
        headers = {"Content-Length": "42"}
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def flaky(req, timeout):
        calls.append(1)
        if len(calls) == 1:
            raise ue.HTTPError(req.full_url, 503, "busy", {}, None)
        return Resp()
    real, ur.urlopen = ur.urlopen, flaky
    real_sleep, build_data.time.sleep = build_data.time.sleep, lambda s: None
    try:
        ok(build_data.head_size("https://example.invalid/x") == 42 and len(calls) == 2,
           "a 503 on a size request is retried")
    finally:
        ur.urlopen, build_data.time.sleep = real, real_sleep

    bad = tmp / "bad"
    window(bad, "d", [ev("us9", ms(2020), ms(2026), status="final")])
    try:
        build_data.build(work, bad, base, tiles=False)
        ok(False, "an unknown status stops the build")
    except SystemExit as exc:
        ok("unknown status" in str(exc), "an unknown status stops the build")

print(f"build: {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
