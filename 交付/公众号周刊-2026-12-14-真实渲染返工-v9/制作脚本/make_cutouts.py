#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Turn macOS Vision foreground masks into transparent cutouts for the 03 cover.

The RGB pixels stay exactly the licensed source pixels; only a straight alpha
channel is added. No product geometry is generated or repainted.
"""
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
PAIRS = [
    ("Optimus-showroom_960x1707.jpg", "Optimus-all.png", "Optimus-抠像-RGBA.png"),
    ("Cybercab_1280x852.jpg", "Cybercab-all.png", "Cybercab-抠像-RGBA.png"),
]
for src_name, mask_name, out_name in PAIRS:
    im = Image.open(ROOT / "原始素材" / src_name).convert("RGB")
    mask = Image.open(ROOT / "制作素材" / "蒙版" / mask_name).convert("L")
    assert im.size == mask.size, (im.size, mask.size)
    rgba = im.convert("RGBA")
    rgba.putalpha(mask)
    out = ROOT / "制作素材" / "抠像" / out_name
    rgba.save(out, "PNG", optimize=True)
    print(out, out.stat().st_size)
