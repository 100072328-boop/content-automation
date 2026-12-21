#!/usr/bin/env python3
"""C03 v7 公众号周刊封面实拍预演。

只用包内已核验许可的真实摄影；本地 Pillow/NumPy 完成取景、冷色编辑调色、
版面与文字渲染。不使用外部生图、付费服务、Canva 或任何网络素材。
本脚本只向指定新目录写文件，遇到同名文件即拒绝覆盖。
"""
from __future__ import annotations
import argparse
import json
import math
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

V7 = Path(__file__).resolve().parents[1]
W, H, BAND_H = 900, 383, 152
S = 2
SAFE = (282, 26, 617, 357)
COLD = (245, 247, 251)
ICE = (232, 240, 255)
BLUE = (37, 99, 235)
NAVY = (23, 41, 64)
TEAL = (38, 138, 130)
SLATE = (100, 116, 139)
RED = (217, 72, 86)
WHITE = (255, 255, 255)

FONT_DIR = V7.parents[1] / "work/W128_MetaMuse质检返工/字体"
F_BOLD = FONT_DIR / "NotoSansCJKsc-Bold.otf"
F_REG = FONT_DIR / "NotoSansCJKsc-Regular.otf"
F_MONO = FONT_DIR / "NotoSansMonoCJKsc-Regular.otf"


def _font(path: Path, size: int):
    return ImageFont.truetype(str(path), size)


def _hex(c):
    return "#" + "".join(f"{v:02X}" for v in c)


def band_background(seed: int) -> Image.Image:
    """Cold-white masthead field with a controlled ice-blue glow; no pattern/grid."""
    ww, hh = W * S, BAND_H * S
    yy = np.linspace(0.0, 1.0, hh, dtype=np.float32)[:, None, None]
    top = np.array(COLD, dtype=np.float32)[None, None, :]
    bot = np.array(ICE, dtype=np.float32)[None, None, :]
    arr = top + (bot - top) * (yy ** 1.5) * 0.82
    # large, soft light from the upper right; restrained rather than a solid pill
    y, x = np.mgrid[0:hh, 0:ww].astype(np.float32)
    x /= ww
    y /= hh
    glow = np.exp(-(((x - 0.73) / 0.36) ** 2 + ((y + 0.08) / 0.88) ** 2))
    arr = arr + glow[..., None] * np.array([9.0, 11.0, 10.0], dtype=np.float32)
    arr = np.clip(arr, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, "RGB")


def grade_photo(im: Image.Image, style: dict) -> Image.Image:
    """Editorial cold grade: preserve skin/product material while uniting three photos."""
    a = np.asarray(im.convert("RGB"), dtype=np.float32) / 255.0
    a = np.clip((a - 0.48) * style["contrast"] + 0.48, 0, 1)
    lum = a[..., 0] * 0.2126 + a[..., 1] * 0.7152 + a[..., 2] * 0.0722
    a = lum[..., None] + (a - lum[..., None]) * style["saturation"]
    a *= np.array(style["gain"], dtype=np.float32)[None, None, :]
    # Cool the shadows toward navy and the highlights toward cold white.
    low = np.clip(1.0 - lum / 0.48, 0, 1) ** 1.7
    high = np.clip((lum - 0.56) / 0.44, 0, 1) ** 1.4
    a = a + low[..., None] * np.array(style["shadow_add"], dtype=np.float32)
    a = a + high[..., None] * np.array(style["high_add"], dtype=np.float32)
    a = np.clip(a, 0, 1)
    out = Image.fromarray((a * 255 + 0.5).astype(np.uint8), "RGB")
    if style.get("sharpen", 0) > 0:
        out = out.filter(ImageFilter.UnsharpMask(radius=1.25, percent=style["sharpen"], threshold=2))
    return out


def crop_resize(src: Path, box: tuple[int, int, int, int], out_w: int, out_h: int) -> Image.Image:
    im = Image.open(src).convert("RGB")
    x0, y0, x1, y1 = box
    if not (0 <= x0 < x1 <= im.width and 0 <= y0 < y1 <= im.height):
        raise ValueError(f"crop out of bounds: {box}, source={im.size}")
    if abs((x1 - x0) / (y1 - y0) - out_w / out_h) > 0.008:
        raise ValueError(f"crop aspect mismatch: {box} vs {out_w}/{out_h}")
    im = im.crop(box).resize((out_w, out_h), Image.Resampling.LANCZOS)
    return im


def tint_dark_photo(im: Image.Image, strength: float = 0.38) -> Image.Image:
    """Darken/cool a blurred continuation so the sharp central plate remains the focus."""
    a = np.asarray(im, dtype=np.float32) / 255.0
    lum = a[..., 0] * 0.2126 + a[..., 1] * 0.7152 + a[..., 2] * 0.0722
    navy = np.array([18, 38, 62], dtype=np.float32) / 255.0
    b = lum[..., None] * strength + navy * (1.0 - strength)
    return Image.fromarray(np.clip(b * 255, 0, 255).astype(np.uint8), "RGB")


def add_grain(im: Image.Image, seed: int, sigma: float = 1.35) -> Image.Image:
    a = np.asarray(im, dtype=np.float32)
    rng = np.random.default_rng(seed)
    grain = rng.normal(0, sigma, (a.shape[0], a.shape[1], 1)).astype(np.float32)
    return Image.fromarray(np.clip(a + grain, 0, 255).astype(np.uint8), "RGB")


def draw_line_centered(draw: ImageDraw.ImageDraw, text: str, font, top: float, fill):
    """Center one headline line and put its actual ink top at logical y=top."""
    b = draw.textbbox((0, 0), text, font=font, anchor="ls")
    width = b[2] - b[0]
    x = (W * S - width) / 2 - b[0]
    baseline = top * S - b[1]
    draw.text((x, baseline), text, font=font, fill=fill, anchor="ls")
    return {
        "text": text,
        "ink_left": b[0] + x,
        "ink_right": b[2] + x,
        "ink_top": top * S,
        "ink_bottom": top * S + (b[3] - b[1]),
    }


def draw_credit_left(draw, lines):
    y = 26
    for text, size, color, fpath, gap in lines:
        font = _font(fpath, int(size * S))
        draw.text((23 * S, y * S), text, font=font, fill=color, anchor="la")
        y += gap


def draw_issue_right(draw):
    draw.text((876 * S, 26 * S), "WEEKLY BRIEF", font=_font(F_MONO, int(11.5 * S)),
              fill=BLUE, anchor="ra")
    draw.text((876 * S, 46 * S), "2026.12.14", font=_font(F_MONO, int(12.5 * S)),
              fill=SLATE, anchor="ra")


def new_top(seed: int):
    im = band_background(seed)
    draw = ImageDraw.Draw(im)
    # footer rule of the masthead field: strong blue seam, photo begins below it.
    draw.rectangle((0, (BAND_H - 3) * S, W * S, BAND_H * S), fill=BLUE)
    return im, draw


def finish(im: Image.Image, out: Path, seed: int):
    im = im.resize((W, H), Image.Resampling.LANCZOS)
    im = add_grain(im, seed, 0.9)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        raise FileExistsError(out)
    im.save(out, "PNG", optimize=False)
    return im


def cover_01(out: Path):
    src = V7 / "原始素材/01-asawin-cc0-original.jpg"
    top, d = new_top(7101)
    # high-res crop: pen tip, hand, report rows. 4400:1129 is 900:231.
    photo = crop_resize(src, (700, 1980, 5100, 3109), W * S, (H - BAND_H) * S)
    photo = grade_photo(photo, {
        "contrast": 1.06, "saturation": 0.64, "gain": [0.935, 0.982, 1.065],
        "shadow_add": [-0.012, 0.012, 0.050], "high_add": [-0.018, 0.004, 0.020],
        "sharpen": 62,
    })
    top.paste(photo, (0, BAND_H * S))
    draw_credit_left(d, [
        ("PHOTO", 10.5, SLATE, F_MONO, 14),
        ("asawin", 16, NAVY, F_BOLD, 18),
        ("CC0 1.0", 12, SLATE, F_REG, 18),
    ])
    draw_issue_right(d)
    f43 = _font(F_BOLD, 43 * S)
    f22 = _font(F_REG, 22 * S)
    metrics = [
        draw_line_centered(d, "AI越强", f43, 27, NAVY),
        draw_line_centered(d, "验收越要重做", f43, 73, BLUE),
        draw_line_centered(d, "从模型评分转向任务质量", f22, 118, SLATE),
    ]
    return finish(top, out, 7201), metrics


def cover_02(out: Path):
    src = V7 / "原始素材/02-usda-wic-publicdomain-original.jpg"
    top, d = new_top(7102)
    # high-res crop: screen left + side profile + headset mic. 5838:1498 = 900:231.
    photo = crop_resize(src, (2262, 900, 8100, 2398), W * S, (H - BAND_H) * S)
    photo = grade_photo(photo, {
        "contrast": 1.07, "saturation": 0.58, "gain": [0.915, 0.978, 1.075],
        "shadow_add": [-0.016, 0.012, 0.050], "high_add": [-0.022, 0.004, 0.018],
        "sharpen": 58,
    })
    top.paste(photo, (0, BAND_H * S))
    draw_credit_left(d, [
        ("PHOTO", 10.5, SLATE, F_MONO, 14),
        ("USDAgov", 16, NAVY, F_BOLD, 18),
        ("Public Domain", 12, SLATE, F_REG, 18),
    ])
    draw_issue_right(d)
    f43 = _font(F_BOLD, 43 * S)
    f22 = _font(F_REG, 22 * S)
    metrics = [
        draw_line_centered(d, "说话时", f43, 27, NAVY),
        draw_line_centered(d, "仍在观察", f43, 73, BLUE),
        draw_line_centered(d, "语音与视觉，在同一时刻发生", f22, 118, SLATE),
    ]
    return finish(top, out, 7202), metrics


def cover_03_a_mliu(out: Path):
    """Alternative: full-width urban scene, Mliu92 CC BY-SA 3.0."""
    src = V7 / "原始素材/03-mliu92-waymo-ccbysa3-960.jpg"
    top, d = new_top(7103)
    # 960:246 = 900:231. Full urban frame, car in side view.
    photo = crop_resize(src, (0, 222, 960, 468), W * S, (H - BAND_H) * S)
    photo = grade_photo(photo, {
        "contrast": 1.06, "saturation": 0.68, "gain": [0.915, 0.985, 1.075],
        "shadow_add": [-0.012, 0.015, 0.055], "high_add": [-0.020, 0.004, 0.022],
        "sharpen": 50,
    })
    top.paste(photo, (0, BAND_H * S))
    draw_credit_left(d, [
        ("PHOTO", 10.5, SLATE, F_MONO, 14),
        ("Mliu92", 16, NAVY, F_BOLD, 18),
        ("CC BY-SA 3.0", 12, SLATE, F_REG, 17),
        ("裁剪调色 · 同许可", 11.5, SLATE, F_REG, 17),
    ])
    draw_issue_right(d)
    f43 = _font(F_BOLD, 43 * S)
    f22 = _font(F_REG, 22 * S)
    metrics = [
        draw_line_centered(d, "能演示", f43, 27, NAVY),
        draw_line_centered(d, "≠ 能交付", f43, 73, RED),
        draw_line_centered(d, "路测只是真实交付的起点", f22, 118, SLATE),
    ]
    return finish(top, out, 7203), metrics


def cover_03_b_dllu(out: Path):
    """Preferred route: whole car centered as a sharp plate with blurred cool continuation."""
    src = V7 / "原始素材/03-dllu-waymo-ccby4-1920.jpg"
    top, d = new_top(7103)
    band_h_px = (H - BAND_H) * S
    # Background: broad street-and-sky crop, deliberately out of focus and dark.
    bg = crop_resize(src, (0, 0, 1920, 1440), 900 * S, band_h_px)
    bg = grade_photo(bg, {
        "contrast": 1.02, "saturation": 0.45, "gain": [0.82, 0.90, 1.00],
        "shadow_add": [-0.018, 0.016, 0.060], "high_add": [-0.04, 0.000, 0.025],
        "sharpen": 0,
    })
    bg = bg.filter(ImageFilter.GaussianBlur(42))
    bg = tint_dark_photo(bg, 0.42)
    top.paste(bg, (0, BAND_H * S))
    # Sharp photo plate: full original width scaled to 620 logical px, cropped 697 px high.
    # Car spans about x=266..634 in the final cover -> wholly inside the 383 square.
    plate_w, plate_h = 620, 225
    px0, py0 = (W - plate_w) // 2, BAND_H + 3
    plate = crop_resize(src, (0, 365, 1920, 1062), plate_w * S, plate_h * S)
    plate = grade_photo(plate, {
        "contrast": 1.05, "saturation": 0.68, "gain": [0.918, 0.986, 1.070],
        "shadow_add": [-0.012, 0.014, 0.050], "high_add": [-0.022, 0.004, 0.020],
        "sharpen": 56,
    })
    top.paste(plate, (px0 * S, py0 * S))
    # thin ice-blue keyline around the sharp plate, 1 logical px
    d.rectangle((px0 * S - S, py0 * S - S, (px0 + plate_w) * S + S - 1, (py0 + plate_h) * S + S - 1),
                outline=ICE + (150,), width=S)
    draw_credit_left(d, [
        ("PHOTO", 10.5, SLATE, F_MONO, 14),
        ("Dllu", 16, NAVY, F_BOLD, 18),
        ("CC BY 4.0", 12, SLATE, F_REG, 17),
        ("裁剪调色 · 署名保留", 11.5, SLATE, F_REG, 17),
    ])
    draw_issue_right(d)
    f43 = _font(F_BOLD, 43 * S)
    f22 = _font(F_REG, 22 * S)
    metrics = [
        draw_line_centered(d, "能演示", f43, 27, NAVY),
        draw_line_centered(d, "≠ 能交付", f43, 73, RED),
        draw_line_centered(d, "路测只是真实交付的起点", f22, 118, SLATE),
    ]
    return finish(top, out, 7203), metrics


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ns = ap.parse_args()
    out = Path(ns.out)
    out.mkdir(parents=True, exist_ok=False)
    allm = {}
    for name, fn in [
        ("01-AI越强-封面.png", cover_01),
        ("02-说话时仍在观察-封面.png", cover_02),
        ("03-A-能演示不等于能交付-封面.png", cover_03_a_mliu),
        ("03-B-能演示不等于能交付-封面.png", cover_03_b_dllu),
    ]:
        im, m = fn(out / name)
        allm[name] = {"size": list(im.size), "lines": m}
        print("wrote", out / name)
    (out / "文字位置.json").write_text(json.dumps(allm, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
