#!/usr/bin/env python3
"""Draw the catalog icon as a 64 px PNG: concentric circles in the magnitude colours.

Drawn for this mirror; it is not a USGS or ANSS logo. stac-js rejects SVG
icons, hence PNG.

    python3 tools/icon.py
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_catalog import MAG_CLASSES  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "catalog" / "_assets" / "icon.png"
S = 256  # drawn at 4x, saved at 64 px
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=48, fill=255)
img.paste(Image.new("RGBA", (S, S), "#2b2f36"), (0, 0), mask)
d = ImageDraw.Draw(img)
c = S / 2
for i, (_, colour, _) in enumerate(MAG_CLASSES):
    r = 104 - i * 22
    d.ellipse([c - r, c - r, c + r, c + r], fill=colour, outline="#2b2f36", width=4)
out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
out.paste(img, (0, 0), mask)
OUT.parent.mkdir(parents=True, exist_ok=True)
out.resize((64, 64), Image.LANCZOS).save(OUT)
print(OUT)
