#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build review-only mobile-width boards for the v9 covers and body visuals."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
WS = ROOT.parents[1]
FONT_DIR = WS / "work" / "W128_MetaMuse质检返工" / "字体"
BOLD = FONT_DIR / "NotoSansCJKsc-Bold.otf"
REG = FONT_DIR / "NotoSansCJKsc-Regular.otf"

COVERS = [
    ("01", "头条｜验收标准", "01-验收标准"),
    ("02", "次条｜持续观察", "02-持续观察"),
    ("03", "次条-2｜物理 AI 交付", "03-物理AI交付"),
]


def f(size):
    return ImageFont.truetype(str(REG), size)


def fb(size):
    return ImageFont.truetype(str(BOLD), size)


def round_rect(im, box, r, fill, outline=None, width=1):
    d = ImageDraw.Draw(im)
    d.rounded_rectangle(box, radius=r, fill=fill, outline=outline, width=width)


def build_cover_board():
    W, H = 820, 916
    bg = (234, 241, 249)
    im = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(im)
    d.text((30, 22), "封面手机宽度合览｜360px", font=fb(27), fill=(23, 41, 64))
    d.text((30, 61), "左侧按 360px 真实手机宽度显示；右侧为 383×383 中央方裁的同屏缩小检查（236px）。", font=f(15), fill=(71, 85, 105))
    rows = [104, 366, 628]
    for y, (n, label, stem) in zip(rows, COVERS):
        round_rect(im, (16, y, W - 16, y + 246), 16, (255, 255, 255), (213, 225, 239), 1)
        d.text((30, y + 10), f"{n}  {label}", font=fb(18), fill=(23, 41, 64))
        cover = Image.open(ROOT / "封面" / f"{stem}-封面-900x383.png").convert("RGB").resize((360, 153), Image.Resampling.LANCZOS)
        im.paste(cover, (28, y + 40))
        square = Image.open(ROOT / "封面" / f"{stem}-中央方裁-383x383.png").convert("RGB").resize((236, 236), Image.Resampling.LANCZOS)
        im.paste(square, (436, y + 5))
        # a very light frame around bitmap edges only, so the reviewed pixels stay visible
        d.rectangle((28, y + 40, 28 + 359, y + 40 + 152), outline=(196, 210, 225), width=1)
        d.rectangle((436, y + 5, 436 + 235, y + 5 + 235), outline=(196, 210, 225), width=1)
        # crop marker: central square's full-width span in the 900px original maps to 137.3 px at 360px
        # (left x=258/900*360=103.2; width=383/900*360=153.2) - no line drawn over image.
    d.text((30, 885), "注：合览为内部检查用，不是发布素材；原图与方裁均逐张单独交付。", font=f(14), fill=(100, 116, 139))
    im.save(ROOT / "手机宽度合览.png", "PNG", optimize=True)
    print(ROOT / "手机宽度合览.png")

    # individual 360-px copies for spot checks
    outdir = ROOT / "手机预览" / "单张-360px"
    outdir.mkdir(parents=True, exist_ok=True)
    for _, _, stem in COVERS:
        cover = Image.open(ROOT / "封面" / f"{stem}-封面-900x383.png").convert("RGB").resize((360, 153), Image.Resampling.LANCZOS)
        cover.save(outdir / f"{stem}-360px.png", optimize=True)

    # three 383 squares at original size side-by-side (review only)
    bw, bh = 1200, 458
    board = Image.new("RGB", (bw, bh), bg)
    db = ImageDraw.Draw(board)
    for i, (_, label, stem) in enumerate(COVERS):
        x = 18 + i * 395
        db.text((x + 2, 10), f"{i + 1:02d}  中央方裁 · 原寸 383×383", font=f(15), fill=(71, 85, 105))
        sq = Image.open(ROOT / "封面" / f"{stem}-中央方裁-383x383.png").convert("RGB")
        board.paste(sq, (x + 3, 44))
        db.rectangle((x + 3, 44, x + 3 + 382, 44 + 382), outline=(196, 210, 225), width=1)
    board.save(ROOT / "手机预览" / "中央方裁三张-原寸并排.png", "PNG", optimize=True)
    print(ROOT / "手机预览" / "中央方裁三张-原寸并排.png")


def build_body_board():
    W, H = 660, 1418
    bg = (240, 245, 251)
    im = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(im)
    d.text((28, 20), "正文机制图｜600px 阅读宽度", font=fb(25), fill=(23, 41, 64))
    d.text((28, 56), "以下为 1200×760 原图的 600×380 等比预览，仅用于检查手机阅读。", font=f(14), fill=(71, 85, 105))
    labels = [
        ("01", "头条：四层业务验收框架"),
        ("02", "次条：说话时仍观察的机制对照"),
        ("03", "次条-2：物理 AI 部署四维评价"),
    ]
    stems = ["01-四层业务验收框架", "02-说话时仍观察机制", "03-物理AI部署四维"]
    y = 92
    for (n, label), stem in zip(labels, stems):
        d.text((30, y), f"{n}  {label}", font=fb(17), fill=(23, 41, 64))
        art = Image.open(ROOT / "正文配图" / f"{stem}.png").convert("RGB").resize((600, 380), Image.Resampling.LANCZOS)
        im.paste(art, (30, y + 29))
        d.rectangle((30, y + 29, 629, y + 408), outline=(201, 214, 229), width=1)
        y += 438
    d.text((28, 1387), "注：合览为内部检查用，不是发布素材；正文实际按 1200×760 原图交付。", font=f(13), fill=(100, 116, 139))
    im.save(ROOT / "手机预览" / "正文图600px实宽合览.png", "PNG", optimize=True)
    print(ROOT / "手机预览" / "正文图600px实宽合览.png")


if __name__ == "__main__":
    build_cover_board()
    build_body_board()
