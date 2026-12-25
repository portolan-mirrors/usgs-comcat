#!/usr/bin/env python3
"""tools/fetch.py window sizing, with the API replaced by a fake.

Checks: a window over the target is split until every fetched window holds
at most comcat.TARGET_EVENTS; a window that cannot be counted (HTTP 503,
"table is full") is split in four; the fetched windows tile the requested
range with no gap or overlap; an empty window is not fetched; a finished
window is not fetched again; the query parameters keep the windows
disjoint (endtime is the end minus 1 ms) and the sync adds `updatedafter`
and `includedeleted`.

    python3 tests/test_fetch.py
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import pyarrow as pa  # noqa: E402

import comcat  # noqa: E402
import fetch  # noqa: E402

failures = []


def ok(cond: bool, msg: str) -> None:
    print(("ok    " if cond else "FAIL  ") + msg)
    if not cond:
        failures.append(msg)


# A fake catalog: one event per second over [0, 100000 s), dense burst in
# [50000, 51000 s) with 40 events per second.
def fake_count(start, end, updated_after):
    if end - start > 80_000_000:
        raise fetch.TooBig("table is full")
    def secs(lo, hi):  # whole seconds k with k * 1000 in [start, end)
        a, b = max(start, lo * 1000), min(end, hi * 1000)
        return max(0, -(-b // 1000) - -(-a // 1000))
    return secs(0, 100000) + 39 * secs(50000, 51000)


fetched = []


def fake_fetch(start, end, updated_after):
    fetched.append((start, end))
    n = fake_count(start, end, updated_after)
    t = pa.table({k: pa.array([None] * n, type=fetch.SCHEMA.field(k).type)
                  for k in fetch.SCHEMA.names}, schema=fetch.SCHEMA)
    return t, {"geojson_rows": n, "csv_rows": n, "csv_missing": 0}


fetch.count = fake_count
fetch.fetch_window = fake_fetch

with tempfile.TemporaryDirectory() as tmp:
    out = Path(tmp)
    metas = fetch.run_window(0, 100_000_000, out, None)
    sizes = [m["count"] for m in metas]
    ok(max(sizes) <= comcat.TARGET_EVENTS, f"every window holds <= target (max {max(sizes)})")
    spans = sorted(fetched)
    ok(spans[0][0] == 0 and spans[-1][1] == 100_000_000, "windows cover the whole range")
    ok(all(a[1] == b[0] for a, b in zip(spans, spans[1:])), "windows neither gap nor overlap")
    ok(sum(sizes) == 100000 + 39 * 1000, "every event is fetched once")
    n = len(fetched)
    fetch.run_window(0, 100_000_000, out, None)
    ok(len(fetched) == n, "a finished window is not fetched again")

    fetched.clear()
    ok(fetch.run_window(200_000_000, 300_000_000, out, None) == [] and not fetched,
       "an empty window is not fetched")

p = fetch.base_params(0, 1000, None)
ok(p == {"starttime": "1970-01-01T00:00:00.000", "endtime": "1970-01-01T00:00:00.999"},
   f"endtime is the window end minus 1 ms ({p})")
p = fetch.base_params(0, 1000, "2026-01-01T00:00:00.000")
ok(p.get("updatedafter") == "2026-01-01T00:00:00.000" and p.get("includedeleted") == "true",
   "the sync asks for updates and deletions")
w = fetch.initial_windows(comcat.EARLIEST, fetch.parse_iso("2027-01-01T00:00:00Z"), False)
ok(len(w) == 2027 - comcat.FIRST_YEAR + 1, f"one window per year plus pre-1900 ({len(w)})")

print(f"fetch: {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
