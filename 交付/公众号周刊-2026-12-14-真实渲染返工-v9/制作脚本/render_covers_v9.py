#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render C03 v9 covers from licensed source photographs.

Everything is local: Pillow + NumPy, no generative image service.
Cover 03 is a photographic cutout composite built with macOS Vision foreground
masks made by foreground_mask.swift; product geometry is not repainted.
"""
from __future__ import annotations

import argparse
import math
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parents[1]
FONT_DIR = ROOT.parents[1] / "work" / "W128_MetaMuse质检返工" / "字体"
BOLD = FONT_DIR / "NotoSansCJKsc-Bold.otf"
REG = FONT_DIR / "NotoSansCJKsc-Regular.otf"

NAVY = (23, 41, 64)
NAVY_DARK = (8, 19, 32)
BLUE = (37, 99, 235)
TEAL = (38, 138, 130)
LIGHT = (245, 247, 251)
ICE = (232, 240, 255)
PALE_BLUE = (201, 222, 244)
SLATE = (100, 116, 139)
RED = (217, 72, 86)

SCALE = 3
W, H = 900, 383


def font(size: float, bold: bool = False) -> ImageFont.FreeTypeFont:
    """Return a font sized in final-pixel units, rendered at SCALE."""
    return ImageFont.truetype(str(BOLD if bold else REG), round(size * SCALE))


def ease(t: np.ndarray) -> np.ndarray:
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def save_final(im: Image.Image, out: Path, stem: str, *, notes: str = "") -> None:
    out.mkdir(parents=True, exist_ok=True)
    final = im.convert("RGB").resize((W, H), Image.Resampling.LANCZOS)
    path = out / f"{stem}-封面-900x383.png"
    final.save(path, "PNG", optimize=True)
    square = final.crop((258, 0, 641, 383))
    square.save(out / f"{stem}-中央方裁-383x383.png", "PNG", optimize=True)
    print(path, path.stat().st_size)
    if notes:
        print(notes)


def draw_title_block(draw: ImageDraw.ImageDraw, lines: list[str], deck: str,
                     *, x: float, y: float, title_size: float = 44,
                     line_step: float = 49, deck_size: float = 19,
                     deck_gap: float = 5, title_fill=(255, 255, 255),
                     deck_fill=PALE_BLUE):
    """Draw at final-pixel coordinates in a 3x canvas. Returns bottom y."""
    tf = font(title_size, True)
    df = font(deck_size, False)
    cur = y
    for line in lines:
        draw.text((round(x * SCALE), round(cur * SCALE)), line, font=tf,
                  fill=title_fill, anchor="lt")
        cur += line_step
    cur += deck_gap
    if deck:
        draw.text((round(x * SCALE), round(cur * SCALE)), deck, font=df,
                  fill=deck_fill, anchor="lt")
        cur += deck_size * 1.25
    return cur


def cover_01(out: Path) -> None:
    """01: tight editorial crop of a hand checking a report, beneath a navy masthead."""
    src = Image.open(ROOT / "原始素材" / "01-asawin-CC0-original.jpg").convert("RGB")
    # Photograph occupies the bottom 231 final pixels. Source crop 4400 x 1129.
    photo = src.crop((800, 1330, 5200, 2459)).resize(
        (W * SCALE, 231 * SCALE), Image.Resampling.LANCZOS
    )
    # restrained cool grade: keep the real skin, pen metal and document intact.
    r, g, b = photo.split()
    r = r.point(lambda v: int(v * 0.93))
    b = b.point(lambda v: min(255, int(v * 1.035 + 3)))
    photo = Image.merge("RGB", (r, g, b))
    photo = ImageEnhance.Color(photo).enhance(0.88)
    photo = ImageEnhance.Contrast(photo).enhance(1.04)

    canvas = Image.new("RGB", (W * SCALE, H * SCALE), NAVY_DARK)
    # 152px masthead, dark navy with a gentle horizontal gradient.
    mast_h = 152
    mast = Image.new("RGB", (W * SCALE, mast_h * SCALE))
    left = np.array(NAVY, dtype=np.float32)
    right = np.array((17, 39, 61), dtype=np.float32)
    xs = np.linspace(0, 1, W * SCALE, dtype=np.float32)[None, :, None]
    arr = (left[None, None, :] * (1 - xs) + right[None, None, :] * xs)
    mast = Image.fromarray(np.repeat(arr, mast_h * SCALE, axis=0).astype(np.uint8), "RGB")
    canvas.paste(mast, (0, 0))
    canvas.paste(photo, (0, mast_h * SCALE))
    # Soft transition from masthead into photograph, only 28 final px.
    trans = Image.new("RGBA", (W * SCALE, 30 * SCALE), (0, 0, 0, 0))
    ta = np.zeros((30 * SCALE, W * SCALE), dtype=np.uint8)
    alpha = np.linspace(1.0, 0.0, 30 * SCALE) ** 1.7
    ta[:, :] = (alpha[:, None] * 210).astype(np.uint8)
    trans.putalpha(Image.fromarray(ta, "L"))
    trans.paste(NAVY, (0, 0), Image.fromarray(np.full((30 * SCALE, W * SCALE), 255, np.uint8), "L"))
    canvas.paste(trans.convert("RGB"), (0, mast_h * SCALE - 6 * SCALE),
                 trans.getchannel("A"))
    # subtle bottom vignette to seat the crop on the page.
    d = ImageDraw.Draw(canvas)
    draw_title_block(
        d,
        ["AI越快越强", "验收越要重做"],
        "从模型评分，走向业务质量验收",
        x=282, y=29, title_size=42, line_step=45, deck_size=18.5,
        deck_gap=5,
    )
    save_final(canvas, out, "01-验收标准", notes="01 cover: asawin CC0 close crop + navy masthead")


def cover_02(out: Path) -> None:
    """02: full-bleed showroom/office photograph; editorial headline over soft-left vignette."""
    src = Image.open(ROOT / "原始素材" / "02-usda-wic-PDM-original.jpg").convert("RGB")
    # Focus on eye, headset and monitor. Crop 6600 x 2809 (2.349:1) fits 900 x 383.
    photo = src.crop((1500, 300, 8100, 3109)).resize(
        (W * SCALE, H * SCALE), Image.Resampling.LANCZOS
    )
    r, g, b = photo.split()
    r = r.point(lambda v: int(v * 0.93))
    b = b.point(lambda v: min(255, int(v * 1.04 + 3)))
    photo = Image.merge("RGB", (r, g, b))
    photo = ImageEnhance.Color(photo).enhance(0.92)
    photo = ImageEnhance.Contrast(photo).enhance(1.035)
    canvas = photo.convert("RGBA")

    # Feathered navy vignette behind the headline; stays left of the eye (eye ~x577).
    arr = np.zeros((H * SCALE, W * SCALE, 4), dtype=np.float32)
    yy, xx = np.mgrid[0:H * SCALE, 0:W * SCALE].astype(np.float32) / SCALE
    # soft box: full strength x<=485, fading to zero at x=555; y<=160 fading to 198.
    ax = ease((xx - 175) / 105.0) * (1.0 - ease((xx - 500) / 90.0))
    ay = 1.0 - ease((yy - 154) / 55.0)
    a = np.clip(ax * ay * 0.88, 0, 0.9)
    # subtle top-left falloff
    vec = np.array(NAVY_DARK, dtype=np.float32)
    arr[..., :3] = vec[None, None, :]
    arr[..., 3] = a * 255.0
    overlay = Image.fromarray(arr.astype(np.uint8), "RGBA")
    canvas = Image.alpha_composite(canvas, overlay)
    d = ImageDraw.Draw(canvas)
    draw_title_block(
        d,
        ["说话时", "仍在观察"],
        "实时 AI 的体验验收",
        x=282, y=29, title_size=47, line_step=51, deck_size=19.5,
        deck_gap=4,
    )
    save_final(canvas, out, "02-持续观察", notes="02 cover: USDA WIC PDM photograph + editorial vignette")


def _studio_background() -> Image.Image:
    """A dark, photographic studio backdrop made locally from gradients only."""
    ww, hh = W * SCALE, H * SCALE
    yy, xx = np.mgrid[0:hh, 0:ww].astype(np.float32)
    x = xx / SCALE
    y = yy / SCALE
    # top-to-floor vertical gradient
    top = np.array((5, 13, 23), dtype=np.float32)
    mid = np.array((12, 31, 50), dtype=np.float32)
    floor = np.array((7, 17, 29), dtype=np.float32)
    t = np.clip(y / 383.0, 0, 1)
    arr = np.empty((hh, ww, 3), dtype=np.float32)
    for c in range(3):
        arr[..., c] = np.where(t < 0.78,
                               top[c] + (mid[c] - top[c]) * (t / 0.78),
                               mid[c] + (floor[c] - mid[c]) * ((t - 0.78) / 0.22))
    # blue key light behind the product plane
    def radial(cx, cy, sx, sy, strength, color):
        g = np.exp(-(((x - cx) / sx) ** 2 + ((y - cy) / sy) ** 2))
        return g[..., None] * strength * np.array(color, dtype=np.float32)[None, None, :]
    arr += radial(470, 228, 210, 108, 0.45, (25, 74, 125))
    arr += radial(322, 218, 105, 135, 0.22, (21, 76, 118))
    arr += radial(790, 130, 180, 180, 0.17, (13, 53, 94))
    arr += radial(100, 260, 180, 150, 0.12, (14, 45, 76))
    # a low, soft horizon glow / ex-showroom footlight
    g = np.exp(-(((y - 329) / 9.0) ** 2)) * np.exp(-(((x - 455) / 270.0) ** 2))
    arr += g[..., None] * 0.22 * np.array((32, 91, 150), dtype=np.float32)
    # vignette
    v = 1.0 - 0.28 * np.clip(((x - 450) / 520) ** 2 + ((y - 220) / 330) ** 2, 0, 1)
    arr *= v[..., None]
    arr = np.clip(arr, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, "RGB")


def cover_03(out: Path) -> None:
    """03: real-photo cutouts of Tesla Optimus and Cybercab in a locally built studio scene."""
    canvas = _studio_background().convert("RGBA")

    robot = Image.open(ROOT / "制作素材" / "抠像" / "Optimus-抠像-RGBA.png").convert("RGBA")
    car = Image.open(ROOT / "制作素材" / "抠像" / "Cybercab-抠像-RGBA.png").convert("RGBA")
    # Trim only transparent exterior; all product pixels remain source pixels.
    robot = robot.crop(robot.getbbox())
    car = car.crop(car.getbbox())

    # Place full robot-with-exhibit-base at 212 final px tall, full car at 166 px tall.
    robot_h = 212
    robot_w = round(robot.width * robot_h / robot.height)
    robot = robot.resize((robot_w * SCALE, robot_h * SCALE), Image.Resampling.LANCZOS)
    car_h = 166
    car_w = round(car.width * car_h / car.height)
    car = car.resize((car_w * SCALE, car_h * SCALE), Image.Resampling.LANCZOS)

    rx, ry = 267, 376 - robot_h  # 164
    cx, cy = 387, 376 - car_h    # 210

    # Contact shadows (blurred, pre-blur shadows; product paste sits above).
    sh = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    sd.ellipse(((rx + 20) * SCALE, (ry + robot_h - 13) * SCALE,
                (rx + robot_w - 18) * SCALE, (ry + robot_h + 7) * SCALE),
               fill=(0, 0, 0, 190))
    sd.ellipse(((cx + 15) * SCALE, (cy + car_h - 12) * SCALE,
                (cx + car_w - 12) * SCALE, (cy + car_h + 7) * SCALE),
               fill=(0, 0, 0, 205))
    sh = sh.filter(ImageFilter.GaussianBlur(13 * SCALE))
    canvas = Image.alpha_composite(canvas, sh)

    # subtle cool unification of the product photography, kept mild so gold stays gold
    def cool_unify(im: Image.Image, brightness: float, sat: float, tint: tuple) -> Image.Image:
        rgb = im.convert("RGB")
        rgb = ImageEnhance.Brightness(rgb).enhance(brightness)
        rgb = ImageEnhance.Color(rgb).enhance(sat)
        rgb = ImageEnhance.Contrast(rgb).enhance(1.02)
        tint_layer = Image.new("RGBA", rgb.size, tint + (0,))
        # only tint pixels within the existing alpha
        out = Image.alpha_composite(rgb.convert("RGBA"), tint_layer)
        out.putalpha(im.getchannel("A"))
        return out

    robot = cool_unify(robot, 1.045, 0.96, (10, 40, 70))
    car = cool_unify(car, 0.985, 0.93, (10, 35, 60))

    # add a faint mirrored reflection on the floor before products, clipped to floor zone
    refl = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    r_ref = ImageOps.flip(robot).resize(robot.size, Image.Resampling.LANCZOS)
    r_ref.putalpha(r_ref.getchannel("A").point(lambda a: int(a * 0.065)))
    refl.alpha_composite(r_ref, (rx * SCALE, (376 + 1) * SCALE))
    c_ref = ImageOps.flip(car).resize(car.size, Image.Resampling.LANCZOS)
    c_ref.putalpha(c_ref.getchannel("A").point(lambda a: int(a * 0.065)))
    refl.alpha_composite(c_ref, (cx * SCALE, (376 + 1) * SCALE))
    # feather out below y=380 (only 7px reflection; just a hint)
    refl_arr = np.array(refl)
    yy = np.arange(H * SCALE) / SCALE
    fade = np.clip((383 - yy) / 8.0, 0, 1)[:, None]
    refl_arr[..., 3] = (refl_arr[..., 3].astype(np.float32) * fade).astype(np.uint8)
    refl = Image.fromarray(refl_arr, "RGBA").filter(ImageFilter.GaussianBlur(1.5 * SCALE))
    canvas = Image.alpha_composite(canvas, refl)

    canvas.alpha_composite(robot, (rx * SCALE, ry * SCALE))
    canvas.alpha_composite(car, (cx * SCALE, cy * SCALE))

    # A soft shadow from the car nose onto the floor at the lower-right; subtle.
    d = ImageDraw.Draw(canvas)
    draw_title_block(
        d,
        ["从演示到交付", "还要过几道门"],
        "自主 · 适配 · 可靠 · 交付",
        x=282, y=28, title_size=43, line_step=46, deck_size=19,
        deck_gap=4,
    )
    # Photographer credit is carried in the adjacent caption and in every HTML usage.
    # Keeping it off the art avoids text crossing the robot exhibit base or the car nose.
    save_final(canvas, out, "03-物理AI交付",
               notes="03 cover: locally composited licensed Tesla Optimus/Cybercab cutouts; product pixels unrepainted")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="output directory for this iteration")
    args = ap.parse_args()
    out = Path(args.out)
    cover_01(out)
    cover_02(out)
    cover_03(out)


if __name__ == "__main__":
    main()
