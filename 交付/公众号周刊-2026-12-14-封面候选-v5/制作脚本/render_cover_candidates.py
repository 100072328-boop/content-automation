#!/usr/bin/env python3
"""v5 三篇封面：每篇两种实质不同构思的候选稿（纯本地原创编辑示意）。"""
from __future__ import annotations
import math
from pathlib import Path
from PIL import Image
from render_lib import *

V5 = Path(__file__).resolve().parents[1]
OUT = V5 / "候选比较" / "终审候选"


def cover01a():
    a = Art(900, 383, PAPER)
    # left margin: giant ghost index and archival microtype
    a.text((39, 172), "01", 214, (24, 27, 25, 18), "bold", "la")
    label(a, 62, 45, "01", "ACCEPTANCE GATE", MUTED, 190)
    # right field: warm print registration / score field that terminates at the gate
    halftone(a, (690, 0, 900, 245), spacing=9, max_r=2.5, color=RED, alpha=42, cx=735, cy=65, radius=250)
    a.text((852, 45), "VETO", 62, (236, 75, 50, 42), "bold", "ra")
    a.line(((700, 343), (824, 343)), (24, 27, 25, 90), 1.2)
    a.text((700, 350), "不参与加权", 13, (24, 27, 25, 150), "reg")
    # headline: all inside central crop
    a.text((282, 35), "先过闸门", 55, INK, "bold")
    a.text((282, 96), "再谈分", 55, RED_DARK, "bold")
    a.text((285, 166), "一票否决先于质量评分", 15, (24, 27, 25, 175), "reg")
    # four quality bands streaming toward the gate (no numbers)
    bands = [(205, BLUE), (222, GOLD), (239, CYAN), (256, TEAL)]
    for yy, col in bands:
        pts = [(226, yy + 4), (300, yy - 2), (390, yy + 3), (460, yy), (510, yy + 1)]
        a.line(pts, (24, 27, 25, 75), 9)
        a.line(pts, col, 8)
    # ghost direction ticks on the left
    for xx in range(236, 510, 27):
        a.line(((xx, 268), (xx, 277)), (24, 27, 25, 80), 1)
    # giant gate, physical paper slab
    a.shadow((505, 129, 599, 350), 18, blur=9, dx=8, dy=8, alpha=74)
    a.gradient_rr((505, 128, 598, 348), 18, RED, RED_DARK, outline=INK, owidth=1.1)
    a.rr((512, 136, 590, 339), 12, outline=(255, 239, 218, 90), width=1)
    for txt, yy in (("关键", 151), ("错误", 188), ("一票", 250), ("否决", 287)):
        a.text((551, yy), txt, 26, PAPER_LIGHT, "bold", "ma")
    a.line(((526, 236), (576, 236)), (255, 239, 218, 210), 1.5)
    # small stop mark below the gate
    a.polygon([(551, 358), (543, 348), (551, 351), (559, 348)], RED_DARK)
    register_marks(a)
    return a.finish(OUT / "01-A-闸门前置.png", seed=501)


def cover01b():
    a = Art(900, 383, PAPER)
    label(a, 58, 45, "01", "FOUR-LEVEL ACCEPTANCE", MUTED, 190)
    halftone(a, (0, 200, 250, 383), spacing=10, max_r=2.0, color=GOLD, alpha=48, cx=115, cy=360, radius=210)
    a.text((36, 215), "01", 160, (24, 27, 25, 22), "bold")
    a.text((282, 30), "四层验收", 47, INK, "bold")
    a.text((282, 88), "不是一张总分", 38, RED_DARK, "bold")
    # four offset slabs
    layers = [
        # y, x0, x1, top colour, bottom colour, text colour, number, name
        (284, 315, 608, (23, 76, 70), (11, 47, 46), PAPER_LIGHT, "04", "资源投入"),
        (238, 326, 617, (124, 172, 172), (86, 145, 145), INK, "03", "核验成本"),
        (192, 304, 600, GOLD_LIGHT, GOLD, INK, "02", "基本质量"),
        (146, 316, 612, RED, (180, 49, 37), PAPER_LIGHT, "01", "关键错误  ×"),
    ]
    for yy, x0, x1, c1, c2, tc, no, name in layers:
        a.shadow((x0, yy, x1, yy + 43), 9, blur=4, dx=3, dy=3, alpha=50)
        a.gradient_rr((x0, yy, x1, yy + 43), 9, c1, c2, outline=(24, 27, 25, 70), owidth=0.8)
        a.text((x0 + 17, yy + 9), no, 19, tc, "mono")
        a.text((x0 + 60, yy + 6), name, 22, tc, "bold")
        # small perforation dots
        for dx in range(0, 5):
            a.ellipse((x1 - 32 + dx * 5, yy + 19, x1 - 29 + dx * 5, yy + 22), fill=(255, 255, 255, 75))
    a.text((315, 340), "先看红线，再看质量、核验成本与资源投入", 13, (24, 27, 25, 175), "reg")
    register_marks(a)
    return a.finish(OUT / "01-B-四层织构.png", seed=502)


def cover02a():
    a = Art(900, 383, PAPER)
    label(a, 60, 45, "02", "REALTIME / CONCURRENT", MUTED, 190)
    halftone(a, (666, 12, 900, 290), spacing=10, max_r=2.2, color=TEAL, alpha=42, cx=780, cy=142, radius=190)
    a.text((727, 177), "02", 168, (24, 27, 25, 20), "bold")
    # headline inside center safe width
    a.text((281, 28), "说话时", 51, INK, "bold")
    a.text((281, 86), "仍在看", 51, TEAL, "bold")
    # continuous cyan frame path (behind cards)
    scan = smooth_path([(226, 216), (316, 225), (412, 211), (507, 221), (602, 208), (700, 217)], samples=22)
    a.line(scan, (79, 171, 174, 90), 7)
    a.line(scan, CYAN, 3)
    a.polygon([(711, 216), (695, 210), (700, 217), (696, 225)], CYAN)
    # three abstract UI frames: state moves across them
    ui_frame(a, 260, 174, 112, 86, variant=0, accent=RED)
    ui_frame(a, 386, 160, 112, 86, variant=1, accent=RED)
    ui_frame(a, 512, 172, 112, 86, variant=2, accent=RED)
    a.text((270, 153), "画面输入", 14, TEAL, "reg")
    a.text((270, 307), "语音输出", 14, RED_DARK, "reg")
    # orange voice continues uninterrupted across the same time span
    pts = [(158 + i * 10, 294 + 8 * math.sin(i / 2.1) + 3 * math.sin(i / 0.9)) for i in range(61)]
    a.line([(x, y + 2) for x, y in pts], (24, 27, 25, 44), 10)
    a.line(pts, RED, 7)
    # shared-time ticks linking frames and voice
    for xx in (316, 442, 568):
        a.line(((xx, 252), (xx, 329)), (24, 27, 25, 80), 1.1)
        a.ellipse((xx - 3.2, 291.5, xx + 3.2, 297.9), fill=RED)
    # small concurrency bracket + microcaption
    a.line(((358, 325), (358, 332), (514, 332), (514, 325)), (24, 27, 25, 125), 1.3)
    a.text((367, 337), "同一时刻：画面变化，语音不停", 13, (24, 27, 25, 175), "reg")
    register_marks(a)
    return a.finish(OUT / "02-A-双流并行.png", seed=503)


def cover02b():
    a = Art(900, 383, PAPER)
    label(a, 60, 45, "02", "PERCEPTION LOOP", MUTED, 190)
    halftone(a, (690, 0, 900, 250), spacing=10, max_r=2.1, color=GOLD, alpha=42, cx=792, cy=92, radius=185)
    a.text((282, 29), "一次看见", 42, INK, "bold")
    a.text((282, 79), "≠ 持续观察", 42, RED_DARK, "bold")
    # orbit traces, then abstract frames placed around it
    a.ellipse((300, 156, 582, 336), outline=(18, 75, 71, 60), width=3)
    a.ellipse((318, 173, 564, 319), outline=(79, 171, 174, 110), width=1.5)
    # four cards around one shared loop, all inside the centre-safe area
    ui_frame(a, 383, 165, 92, 68, variant=0, accent=RED)
    ui_frame(a, 512, 219, 92, 68, variant=1, accent=RED)
    ui_frame(a, 382, 302, 92, 68, variant=2, accent=RED)
    ui_frame(a, 292, 222, 92, 68, variant=1, accent=RED)
    # continuous orange voice loop; it never terminates at a frame
    ring = []
    for i in range(0, 361, 3):
        rad = math.radians(i)
        rx = 155 + 5 * math.sin(i / 15)
        ry = 82 + 5 * math.sin(i / 11)
        ring.append((436 + rx * math.cos(rad), 246 + ry * math.sin(rad)))
    a.line(ring, RED, 4)
    a.polygon([(596, 251), (582, 242), (586, 256)], RED_DARK)
    # small centre label in the hole between four frames
    a.text((436, 235), "看", 20, TEAL, "bold", "ma")
    a.text((436, 259), "不停", 16, TEAL, "bold", "ma")
    register_marks(a)
    return a.finish(OUT / "02-B-感知轨道.png", seed=504)

def _arch(a: Art, box, colour, hole=PAPER, radius=28, thick=0):
    a.shadow(box, radius, blur=5, dx=3, dy=4, alpha=48)
    a.rr(box, radius, fill=colour)
    x0, y0, x1, y1 = box
    inset = thick or 10
    a.rr((x0 + inset, y0 + inset, x1 - inset, y1 + 2), radius - inset, fill=hole)


def cover03a():
    a = Art(900, 383, PAPER)
    label(a, 60, 45, "03", "FIELD PROOF", MUTED, 190)
    halftone(a, (654, 0, 900, 250), spacing=10, max_r=2.3, color=RED, alpha=42, cx=760, cy=65, radius=210)
    a.text((748, 152), "04", 166, (24, 27, 25, 18), "bold")
    # headline inside central safe area
    a.text((282, 29), "过了演示", 44, INK, "bold")
    a.text((282, 81), "还有四道门", 44, TEAL, "bold")
    # the four gates, increasing in force; no company logos/products
    _arch(a, (297, 193, 359, 339), TEAL, radius=30, thick=10)
    _arch(a, (375, 185, 439, 339), GOLD, radius=31, thick=10)
    _arch(a, (455, 175, 519, 339), BLUE, radius=31, thick=10)
    a.shadow((534, 150, 619, 340), 23, blur=6, dx=4, dy=5, alpha=55)
    a.gradient_rr((534, 150, 619, 340), 23, RED, RED_DARK)
    # embedded door labels (pale panels so text can live on the paper)
    for (cx, yy, word, col) in [(328, 300, "操作", TEAL), (407, 300, "适配", (144, 99, 20)), (487, 300, "可靠", BLUE)]:
        a.rr((cx - 24, yy, cx + 24, yy + 26), 5, fill=PAPER, outline=(24, 27, 25, 45), width=0.7)
        a.text((cx, yy + 3), word, 17, col, "bold", "ma")
    a.vtext(576.5, 240, "交付", 24, PAPER_LIGHT, "bold", 1.1)
    a.line(((548, 228), (605, 228)), (255, 239, 218, 135), 1)
    a.line(((548, 302), (605, 302)), (255, 239, 218, 135), 1)
    # path: moves through the first three openings, stops before the closed red gate
    route = [(232, 292), (280, 288), (328, 280), (367, 281), (407, 280), (446, 281), (487, 280), (527, 280)]
    a.line(route, (24, 27, 25, 70), 9)
    a.line(route, GOLD_LIGHT, 7)
    a.polygon([(536, 280), (521, 270), (521, 290)], RED_DARK)
    a.ellipse((226, 286.5, 237, 297.5), fill=INK)
    a.text((229, 307), "DEMO", 11, (24, 27, 25, 160), "mono")
    a.text((630, 345), "路测 ≠ 商业交付", 12, (24, 27, 25, 165), "reg", "ra")
    register_marks(a)
    return a.finish(OUT / "03-A-四重门槛.png", seed=505)


def cover03b():
    a = Art(900, 383, PAPER)
    label(a, 60, 45, "03", "FROM DEMO TO DELIVERY", MUTED, 190)
    halftone(a, (0, 0, 240, 150), spacing=10, max_r=1.9, color=CYAN, alpha=42, cx=80, cy=45, radius=180)
    a.text((282, 29), "从演示", 47, INK, "bold")
    a.text((282, 84), "到交付", 47, TEAL, "bold")
    a.text((285, 145), "四类证据，分别核验", 14, (24, 27, 25, 170), "reg")
    # two banks separated by a real gap; four evidence lines span it
    a.shadow((292, 274, 407, 335), 5, blur=5, dx=3, dy=4, alpha=45)
    a.rr((292, 274, 407, 335), 5, fill=TEAL_DARK)
    a.shadow((519, 274, 632, 335), 5, blur=5, dx=3, dy=4, alpha=45)
    a.rr((519, 274, 632, 335), 5, fill=RED_DARK)
    a.text((350, 290), "演示", 28, PAPER_LIGHT, "bold", "ma")
    a.text((576, 290), "交付", 28, PAPER_LIGHT, "bold", "ma")
    # four parallel taut lines = four checks, not a stacked score
    cols = [GOLD, CYAN, TEAL, RED]
    for i, (yy, col) in enumerate(zip([205, 217, 229, 241], cols)):
        a.line(((284, yy), (632, yy)), (24, 27, 25, 75), 5)
        a.line(((284, yy), (632, yy)), col, 3)
        a.ellipse((280 - 4, yy - 4, 280 + 4, yy + 4), fill=col)
        a.ellipse((636 - 4, yy - 4, 636 + 4, yy + 4), fill=col)
    # tiny hanging key beneath the lines, within crop
    a.text((292, 250), "操作方式 / 环境适配 / 运行可靠性 / 实际交付条件", 12, (24, 27, 25, 180), "reg")
    # ghost arch behind right bank
    a.arc((478, 150, 676, 348), 195, 345, (24, 27, 25, 38), 14)
    # left side typographic atom
    a.text((53, 253), "04", 112, (24, 27, 25, 35), "bold")
    a.text((58, 347), "EVIDENCE, NOT A SCORE", 11, (24, 27, 25, 145), "mono")
    register_marks(a)
    return a.finish(OUT / "03-B-四线成桥.png", seed=506)


if __name__ == "__main__":
    OUTPUTS = [cover01a, cover01b, cover02a, cover02b, cover03a, cover03b]
    for fn in OUTPUTS:
        p = fn()
        print("created", p)
