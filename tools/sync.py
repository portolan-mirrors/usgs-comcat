#!/usr/bin/env python3
"""Keep the mirror in step with ComCat: re-pull recent changes, rebuild what moved.

    python3 tools/sync.py --work DIR [--dry-run] [--force] [--window-days 90]
        [--base-dir DIR] [--memory 9GB]

1. Probe. One `count` request: events updated after the newest `updated`
   the mirror holds (`high_water` in tools/upstream.json), deleted ones
   included. Zero, and no --force: print "nothing changed" and stop.
2. Re-pull. tools/fetch.py fetches every event updated in the trailing
   window (default 90 days, or from the high-water mark when that is older),
   with `updatedafter` and `includedeleted=true`, in counted time windows.
   Re-pulling a window longer than the gap since the last run means a run
   that failed, or a revision that reached the API late, is caught by the
   next one. Applying the same changes twice gives the same rows.
3. Apply. tools/build_data.py finds the partitions that hold a changed,
   deleted or merged id (it reads only the `id` column of the published
   partitions) or receive a new event, downloads those partitions, checks
   each against its recorded `file:checksum`, and rewrites only the ones
   whose rows changed. A partition whose published size (checked by HEAD
   for every partition) does not match the record, as after a run that
   failed between its upload and its commit, is rewritten and staged: from
   the local base copy if that matches the record, otherwise from a fresh
   download, otherwise fetched again in full from the API. So the next run
   recovers on its own. A partition rewritten with the same size is caught
   only when a later change touches it. The map tiles are rebuilt when any partition was.
4. Regenerate. tools/make_catalog.py writes the items, the collection and
   items.parquet. The files to upload are staged in `<work>/stage-data`.
   tools/upstream.json records the new high-water mark and the run.

--base-dir holds the published partitions already on disk (a maintainer's
copy); without it, they are downloaded to `<work>/base` as needed.
Prints `changed=true|false` and, in GitHub Actions, writes it to
$GITHUB_OUTPUT.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_data  # noqa: E402
import comcat  # noqa: E402
import fetch  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
UPSTREAM = ROOT / "tools" / "upstream.json"
PUBLIC = comcat.PUBLIC
UTC = dt.timezone.utc


def output(key: str, value: str) -> None:
    print(f"{key}={value}")
    gh = os.environ.get("GITHUB_OUTPUT")
    if gh:
        with open(gh, "a") as f:
            f.write(f"{key}={value}\n")


def now_iso() -> str:
    return dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def download(partition: str, dest: Path) -> None:
    url = f"{PUBLIC}/{build_data.COLL}/{build_data.part_rel(partition)}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": comcat.USER_AGENT})
    with urllib.request.urlopen(req, timeout=300) as r, tmp.open("wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    tmp.replace(dest)
    print(f"downloaded {partition} ({dest.stat().st_size / 1e6:.1f} MB)", flush=True)


def record_run(state: dict, run: dict, partitions: list[str], written: list[str]) -> None:
    """Update the sync state for one run. Every partition not yet in the map
    is pinned to the time it was last written (the previous sync, or the full
    build), so an item's `updated` moves only when its own file is rewritten."""
    parts = state.setdefault("partitions", {})
    for p in partitions:
        parts.setdefault(p, {"synced": state["synced"]})
    state["synced"] = run["at"]
    state["last_run"] = run
    for p in written:
        parts[p] = {"synced": run["at"]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--base-dir", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--window-days", type=int, default=None)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--memory", default="9GB")
    a = ap.parse_args(argv)

    state = json.loads(UPSTREAM.read_text())
    window_days = a.window_days or state["window_days"]
    high_water = fetch.parse_iso(state["high_water"])
    now = dt.datetime.now(UTC)
    end = dt.datetime(now.year + 1, 1, 1, tzinfo=UTC)
    probe = fetch.count(fetch.to_ms(comcat.EARLIEST), fetch.to_ms(end),
                        fetch.iso(fetch.to_ms(high_water)))
    print(f"probe: {probe} events updated after {state['high_water']}")
    if probe == 0 and not a.force:
        print("nothing changed")
        output("changed", "false")
        return 0
    since = min(now - dt.timedelta(days=window_days), high_water - dt.timedelta(hours=1))
    since_iso = fetch.iso(fetch.to_ms(since))
    if a.dry_run:
        print(f"dry run: would re-pull events updated after {since_iso} "
              f"({probe} new since the last sync) and rebuild the partitions they touch")
        output("changed", "false")
        return 0

    raw = a.work / "inc" / now.strftime("%Y%m%dT%H%M%S")
    metas = fetch.fetch(raw, comcat.EARLIEST, end, since_iso, a.workers)
    print(f"re-pulled {sum(m['geojson_rows'] for m in metas)} events in {len(metas)} windows")
    base = a.base_dir or (a.work / "base")
    def refetch(partition: str) -> Path:
        start, stop = comcat.partition_bounds(partition)
        out = a.work / "refetch" / now.strftime("%Y%m%dT%H%M%S") / partition
        fetch.fetch(out, start, stop, None, a.workers)
        return out

    rep, written = build_data.build(a.work, raw, base, PUBLIC, a.memory, tiles=True,
                                    fetch_base=download, refetch=refetch)
    stats = rep["last_build"]
    newest = build_data.connect("1GB").execute(
        f"SELECT max(updated) FROM read_parquet('{raw}/*.parquet')").fetchone()[0]
    run = {"at": now_iso(), "updated_after": since_iso, "rewritten": written,
           **{k: stats[k] for k in ("fetched", "upserts", "removals", "listed_in_another")}}
    if newest is not None:
        state["high_water"] = max(state["high_water"], build_data.iso(newest))
    record_run(state, run, list(rep["partitions"]), written)
    UPSTREAM.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n")

    if not written:
        print("no partition changed")
        output("changed", "state")
        return 0
    pub = a.work / "publish"
    subprocess.run([sys.executable, str(ROOT / "tools" / "make_catalog.py"),
                    "--data-dir", str(pub)], check=True)
    stage = a.work / "stage-data"
    if stage.exists():
        shutil.rmtree(stage)
    files = [build_data.part_rel(p) for p in written] + ["events.pmtiles", "items.parquet"]
    for rel in files:
        dest = stage / build_data.COLL / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(pub / build_data.COLL / rel, dest)
    print(f"staged {len(files)} files in {stage}")
    output("changed", "true")
    return 0


if __name__ == "__main__":
    sys.exit(main())
