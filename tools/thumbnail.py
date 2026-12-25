#!/usr/bin/env python3
"""Render catalog/<collection>/thumbnail.png with a running chiitiler server.

Adapted from the portolan-thumbnails skill (render_one.sh, buildstyle.py and
frame.py), by way of portolan-mirrors/fews-net-ipc. It frames the
whole world, 74 S to 77.6 N, at 3:2 in Web Mercator, draws the default style over the
local PMTiles on the Esri World Light Gray canvas, and runs the skill's
Gate 1: a probe with no basemap must differ from a blank render and be at
least 15% larger. Only a render that passes replaces the thumbnail;
otherwise the previous image stays and the script exits 1. Gate 2, looking
at the image, stays a person's or an agent's job.

Start chiitiler first (the skill's start_server.sh flags are stale):

    CHIITILER_PORT=13654 CHIITILER_PROCESSES=0 CHIITILER_CACHE_METHOD=none \\
        npx tsx src/main.ts

    python3 tools/thumbnail.py --data-dir ../work/publish

Run tools/make_catalog.py again afterwards so file:size and file:checksum
follow the new image.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from build_data import COLL  # noqa: E402

BASEMAP = ("https://services.arcgisonline.com/ArcGIS/rest/services/Canvas/"
           "World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}")
R = 6378137.0
IDS = [COLL]
# The whole width of the world at 3:2 in Web Mercator: 74 S to 77.6 N, with
# no margin (a margin would push the frame past the antimeridian).
FRAME = (-180.0, -74.0, 180.0, 77.6)


def mx(lon: float) -> float:
    return math.radians(lon) * R


def my(lat: float) -> float:
    lat = max(min(lat, 85.05112878), -85.05112878)
    return R * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


def inv_mx(x: float) -> float:
    return math.degrees(x / R)


def inv_my(y: float) -> float:
    return math.degrees(2 * math.atan(math.exp(y / R)) - math.pi / 2)


def frame(w: float, s: float, e: float, n: float, target=1.5, margin=0.05, max_context=2.5):
    """The skill's frame.py: margin, then grow the short axis toward 3:2."""
    x0, x1, y0, y1 = mx(w), mx(e), my(s), my(n)
    dx, dy = (x1 - x0) * margin, (y1 - y0) * margin
    x0, x1, y0, y1 = x0 - dx, x1 + dx, y0 - dy, y1 + dy
    width, height = x1 - x0, y1 - y0
    if width / height < target:
        pad = (min(height * target, width * max_context) - width) / 2
        x0, x1 = x0 - pad, x1 + pad
    elif width / height > target:
        pad = (min(width / target, height * max_context) - height) / 2
        y0, y1 = y0 - pad, y1 + pad
    # As frame.py does: shift a frame that crosses the world edge back
    # inside, keeping its shape; only one wider than the world is clamped.
    half = math.pi * R
    for lo, hi, axis in ((x0, x1, "x"), (y0, y1, "y")):
        if hi - lo > 2 * half:
            lo, hi = -half, half
        elif hi > half:
            lo, hi = lo - (hi - half), half
        elif lo < -half:
            lo, hi = -half, hi - lo - half
        if axis == "x":
            x0, x1 = lo, hi
        else:
            y0, y1 = lo, hi
    return inv_mx(x0), inv_my(y0), inv_mx(x1), inv_my(y1)


def clip(port: int, style: dict, bbox: tuple, size: int) -> bytes:
    q = ",".join(f"{v:.6f}" for v in bbox)
    req = urllib.request.Request(
        f"http://localhost:{port}/clip.png?bbox={q}&size={size}&quality=100",
        data=json.dumps({"style": style}).encode(), method="POST",
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return r.read()


def render(cid: str, data_dir: Path, port: int, size: int) -> Path | None:
    """Render to a temporary file beside the thumbnail; None if Gate 1 fails."""
    cdir = ROOT / "catalog" / cid
    coll = json.loads((cdir / "collection.json").read_text())
    default = next(x for x in coll["assets"].values()
                   if "style" in x["roles"] and "default" in x["roles"])
    style = json.loads((cdir / default["href"]).read_text())
    href = coll["assets"]["pmtiles"]["href"]
    pmtiles = (data_dir / cid / href.removeprefix("./")).resolve()
    with pmtiles.open("rb") as f:
        head = f.read(127)
    if len(head) < 127 or head[:7] != b"PMTiles":
        raise SystemExit(f"{pmtiles} is not a PMTiles v3 archive")
    src = {"type": "vector", "tiles": [f"pmtiles://{pmtiles}/{{z}}/{{x}}/{{y}}"],
           "minzoom": head[100], "maxzoom": head[101]}
    white = {"id": "background", "type": "background", "paint": {"background-color": "#ffffff"}}
    layers = [dict(layer, source="data") for layer in style["layers"]
              if layer.get("type") != "symbol"]
    render_style = {**style, "sources": {"data": src, "basemap": {
        "type": "raster", "tiles": [BASEMAP], "tileSize": 256}},
        "layers": [white, {"id": "basemap", "type": "raster", "source": "basemap",
                           "paint": {"raster-opacity": 0.55}}] + layers}
    probe = {**style, "sources": {"data": src}, "layers": [white] + layers}
    blank = {"version": 8, "sources": {}, "layers": [white]}
    bbox = frame(*FRAME, margin=0)
    image = clip(port, render_style, bbox, size)
    p, b = clip(port, probe, bbox, 256), clip(port, blank, bbox, 256)
    if hashlib.sha256(p).digest() == hashlib.sha256(b).digest() or len(p) < len(b) * 1.15:
        print(f"{cid}: gate1=FAIL probe={len(p)} blank={len(b)}; the previous thumbnail stays")
        return None
    with tempfile.NamedTemporaryFile(dir=cdir, delete=False, suffix=".tmp") as tmp:
        tmp.write(image)
    print(f"{cid}: gate1=PASS probe={len(p)} blank={len(b)} bytes={len(image)}")
    return Path(tmp.name)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--port", type=int, default=int(os.environ.get("CHIITILER_PORT", 13654)))
    ap.add_argument("--size", type=int, default=900)
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    ids = [i for i in a.only.split(",") if i] or IDS
    try:
        urllib.request.urlopen(f"http://localhost:{a.port}/health", timeout=10).read()
    except OSError as exc:
        print(f"no chiitiler on port {a.port} ({exc})")
        return 1
    # Render every requested collection first and replace the thumbnails only
    # when all of them passed, so a failed batch changes no image.
    staged: dict[str, Path | None] = {}
    try:
        for cid in ids:
            staged[cid] = render(cid, a.data_dir, a.port, a.size)
    finally:
        # A failed or raising render leaves no temporary file in catalog/.
        if len(staged) < len(ids) or not all(staged.values()):
            for path in staged.values():
                if path:
                    path.unlink()
    if not all(staged.values()):
        print("a render failed; no thumbnail was replaced")
        return 1
    for cid, path in staged.items():
        os.replace(path, ROOT / "catalog" / cid / "thumbnail.png")
        print(f"{cid}: thumbnail replaced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
