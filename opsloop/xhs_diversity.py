"""Compare fresh visual compositions with recent distinct local image notes."""

from collections import Counter
from hashlib import sha256
import json
from math import sqrt
from pathlib import Path
import re

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

from .external_materials import MAX_PAGES

LIMIT = 6
METHOD = "layout-grid-v1"
COVER_METHOD = "layout-cover-v2"
COVER_REPEAT_LIMIT = 3


def recent(root, project, flow, limit=LIMIT):
    """Most recent version of each other topic, with manifest-verified images."""
    root = root.resolve()
    rows, seen = [], {flow}
    manifests = sorted((root / "交付").glob("W*-FLOW-*/成品清单.json"),
                       key=lambda p: (p.stat().st_mtime_ns, p.parent.name), reverse=True)
    for path in manifests:
        try:
            raw = path.read_bytes()
            data = json.loads(raw)
            variant, package = data["content_variant"], data["package_manifest"]
            inputs = package["inputs"]
            other, work = inputs["flow_ref"], inputs["work_ref"].lstrip("#")
            if (other in seen or variant["project_id"] != project or variant["format"] != "image_note"
                    or not re.fullmatch(r"W\d+", work) or not re.fullmatch(r"FLOW-\d{8}-\d{16}", other)
                    or path.parent.name != f"{work}-{other}"):
                continue
            names = variant["card_order"]
            if (not isinstance(names, list) or not 1 <= len(names) <= MAX_PAGES
                    or any(not isinstance(name, str) for name in names)
                    or len(set(names)) != len(names)):
                continue
            files = {row["path"]: row["sha256"] for row in package["files"]}
            images = []
            for name in names:
                if Path(name).name != name or Path(name).suffix.lower() != ".png":
                    raise ValueError("invalid historical image path")
                image = path.parent / name
                if image.resolve(strict=True) != image or sha256(image.read_bytes()).hexdigest() != files[name]:
                    raise ValueError("historical image changed")
                images.append(image)
            rows.append({"work": work, "flow": other, "title": variant["title"],
                         "style": variant.get("visual_style"), "manifest_sha256": sha256(raw).hexdigest(),
                         "images": images})
            seen.add(other)
            if len(rows) >= limit:
                break
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return rows


def references(rows):
    return [{"work": row["work"], "manifest_sha256": row["manifest_sha256"]} for row in rows]


def style_usage(rows):
    counts = Counter()
    for row in rows:
        style = row.get("style")
        if isinstance(style, str) and re.fullmatch(r"xhs-(?:open-v3|five-v2)/\d{2}", style):
            counts[style.rsplit("/", 1)[1]] += 1
    return counts


def contact_sheet(rows, out):
    out.mkdir()
    columns, cell_width, cell_height, label_height = 5, 144, 216, 24
    row_heights = [max(1, (len(row["images"]) + columns - 1) // columns) for row in rows]
    canvas = Image.new("RGB", (columns * cell_width,
                              max(1, sum(row_heights or [1])) * cell_height), "white")
    draw = ImageDraw.Draw(canvas)
    top = 0
    for row, row_height in zip(rows, row_heights):
        draw.text((5, top + 5), f"{row['work']} | {row['style']}", fill="black")
        for index, path in enumerate(row["images"]):
            line, column = divmod(index, columns)
            with Image.open(path) as image:
                canvas.paste(image.convert("RGB").resize((cell_width, cell_height - label_height)),
                             (column * cell_width, top + line * cell_height + label_height))
        top += row_height * cell_height
    if not rows:
        draw.text((5, 5), "No other verified image notes", fill="black")
    canvas.save(out / "近期成品.png")
    report = {"references": references(rows), "style_usage": dict(style_usage(rows)),
              "notes": [{k: row[k] for k in ("work", "flow", "title", "style")} for row in rows]}
    (out / "近期成品.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def validate_plan(plan, rows):
    if not isinstance(plan, dict) or not isinstance(plan.get("concept"), str) or not plan["concept"].strip():
        raise ValueError("须说明本文独立的视觉构想 diversity.concept")
    if plan.get("recent") != references(rows):
        raise ValueError("近期成品版本不符：重新运行 recent，更新对照记录")
    contrasts = plan.get("contrasts")
    if not isinstance(contrasts, dict) or set(contrasts) != {r["work"] for r in rows}:
        raise ValueError("须逐一对照近期不同主题的实际版式，写明本篇的具体差异")
    if any(not isinstance(v, str) or not v.strip() for v in contrasts.values()):
        raise ValueError("近期成品对照须有具体差异")
    if len(set(" ".join(v.split()) for v in contrasts.values())) != len(contrasts):
        raise ValueError("近期成品对照不能复制同一条理由")


def features(path):
    # Compare spatial layout, not hue. Remove the fixed outer margin/header/footer;
    # combine coarse contrast and edge-density maps so text substitutions count less.
    with Image.open(path) as raw:
        im = raw.convert("L").resize((180, 240)).crop((6, 17, 174, 224))
        bg = int(ImageStat.Stat(im).median[0])
        ink = ImageChops.difference(im, Image.new("L", im.size, bg))
        ink = ink.filter(ImageFilter.GaussianBlur(2)).resize((9, 12), Image.Resampling.BOX)
        edge = im.filter(ImageFilter.GaussianBlur(1)).filter(ImageFilter.FIND_EDGES)
        edge = edge.crop((2, 2, im.width - 2, im.height - 2)).resize((9, 12), Image.Resampling.BOX)
        return list(ink.getdata()), list(edge.getdata())


def correlation(a, b):
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    x, y = [v - ma for v in a], [v - mb for v in b]
    denominator = sqrt(sum(v * v for v in x) * sum(v * v for v in y))
    return sum(u * v for u, v in zip(x, y)) / denominator if denominator else 0.0


def similarity(a, b):
    return round(.55 * correlation(a[0], b[0]) + .45 * correlation(a[1], b[1]), 3)


def cover_look(path):
    """Identify a largely flat, neutral cover with sparse contrasting content."""
    with Image.open(path) as raw:
        art = raw.convert("RGB").resize((180, 240)).crop((6, 17, 174, 224))
    colors = Counter(tuple(channel // 12 * 12 for channel in pixel) for pixel in art.getdata())
    (r, g, b), area = colors.most_common(1)[0]
    luma = art.convert("L")
    background = ImageStat.Stat(luma).median[0]
    ink = sum(abs(value - background) >= 24 for value in luma.getdata())
    size = art.width * art.height
    if area / size < .55 or max(r, g, b) - min(r, g, b) > 48 or ink / size > .28:
        return None
    if background >= 190:
        return "light_neutral"
    if background <= 65:
        return "dark_neutral"
    return None


def compare(paths, rows, *, check_cover=False):
    current = [features(path) for path in paths]
    hashes = {sha256(path.read_bytes()).hexdigest() for path in paths}
    matches, alerts, blockers = [], [], []
    for row in rows:
        old = [features(path) for path in row["images"]]
        exact = bool(hashes & {sha256(path.read_bytes()).hexdigest() for path in row["images"]})
        by_page = [similarity(a, b) for a, b in zip(current, old)]
        # A cover alert is a review prompt, not a style ban. Very close repeated
        # compositions or exact reuse warrant repair; same-flow versions are excluded.
        near = sum(s >= .80 for s in by_page)
        match = {"work": row["work"], "by_page": by_page, "exact_reuse": exact}
        matches.append(match)
        if exact or by_page[0] >= .92 or (by_page[0] >= .82 and max(by_page[1:], default=0) >= .55) or near >= 3:
            blockers.append(row["work"])
        elif by_page[0] >= .65 or sum(s >= .65 for s in by_page) >= 2:
            alerts.append(row["work"])
    report = {"method": COVER_METHOD if check_cover else METHOD, "references": references(rows),
              "matches": matches, "alerts": alerts, "blockers": blockers}
    if check_cover:
        look = cover_look(paths[0])
        similar = [row["work"] for row in rows if look and cover_look(row["images"][0]) == look]
        report["cover_look"] = {"kind": look, "matches": similar, "limit": COVER_REPEAT_LIMIT,
                                "blocked": len(similar) >= COVER_REPEAT_LIMIT}
    return report


def validate_review(report, review):
    if report["blockers"]:
        raise ValueError("近期不同主题成品构图高度重复，须调整实际画面：" + "、".join(report["blockers"]))
    cover = report.get("cover_look")
    if cover is not None:
        if cover["blocked"]:
            kind = "浅色" if cover["kind"] == "light_neutral" else "深色"
            raise ValueError(
                f"近期已有 {len(cover['matches'])} 张{kind}中性底、低画面覆盖的相似封面"
                f"（{'、'.join(cover['matches'])}）。须重新设计封面主视觉后预检。")
        identity = review.get("style_identity")
        if not isinstance(identity, dict) or any(
            not isinstance(identity.get(key), str) or not identity[key].strip()
            for key in ("cover", "key_card")
        ):
            raise ValueError("须记录封面与关键页实图可见的风格特征（style_identity）")
    observations = review.get("similarity_observations", {})
    if not isinstance(observations, dict) or set(observations) != set(report["alerts"]):
        raise ValueError("须并排查看实图并记录相似提示的具体差异：" + "、".join(report["alerts"]))
    for text in observations.values():
        if not isinstance(text, str) or not text.strip():
            raise ValueError("相似提示须说明实际可见的构图差异")
