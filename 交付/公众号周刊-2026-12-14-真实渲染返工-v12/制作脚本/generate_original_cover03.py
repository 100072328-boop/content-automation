#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""原创新闻封面03：从演示到交付——四道门槛（抽象机制示意）。

仅在本地用 Pillow / NumPy 从零绘制，不使用任何照片、外部生成图、品牌标识、
真实车辆/机器人轮廓或第三方素材。2 倍超采样后缩到 900x383；方裁直接取
最终横版 (258,0,641,383)，确保逐像素一致。字体仅本地栅格化，不分发。
"""
from pathlib import Path
import argparse
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
# 字体只在本地栅格化，不随交付复制。脚本在交付目录或 work 草稿目录运行都可找到字体。
FONT_DIR = ROOT.parent.parent / "work" / "W128_MetaMuse质检返工" / "字体"
if not FONT_DIR.exists():
    FONT_DIR = ROOT.parent / "work" / "W128_MetaMuse质检返工" / "字体"
BOLD = str(FONT_DIR / "NotoSansCJKsc-Bold.otf")
REGULAR = str(FONT_DIR / "NotoSansCJKsc-Regular.otf")
S = 2
FW, FH = 900, 383
W, H = FW * S, FH * S


def px(v):
    return int(round(v * S))


def font(path, size):
    return ImageFont.truetype(path, px(size))


def new_layer():
    return Image.new("RGBA", (W, H), (0, 0, 0, 0))


def comp(base, layer):
    return Image.alpha_composite(base, layer)


def tracked_text(draw, text, ft, xy, fill, tracking=2.0, align="left"):
    """按字距逐字绘制（坐标、字号均为当前图层像素）。"""
    widths = [draw.textlength(ch, font=ft) for ch in text]
    gap = tracking
    total = sum(widths) + gap * (len(text) - 1)
    x, y = xy
    if align == "right":
        x -= total
    elif align == "center":
        x -= total / 2
    for ch, w in zip(text, widths):
        draw.text((x, y), ch, font=ft, fill=fill, anchor="lt")
        x += w + gap
    return total


def background():
    """与已通过的01/02同组的深蓝冷色渐变；仅本地 Pillow 数值合成。"""
    stops_y = [(0.0, (23, 41, 68)), (0.50, (39, 67, 112)), (1.0, (38, 67, 113))]
    row = Image.new("RGB", (1, H))
    for y in range(H):
        t = y / (H - 1)
        if t <= 0.50:
            f = t / 0.50
            c0, c1 = stops_y[0][1], stops_y[1][1]
        else:
            f = (t - 0.50) / 0.50
            c0, c1 = stops_y[1][1], stops_y[2][1]
        row.putpixel((0, y), tuple(int(round(a + (b - a) * f)) for a, b in zip(c0, c1)))
    img = row.resize((W, H), Image.Resampling.NEAREST).convert("RGBA")
    # 中央偏右与底部的柔光，提供与同组写实场景一致的冷蓝舞台光，不承载数据。
    for box, color, blur in [
        ([px(70), px(104), px(830), px(474)], (70, 143, 225, 46), 96),
        ([px(560), px(230), px(980), px(475)], (72, 137, 224, 36), 80),
        ([px(100), px(-160), px(800), px(170)], (67, 119, 191, 22), 76),
    ]:
        layer = new_layer()
        ImageDraw.Draw(layer).ellipse(box, fill=color)
        layer = layer.filter(ImageFilter.GaussianBlur(px(blur)))
        img = comp(img, layer)
    return img

def build():
    img = background()

    # ---------- 背景光晕与抽象场域 ----------
    # 中央椭圆柔光：让四道门所在区域有舞台聚光，不描画任何真实灯具或结构。
    glow = new_layer()
    gd = ImageDraw.Draw(glow)
    gd.ellipse([px(170), px(125), px(730), px(300)], fill=(80, 168, 255, 30))
    glow = glow.filter(ImageFilter.GaussianBlur(px(45)))
    img = comp(img, glow)

    halo = new_layer()
    hd = ImageDraw.Draw(halo)
    hd.ellipse([px(150), px(142), px(750), px(292)], outline=(125, 211, 255, 52), width=px(1.4))
    hd.ellipse([px(80), px(118), px(820), px(304)], outline=(105, 176, 240, 24), width=px(1.2))
    halo = halo.filter(ImageFilter.GaussianBlur(px(1.2)))
    img = comp(img, halo)

    # 底部极淡的弧形反光与两侧细碎光点，保持宽阔横版构图平衡。
    low = new_layer()
    ld = ImageDraw.Draw(low)
    ld.arc([px(40), px(316), px(860), px(470)], start=200, end=340, fill=(122, 191, 245, 30), width=px(1.2))
    low = low.filter(ImageFilter.GaussianBlur(px(3.5)))
    img = comp(img, low)
    dots = [(68, 168, 1.6, 64), (112, 286, 1.4, 54), (210, 310, 1.7, 56), (222, 146, 1.2, 50),
            (690, 148, 1.4, 55), (724, 294, 1.8, 62), (800, 172, 1.6, 58), (834, 306, 1.2, 50),
            (762, 122, 1.2, 42), (178, 118, 1.2, 40)]
    do = new_layer()
    dd = ImageDraw.Draw(do)
    for x, y, r, a in dots:
        dd.ellipse([px(x - r), px(y - r), px(x + r), px(y + r)], fill=(170, 222, 255, a))
    img = comp(img, do)

    # ---------- 左右延展的幽灵字与细线（作为抽象流向的装饰层） ----------
    ghost = new_layer()
    gd = ImageDraw.Draw(ghost)
    fb = font(BOLD, 43)
    tracked_text(gd, "DEMO", fb, (px(50), px(154)), (164, 211, 255, 36), tracking=px(2.2))
    tracked_text(gd, "DELIVERY", fb, (px(850), px(154)), (177, 228, 255, 42), tracking=px(2.2), align="right")
    gd.line([(px(50), px(209)), (px(205), px(209))], fill=(144, 204, 255, 66), width=px(1))
    gd.line([(px(639), px(209)), (px(850), px(209))], fill=(144, 204, 255, 66), width=px(1))
    img = comp(img, ghost)

    side = new_layer()
    sd = ImageDraw.Draw(side)
    fs = font(REGULAR, 15)
    sd.text((px(50), px(249)), "演示端", font=fs, fill=(202, 227, 250, 222), anchor="lt")
    sd.text((px(850), px(249)), "交付端", font=fs, fill=(218, 241, 255, 232), anchor="lt", align="right")
    img = comp(img, side)

    # ---------- 标题与副题：与01/02同样左起 x=276，完整落在中央方裁 x258..641 内 ----------
    # 先做极浅的投影，再上清晰的白色字形。
    shadow = new_layer()
    sh = ImageDraw.Draw(shadow)
    f_title = font(BOLD, 42)
    f_sub = font(REGULAR, 19.5)
    title1, title2 = "从演示到交付", "还有几道门槛"
    sub = "物理AI的四道交付门槛"
    for txt, y in ((title1, 16), (title2, 65)):
        sh.text((px(276), px(y + 2)), txt, font=f_title, fill=(4, 13, 27, 105), anchor="lt")
    sh.text((px(276), px(112)), sub, font=f_sub, fill=(4, 13, 27, 90), anchor="lt")
    shadow = shadow.filter(ImageFilter.GaussianBlur(px(2.2)))
    img = comp(img, shadow)
    txt_layer = new_layer()
    td = ImageDraw.Draw(txt_layer)
    td.text((px(276), px(16)), title1, font=f_title, fill=(255, 255, 255, 255), anchor="lt")
    td.text((px(276), px(65)), title2, font=f_title, fill=(255, 255, 255, 255), anchor="lt")
    td.text((px(276), px(112)), sub, font=f_sub, fill=(205, 225, 247, 255), anchor="lt")
    img = comp(img, txt_layer)

    # ---------- 四个并列核验关卡：等宽、等高、无高低数值含义 ----------
    centers = [303, 401, 499, 597]
    gate_w, gate_top, gate_bot = 64, 165, 278
    radius = 22
    beam_y = 222
    gate_names = [("自主", "程度"), ("环境", "适配"), ("运行", "可靠性"), ("交付", "条件")]
    gate_nums = ["01", "02", "03", "04"]

    # 关卡外发光（模糊描边）和填充。
    gglow = new_layer()
    ggd = ImageDraw.Draw(gglow)
    for cx in centers:
        ggd.rounded_rectangle([px(cx - gate_w / 2), px(gate_top), px(cx + gate_w / 2), px(gate_bot)],
                              radius=px(radius), outline=(104, 207, 255, 170), width=px(7))
    gglow = gglow.filter(ImageFilter.GaussianBlur(px(8)))
    img = comp(img, gglow)

    gates = new_layer()
    gt = ImageDraw.Draw(gates)
    for cx in centers:
        gt.rounded_rectangle([px(cx - gate_w / 2), px(gate_top), px(cx + gate_w / 2), px(gate_bot)],
                             radius=px(radius), fill=(9, 31, 61, 108))

    # 光路：左侧虚线输入；穿过四门后越来越亮并向右输出。
    beam_glow = new_layer()
    bgd = ImageDraw.Draw(beam_glow)
    # 输入段柔光
    bgd.line([(px(52), px(beam_y)), (px(270), px(beam_y))], fill=(82, 177, 255, 95), width=px(7))
    # 穿过四门与输出段的柔光
    bgd.line([(px(270), px(beam_y)), (px(836), px(beam_y))], fill=(107, 215, 255, 128), width=px(12))
    bgd.ellipse([px(265), px(beam_y - 22), px(637), px(beam_y + 22)], fill=(82, 191, 255, 34))
    beam_glow = beam_glow.filter(ImageFilter.GaussianBlur(px(9)))
    img = comp(img, beam_glow)

    # 将门填充与光路叠加到图上；门填充之后画光束、再画清晰门框。
    img = comp(img, gates)
    beam = new_layer()
    bd = ImageDraw.Draw(beam)
    x = 52.0
    while x < 263:
        bd.line([(px(x), px(beam_y)), (px(min(x + 7, 263)), px(beam_y))], fill=(142, 210, 255, 182), width=px(3))
        x += 13.0
    # 第一门至第四门之间，颜色由柔蓝渐亮至冰青；光束宽度恒定，不编码数值。
    x_start, x_end = 271.0, 629.0
    x = x_start
    while x < x_end:
        tt = (x - x_start) / (x_end - x_start)
        rr = int(124 + (205 - 124) * tt)
        gg = int(198 + (239 - 198) * tt)
        bb = int(247 + (255 - 247) * tt)
        bd.rectangle([px(x), px(beam_y - 1.9), px(x + 1.6), px(beam_y + 1.9)], fill=(rr, gg, bb, 240))
        x += 1.5
    # 第四门后的输出更亮更粗
    bd.rectangle([px(629), px(beam_y - 2.5), px(837), px(beam_y + 2.5)], fill=(233, 250, 255, 255))
    # 箭头：门间隙里的三个小箭头与右端出口箭头
    def arrow_head(d, tip_x, tip_y, w, h, fill):
        d.polygon([(px(tip_x), px(tip_y)), (px(tip_x - w), px(tip_y - h)), (px(tip_x - w), px(tip_y + h))], fill=fill)
    for ax in (357, 455, 553):
        arrow_head(bd, ax + 6, beam_y, 9, 5.5, (236, 250, 255, 248))
    arrow_head(bd, 849, beam_y, 16, 9, (239, 252, 255, 255))
    img = comp(img, beam)

    # 清晰门框与顶部高光。
    border = new_layer()
    br = ImageDraw.Draw(border)
    for i, cx in enumerate(centers):
        col = [(135, 204, 251, 238), (123, 215, 251, 242), (124, 228, 252, 246), (161, 237, 255, 252)][i]
        br.rounded_rectangle([px(cx - gate_w / 2), px(gate_top), px(cx + gate_w / 2), px(gate_bot)],
                             radius=px(radius), outline=col, width=px(3))
        br.rounded_rectangle([px(cx - gate_w / 2 + 4), px(gate_top + 4), px(cx + gate_w / 2 - 4), px(gate_bot - 4)],
                             radius=px(radius - 4), outline=(213, 241, 255, 42), width=px(1))
        # 门内顶部短高光
        br.line([(px(cx - 12), px(gate_top + 8.5)), (px(cx + 12), px(gate_top + 8.5))],
                fill=(231, 248, 255, 152), width=px(1.4))
    img = comp(img, border)

    # 光束上的四个菱形节点（象征通过/核验点，不表达分数）。
    nodes = new_layer()
    nd = ImageDraw.Draw(nodes)
    for cx in centers:
        r = 4.8
        nd.polygon([(px(cx), px(beam_y - r)), (px(cx + r), px(beam_y)), (px(cx), px(beam_y + r)), (px(cx - r), px(beam_y))],
                   fill=(255, 255, 255, 255))
    img = comp(img, nodes)

    # 门内编号与下方标签。
    typo = new_layer()
    td = ImageDraw.Draw(typo)
    f_num = font(BOLD, 15)
    f_top = font(BOLD, 25)
    f_bot = font(REGULAR, 22)
    for i, cx in enumerate(centers):
        td.text((px(cx), px(177)), gate_nums[i], font=f_num, fill=(227, 243, 255, 238), anchor="mt")
        td.text((px(cx), px(290)), gate_names[i][0], font=f_top, fill=(250, 252, 255, 255), anchor="mt")
        td.text((px(cx), px(320)), gate_names[i][1], font=f_bot, fill=(198, 223, 247, 255), anchor="mt")
    # 中心轴最下方极细的装饰刻度线（非数据坐标，无刻度数字），用来收束构图。
    x = 271.0
    while x <= 629:
        major = abs(x - 450) < 30
        td.line([(px(x), px(351)), (px(x), px(351 + (5 if major else 3)))], fill=(154, 206, 247, 70 if major else 52), width=px(1))
        x += 11.0
    img = comp(img, typo)

    # ---------- 精确输出：先 2x → 900x383，再从最终横版裁出方裁 ----------
    pre = img.convert("RGB")
    out = pre.resize((FW, FH), Image.Resampling.LANCZOS)
    return pre, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-root", type=Path, default=ROOT)
    ap.add_argument("--draft", action="store_true", help="保存到草稿子目录，不写最终文件名")
    args = ap.parse_args()
    out_root = args.out_root
    if args.draft:
        (out_root / "draft").mkdir(parents=True, exist_ok=False)
        wide_path = out_root / "draft" / "03-wide.png"
        crop_path = out_root / "draft" / "03-square.png"
        raw2x_path = out_root / "draft" / "03-wide-2x.png"
    else:
        (out_root / "封面").mkdir(parents=True, exist_ok=True)
        (out_root / "制作素材").mkdir(parents=True, exist_ok=True)
        (out_root / "手机预览" / "单张-360px").mkdir(parents=True, exist_ok=True)
        (out_root / "手机预览" / "单张-600px").mkdir(parents=True, exist_ok=True)
        wide_path = out_root / "封面" / "03-物理AI交付-原创机制封面-900x383.png"
        crop_path = out_root / "封面" / "03-物理AI交付-原创机制中央方裁-383x383.png"
        raw2x_path = out_root / "制作素材" / "03-原创机制封面-2x原稿.png"
    pre, img = build()
    # 保存真实 1800x766 超采样原稿，供内部复核制作过程；成品仍为 900x383。
    pre.save(raw2x_path, format="PNG", optimize=False)
    img.save(wide_path, format="PNG", optimize=False)
    img.crop((258, 0, 641, 383)).save(crop_path, format="PNG", optimize=False)
    from PIL import ImageChops
    w = Image.open(wide_path).convert("RGB")
    sq = Image.open(crop_path).convert("RGB")
    assert ImageChops.difference(w.crop((258, 0, 641, 383)), sq).getbbox() is None
    if not args.draft:
        w.resize((360, 153), Image.Resampling.LANCZOS).save(out_root / "手机预览" / "单张-360px" / "03-封面-360px.png")
        w.resize((600, 255), Image.Resampling.LANCZOS).save(out_root / "手机预览" / "单张-600px" / "03-封面-600px.png")
    print(wide_path, crop_path)


if __name__ == "__main__":
    main()
