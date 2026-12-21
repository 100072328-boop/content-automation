#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""C03 v9 body illustrations: three original 1200x760 diagrams in the cold dashboard palette.

All diagrams are original explanatory graphics, not real product screens or measurements.
They carry only the claims stated in the three issue articles. No numeric scores, weights,
rankings, measured latencies or accuracy rates are invented.
"""
from __future__ import annotations

import argparse
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parents[1]
FONT_DIR = WORKSPACE / "work" / "W128_MetaMuse质检返工" / "字体"
BOLD = FONT_DIR / "NotoSansCJKsc-Bold.otf"
REG = FONT_DIR / "NotoSansCJKsc-Regular.otf"
MONO = FONT_DIR / "NotoSansMonoCJKsc-Regular.otf"

S = 2
W, H = 1200, 760

BG = (245, 247, 251)
WHITE = (255, 255, 255)
INK = (23, 41, 64)
SUB = (71, 85, 105)
MUTED = (100, 116, 139)
LINE = (214, 224, 237)
BLUE = (37, 99, 235)
BLUE_DK = (29, 78, 216)
BLUE_DEEP = (30, 58, 138)
ICE = (232, 240, 255)
ICE_EDGE = (199, 216, 246)
TEAL = (38, 138, 130)
TEAL_DK = (15, 91, 87)
TEAL_LIGHT = (227, 243, 240)
TEAL_EDGE = (187, 223, 218)
RED = (217, 72, 86)
RED_DK = (180, 35, 58)
ROSE_LIGHT = (255, 239, 242)
GREY_BG = (241, 245, 250)


def ft(size: float, face: str = "reg") -> ImageFont.FreeTypeFont:
    path = {"bold": BOLD, "reg": REG, "mono": MONO}[face]
    return ImageFont.truetype(str(path), round(size * S))


def rgba(c, a=255):
    return (c[0], c[1], c[2], a) if len(c) == 3 else c


class Art:
    def __init__(self):
        self.im = Image.new("RGBA", (W * S, H * S), BG + (255,))
        self.d = ImageDraw.Draw(self.im, "RGBA")
        # quiet field: very light dotted texture only on the far edge, never carrying data
        for yy in range(30, 112, 12):
            for xx in range(1084, 1164, 12):
                self.d.ellipse(((xx - 1) * S, (yy - 1) * S, (xx + 1) * S, (yy + 1) * S),
                               fill=(37, 99, 235, 38))

    def rr(self, box, r, fill=None, outline=None, width=1):
        self.d.rounded_rectangle(tuple(round(v * S) for v in box), radius=round(r * S),
                                 fill=rgba(fill) if fill is not None else None,
                                 outline=rgba(outline) if outline is not None else None,
                                 width=max(1, round(width * S)))

    def rect(self, box, fill):
        self.d.rectangle(tuple(round(v * S) for v in box), fill=rgba(fill))

    def line(self, pts, fill, width=1.5, joint="curve"):
        self.d.line([(round(x * S), round(y * S)) for x, y in pts], fill=rgba(fill),
                    width=max(1, round(width * S)), joint=joint)

    def ellipse(self, box, fill=None, outline=None, width=1):
        self.d.ellipse(tuple(round(v * S) for v in box),
                       fill=rgba(fill) if fill is not None else None,
                       outline=rgba(outline) if outline is not None else None,
                       width=max(1, round(width * S)))

    def polygon(self, pts, fill):
        self.d.polygon([(round(x * S), round(y * S)) for x, y in pts], fill=rgba(fill))

    def text(self, x, y, s, size, fill=INK, face="reg", anchor="lt"):
        self.d.text((round(x * S), round(y * S)), s, font=ft(size, face),
                    fill=rgba(fill), anchor=anchor)

    def tw(self, s, size, face="reg"):
        return self.d.textlength(s, font=ft(size, face)) / S

    def gradient(self, box, r, c1, c2, horizontal=True):
        x1, y1, x2, y2 = [round(v * S) for v in box]
        w, h = x2 - x1, y2 - y1
        t = np.linspace(0, 1, w, dtype=np.float32)[None, :] if horizontal else np.linspace(0, 1, h, dtype=np.float32)[:, None]
        a = np.asarray(c1, np.float32); b = np.asarray(c2, np.float32)
        arr = np.broadcast_to(a[None, None, :] + (b - a)[None, None, :] * t[:, :, None]
                              if horizontal else
                              a[None, None, :] + (b - a)[None, None, :] * t[:, None, None],
                              (h, w, 3)).astype(np.uint8)
        layer = Image.fromarray(arr, "RGB").convert("RGBA")
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=round(r * S), fill=255)
        layer.putalpha(mask)
        self.im.alpha_composite(layer, (x1, y1))
        self.d = ImageDraw.Draw(self.im, "RGBA")

    def shadow(self, box, r, blur=10, dy=6, alpha=20):
        layer = Image.new("RGBA", self.im.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        x1, y1, x2, y2 = [round(v * S) for v in box]
        d.rounded_rectangle((x1, y1 + dy * S, x2, y2 + dy * S), radius=round(r * S),
                            fill=(24, 42, 70, alpha))
        layer = layer.filter(ImageFilter.GaussianBlur(blur * S))
        self.im = Image.alpha_composite(self.im, layer)
        self.d = ImageDraw.Draw(self.im, "RGBA")

    def finish(self, path: Path) -> None:
        final = self.im.convert("RGB").resize((W, H), Image.Resampling.LANCZOS)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            raise FileExistsError(path)
        final.save(path, "PNG", optimize=True)
        # review copy at 600 CSS pixels: exactly half-size, for legibility checking only
        prev = final.resize((600, 380), Image.Resampling.LANCZOS)
        review = path.with_name(path.stem + "-600px实宽.png")
        if review.exists():
            raise FileExistsError(review)
        prev.save(review, "PNG", optimize=True)
        print(path, path.stat().st_size, "|", review)


def overline(a: Art, s: str) -> None:
    # small blue square + restrained overline; carries the section label, not data
    a.rr((70, 38, 82, 50), 2, fill=BLUE)
    a.text(92, 29, s, 21, BLUE, "bold")


def footer_line(a: Art, first: str, second: str) -> None:
    a.line([(68, 663), (1132, 663)], LINE, 1.3)
    a.text(68, 681, first, 25, (51, 65, 85), "reg")
    a.text(68, 719, second, 23, MUTED, "reg")


def draw_01(out: Path) -> None:
    a = Art()
    overline(a, "业务验收 / 四层框架")
    a.text(67, 62, "四层验收，不只是一个总分", 51, INK, "bold")
    a.text(69, 128, "先过红线，再把质量、核验成本与资源投入放在一起判断", 28, SUB, "reg")

    rows = [
        dict(y=188, h=101, fill=None, c1=(18, 36, 57), c2=(28, 60, 92),
             num="01", numc=(124, 161, 204, 225), title="关键错误", tcol=WHITE,
             desc="触发即不得进入后续业务流程", dcol=(212, 226, 243)),
        dict(y=300, h=92, fill=ICE, border=ICE_EDGE, num="02", numc=(37, 99, 235, 200),
             title="基本质量", tcol=INK, desc="准确性 / 信息完整性 / 交付规范", dcol=(33, 60, 96)),
        dict(y=403, h=92, fill=TEAL_LIGHT, border=TEAL_EDGE, num="03", numc=(38, 138, 130, 210),
             title="核验成本", tcol=TEAL_DK, desc="人工复查 / 纠错 / 返工时间", dcol=(22, 73, 68)),
        dict(y=506, h=99, fill=None, c1=(37, 99, 235), c2=(29, 78, 216), num="04", numc=(190, 216, 255, 240),
             title="资源投入", tcol=WHITE, desc="模型 / 思考档位 / 定制方案", dcol=(229, 240, 255)),
    ]
    for r in rows:
        box = (70, r["y"], 1130, r["y"] + r["h"])
        if r.get("fill"):
            a.rr(box, 15, fill=r["fill"], outline=r["border"], width=1.4)
        else:
            a.shadow(box, 15, blur=9, dy=5, alpha=24)
            a.gradient(box, 15, r["c1"], r["c2"])
        a.text(94, r["y"] + 16, r["num"], 48, r["numc"], "bold")
        a.text(186, r["y"] + (12 if r["h"] > 97 else 10), r["title"], 35, r["tcol"], "bold")
        a.text(186 if r["h"] < 98 else 186, r["y"] + (54 if r["h"] > 97 else 50),
               r["desc"], 28 if r["h"] < 98 else 27, r["dcol"], "reg")

    # red hard-gate badge lives only in row 1 and is not a score.
    a.rr((900, 211, 1104, 267), 12, fill=RED)
    a.text(1002, 221, "一票否决", 32, WHITE, "bold", anchor="mt")
    # cost/benefit emphasis inside the investment row
    a.text(862, 548, "成本  ↔  质量收益", 28, (167, 243, 208), "bold")
    footer_line(a, "关系：关键错误设闸门；基本质量、核验成本与资源投入需要一起权衡。",
                "依据正文“四层业务验收框架”归纳｜纯示意：无数值、比例、权重或模型排名。")
    a.finish(out / "01-四层业务验收框架.png")


def frame_icon(a: Art, x: float, y: float, w: float, h: float, state: str, dim: bool = False) -> None:
    """An explicitly abstract screen placeholder for the time-sequence diagram.

    state: 'before' | 'change' | 'after'. No text and no imitation of any product UI.
    """
    if dim:
        fill = (247, 249, 252, 255); edge = (191, 204, 220, 255); bar = (166, 180, 198, 255)
        accent = (203, 211, 222, 255)
    else:
        fill = (255, 255, 255, 255); edge = (175, 191, 211, 255); bar = (172, 190, 212, 255)
        accent = BLUE
    a.rr((x, y, x + w, y + h), 10, fill=fill, outline=edge, width=1.4)
    # browser-like chrome without brand marks
    a.rr((x + 10, y + 9, x + 19, y + 18), 4, fill=(172, 190, 212, 255) if not dim else bar)
    a.line([(x + 25, y + 14), (x + w - 12, y + 14)], bar, 2.3)
    # content placeholders
    a.rr((x + 11, y + 28, x + w * 0.58, y + 36), 3, fill=INK if not dim else (122, 141, 164, 255))
    a.rr((x + 11, y + 42, x + w * 0.76, y + 48), 3, fill=bar)
    # button / clicked state
    bx1, by1 = x + 12, y + h - 20
    bx2, by2 = x + 55, y + h - 9
    if state == "before":
        a.rr((bx1, by1, bx2, by2), 5, fill=RED if not dim else accent)
    elif state == "change":
        # cursor-like ring shows the click; teal button shows the resulting state
        a.rr((bx1, by1, bx2, by2), 5, fill=TEAL)
        a.ellipse((bx1 + 19, by1 - 6, bx1 + 35, by1 + 10), outline=(23, 41, 64, 235), width=1.8)
        a.line([(bx1 + 32, by1 + 8), (bx1 + 44, by1 + 21)], (23, 41, 64, 235), 2.3)
    else:
        a.rr((bx1, by1, bx2, by2), 5, fill=TEAL if not dim else accent)
    a.rr((x + w - 36, y + h - 20, x + w - 12, y + h - 9), 5, fill=(222, 231, 241, 255) if not dim else (237, 241, 246, 255))


def arrow(a: Art, x1: float, x2: float, y: float, color, width=2.0) -> None:
    a.line([(x1, y), (x2 - 10, y)], color, width)
    a.polygon([(x2, y), (x2 - 12, y - 6), (x2 - 12, y + 6)], color)


def draw_02(out: Path) -> None:
    a = Art()
    overline(a, "实时 AI / 机制方案对照")
    a.text(67, 62, "两种观察，差别发生在说话时", 48, INK, "bold")
    a.text(69, 125, "依据 Google、OpenAI 官方功能描述整理｜官方描述 ≠ 实测表现", 25, SUB, "reg")

    # --- A: hypothesis: the answer only uses the frame from before speech ------------------
    a.shadow((64, 166, 1136, 366), 20, blur=12, dy=5, alpha=18)
    a.rr((64, 166, 1136, 366), 20, fill=WHITE, outline=LINE, width=1.2)
    a.rr((88, 182, 122, 216), 7, fill=GREY_BG, outline=(184, 196, 213), width=1.2)
    a.text(105, 186, "A", 27, (71, 85, 105), "bold", anchor="mt")
    a.text(137, 180, "假设：只依据开口前的一帧", 31, (51, 65, 85), "bold")
    a.text(648, 188, "之后画面变了，也不会更新这次判断依据", 23, MUTED, "reg")

    frame_icon(a, 94, 226, 134, 63, "before")
    arrow(a, 242, 302, 260, (148, 163, 184), 2.2)
    frame_icon(a, 316, 226, 134, 63, "after", dim=True)
    a.text(94, 294, "开口前的一帧", 22, SUB, "reg")
    a.text(316, 294, "后来的变化：未读入", 22, MUTED, "reg")
    # speech band remains active but tied only to old frame
    a.rr((94, 324, 1102, 356), 12, fill=(237, 243, 250))
    a.text(112, 330, "语音继续输出，但只依据开口前的那一帧", 23, (51, 65, 85), "reg")

    # --- B: mechanism direction: observation continues while speaking ----------------------
    a.shadow((64, 381, 1136, 654), 20, blur=12, dy=5, alpha=18)
    a.rr((64, 381, 1136, 654), 20, fill=WHITE, outline=LINE, width=1.2)
    a.rr((88, 397, 122, 431), 7, fill=TEAL)
    a.text(105, 401, "B", 27, WHITE, "bold", anchor="mt")
    a.text(137, 395, "说话期间持续观察", 31, TEAL_DK, "bold")
    a.text(453, 403, "画面变化仍进入感知；能否及时调整，需要另测", 23, (15, 91, 87), "reg")

    # three abstract states, from left to right
    frame_icon(a, 94, 450, 128, 65, "before")
    frame_icon(a, 305, 450, 128, 65, "change")
    frame_icon(a, 516, 450, 128, 65, "after")
    a.text(94, 519, "共享的画面", 21, TEAL_DK, "reg")
    a.text(305, 519, "用户点击：画面变化", 21, TEAL_DK, "reg")
    a.text(516, 519, "界面新状态", 21, TEAL_DK, "reg")
    for x in (236, 447):
        arrow(a, x, x + 54, 482, (38, 138, 130, 205), 2.1)

    # observation rail spans the same interval as speech
    a.rr((94, 553, 1102, 583), 15, fill=(215, 240, 236))
    # The rail is a filled band; draw the arrow strictly in the empty gap.
    # Do not draw a line through either text label.
    a.line([(542, 568), (632, 568)], TEAL, 2.4)
    a.polygon([(646, 568), (632, 561), (632, 575)], TEAL)
    a.ellipse((108, 562, 120, 574), fill=TEAL)
    a.text(132, 558, "持续观察（示意）：画面仍在输入", 22, TEAL_DK, "bold")
    a.text(779, 558, "变化发生在说话期间", 22, TEAL_DK, "bold")
    # event marker touching the observation rail
    a.line([(658, 513), (658, 567)], (38, 138, 130, 160), 1.8)
    a.ellipse((651, 561, 665, 575), fill=TEAL)

    # speech rail: still active, while correction is not guaranteed by perception alone
    a.rr((94, 595, 1102, 638), 14, fill=BLUE)
    a.text(112, 601, "语音输出：助手仍在讲解", 25, WHITE, "reg")
    a.text(646, 601, "感知基础  ≠  必然及时纠正", 25, (202, 224, 255), "bold")
    footer_line(a, "示意不表示实测时延、准确率或必然纠正；界面图形为原创抽象占位，不代表真实产品页面。",
                "A 为依据正文假设绘制的对照；B 对应官方功能描述所指的持续观察机制。")
    a.finish(out / "02-说话时仍观察机制.png")


def draw_03(out: Path) -> None:
    a = Art()
    overline(a, "物理 AI / 部署评价")
    # title with red hard-boundary marker
    a.text(67, 59, "能演示", 51, INK, "bold")
    x = 67 + a.tw("能演示", 51, "bold") + 16
    a.text(x, 59, "≠", 51, RED, "bold")
    x2 = x + a.tw("≠", 51, "bold") + 16
    a.text(x2, 59, "能交付", 51, INK, "bold")
    a.text(69, 127, "物理 AI 部署：四个维度，分别核对证据", 29, SUB, "reg")

    cards = [
        dict(x=70, accent=BLUE, num="01", head=["操作方式", "自主程度"], question=["是谁在操作？"],
             notes=["远程操作演示", "≠ 自主作业", "看人工介入程度"]),
        dict(x=347, accent=TEAL, num="02", head=["环境适配"], question=["换个场景", "还稳吗？"],
             notes=["道路规则与交通", "环境仍需适配验证", "还须适配当地交通"]),
        dict(x=624, accent=INK, num="03", head=["运行可靠性"], question=["能连续运行吗？"],
             notes=["连续作业稳定性", "人工干预频率", "还要看维护成本"]),
        dict(x=901, accent=RED, num="04", head=["实际交付条件"], question=["走到哪一步？"],
             notes=["新品发布、路测", "不等于商业交付", "别推断可常态使用"]),
    ]
    y0, y1 = 184, 612
    for c in cards:
        x = c["x"]
        w = 230
        a.shadow((x, y0, x + w, y1), 17, blur=12, dy=5, alpha=20)
        a.rr((x, y0, x + w, y1), 17, fill=WHITE, outline=LINE, width=1.3)
        # top accent strip clipped via inner rounded badge
        a.rr((x + 22, y0 + 22, x + 84, y0 + 63), 9, fill=c["accent"])
        a.text(x + 53, y0 + 27, c["num"], 25, WHITE, "bold", anchor="mt")
        # heading block; card 1 is deliberately two lines, all start at same top
        yy = y0 + 85
        for ln in c["head"]:
            a.text(x + 22, yy, ln, 30, INK, "bold")
            yy += 39
        # question block starts at fixed y to keep rhythm, with a thin rule above
        qy = y0 + 176
        a.line([(x + 22, qy - 14), (x + w - 22, qy - 14)], (214, 224, 237), 1.2)
        a.text(x + 22, qy + 2, "先问", 19, c["accent"], "bold")
        yy = qy + 30
        for q in c["question"]:
            a.text(x + 22, yy, q, 25, (51, 65, 85), "bold")
            yy += 33
        # evidence notes begin below question block
        ny = y0 + 282
        a.line([(x + 22, ny - 10), (x + w - 22, ny - 10)], (214, 224, 237), 1.2)
        a.text(x + 22, ny + 3, "核验什么", 19, c["accent"], "bold")
        yy = ny + 33
        for j, n in enumerate(c["notes"]):
            if j == 1 and n.startswith("≠"):
                a.text(x + 22, yy, n, 24, RED_DK, "bold")
            elif j == 1 and n.startswith("环境") or j == 1 and n.startswith("不等于") or j == 1 and n.startswith("别"):
                a.text(x + 22, yy, n, 23, c["accent"] if c["accent"] != INK else INK, "bold")
            else:
                a.text(x + 22, yy, n, 23 if len(n) >= 8 else 24, (51, 65, 85), "reg")
            yy += 32
    footer_line(a, "四列是四类核验问题，不是成熟度评分；不同企业、不同阶段的证据要分别核对。",
                "依据正文中的机器人、自动驾驶案例与部署评价框架归纳｜纯示意，不含虚构数据或结论。")
    a.finish(out / "03-物理AI部署四维.png")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ns = ap.parse_args()
    out = Path(ns.out)
    draw_01(out)
    draw_02(out)
    draw_03(out)


if __name__ == "__main__":
    main()
