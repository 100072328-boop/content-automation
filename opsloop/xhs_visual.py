"""Pick a single local visual reference and bind reviews to the rendered PNGs."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import sys

from PIL import Image
from . import concrete_structure, external_materials, xhs_design_engine, xhs_diversity

VERSION = "xhs-five-v2"
OPEN_VERSION = "xhs-open-v3"
ROOT = Path(__file__).resolve().parents[1]
REFERENCES = ROOT / "视觉参考/小红书五风格-v2"
SIZE = (1080, 1440)
STYLE_IDS = ("01", "02", "03", "04", "05")
MATCH_METHOD = "content-first-v2"
COVER_MATCH_METHOD = "content-first-v3"
# New Harness assignments issued from 2026-12-28 00:00 Asia/Shanghai.
COVER_MATCH_REQUIRED_FROM_MS = 1798387200000
LEGACY_MATCH_METHOD = "content-first-v1"
# Harness assignments issued before 2026-12-17 11:58:20 Asia/Shanghai can finish on the old contract.
MATCH_REQUIRED_FROM_MS = 1797479900000
STRUCTURES = {"focus", "compare", "demo", "explain", "act"}
# Enable the new contract for first deliveries of assignments issued from this time.
DIVERSITY_REQUIRED_FROM_MS = 1797556383000
MATCH = dict(task=25, structure=25, tone=20, assets=15, mobile=15)
VISUAL = dict(cover=18, type_color=20, grid=18, details=16, diagram=16, mobile=12)
COPY = dict(transcription=10, sources=10, fidelity=10, attribution=8, status=8, limits=9,
            illustration=8, footer=7, replacement=6, sequence=5, fit=4, title=4, body=6, disclosure=5)
COPY_CRITICAL = {"sources", "fidelity", "attribution", "status", "limits", "illustration", "title", "body"}


def record(obj, keys, label):
    if not isinstance(obj, dict) or not all(key in obj for key in keys):
        raise ValueError(f"{label}缺少字段：{', '.join(keys)}")
    return obj


def note(text, label):
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"{label}须写明具体内容")


def grades(values, weights, label):
    record(values, weights, label)
    if any(type(values[k]) is not int or not 0 <= values[k] <= 5 for k in weights):
        raise ValueError(f"{label}须使用 0–5 的整数等级")
    return sum(values[k] * w for k, w in weights.items()) / 5


def match_context(protocol, draft):
    match = record(protocol.get("matching"),
                   ("method", "reader_goal", "structure", "anchor", "trials", "decision"), "文图匹配")
    if (match["method"] not in (COVER_MATCH_METHOD, MATCH_METHOD, LEGACY_MATCH_METHOD)
            or not isinstance(match["structure"], str) or match["structure"] not in STRUCTURES):
        raise ValueError("文图匹配方法或主结构无效")
    for key in ("reader_goal", "anchor", "decision"):
        note(match[key], f"文图匹配 {key}")
    if (draft is None or not isinstance(draft.get("note"), str)
            or len(match["anchor"].strip()) < 8 or match["anchor"].strip() not in draft["note"]):
        raise ValueError("文图匹配须引用最终正文中至少 8 字的关键原句")
    return match


def diversity_enabled(protocol):
    return (xhs_design_engine.content_layout(protocol)
            or protocol.get("matching", {}).get("method") in (MATCH_METHOD, COVER_MATCH_METHOD))


def cover_check_enabled(protocol):
    return protocol.get("matching", {}).get("method") == COVER_MATCH_METHOD


def validate_composition(draft, history):
    proof = draft["xhs_visual"].get("diversity")
    if history is None:
        raise ValueError("新选型须提供当前流程并读取实际近期成品（--flow）")
    xhs_diversity.validate_plan(proof, history)
    compositions = []
    for card in draft.get("cards", []):
        plan = card.get("visual_plan", {})
        composition = plan.get("composition")
        note(composition, "每页独立构图（主体、位置、信息层级及读序）")
        compositions.append(" ".join(composition.split()))
    if not compositions or len(set(compositions)) != len(compositions):
        raise ValueError("逐页构图不能复制同一个布局说明")


def style_library(version):
    if version == VERSION:
        base = REFERENCES
        manifest = base / "本地参考清单.json"
    elif version == OPEN_VERSION:
        base = ROOT / "视觉参考"
        manifest = base / "小红书开放风格-v3/参考清单.json"
    elif version == xhs_design_engine.VERSION:
        base = ROOT / xhs_design_engine.LIBRARY
        manifest = base / "参考清单.json"
    else:
        raise ValueError("小红书风格库版本无效")
    return base, json.loads(manifest.read_text(encoding="utf-8"))["styles"]


def selection(protocol, *, draft=None, history=None):
    record(protocol, ("version", "candidates", "selected"), "视觉风格选型")
    base, library = style_library(protocol["version"])
    if xhs_design_engine.active(protocol):
        return xhs_design_engine.select(protocol, base, library)
    style_ids = tuple(library)
    candidates = protocol["candidates"]
    record(candidates, style_ids, "候选评分")
    if set(candidates) != set(style_ids):
        raise ValueError("应完整评估当前参考库的所有候选风格")
    match = match_context(protocol, draft) if "matching" in protocol else None
    check_cover = cover_check_enabled(protocol)
    if check_cover and history is None:
        raise ValueError("content-first-v3 须使用 --flow 读取近期成品")
    usage = xhs_diversity.style_usage(history) if check_cover else {}
    scores, adjusted, ranked, treatments = {}, {}, [], set()
    for style in style_ids:
        row = record(candidates[style], ("grades", "evidence", "limit"), f"{style} 的评分")
        g = row["grades"]
        scores[style] = grades(g, MATCH, f"{style} 选型")
        note(row["evidence"], f"{style} 的文章依据")
        note(row["limit"], f"{style} 的限制")
        if match:
            treatment = row.get("treatment")
            note(treatment, f"{style} 如何用图表达本文")
            normalized = " ".join(treatment.split())
            if normalized in treatments:
                raise ValueError("各候选风格必须给出各自的文图表达，不能复制同一方案")
            treatments.add(normalized)
        eligible = scores[style] >= 75 and min(g["task"], g["structure"], g["assets"]) >= 3
        recent_uses = usage.get(style, 0)
        adjusted[style] = scores[style] - min(4 * recent_uses, 8)
        ranked.append((not eligible, -adjusted[style], recent_uses, -g["structure"],
                       -g["task"], -g["assets"], style))
    ranked.sort()
    winner = ranked[0][-1] if not ranked[0][0] else None
    if match:
        pair = [row[-1] for row in ranked[:2]]
        trials = match["trials"]
        if not isinstance(trials, dict) or set(trials) != set(pair):
            raise ValueError(f"正式出图前须对照同一封面任务和同一关键内页的两套版式：{'、'.join(pair)}")
        for key in ("cover", "key_card", "reader_check"):
            variants = []
            for style in pair:
                trial = record(trials[style], ("cover", "key_card", "reader_check"), f"{style} 的版式小样")
                note(trial[key], f"{style} 的版式小样 {key}")
                variants.append(" ".join(trial[key].split()))
            if variants[0] == variants[1]:
                raise ValueError(f"两套版式小样的 {key} 须写明不同的画面安排或阅读取舍")
    selected = protocol["selected"]
    # A close alternative can win after trials if it meets the content floor
    # and, under v3, has been used no more often than the first-ranked style.
    if (diversity_enabled(protocol) and winner is not None and not ranked[1][0]
            and selected == ranked[1][-1] and adjusted[winner] - adjusted[selected] <= 5
            and usage.get(selected, 0) <= usage.get(winner, 0)):
        winner = selected
    if selected != winner:
        raise ValueError("锁定风格与合格候选的排序不符")
    if winner is None:
        return scores, None
    ref = record(protocol.get("reference"), ("path", "rules", "avoid"), "锁定参考")
    style = library[winner]
    sample = next((row for row in style["samples"] if row["path"] == ref["path"]), None)
    if sample is None or sha256((base / sample["path"]).read_bytes()).hexdigest() != sample["sha256"]:
        raise ValueError("锁定参考须使用本地库的已登记参考，且内容须与清单一致")
    if not (base / style["analysis"]).is_file():
        raise ValueError("锁定参考缺少对应 TASTE 解析")
    rules = ref["rules"]
    if not isinstance(rules, list) or len(rules) != 3 or any(not isinstance(s, str) or not s.strip() for s in rules):
        raise ValueError("锁定参考须写明三条可迁移视觉规则")
    if len({s.strip() for s in rules}) != 3:
        raise ValueError("三条视觉规则不能重复")
    note(ref["avoid"], "禁止直接复用的元素")
    return scores, winner


def image_paths(draft, draft_path):
    cards = draft.get("cards")
    if not isinstance(cards, list) or not cards:
        raise ValueError("须提供逐图计划")
    base = draft_path.parent.resolve()
    paths = []
    for card in cards:
        record(card, ("image", "title", "body", "claim_refs", "visual_plan"), "图卡")
        name = card["image"]
        if not isinstance(name, str) or Path(name).name != name or Path(name).suffix.lower() != ".png":
            raise ValueError("图卡须指定草稿同目录 PNG")
        path = base / name
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError("图卡须是草稿同目录的普通文件")
        plan = record(card["visual_plan"], ("task", "question", "must_read", "relation", "disclosure", "check_360", "style_rule"), "逐图清晰度计划")
        for key, value in plan.items():
            note(value, key)
        paths.append(path)
    if len(set(paths)) != len(paths):
        raise ValueError("每张图卡须使用独立文件")
    return paths


def inspect(draft, paths, *, history=None, material_evidence=None):
    protocol = record(draft.get("xhs_visual"), ("version", "candidates", "selected", "reference"), "视觉风格选型")
    scores, winner = selection(protocol, draft=draft, history=history)
    if winner is None:
        raise ValueError("no_suitable_reference：无风格通过选型，不出图")
    evidence = {k: protocol[k] for k in ("version", "candidates", "selected", "reference")}
    if "matching" in protocol:
        evidence["matching"] = protocol["matching"]
    if diversity_enabled(protocol):
        validate_composition(draft, history)
        if not xhs_design_engine.active(protocol):
            evidence["diversity"] = protocol["diversity"]
    if xhs_design_engine.active(protocol):
        evidence["design"] = protocol["design"]
    material_summary = None
    if material_evidence is not None:
        external_materials.validate_evidence(material_evidence, page_count=len(paths))
        material_summary = external_materials.evidence_summary(material_evidence)
    payload = {k: draft[k] for k in ("title", "note", "cards")}
    if draft.get("materials"):
        payload["materials"] = draft["materials"]
    if material_summary is not None:
        payload["material_composition"] = material_summary
    if xhs_design_engine.active(protocol):
        payload["render_source"] = draft.get("render_source")
    payload["xhs_visual"] = evidence
    fingerprint = sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    rows, thumbs = [], []
    for pos, path in enumerate(paths):
        if not 0 < path.stat().st_size <= 12 * 1024 * 1024:
            raise ValueError(f"{path.name} 须为非空且不超过 12 MiB")
        raw = path.read_bytes()
        digest = sha256(raw).hexdigest()
        if any(row["sha256"] == digest for row in rows):
            raise ValueError("不得重复使用同张图卡")
        if material_summary is not None and digest != material_summary["pages"][pos]["card_sha256"]:
            raise ValueError("待自审图卡与真实素材合成证据的最终图哈希不符")
        with Image.open(BytesIO(raw)) as image:
            if image.format != "PNG" or image.size != SIZE or getattr(image, "n_frames", 1) != 1:
                raise ValueError(f"{path.name} 须为单帧 1080×1440 PNG")
            image.load()
            thumbs.append(image.convert("RGBA").resize((360, 480), Image.Resampling.LANCZOS))
        rows.append({"image": path.name, "sha256": digest})
    result = {"snapshot": fingerprint, "images": rows, "selection_scores": scores, "selected": winner}
    if material_summary is not None:
        result["material_composition"] = material_summary
    if diversity_enabled(protocol):
        result["similarity"] = xhs_diversity.compare(paths, history, check_cover=cover_check_enabled(protocol))
    return result, thumbs


def assessment(row, count):
    record(row, ("snapshot", "image_sha256", "visual", "copy", "cards", "blockers"), "自审轮次")
    if not isinstance(row["snapshot"], str) or not re.fullmatch(r"[0-9a-f]{64}", row["snapshot"]):
        raise ValueError("自审须来自实渲预检快照")
    if (not isinstance(row["image_sha256"], list) or len(row["image_sha256"]) != count
            or any(not isinstance(h, str) or not re.fullmatch(r"[0-9a-f]{64}", h) for h in row["image_sha256"])
            or len(set(row["image_sha256"])) != count):
        raise ValueError("自审须列出本轮每张实渲图的哈希")
    v = record(row["visual"], VISUAL, "视觉自评分")
    c = record(row["copy"], COPY, "文案自评分")
    for key in VISUAL:
        record(v[key], ("grade", "evidence"), key)
        note(v[key]["evidence"], f"{key} 的实图证据")
    visual = grades({key: v[key]["grade"] for key in VISUAL}, VISUAL, "视觉分")
    copy = 0
    critical = False
    for key in COPY:
        entry = record(c[key], ("result", "evidence"), key)
        result = entry["result"]
        if result not in ("pass", "fail", "na") or (result == "na" and key in COPY_CRITICAL - {"illustration"}):
            raise ValueError(f"{key} 自审结果无效")
        note(entry["evidence"], f"{key} 的依据或不适用理由")
        copy += COPY[key] if result != "fail" else 0
        critical |= result == "fail" and key in COPY_CRITICAL
    cards, blockers = row["cards"], row["blockers"]
    if not isinstance(cards, list) or len(cards) != count or not isinstance(blockers, list):
        raise ValueError("须逐张审核并列出阻断项")
    for reason in blockers:
        note(reason, "阻断项")
    failures = len(blockers)
    for pos, card in enumerate(cards, 1):
        record(card, ("page", "result", "observed"), "逐图验收")
        if card["page"] != pos or card["result"] not in ("pass", "fail", "unknown"):
            raise ValueError("验收须按实图页序记录")
        note(card["observed"], "原尺寸与 360 px 的检查证据")
        if card["result"] != "pass":
            failures += 1
            for key in ("position", "expected", "edit", "preserve", "recheck"):
                note(card.get(key), f"{pos:02d} 修图要求 {key}")
    if critical:
        copy = min(copy, 95)
    # Concrete objects have a separate, non-compensating gate.  A high visual
    # score or a previous "outline is recognizable" note cannot excuse a
    # distorted vehicle, person, building or machine.
    structure = concrete_structure.validate_structure_review(
        row.get("structure_review"), row["image_sha256"], label="制作 Bot 具象主体结构审查")
    failures += len(structure["blocking"])
    return visual, copy, failures


def approved_review(draft, paths, *, history=None, material_evidence=None):
    has_materials = bool(draft.get("materials"))
    if has_materials and material_evidence is None:
        raise ValueError("使用真实素材须先完成底图、原件与配方的合成，再对最终图自审")
    if not has_materials and material_evidence is not None:
        raise ValueError("没有登记真实素材却提供了素材合成证据")
    protocol = draft["xhs_visual"]
    if xhs_design_engine.active(protocol):
        rendered, _ = inspect(draft, paths, history=history, material_evidence=material_evidence)
        review = xhs_design_engine.check_review(draft, rendered)
        if "similarity" in rendered:
            chosen = review["rounds"][review["chosen"] - 1]
            xhs_diversity.validate_review(rendered["similarity"], chosen)
        xhs_design_engine.check_delivery(draft, rendered)
        audit = {
            "version": protocol["version"], "selection": protocol["candidates"],
            "selected": rendered["selected"], "selection_scores": rendered["selection_scores"],
            "reference": protocol["reference"], "design": protocol["design"],
            "review": review, "rendered": rendered,
            "plans": [card["visual_plan"] for card in draft["cards"]],
        }
        if isinstance(protocol.get("approvals"), dict):
            audit["approvals"] = protocol["approvals"]
        if "similarity" in rendered:
            audit["diversity"] = protocol["diversity"]
        return audit
    review = record(draft["xhs_visual"].get("review"), ("rounds", "chosen"), "实图自审")
    rounds = review["rounds"]
    if not isinstance(rounds, list) or not 1 <= len(rounds) <= 3:
        raise ValueError("自审最多三轮，首稿计为第一轮")
    locked = draft["xhs_visual"]["reference"]["path"]
    if any(not isinstance(row, dict) or row.get("reference_path") != locked for row in rounds):
        raise ValueError("每轮须用同一套锁定原图作视觉对照")
    snapshots = [assessment(row, len(paths)) for row in rounds]
    if len({(row["snapshot"], tuple(row["image_sha256"])) for row in rounds}) != len(rounds):
        raise ValueError("每轮须绑定一份独立快照，不得重复给同一版本打分")
    def passed(s):
        return s[0] >= 96 and s[1] >= 96 and s[2] == 0
    if any(passed(s) for s in snapshots[:-1]):
        raise ValueError("已有达线版本，须停止迭代")
    best = min(range(len(rounds)), key=lambda i: (snapshots[i][2], -min(snapshots[i][:2]), -sum(snapshots[i][:2]), i))
    if type(review["chosen"]) is not int or review["chosen"] != best + 1:
        raise ValueError("须选历史最佳完整快照，不得混用不同轮次")
    if not passed(snapshots[best]):
        raise ValueError("视觉自审未达线或有阻断：保留最佳快照供人工复核")
    rendered, _ = inspect(draft, paths, history=history, material_evidence=material_evidence)
    chosen = rounds[best]
    if chosen["snapshot"] != rendered["snapshot"] or chosen["image_sha256"] != [i["sha256"] for i in rendered["images"]]:
        raise ValueError("当前稿件与所选实渲自审快照不符")
    if "similarity" in rendered:
        xhs_diversity.validate_review(rendered["similarity"], chosen)
    audit = {"version": draft["xhs_visual"]["version"], "selection": draft["xhs_visual"]["candidates"],
            "selected": rendered["selected"], "selection_scores": rendered["selection_scores"],
            "reference": draft["xhs_visual"]["reference"], "plans": [c["visual_plan"] for c in draft["cards"]],
            "review": review, "scores": [
                {"visual": v, "copy": c, "blocking": b} for v, c, b in snapshots], "rendered": rendered}
    if "matching" in draft["xhs_visual"]:
        audit["matching"] = draft["xhs_visual"]["matching"]
    if "similarity" in rendered:
        audit["diversity"] = draft["xhs_visual"]["diversity"]
    return audit


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("recent", "select", "preview"))
    p.add_argument("--draft", type=Path)
    p.add_argument("--flow", help="当前图文的 FLOW 编号；排除同题返工版本")
    p.add_argument("--out", type=Path, help="全新手机宽度预览目录")
    args = p.parse_args(argv)
    try:
        history = None
        if args.flow:
            if not re.fullmatch(r"FLOW-\d{8}-\d{16}", args.flow):
                raise ValueError("flow 编号无效")
            history = xhs_diversity.recent(ROOT, "ai-b2b-pilot", args.flow)
        if args.action == "recent":
            if history is None or args.out is None:
                p.error("recent 须提供 --flow 和 --out")
            result = xhs_diversity.contact_sheet(history, args.out)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.draft is None:
            p.error("select/preview 须提供 --draft")
        draft = json.loads(args.draft.read_text(encoding="utf-8"))
        if args.action == "select":
            protocol = draft["xhs_visual"]
            scores, winner = selection(protocol, draft=draft, history=history)
            if xhs_design_engine.content_layout(protocol):
                if history is None:
                    raise ValueError("新设计引擎选型须用 --flow 读取近期成品")
                xhs_diversity.validate_plan(protocol.get("diversity"), history)
            elif diversity_enabled(protocol) and winner is not None:
                validate_composition(draft, history)
            result = {"status": "selected" if winner else "no_suitable_reference", "scores": scores, "selected": winner}
            if cover_check_enabled(protocol):
                result["recent_style_usage"] = dict(xhs_diversity.style_usage(history))
        else:
            if args.out is None:
                p.error("preview 须提供 --out")
            if xhs_design_engine.active(draft.get("xhs_visual")):
                xhs_design_engine.source_bytes(draft, args.draft)
            paths = image_paths(draft, args.draft)
            material_evidence = None
            if draft.get("materials") or draft.get("material_recipes") is not None:
                materials = external_materials.normalized(draft, args.draft)
                placements = external_materials.recipes(draft, materials, len(paths))
                if materials:
                    import tempfile
                    with tempfile.TemporaryDirectory(prefix="xhs-material-preview-") as temp:
                        base = Path(temp)
                        outputs = [base / f"card-{pos:02d}.png" for pos in range(1, len(paths) + 1)]
                        material_evidence = external_materials.compose_cards(
                            paths, outputs, materials, placements, page_count=len(paths))
                        result, thumbs = inspect(draft, outputs, history=history,
                                                 material_evidence=material_evidence)
                else:
                    result, thumbs = inspect(draft, paths, history=history)
            else:
                result, thumbs = inspect(draft, paths, history=history)
            args.out.mkdir()
            for pos, thumb in enumerate(thumbs, 1):
                thumb.save(args.out / f"card-{pos:02d}-360.png")
            (args.out / "预检快照.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (KeyError, OSError, TypeError, ValueError) as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
