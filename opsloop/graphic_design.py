"""Original editorial layouts selected once per graphic package."""

from dataclasses import dataclass
from math import cos, pi, sin
from pathlib import Path
import re

from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont, ImageOps

SIZE = (1080, 1440)
FONT_DIR = Path("/System/Library/Fonts")
FONT_BOLD = FONT_DIR / "STHeiti Medium.ttc"
FONT_BODY = FONT_DIR / "STHeiti Light.ttc"
FONT_SONG = FONT_DIR / "Supplemental/Songti.ttc"
MARGIN = 82


@dataclass(frozen=True)
class Style:
    label: str
    background: str
    light: str
    ink: str
    accent: str
    signal: str
    keywords: str = ""


STYLES = {
    "culture": Style("文化与手作", "#EFE4C9", "#FFF9EB", "#252520", "#284A6C", "#8C352D",
                     r"书法|篆刻|国风|非遗|水墨|手作|传统工艺"),
    "creative": Style("创作与作品征集", "#DDE3E6", "#FAF9F4", "#17283B", "#2F64A0", "#AE3329",
                       r"创作|短电影|互动剧情|视觉作品|生成世界|知识动画|作品征集"),
    "event": Style("征集与活动", "#1D100C", "#75391B", "#FFF3DB", "#EFB46E", "#F7D280",
                     r"征集|报名|奖金|大赏|大赛|评选|奖项|获奖|活动排期"),
    "developer": Style("开发者与现场", "#0C1115", "#1B3138", "#F2F6F5", "#72E4ED", "#99CDD4",
                       r"开发者图鉴|图鉴|现场纪实|开发者故事|开发者案例|作品巡礼|访谈|TechIRL|Maker"),
    "release": Style("产品发布与教程", "#151125", "#443368", "#F7F3FF", "#D8CEFF", "#B4C5FF",
                     r"上线|上架|更新|发布|公测|开放体验|支持说明|设置|教程|使用指南|新版"),
    "research": Style("研究与行业解读", "#E6E4DB", "#F9F7EF", "#172821", "#365C4C", "#9C542F"),
}


def choose_style(requested, item):
    if requested is not None:
        if not isinstance(requested, str) or requested not in STYLES:
            raise ValueError("visual_style 须使用图文出图方案中的风格编号")
        return requested
    title = item.get("title", "")
    angle = item.get("angle", "")
    for field in (title, angle):
        if not isinstance(field, str):
            continue
        if re.search(r"报名|奖金|招募|获奖", field):
            return "event"
        if re.search(r"研究报告|研究结论|证据边界|样本局限|结果可信", field):
            return "research"
        for name, style in STYLES.items():
            if style.keywords and re.search(style.keywords, field, re.IGNORECASE):
                return name
    return "research"


def font(path, size):
    if not path.is_file():
        path = FONT_BOLD
    return ImageFont.truetype(str(path), size)


def wrap(draw, value, face, width):
    lines = []
    for paragraph in value.strip().splitlines():
        line = ""
        tokens = re.findall(r"[A-Za-z0-9]+(?:[.·/-][A-Za-z0-9]+)*|.", paragraph)
        for token in tokens:
            if draw.textlength(token, font=face) > width:
                parts = list(token)
            else:
                parts = [token]
            for part in parts:
                if line and draw.textlength(line + part, font=face) > width:
                    lines.append(line.rstrip())
                    line = part.lstrip()
                else:
                    line += part
        lines.append(line.rstrip())
    return lines


def typeset(draw, value, path, sizes, x, y, width, height, ink, centered=False, *, title=False):
    for size in sizes:
        face = font(path, size)
        lines = wrap(draw, value, face, width)
        step = round(size * 1.27)
        if title and any(line.startswith(tuple("，。？！；：、）》」】")) for line in lines):
            continue
        if len(lines) * step <= height:
            for line in lines:
                text_x = x + width / 2 if centered else x
                draw.text((text_x, y), line, font=face, fill=ink, anchor="mt" if centered else "lt")
                y += step
            return y
    raise ValueError("图卡文字放不下，请缩短或减少换行")


def backdrop(style):
    stops = Image.linear_gradient("L").resize(SIZE)
    wash = ImageOps.colorize(stops, style.light, style.background)
    grain = ImageOps.colorize(Image.effect_noise(SIZE, 12), "#16171C", "#F9F1E5")
    return Image.blend(wash, grain, .055)


def event_art(draw, width, height, style):
    # A spotlight and a single tiered stage.
    draw.polygon([(width*.46, 0), (width*.54, 0), (width*.84, height*.87),
                  (width*.16, height*.87)], fill="#774225")
    draw.polygon([(width*.48, 0), (width*.52, 0), (width*.70, height*.88),
                  (width*.30, height*.88)], fill="#9B5E37")
    for level, fill in ((.80, "#382118"), (.72, "#61381F"), (.64, style.accent)):
        draw.ellipse((width*.18, height*level, width*.82, height*(level+.17)), fill=fill, outline=style.light, width=3)
    for offset in (.14, .27, .40):
        draw.arc((width*offset, height*.13, width*(1-offset), height*.70), 190, 350, fill=style.signal, width=2)


def release_art(draw, width, height, style):
    # A brushed capsule with a beveled circular control.
    length, depth = round(width*.67), round(height*.47)
    x, y = (width-length)//2, (height-depth)//2
    draw.rounded_rectangle((x, y+19, x+length, y+depth+28), depth//2, fill="#100F22")
    draw.rounded_rectangle((x, y, x+length, y+depth), depth//2, fill="#3E335D", outline=style.accent, width=4)
    pad = int(depth*.09)
    for line in range(depth-2*pad, 0, -2):
        cx, cy = x+length-depth//2, y+depth//2
        radius = line/2
        shade = 224 - round(radius/depth*67)
        draw.ellipse((cx-radius, cy-radius, cx+radius, cy+radius), fill=(shade, shade-7, min(255, shade+27)))
    for angle in (0, pi/2):
        cx, cy = x+length*.29, y+depth/2
        dx, dy = cos(angle)*depth*.18, sin(angle)*depth*.18
        draw.line((cx-dx, cy-dy, cx+dx, cy+dy), fill=style.signal, width=3)


def developer_art(draw, width, height, style):
    # Wireframe modules, without simulated screenshots.
    for x in range(0, width, max(24, width//18)):
        draw.line((x, 0, x, height), fill="#2C4449", width=1)
    for y in range(0, height, max(24, height//11)):
        draw.line((0, y, width, y), fill="#2C4449", width=1)
    for x, y, size in ((.15, .12, .30), (.53, .42, .27)):
        left, top, span = width*x, height*y, width*size
        points = [(left, top+span*.23), (left+span*.5, top),
                  (left+span, top+span*.23), (left+span*.5, top+span*.45)]
        draw.polygon(points, fill="#24444A", outline=style.accent, width=2)
        draw.line([points[0], (left, top+span*.54), (left+span*.5, top+span*.78),
                   (left+span, top+span*.54), points[2]], fill=style.signal, width=2)
        draw.line((points[3], (left+span*.5, top+span*.78)), fill=style.signal, width=2)
    draw.line([(width*.40, height*.38), (width*.53, height*.38), (width*.66, height*.55)],
              fill=style.accent, width=3)


def creative_art(draw, width, height, style):
    for x in range(0, width, 28):
        draw.line((x, 0, x, height), fill="#BFC9CA")
    for y in range(0, height, 28):
        draw.line((0, y, width, y), fill="#BFC9CA")
    for x, y, w, h, color in ((.07, .12, .46, .56, "#B9CDD9"), (.38, .28, .53, .60, "#7699B6")):
        box = (x*width, y*height, (x+w)*width, (y+h)*height)
        draw.rectangle(box, fill=color, outline=style.light, width=7)
        draw.line((box[0], box[3], box[2], box[1]), fill=style.light, width=3)
    draw.rectangle((width*.58, height*.38, width*.70, height*.56), outline=style.signal, width=3)
    draw.line((width*.70, height*.38, width*.88, height*.19), fill=style.signal, width=2)


def culture_art(draw, width, height, style):
    # An original ink landscape on paper.
    for color, ridge, end in (("#B4B3A0", .28, .75), ("#7F9084", .44, .85), ("#344A45", .65, 1.0)):
        peaks = [(width*t, height*(ridge + delta)) for t, delta in
                 ((0, .23), (.15, .04), (.27, .14), (.41, -.11), (.59, .12), (.74, .04), (1, .22))]
        draw.polygon([*peaks, (width, height*end), (0, height*end)], fill=color)
    size = height*.10
    draw.rectangle((width*.82, height*.14, width*.82+size, height*.14+size), outline=style.signal, width=4)


def research_art(draw, width, height, style):
    # An abstract editorial diagram with no implied data.
    left, right, mid = width*.19, width*.81, height*.52
    draw.line((left, mid, right, mid), fill=style.accent, width=4)
    for n, x in enumerate((left, width*.50, right)):
        radius = min(width, height)*(.125 if n == 1 else .087)
        draw.ellipse((x-radius, mid-radius, x+radius, mid+radius),
                     fill=style.accent if n == 1 else style.light, outline=style.accent, width=4)
        draw.line((x, mid+radius, x, mid+radius+height*.13), fill=style.accent, width=2)
    draw.arc((left, height*.14, right, height*.90), 190, 350, fill=style.signal, width=3)


ART = {"event": event_art, "release": release_art, "developer": developer_art,
       "creative": creative_art, "culture": culture_art, "research": research_art}


def write_image(path, pos, count, card, evidence, visual_style):
    style = STYLES[visual_style]
    cover = pos == 1
    image = backdrop(style)
    draw = ImageDraw.Draw(image)
    right = SIZE[0] - MARGIN
    width = right - MARGIN
    header = font(FONT_BODY, 30)
    draw.text((MARGIN, 72), style.label, font=header, fill=style.ink, anchor="lt")
    draw.text((right, 72), f"{pos:02d} / {count:02d}", font=header, fill=style.ink, anchor="rt")
    draw.line((MARGIN, 130, right, 130), fill=style.accent, width=2)

    display_font = FONT_SONG if visual_style == "culture" else FONT_BOLD
    centered = cover and visual_style in {"event", "release"}
    title_end = typeset(draw, card["title"], display_font,
                        range(96 if cover else 74, 46, -4), MARGIN, 190, width, 345 if cover else 260,
                        style.ink, centered=centered, title=True)
    diagram_first = not cover and pos % 2 == 0 and visual_style in {"release", "creative", "research"}
    art_left = MARGIN
    if cover:
        art_top = max(366, title_end + 38)
        art_width = width
        if visual_style == "developer":
            art_width = round(width * .82)
            art_left = right - art_width
        art_size = (art_width, min(555, 1050 - art_top))
        body_top = art_top + art_size[1] + 32
        body_limit = 1280
    elif diagram_first:
        art_top = max(335, title_end + 24)
        art_size = (width, 272)
        body_top = art_top + art_size[1] + 48
        body_limit = 1260
    else:
        body_top = max(360, title_end + 40)
        art_top = 925
        art_size = (width if visual_style in {"developer", "culture"} else round(width * .70), 298)
        art_left = right - art_size[0]
        body_limit = art_top - 32

    if not cover:
        draw.rectangle((MARGIN, body_top - 22, MARGIN + 58, body_top - 16), fill=style.accent)
    plate = Image.new("RGB", art_size, style.background)
    ART[visual_style](ImageDraw.Draw(plate), *art_size, style)
    grain = ImageOps.colorize(Image.effect_noise(art_size, 14), "#111316", "#FFF2D8")
    plate = Image.blend(plate, grain, .075)
    shadow = Image.new("L", SIZE)
    ImageDraw.Draw(shadow).rectangle((art_left+3, art_top+12, right+3, art_top+art_size[1]+14), fill=65)
    image.paste((10, 12, 18), (0, 0, *SIZE), shadow.filter(ImageFilter.GaussianBlur(16)))
    image.paste(plate, (art_left, art_top))
    typeset(draw, card["body"], FONT_BODY, range(40 if cover else 52, 27, -2),
            MARGIN, body_top, width, body_limit-body_top, style.ink, centered=centered)
    draw.line((MARGIN, 1310, right, 1310), fill=style.accent, width=2)
    publishers = list(dict.fromkeys(evidence[key]["publisher"] for key in card["claim_refs"]))
    footer = "发布方  " + " / ".join(publishers) if publishers else "观察与分析"
    typeset(draw, footer[:60], FONT_BODY, range(27, 20, -2), MARGIN, 1334, width, 76, style.ink)
    image.save(path, optimize=True)
    with Image.open(path) as check:
        check.load()
        if check.size != SIZE or check.format != "PNG":
            raise ValueError("图卡解码或尺寸核对失败")
