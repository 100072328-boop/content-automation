#!/usr/bin/env python3
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import shutil
from render_lib import F_REG, F_BOLD

V5 = Path(__file__).resolve().parents[1]
C = V5 / "候选比较" / "终审候选"
CHOICES = [
    ("01", "先过闸门再谈分", "01-A-闸门前置.png"),
    ("02", "说话时仍在看", "02-A-双流并行.png"),
    ("03", "过了演示还有四道门", "03-A-四重门槛.png"),
]
# 1) publish final wides and exact centre squares
for no, theme, fn in CHOICES:
    src = C / fn
    wide = Image.open(src).convert("RGB")
    assert wide.size == (900, 383)
    wp = V5 / f"{no}-{theme}-封面.png"
    sp = V5 / f"{no}-{theme}-中央方裁.png"
    if wp.exists() or sp.exists():
        raise FileExistsError((wp, sp))
    # lossless copy of already-compressed final 900-wide master
    with src.open("rb") as f, wp.open("xb") as f2:
        f2.write(f.read())
    wide.crop((258, 0, 641, 383)).save(sp, "PNG", optimize=False)
    assert wide.crop((258, 0, 641, 383)).tobytes() == Image.open(sp).convert("RGB").tobytes()

# 2) 360px-wide phone proof sheet
W, H = 800, 1336
bg, ink, sub = (260, 252, 238), (225, 222, 211), (150, 156, 150)
sheet = Image.new("RGB", (W, H), bg)
d = ImageDraw.Draw(sheet)
f_title = ImageFont.truetype(str(F_BOLD), 20)
f_label = ImageFont.truetype(str(F_REG), 18)
f_hint = ImageFont.truetype(str(F_REG), 14)
d.text((38, 18), "v5 手机宽度合览", font=f_title, fill=ink)
d.text((215, 23), "宽图 360×153 · 中央方裁 360×360", font=f_hint, fill=sub)
for i, (no, theme, _) in enumerate(CHOICES):
    y = 72 + i * 420
    d.text((38, y), f"{no}  {theme}", font=f_label, fill=ink)
    d.text((440, y), "中央方裁（383→360）", font=f_label, fill=ink)
    y += 30
    wide = Image.open(V5 / f"{no}-{theme}-封面.png").convert("RGB").resize((360, 153), Image.Resampling.LANCZOS)
    sq = Image.open(V5 / f"{no}-{theme}-中央方裁.png").convert("RGB").resize((360, 360), Image.Resampling.LANCZOS)
    sheet.paste(wide, (38, y))
    sheet.paste(sq, (440, y))
p = V5 / "手机宽度合览.png"
if p.exists():
    raise FileExistsError(p)
sheet.save(p, "PNG", optimize=False)
print("assembled", [f"{a}-{b}" for a, b, _ in CHOICES])
