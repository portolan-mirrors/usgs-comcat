#!/usr/bin/env python3
"""Layout, item-mirror and style gates.

1. The root links exactly the one collection.
2. A collection with item links MUST publish an `items.parquet`
   stac-geoparquet mirror with role `collection-mirror` (PORTO-FMT-040,
   PORTO-FMT-041). A single-file collection (one GeoParquet, no items)
   would expose its file as a collection-level `data` asset instead and be
   exempt (PORTO-CORE-017, rashid PTL-COL-001); this catalog has none, but
   the rule is checked for any collection the root links.
3. There is one item per partition in tools/build_report.json, in its
   decade subcatalog (which has README and AGENTS links), each with a `data`
   asset carrying file:size, file:checksum and table:row_count, and the item
   counts add up to the collection's table:row_count. No item file is
   unlinked.
4. The collection has one PMTiles link with layers, exactly one default
   style and a thumbnail; every style reads the PMTiles layer, and every
   property a style reads is a tile column.
5. With LAYOUT_DATA_DIR set to a local build, items.parquet has one row per
   item and the stac-geoparquet columns stac_version, assets, bbox and
   geometry, and every local data file matches its recorded checksum. With
   LAYOUT_PARTIAL=1 (a sync's stage directory) only the files present are
   checked.

    python3 tests/test_layout.py
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CAT = ROOT / "catalog"
sys.path.insert(0, str(ROOT / "tools"))
import comcat  # noqa: E402
from build_data import COLL, TILE_LAYER  # noqa: E402

failures = []


def fail(msg: str) -> None:
    failures.append(msg)
    print(f"FAIL  {msg}")


def multihash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return "1220" + h.hexdigest()


def gets(expr) -> set[str]:
    """Every property a style expression reads with ["get", ...]."""
    out = set()
    if isinstance(expr, list):
        if len(expr) == 2 and expr[0] == "get" and isinstance(expr[1], str):
            out.add(expr[1])
        for e in expr:
            out |= gets(e)
    elif isinstance(expr, dict):
        for e in expr.values():
            out |= gets(e)
    return out


report = json.loads((ROOT / "tools" / "build_report.json").read_text())[COLL]
root = json.loads((CAT / "catalog.json").read_text())
children = sorted(link["href"] for link in root["links"] if link["rel"] == "child")
expected = [f"./{COLL}/collection.json"]
if children != expected:
    fail(f"root child links {children} are not {expected}")

data_dir = os.environ.get("LAYOUT_DATA_DIR")
local = Path(data_dir).resolve() if data_dir else None
partial = os.environ.get("LAYOUT_PARTIAL") == "1"


def check_local(cid: str, rel: str, asset: dict) -> None:
    if local is None:
        return
    path = local / cid / rel.removeprefix("./")
    if not path.exists():
        if not partial:
            fail(f"{cid}: {rel} is not in {local}")
    elif multihash(path) != asset.get("file:checksum"):
        fail(f"{cid}: {rel} does not match its file:checksum")


linked: list[Path] = []
for href in children:
    cpath = (CAT / href).resolve()
    cid = cpath.parent.name
    if not cpath.exists():
        fail(f"{cid}: no collection.json")
        continue
    coll = json.loads(cpath.read_text())
    assets = coll["assets"]
    # Items sit in one subcatalog per decade (PORTO-CORE-078: a long flat
    # list of items is grouped); collect them through the child catalogs.
    items = [(cpath.parent, link) for link in coll["links"] if link["rel"] == "item"]
    for child in [link for link in coll["links"] if link["rel"] == "child"]:
        sub = (cpath.parent / child["href"]).resolve()
        if not sub.exists():
            fail(f"{cid}: child link {child['href']} has no file")
            continue
        subcat = json.loads(sub.read_text())
        for k in ("describedby", "agents"):
            if not any(lk["rel"] == k for lk in subcat["links"]):
                fail(f"{sub}: no {k} link")
        items += [(sub.parent, link) for link in subcat["links"] if link["rel"] == "item"]
    data = [k for k, a in assets.items() if "data" in a.get("roles", [])]
    if items:
        mirror = [a for a in assets.values() if "collection-mirror" in a.get("roles", [])]
        if len(mirror) != 1 or mirror[0].get("href") != "./items.parquet":
            fail(f"{cid}: has {len(items)} items but no items.parquet collection-mirror asset")
        elif mirror[0].get("type") != "application/vnd.apache.parquet":
            fail(f"{cid}: items.parquet has type {mirror[0].get('type')}")
        else:
            check_local(cid, "items.parquet", mirror[0])
        if data:
            fail(f"{cid}: has items and also collection-level data assets {data}")
        for where, link in items:
            ipath = (where / link["href"]).resolve()
            if not ipath.exists():
                fail(f"{cid}: item link {link['href']} has no file")
                continue
            linked.append(ipath)
            item = json.loads(ipath.read_text())
            if item.get("collection") != cid or item["id"] != ipath.stem:
                fail(f"{ipath}: id or collection is wrong")
            a = item["assets"].get("data", {})
            for k in ("file:size", "file:checksum", "table:row_count"):
                if k not in a:
                    fail(f"{ipath}: data asset lacks {k}")
            rel = ipath.parent.relative_to(cpath.parent).as_posix()
            check_local(cid, f"{rel}/{a.get('href', '').removeprefix('./')}", a)
    elif len(data) != 1:
        fail(f"{cid}: a single-file collection needs exactly one collection-level data asset, "
             f"has {data}")

    pm = [link for link in coll["links"] if link["rel"] == "pmtiles"]
    if len(pm) != 1 or not pm[0].get("pmtiles:layers"):
        fail(f"{cid}: needs one rel:pmtiles link with pmtiles:layers")
    check_local(cid, assets["pmtiles"]["href"], assets["pmtiles"])
    styles = {k: a for k, a in assets.items() if "style" in a.get("roles", [])}
    defaults = [k for k, a in styles.items() if "default" in a["roles"]]
    if len(defaults) != 1:
        fail(f"{cid}: {len(defaults)} default styles")
    if "thumbnail" not in assets or not (cpath.parent / "thumbnail.png").exists():
        fail(f"{cid}: no thumbnail")
    tile_cols = set(report["tiles"]["tile_columns"])
    for k, a in styles.items():
        style = json.loads((cpath.parent / a["href"]).read_text())
        for layer in style["layers"]:
            if layer.get("source-layer") != TILE_LAYER:
                fail(f"{cid}: style {k} layer {layer['id']} does not read {TILE_LAYER}")
            unknown = sorted(gets(layer) - tile_cols)
            if unknown:
                fail(f"{cid}: style {k} reads {unknown}, which the tiles do not carry")

# 3. One item per partition, each in its own decade subcatalog.
coll = json.loads((CAT / COLL / "collection.json").read_text())
ids = sorted(p.stem for p in linked)
for p in linked:
    want = (CAT / COLL / comcat.decade_of(p.stem) / p.stem / f"{p.stem}.json").resolve()
    if p != want:
        fail(f"item {p.stem} is not in its subcatalog {comcat.decade_of(p.stem)}")
on_disk = {p.resolve() for p in (CAT / COLL).glob("*/*/*.json")}
for p in sorted(on_disk - set(linked)):
    fail(f"{p} is on disk but no subcatalog links it")
parts = sorted(report["partitions"])
if ids != parts:
    fail(f"items {ids} are not the partitions {parts}")
total = sum(p["rows"] for p in report["partitions"].values())
if total != coll["table:row_count"]:
    fail(f"partitions hold {total} rows, collection table:row_count {coll['table:row_count']}")

# 5. The item mirror itself.
mirror_path = local / COLL / "items.parquet" if local else None
if mirror_path is not None and mirror_path.exists():
    import pyarrow.parquet as pq

    t = pq.read_table(mirror_path)
    for col in ("stac_version", "assets", "bbox", "geometry", "id"):
        if col not in t.column_names:
            fail(f"items.parquet lacks the {col} column")
    if sorted(t.column("id").to_pylist()) != ids:
        fail("items.parquet rows are not the items")
elif local is not None and not partial:
    fail(f"no items.parquet in {local}")

print(f"layout: {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
