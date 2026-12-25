#!/usr/bin/env python3
"""tools/sync.py probe and dry run, with the API replaced by a fake.

Checks: the probe asks for events updated after the recorded high-water
mark; when none changed the run prints changed=false, fetches nothing and
leaves tools/upstream.json alone; a dry run with changes reports the
re-pull window (90 days back, or from the high-water mark when that is
older) and fetches nothing.

    python3 tests/test_sync.py
"""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import fetch  # noqa: E402
import sync  # noqa: E402

failures = []


def ok(cond: bool, msg: str) -> None:
    print(("ok    " if cond else "FAIL  ") + msg)
    if not cond:
        failures.append(msg)


asked = []
answer = {"n": 0}


def fake_count(start, end, updated_after):
    asked.append(updated_after)
    return answer["n"]


def no_fetch(*a, **k):
    raise AssertionError("fetched")


fetch.count = fake_count
fetch.fetch = no_fetch

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    state = {"synced": "2026-12-01T00:00:00Z", "high_water": "2026-12-01T00:00:00.000Z",
             "window_days": 90, "partitions": {}}
    sync.UPSTREAM = tmp / "upstream.json"
    sync.UPSTREAM.write_text(json.dumps(state))
    before = sync.UPSTREAM.read_text()

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = sync.main(["--work", str(tmp / "work")])
    ok(rc == 0 and "changed=false" in out.getvalue(), "no change: changed=false")
    ok(asked[-1] == "2026-12-01T00:00:00.000", f"the probe asks from the high-water mark ({asked})")
    ok(sync.UPSTREAM.read_text() == before, "no change: upstream.json untouched")

    answer["n"] = 5
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = sync.main(["--work", str(tmp / "work"), "--dry-run"])
    want = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=90)).strftime("%Y-%m-%d")
    ok(rc == 0 and "dry run: would re-pull" in out.getvalue() and want in out.getvalue(),
       f"dry run reports the 90-day window ({out.getvalue().strip()})")

    state["high_water"] = "2026-01-01T00:00:00.000Z"
    sync.UPSTREAM.write_text(json.dumps(state))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        sync.main(["--work", str(tmp / "work"), "--dry-run"])
    ok("2025-12-31T23:00:00.000" in out.getvalue(),
       "an old high-water mark widens the window to it (less one hour)")

# Only rewritten partitions get the run's time; the others keep the time
# they were last written.
st = {"synced": "T0", "partitions": {"2022": {"synced": "T1"}}}
sync.record_run(st, {"at": "T2"}, ["1900", "2022", "2026"], ["2026"])
ok(st["partitions"] == {"1900": {"synced": "T0"}, "2022": {"synced": "T1"}, "2026": {"synced": "T2"}}
   and st["synced"] == "T2", f"per-partition sync times ({st['partitions']})")
sync.record_run(st, {"at": "T3"}, ["1900", "2022", "2026"], [])
ok(st["partitions"]["1900"] == {"synced": "T0"} and st["synced"] == "T3",
   "a run that rewrites nothing moves no partition time")

print(f"sync: {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
