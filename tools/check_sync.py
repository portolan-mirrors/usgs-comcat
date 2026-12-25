#!/usr/bin/env python3
"""Compare the published metadata with catalog/ in this checkout, over HTTPS.

    python3 tools/check_sync.py                 # fail on any difference
    python3 tools/check_sync.py --allow-behind  # fail only if the bucket is ahead

"Ahead" means the published `updated` of the root catalog or a collection is
newer than the one in git: a sync published and failed to commit. Only those
carry the global sync time; decade catalogs and items take the time their
partitions were last written, which a correction can move back. "Behind" is the
normal state just before a publish. No credentials needed.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from publish import is_publishable, load_config  # noqa: E402


def fetch(url: str) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": "portolan-mirror-check-sync/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--allow-behind", action="store_true")
    args = ap.parse_args()
    config = load_config()
    base = config["public_base"].rstrip("/")
    pub = ROOT / config["publish_dir"]
    differ, ahead = [], []
    for path in sorted(pub.rglob("*")):
        rel = path.relative_to(pub)
        if not path.is_file() or not is_publishable(rel):
            continue
        remote = fetch(f"{base}/{rel.as_posix()}")
        if remote == path.read_bytes():
            continue
        differ.append(rel.as_posix())
        if remote is not None and (rel.name == "collection.json"
                                   or rel.as_posix() == "catalog.json"):
            try:
                r_upd = json.loads(remote).get("updated") or ""
                l_upd = json.loads(path.read_text()).get("updated") or ""
            except ValueError:
                continue
            if r_upd > l_upd:
                ahead.append(f"{rel.as_posix()} (bucket {r_upd}, git {l_upd})")
    for a in ahead:
        print(f"AHEAD  {a}")
    for d in differ:
        print(f"differs  {d}")
    if ahead:
        print("The bucket holds a newer sync than git. Commit the sync run's metadata first.")
        return 1
    if differ and not args.allow_behind:
        print(f"{len(differ)} published file(s) differ from git")
        return 1
    print("bucket and git agree" if not differ else f"{len(differ)} file(s) to publish")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
