#!/usr/bin/env python3
"""v5 正文配图（较大字版）：三张 1200×760 原创编辑示意，采用与封面相同的纸感、油墨和限定色。
全部为原创抽象表达：不画具体公司产品、不伪造真实界面、不含数值型评分。
"""
from __future__ import annotations
import argparse
from pathlib import Path
from render_lib import *
from render_lib import _rgba

V5 = Path(__file__).resolve().parents[1]


def caption(a: Art, y: int, lines, x=68):
    for i, (s, col, size) in enumerate(lines):
        a.text((x, y + i * 34), s, size, col, "reg")


def draw_body01(save: Path):
    a = Art(1200, 760, PAPER)
    label(a, 68, 35, "01", "ACCEPTANCE / FOUR LAYERS", MUTED, 190)
    halftone(a, (960, 20, 1170, 190), spacing=10, max_r=2.0, color=RED, alpha=34, cx=1080, cy=72, radius=180)
    a.text((68, 55), "四层验收，不只是一个总分", 56, INK, "bold")
    a.text((70, 131), "先看红线，再看质量、核验成本与资源投入", 28, (24, 27, 25, 185), "reg")
    # stage labels / thin axis
    a.line(((113, 219), (113, 618)), (24, 27, 25, 100), 2)
    a.polygon([(113, 636), (105, 616), (121, 616)], (24, 27, 25, 145))
    a.vtext(82, 253, "逐层考察", 20, (24, 27, 25, 120), "mono", 1.17)
    # row 1: hard gate
    y1 = 196
    a.shadow((150, y1, 1128, y1 + 110), 13, blur=6, dx=4, dy=6, alpha=50)
    a.gradient_rr((150, y1, 1128, y1 + 110), 13, (38, 43, 39), (18, 22, 20))
    a.text((170, y1 + 11), "01", 70, (255, 246, 231, 42), "bold")
    a.text((279, y1 + 16), "关键错误", 37, PAPER_LIGHT, "bold")
    a.text((281, y1 + 65), "触发即不得进入后续业务流程", 26, (244, 235, 220, 220), "reg")
    a.shadow((946, y1 + 14, 1105, y1 + 96), 11, blur=4, dx=3, dy=4, alpha=60)
    a.gradient_rr((946, y1 + 14, 1105, y1 + 96), 11, RED, RED_DARK)
    a.text((1025.5, y1 + 22), "一票否决", 32, PAPER_LIGHT, "bold", "ma")
    a.text((1025.5, y1 + 66), "ADMISSION GATE", 12, (255, 239, 220, 190), "mono", "ma")
    # row 2
    y2 = 314
    a.shadow((150, y2, 1128, y2 + 94), 13, blur=6, dx=4, dy=6, alpha=42)
    a.gradient_rr((150, y2, 1128, y2 + 94), 13, (208, 225, 216), (164, 199, 188))
    a.text((170, y2 + 3), "02", 70, (18, 75, 71, 40), "bold")
    a.text((279, y2 + 13), "基本质量", 36, TEAL_DARK, "bold")
    a.text((506, y2 + 24), "准确性   /   信息完整性   /   交付规范", 31, (20, 52, 48, 235), "reg")
    # row 3
    y3 = 416
    a.shadow((150, y3, 1128, y3 + 88), 13, blur=6, dx=4, dy=6, alpha=40)
    a.gradient_rr((150, y3, 1128, y3 + 88), 13, GOLD_LIGHT, GOLD)
    a.text((170, y3 + 0), "03", 70, (70, 48, 12, 36), "bold")
    a.text((279, y3 + 8), "核验成本", 36, (50, 37, 13), "bold")
    a.text((506, y3 + 17), "人工复查   /   纠错   /   返工时间", 31, (48, 37, 14, 235), "reg")
    # row 4
    y4 = 512
    a.shadow((150, y4, 1128, y4 + 109), 13, blur=6, dx=4, dy=6, alpha=48)
    a.gradient_rr((150, y4, 1128, y4 + 109), 13, (18, 80, 76), (10, 46, 45))
    a.text((170, y4 + 7), "04", 70, (255, 246, 231, 40), "bold")
    a.text((279, y4 + 12), "资源投入", 37, PAPER_LIGHT, "bold")
    a.text((281, y4 + 60), "模型   /   思考档位   /   定制方案", 29, (234, 230, 211, 225), "reg")
    a.text((760, y4 + 60), "成本  ↔  质量收益", 29, (235, 193, 105), "bold")
    # mini legend tags at foot
    caption(a, 645, [
        ("关系：关键错误设闸门；基本质量、核验成本与资源投入需要一起权衡。", (24, 27, 25, 205), 24),
        ("依据正文四层业务验收框架归纳｜纯示意，无数值、比例、权重或模型排名。", (24, 27, 25, 145), 21),
    ], x=68)
    # side registration chip
    a.rr((68, 614, 88, 634), 4, outline=(24, 27, 25, 115), width=1)
    register_marks(a)
    return a.finish(save, seed=701)


def _ghost_frame(a: Art, x, y, w, h, label_text="画面已变"):
    a.rr((x, y, x + w, y + h), 12, fill=(247, 243, 233, 120), outline=(114, 106, 94, 135), width=2)
    a.line(((x + 15, y + 24), (x + w - 18, y + 24)), (114, 106, 94, 105), 5)
    a.line(((x + 15, y + 44), (x + w * .6, y + 44)), (114, 106, 94, 80), 4)
    a.line(((x + 15, y + h - 21), (x + w - 25, y + h - 21)), (114, 106, 94, 80), 4)
    a.text((x + w / 2, y + h + 5), label_text, 20, (114, 106, 94), "reg", "ma")


def draw_body02(save: Path):
    a = Art(1200, 760, PAPER)
    label(a, 68, 35, "02", "TWO TIME-ARROWS / MECHANISM", MUTED, 190)
    halftone(a, (952, 5, 1180, 190), spacing=10, max_r=2.1, color=GOLD, alpha=38, cx=1060, cy=70, radius=190)
    a.text((68, 55), "两种观察，差别发生在说话时", 54, INK, "bold")
    a.text((70, 128), "官方功能描述指向的机制变化；不是产品截图或实测结果", 26, (24, 27, 25, 180), "reg")
    # ---- A: snapshot only ----
    ya = 181
    a.rr((68, ya, 112, ya + 44), 9, fill=(238, 232, 217), outline=(114, 106, 94, 130), width=1.2)
    a.text((90, ya + 2), "A", 34, (114, 106, 94), "bold", "ma")
    a.text((132, ya + 1), "只在开口前看一次", 34, (64, 62, 56), "bold")
    a.text((505, ya + 7), "后来发生变化，判断依据却停在旧帧", 24, (64, 62, 56, 220), "reg")
    # timeline A
    a.line(((230, ya + 72), (489, ya + 72)), (114, 106, 94, 120), 2)
    a.polygon([(502, ya + 72), (485, ya + 64), (485, ya + 80)], (114, 106, 94, 170))
    ui_frame(a, 96, ya + 51, 126, 82, variant=0, accent=RED)
    _ghost_frame(a, 520, ya + 51, 126, 82, label_text="后来的变化：未读入")
    a.text((96, ya + 141), "开口前的一帧", 20, (64, 62, 56), "reg")
    a.text((758, ya + 66), "画面已经变化，", 24, (114, 106, 94), "reg")
    a.text((758, ya + 100), "但不在这次判断的输入里。", 24, (114, 106, 94), "reg")
    a.rr((96, ya + 173, 1120, ya + 215), 21, fill=(213, 187, 141, 110), outline=(114, 106, 94, 95), width=1.2)
    a.text((116, ya + 179), "语音继续输出，但只依据开口前的一帧", 24, (85, 70, 49), "reg")
    # ---- B: perception continues ----
    yb = 412
    a.rr((68, yb, 112, yb + 44), 9, fill=(199, 222, 213), outline=(18, 75, 71, 150), width=1.2)
    a.text((90, yb + 2), "B", 34, TEAL, "bold", "ma")
    a.text((132, yb + 1), "说话期间持续观察", 34, TEAL_DARK, "bold")
    a.text((448, yb + 7), "画面变化仍进入感知；是否及时调整，需要另测", 24, (18, 75, 71, 230), "reg")
    # three frames showing one abstract state change
    ui_frame(a, 96, yb + 54, 126, 80, variant=0, accent=RED)
    ui_frame(a, 308, yb + 54, 126, 80, variant=1, accent=RED)
    ui_frame(a, 520, yb + 54, 126, 80, variant=2, accent=RED)
    a.text((96, yb + 141), "共享的画面", 20, TEAL_DARK, "reg")
    a.text((308, yb + 141), "用户提前点击：变化", 20, TEAL_DARK, "reg")
    a.text((520, yb + 141), "界面新状态", 20, TEAL_DARK, "reg")
    for x in (241, 453):
        a.line(((x, yb + 94), (x + 38, yb + 94)), (18, 75, 71, 155), 2.2)
        a.polygon([(x + 50, yb + 94), (x + 34, yb + 86), (x + 34, yb + 102)], (18, 75, 71, 185))
    # continuous cyan observation rail: same span as speech
    a.line(((96, yb + 182), (1120, yb + 182)), (79, 171, 174, 105), 19)
    a.line(((96, yb + 182), (1120, yb + 182)), CYAN, 4)
    a.polygon([(1137, yb + 182), (1116, yb + 172), (1116, yb + 192)], CYAN)
    a.text((768, yb + 153), "持续观察（示意）", 20, TEAL_DARK, "reg")
    # change event reaches perception while speech continues
    a.line(((599, yb + 136), (599, yb + 203)), (18, 75, 71, 190), 2.2)
    a.ellipse((593, yb + 177, 605, yb + 189), fill=CYAN)
    a.text((616, yb + 190), "变化落在说话期间", 20, TEAL_DARK, "reg")
    # speech bar continues through the whole moment
    a.rr((96, yb + 219, 1120, yb + 263), 22, fill=RED)
    a.text((116, yb + 226), "语音输出：助手正在讲解，尚未停下", 24, PAPER_LIGHT, "reg")
    a.text((686, yb + 228), "感知基础  ≠  必然及时纠正", 21, (255, 226, 200), "bold")
    # footnote strip
    a.line(((68, 692), (1132, 692)), (24, 27, 25, 68), 1)
    a.text((68, 698), "依据Google、OpenAI官方功能描述整理｜示意为非实测场景：不表示时延、准确率或必然纠错。", 20, (24, 27, 25, 155), "reg")
    a.text((68, 728), "界面图形为原创抽象占位，不代表任何真实产品页面。", 19, (24, 27, 25, 130), "reg")
    register_marks(a)
    return a.finish(save, seed=702)

def draw_body03(save: Path):
    a = Art(1200, 760, PAPER)
    label(a, 68, 35, "03", "DEPLOYMENT LENS / FOUR CHECKS", MUTED, 190)
    halftone(a, (980, 10, 1180, 155), spacing=10, max_r=2.0, color=CYAN, alpha=38, cx=1090, cy=55, radius=180)
    a.text((68, 55), "能演示", 60, INK, "bold")
    a.text((258, 55), "≠", 60, RED_DARK, "bold")
    a.text((320, 55), "能交付", 60, RED_DARK, "bold")
    a.text((70, 132), "物理AI部署：四个维度，逐项追问事实", 28, (24, 27, 25, 185), "reg")
    # four dimension columns
    cols = [
        {"x": 70, "y": 185, "c1": (39, 44, 40), "c2": (18, 22, 20), "txt": PAPER_LIGHT, "num": GOLD_LIGHT,
         "no": "01", "head": "操作方式\n自主程度", "q": "是谁在操作？", "note": "远程操作演示\n不等于自主作业", "note2": "还要看人工介入程度", "ns": 24},
        {"x": 348, "y": 203, "c1": (21, 88, 84), "c2": (9, 46, 45), "txt": PAPER_LIGHT, "num": CYAN,
         "no": "02", "head": "环境适配", "q": "换个场景还稳吗？", "note": "道路规则与交通\n环境仍需适配验证", "note2": "同一平台 ≠ 各地即用", "ns": 23},
        {"x": 626, "y": 185, "c1": (234, 193, 105), "c2": (205, 155, 55), "txt": (42, 32, 12), "num": (118, 82, 16),
         "no": "03", "head": "运行可靠性", "q": "能连续运行吗？", "note": "连续作业稳定性\n人工干预频率", "note2": "还有设备维护成本", "ns": 24},
        {"x": 904, "y": 203, "c1": RED, "c2": (174, 48, 35), "txt": PAPER_LIGHT, "num": (255, 229, 190),
         "no": "04", "head": "实际交付条件", "q": "现在走到哪一步？", "note": "新品发布、公开路测\n不等于商业交付", "note2": "不能推断已可常态使用", "ns": 22, "ns2": 19},
    ]
    for c in cols:
        x, y = c["x"], c["y"]
        a.shadow((x, y, x + 230, y + 438), 15, blur=6, dx=4, dy=7, alpha=52)
        a.gradient_rr((x, y, x + 230, y + 438), 15, c["c1"], c["c2"])
        a.text((x + 22, y + 19), c["no"], 28, c["num"], "mono")
        a.line(((x + 22, y + 63), (x + 208, y + 63)), _rgba(c["txt"], 95), 1.2)
        # heading, may contain newline
        yy = y + 86
        for line in c["head"].split("\n"):
            a.text((x + 22, yy), line, 34, c["txt"], "bold")
            yy += 44
        # spacing before question block
        a.text((x + 22, y + 198), c["q"], 25, c["txt"], "bold")
        a.line(((x + 22, y + 255), (x + 208, y + 255)), _rgba(c["txt"], 70), 1.2)
        yy = y + 277
        for line in c["note"].split("\n"):
            a.text((x + 22, yy), line, c.get("ns", 23), _rgba(c["txt"], 238), "reg")
            yy += 32
        a.text((x + 22, yy + 10), c["note2"], c.get("ns2", 20), _rgba(c["txt"], 210), "reg")
        # four hollow evidence marks, no scores or ticks
        for i in range(4):
            cx = x + 25 + i * 18
            a.ellipse((cx - 4.5, y + 386, cx + 4.5, y + 395), outline=_rgba(c["txt"], 150), width=1.6)
        a.text((x + 145, y + 384), "待证据", 18, _rgba(c["txt"], 180), "reg")
    # bottom explanatory strip
    a.line(((68, 676), (1132, 676)), (24, 27, 25, 68), 1)
    a.text((68, 687), "用于逐项追问，不是成熟度评分或产品排名。不同阶段、不同企业的证据需分别核对。", 24, (24, 27, 25, 188), "reg")
    a.text((68, 721), "依据正文中的机器人、自动驾驶案例与部署评价框架归纳｜纯示意，不含虚构数据或公司结论。", 20, (24, 27, 25, 140), "reg")
    register_marks(a)
    return a.finish(save, seed=703)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(V5 / "检查/正文配图预演1"))
    ns = ap.parse_args()
    out = Path(ns.out)
    out.mkdir(parents=True, exist_ok=True)
    for fn, name in [(draw_body01, "01-四层业务验收框架.png"), (draw_body02, "02-持续观察与语音时序.png"), (draw_body03, "03-物理AI部署四维评价.png")]:
        p = out / name
        if p.exists():
            raise FileExistsError(p)
        print(fn(p))


if __name__ == "__main__":
    main()
