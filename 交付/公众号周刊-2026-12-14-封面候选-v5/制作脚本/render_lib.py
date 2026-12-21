#!/usr/bin/env python3
"""Small local editorial-art toolkit for the v5 rework. No network, no AI image services."""
from __future__ import annotations
import math
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

V5 = Path(__file__).resolve().parents[1]
WORKSPACE = V5.parents[1]
FONT_DIR = WORKSPACE / "work/W128_MetaMuse质检返工/字体"
F_BOLD = FONT_DIR / "NotoSansCJKsc-Bold.otf"
F_REG = FONT_DIR / "NotoSansCJKsc-Regular.otf"
F_MONO = FONT_DIR / "NotoSansMonoCJKsc-Regular.otf"

PAPER = (241, 235, 222)
PAPER_LIGHT = (247, 243, 233)
INK = (24, 27, 25)
RED = (236, 75, 50)
RED_DARK = (178, 50, 37)
TEAL = (18, 75, 71)
TEAL_DARK = (10, 47, 46)
CYAN = (79, 171, 174)
GOLD = (213, 163, 68)
GOLD_LIGHT = (235, 193, 105)
BLUE = (41, 92, 119)
MUTED = (113, 106, 93)
GREY = (190, 181, 166)


def _rgba(c, a=255):
    if len(c) == 4:
        return c
    return (*c, a)


class Art:
    def __init__(self, w, h, bg=PAPER, scale=2):
        self.w, self.h, self.s = w, h, scale
        self.im = Image.new("RGB", (w * scale, h * scale), bg)
        self.d = ImageDraw.Draw(self.im, "RGBA")

    def _sc(self, box):
        return tuple(int(round(v * self.s)) for v in box)

    def rr(self, box, radius, fill=None, outline=None, width=1):
        self.d.rounded_rectangle(self._sc(box), radius=int(radius * self.s),
                                 fill=_rgba(fill) if fill else None,
                                 outline=_rgba(outline) if outline else None,
                                 width=max(1, int(width * self.s)))

    def rect(self, box, fill):
        self.d.rectangle(self._sc(box), fill=_rgba(fill))

    def ellipse(self, box, fill=None, outline=None, width=1):
        self.d.ellipse(self._sc(box), fill=_rgba(fill) if fill else None,
                       outline=_rgba(outline) if outline else None,
                       width=max(1, int(width * self.s)))

    def line(self, points, fill, width=2, joint="curve"):
        pts = [(int(x * self.s), int(y * self.s)) for x, y in points]
        self.d.line(pts, fill=_rgba(fill), width=max(1, int(width * self.s)), joint=joint)

    def arc(self, box, start, end, fill, width=2):
        self.d.arc(self._sc(box), start, end, fill=_rgba(fill), width=max(1, int(width * self.s)))

    def polygon(self, points, fill, outline=None):
        self.d.polygon([(int(x * self.s), int(y * self.s)) for x, y in points],
                       fill=_rgba(fill) if fill else None,
                       outline=_rgba(outline) if outline else None)

    def text(self, xy, text, size, fill=INK, font="bold", anchor="la", stroke=0):
        fp = {"bold": F_BOLD, "reg": F_REG, "mono": F_MONO}[font]
        ft = ImageFont.truetype(str(fp), int(round(size * self.s)))
        self.d.text((int(xy[0] * self.s), int(xy[1] * self.s)), text, font=ft,
                    fill=_rgba(fill), anchor=anchor,
                    stroke_width=int(stroke * self.s), stroke_fill=_rgba(fill))
        return ft

    def text_width(self, text, size, font="bold"):
        fp = {"bold": F_BOLD, "reg": F_REG, "mono": F_MONO}[font]
        ft = ImageFont.truetype(str(fp), int(round(size * self.s)))
        b = self.d.textbbox((0, 0), text, font=ft)
        return (b[2] - b[0]) / self.s

    def vtext(self, x, y, text, size, fill=INK, font="bold", leading=1.12):
        fp = {"bold": F_BOLD, "reg": F_REG, "mono": F_MONO}[font]
        ft = ImageFont.truetype(str(fp), int(round(size * self.s)))
        yy = y
        for ch in text:
            self.d.text((int(x * self.s), int(yy * self.s)), ch, font=ft, fill=_rgba(fill), anchor="ma")
            yy += size * leading

    def replace_im(self, im):
        self.im = im
        self.d = ImageDraw.Draw(self.im, "RGBA")

    def shadow(self, box, radius, blur=7, dx=4, dy=6, alpha=85):
        layer = Image.new("RGBA", self.im.size, (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        b = self._sc([box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy])
        ld.rounded_rectangle(b, radius=int(radius * self.s), fill=(0, 0, 0, alpha))
        layer = layer.filter(ImageFilter.GaussianBlur(blur * self.s))
        self.replace_im(Image.alpha_composite(self.im.convert("RGBA"), layer).convert("RGB"))

    def gradient_rr(self, box, radius, c1, c2, horizontal=False, alpha=255, outline=None, owidth=1):
        x1, y1, x2, y2 = [int(round(v * self.s)) for v in box]
        w, h = x2 - x1, y2 - y1
        a = np.asarray(c1[:3], dtype=np.float32)
        b = np.asarray(c2[:3], dtype=np.float32)
        if horizontal:
            t = np.linspace(0, 1, w, dtype=np.float32)[None, :, None]
        else:
            t = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
        arr = np.clip(a + (b - a) * t, 0, 255).astype(np.uint8)
        arr = np.broadcast_to(arr, (h, w, 3)).copy()
        layer = Image.fromarray(arr, "RGB")
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=int(radius * self.s), fill=alpha)
        self.im.paste(layer, (x1, y1), mask)
        if outline:
            self.rr(box, radius, outline=outline, width=owidth)

    def bounce(self, asset, xy, angle=0, shadow=True):
        # asset: RGB(A) at high resolution already; xy logical top-left. angle degrees counterclockwise.
        if angle:
            r = asset.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
        else:
            r = asset
        x, y = int(xy[0] * self.s), int(xy[1] * self.s)
        if shadow:
            m = Image.new("L", self.im.size, 0)
            if r.mode == "RGBA":
                m.paste(r.getchannel("A"), (x + int(4 * self.s), y + int(6 * self.s)))
            else:
                m.paste(255, (x + int(4 * self.s), y + int(6 * self.s), x + int(4 * self.s) + r.width, y + int(6 * self.s) + r.height))
            m = m.filter(ImageFilter.GaussianBlur(5 * self.s)).point(lambda v: int(v * 0.24))
            sh = Image.new("RGBA", self.im.size, (0, 0, 0, 0))
            sh.putalpha(m)
            self.replace_im(Image.alpha_composite(self.im.convert("RGBA"), sh).convert("RGB"))
        self.im.paste(r, (x, y), r if r.mode == "RGBA" else None)
        self.d = ImageDraw.Draw(self.im, "RGBA")

    def finish(self, save, paper_noise=2.2, grain=1.2, seed=11):
        img = self.im.resize((self.w, self.h), Image.Resampling.LANCZOS).convert("RGB")
        arr = np.asarray(img).astype(np.float32)
        rng = np.random.default_rng(seed)
        # very low-frequency pigment mottling, then fine print grain
        cw, ch = max(2, self.w // 20), max(2, self.h // 20)
        coarse = rng.normal(0, 1, (ch, cw)).astype(np.float32)
        cim = Image.fromarray(np.clip(coarse * 34 + 128, 0, 255).astype(np.uint8), "L").resize((self.w, self.h), Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(4))
        coarse_up = (np.asarray(cim).astype(np.float32) - 128) / 34
        arr += coarse_up[..., None] * paper_noise
        arr += rng.normal(0, grain, (self.h, self.w, 1)).astype(np.float32)
        arr = np.clip(arr, 0, 255).astype(np.uint8)
        out = Image.fromarray(arr, "RGB")
        save = Path(save)
        save.parent.mkdir(parents=True, exist_ok=True)
        if save.exists():
            raise FileExistsError(save)
        out.save(save, "PNG", optimize=False)
        return out


def paste_asset(art: Art, box, radius, c1, c2, horizontal=False, angle=0, border=None, shadow=True):
    """Create a rounded gradient card at high res, optionally rotate + paste."""
    x1, y1, x2, y2 = [int(round(v * art.s)) for v in box]
    w, h = x2 - x1, y2 - y1
    a = np.asarray(c1[:3], dtype=np.float32)
    b = np.asarray(c2[:3], dtype=np.float32)
    if horizontal:
        t = np.linspace(0, 1, w, dtype=np.float32)[None, :, None]
    else:
        t = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
    arr = np.clip(a + (b - a) * t, 0, 255).astype(np.uint8)
    arr = np.broadcast_to(arr, (h, w, 3)).copy()
    card = Image.fromarray(arr, "RGB").convert("RGBA")
    mask = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle((0, 0, w - 1, h - 1), radius=int(radius * art.s), fill=255)
    card.putalpha(mask)
    if border:
        bd = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(bd).rounded_rectangle((int(1 * art.s), int(1 * art.s), w - 1 - int(1 * art.s), h - 1 - int(1 * art.s)), radius=int(radius * art.s), outline=_rgba(border), width=int(1.2 * art.s))
        card = Image.alpha_composite(card, bd)
    if angle:
        card = card.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
    art.bounce(card, (box[0], box[1]), angle=0, shadow=shadow)
    return card


def halftone(art: Art, region, spacing=10, max_r=2.2, color=CYAN, alpha=95, cx=None, cy=None, radius=None, invert=False):
    """Draw a soft radial halftone field; circles are decorative only (not data)."""
    x0, y0, x1, y1 = region
    if cx is None: cx = (x0 + x1) / 2
    if cy is None: cy = (y0 + y1) / 2
    if radius is None: radius = min(x1 - x0, y1 - y0) / 2
    layer = Image.new("RGBA", art.im.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    y = y0
    while y <= y1:
        x = x0
        while x <= x1:
            d = math.hypot((x - cx) / radius, (y - cy) / radius)
            f = max(0.0, 1 - d)
            if invert: f = min(1.0, d)
            r = max_r * (f ** 0.65)
            if r > 0.28:
                ld.ellipse(((x - r) * art.s, (y - r) * art.s, (x + r) * art.s, (y + r) * art.s), fill=_rgba(color, alpha))
            x += spacing
        y += spacing
    art.replace_im(Image.alpha_composite(art.im.convert("RGBA"), layer).convert("RGB"))


def ui_frame(art: Art, x, y, w, h, variant=0, angle=0, accent=RED, outline=TEAL, bg=PAPER_LIGHT):
    """Small abstract interface card; no readable fake data. variant changes button/menu state."""
    s = art.s
    cw, ch = int(w * s), int(h * s)
    card = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(card)
    d.rounded_rectangle((0, 0, cw - 1, ch - 1), radius=int(12 * s), fill=_rgba(bg, 255))
    # top chrome
    d.rounded_rectangle((int(10 * s), int(11 * s), int(10 * s) + int(10 * s), int(11 * s) + int(10 * s)), radius=int(5 * s), fill=_rgba(TEAL, 255))
    d.rounded_rectangle((int(26 * s), int(13 * s), int(cw - int(12 * s)), int(18 * s)), radius=int(2 * s), fill=_rgba((207, 221, 211), 255))
    # abstract content blocks
    d.rounded_rectangle((int(11 * s), int(36 * s), int(cw * 0.58), int(45 * s)), radius=int(3 * s), fill=_rgba((44, 69, 62), 230))
    d.rounded_rectangle((int(11 * s), int(52 * s), int(cw * 0.76), int(60 * s)), radius=int(3 * s), fill=_rgba((151, 177, 162), 240))
    d.rounded_rectangle((int(11 * s), int(67 * s), int(cw * 0.66), int(75 * s)), radius=int(3 * s), fill=_rgba((193, 207, 193), 240))
    # state change: button / cursor / menu
    bw, bh = int(35 * s), int(18 * s)
    by = int(ch - 30 * s)
    if variant == 0:
        bx = int(13 * s)
        d.rounded_rectangle((bx, by, bx + bw, by + bh), radius=int(5 * s), fill=_rgba(accent, 255))
        d.ellipse((bx + int(17 * s), by + int(4 * s), bx + int(23 * s), by + int(10 * s)), fill=_rgba(PAPER_LIGHT, 255))
    elif variant == 1:
        bx = int(cw * 0.38)
        d.rounded_rectangle((bx, by, bx + bw, by + bh), radius=int(5 * s), fill=_rgba((100, 168, 166), 255))
        # click cursor
        d.ellipse((bx + int(8 * s), by + int(2 * s), bx + int(21 * s), by + int(15 * s)), outline=_rgba(INK, 230), width=int(2 * s))
        d.line(((bx + int(19 * s), by + int(13 * s)), (bx + int(29 * s), by + int(24 * s))), fill=_rgba(INK, 230), width=int(2.4 * s))
    else:
        bx = int(cw - bw - int(13 * s))
        d.rounded_rectangle((bx, by, bx + bw, by + bh), radius=int(5 * s), fill=_rgba(GOLD, 255))
        d.rectangle((bx + int(8 * s), by + int(5 * s), bx + int(27 * s), by + int(7 * s)), fill=_rgba(PAPER_LIGHT, 255))
        d.rectangle((bx + int(8 * s), by + int(10 * s), bx + int(21 * s), by + int(12 * s)), fill=_rgba(PAPER_LIGHT, 255))
    # warm header corner wedge
    d.rounded_rectangle((int(11 * s), int(11 * s), int(11 * s) + int(44 * s), int(11 * s) + int(5 * s)), radius=int(2 * s), fill=_rgba(GOLD, 245))
    if angle:
        card = card.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
    art.bounce(card, (x, y), angle=0, shadow=True)


def dashed_line(art: Art, p0, p1, fill, width=2, dash=8, gap=6):
    x0, y0 = p0
    x1, y1 = p1
    length = math.hypot(x1 - x0, y1 - y0)
    n = int(length // (dash + gap)) + 1
    for i in range(n):
        a = i * (dash + gap) / length
        b = min(1.0, (i * (dash + gap) + dash) / length)
        art.line(((x0 + (x1 - x0) * a, y0 + (y1 - y0) * a), (x0 + (x1 - x0) * b, y0 + (y1 - y0) * b)), fill, width)


def smooth_path(points, samples=30):
    """Catmull-Rom spline through points -> polyline."""
    pts = [points[0]] + list(points) + [points[-1]]
    out = []
    for i in range(1, len(pts) - 2):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[i + 1], pts[i + 2]
        for j in range(samples):
            t = j / samples
            t2, t3 = t * t, t * t * t
            x = 0.5 * ((2 * p1[0]) + (-p0[0] + p2[0]) * t + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2 + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3)
            y = 0.5 * ((2 * p1[1]) + (-p0[1] + p2[1]) * t + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2 + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3)
            out.append((x, y))
    out.append(points[-1])
    return out


def label(art: Art, x, y, no, text, color=INK, opacity=205, size=13, with_line=True):
    art.text((x, y), no, size, _rgba(color, opacity), "mono", "la")
    art.text((x + 38, y), text, size, _rgba(color, opacity), "mono", "la")
    if with_line:
        art.line(((x, y + size + 7), (x + 62, y + size + 7)), _rgba(color, 175), 1.2)


def register_marks(art: Art, color=INK, alpha=75):
    for x, y in [(26, 26), (art.w - 26, 26), (26, art.h - 26), (art.w - 26, art.h - 26)]:
        art.line(((x - 6, y), (x + 6, y)), _rgba(color, alpha), 1)
        art.line(((x, y - 6), (x, y + 6)), _rgba(color, alpha), 1)
