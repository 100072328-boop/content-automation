"""Render a verified Harness graphic assignment into an internal review package."""

import argparse
import fcntl
from datetime import datetime, timezone
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile

from . import editorial_copy, external_materials, font_license, graphic_handoff, planning_handoff as planning, publish_archive, selection, xhs_design_engine, xhs_visual, xhs_payload, xhs_diversity
from .graphic_design import choose_style, FONT_BODY, SIZE, write_image
from .project_control import ProjectGate, file_lock


def short_text(value, label, minimum, maximum):
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum:
        raise ValueError(f"{label}须为 {minimum}–{maximum} 字")
    return value.strip()


def reader_text(value, label, minimum, maximum):
    value = short_text(value, label, minimum, maximum)
    if xhs_payload.has_reader_url(value):
        raise ValueError(f"{label}不得出现来源链接，链接只作为内部证据")
    if xhs_payload.SOURCE_HEADING.search(value):
        raise ValueError(f"{label}不得使用来源或参考来源分节标题")
    if xhs_payload.AI_NOTICE.search(value):
        raise ValueError(f"{label}不添加 AI 参与说明，平台原生类型声明由发布环节处理")
    return value


def content(draft, item, *, design_engine=False):
    title = reader_text(draft["title"], "标题", 6, 64)
    note = reader_text(draft["note"], "正文", 150, 2800)
    cards = draft["cards"]
    uses_engine = item["format"] == "image_note" and (
        design_engine or xhs_design_engine.active(draft.get("xhs_visual")))
    if uses_engine and (not isinstance(cards, list) or not cards):
        raise ValueError("图文至少要有一张封面")
    if not uses_engine and (not isinstance(cards, list) or not 1 <= len(cards) <= external_materials.MAX_PAGES):
        raise ValueError(f"图卡须为 1–{external_materials.MAX_PAGES} 张")
    count = len(cards)
    references = {fact["claim_ref"] for fact in item["evidence"]}
    used = set()
    for card in cards:
        reader_text(card["title"], "图卡标题", 4, 38)
        reader_text(card["body"], "图卡正文", 18, 115)
        refs = card["claim_refs"]
        if not isinstance(refs, list) or not set(refs) <= references:
            raise ValueError("图卡引用超出本工单范围")
        used.update(refs)
    if not used:
        raise ValueError("至少一张事实图卡须标注所用依据")
    if len({card["title"].strip() for card in cards}) != count:
        raise ValueError("图卡标题重复")
    return title, note, cards


def custom_cards(draft, draft_path):
    if "xhs_visual" in draft:
        return xhs_visual.image_paths(draft, draft_path)
    cards = draft["cards"]
    if not any("image" in card for card in cards):
        return None
    reference = draft.get("visual_reference", {})
    if not isinstance(reference, dict) or not re.fullmatch(
        r"https://www\.xiaohongshu\.com/explore/[0-9a-f]{24}", reference.get("url", "")
    ):
        raise ValueError("定制图卡须在 visual_reference.url 指定一条对照笔记")
    for key, label in (("observed", "参考特征"), ("applied", "本稿的应用方式")):
        short_text(reference.get(key), label, 6, 260)
    base = draft_path.parent.resolve()
    paths = []
    for card in cards:
        name = card.get("image")
        if not isinstance(name, str) or Path(name).name != name or Path(name).suffix.lower() != ".png":
            raise ValueError("每张定制图卡须指定同目录的 PNG 文件名")
        path = base / name
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError("图卡文件超出草稿目录")
        paths.append(path)
    if len(set(paths)) != len(cards):
        raise ValueError("每张定制图卡须使用独立的文件")
    return paths


def preview_html(title, note, images, cards):
    paragraphs = "".join(f"<p>{escape(line.strip())}</p>" for line in note.split("\n") if line.strip())
    gallery = "".join(f'<figure><img src="{name}" alt="{escape(card["title"], quote=True)}"></figure>'
                      for name, card in zip(images, cards))
    return (
        f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        f'<title>{escape(title)}</title><style>body{{max-width:48rem;margin:auto;padding:24px;'
        'font:18px/1.75 system-ui,sans-serif;color:#202d29;background:#f5f2e9}'
        'figure{margin:24px 0}img{width:100%;height:auto;border-radius:12px}</style>'
        f'<main><h1>{escape(title)}</h1>{paragraphs}{gallery}</main></html>'
    )


def write_package(folder, project, flow, work, item, draft, *, card_images=None, history=None,
                  draft_path=None, rework=None):
    title, note, cards = content(draft, item)
    materials = external_materials.normalized(draft, draft_path)
    if "xhs_visual" in draft and (item["format"] != "image_note" or card_images is None):
        raise ValueError("视觉自审仅适用于有实图的小红书图文")
    base_style = None
    if card_images is None and "xhs_visual" not in draft:
        base_style = choose_style(draft.get("visual_style"), item)
    evidence = {fact["claim_ref"]: fact for fact in item["evidence"]}
    body = note
    if item["format"] == "image_note" and (problem := xhs_payload.text_problem(title, body)):
        raise ValueError(f"小红书发布文字预检失败：{problem}，标题≤20、正文≤1000，读者可见内容不含来源链接")
    folder = Path(folder)
    images = [f"card-{pos:02d}.png" for pos in range(1, len(cards) + 1)]
    if materials:
        base_dir = folder / external_materials.BASE_DIR
        base_dir.mkdir()
        base_paths = [base_dir / name for name in images]
    else:
        base_paths = [folder / name for name in images]
    if card_images is None:
        for pos, (card, path) in enumerate(zip(cards, base_paths), 1):
            write_image(path, pos, len(cards), card, evidence, base_style or choose_style(draft.get("visual_style"), item))
    else:
        from PIL import Image
        if len(card_images) != len(images):
            raise ValueError("定制图卡数量与工单要求不一致")
        hashes = set()
        for src, path in zip(card_images, base_paths):
            raw = src.read_bytes()
            digest = sha256(raw).digest()
            if digest in hashes or not 0 < len(raw) <= 12 * 1024 * 1024:
                raise ValueError("图卡重复或超过 12 MiB")
            hashes.add(digest)
            path.write_bytes(raw)
            with Image.open(path) as image:
                if image.size != SIZE or image.format != "PNG":
                    raise ValueError("定制图卡须为 1080×1440 PNG")
                image.load()
    font_summary, font_files = None, []
    if draft.get("font_license") is not None:
        if draft_path is None:
            raise ValueError("登记字体许可证据须提供草稿路径")
        font_summary, font_files = font_license.stage(
            folder, draft["font_license"], draft_path.parent, work)
    material_evidence = None
    material_records, material_files, recipe_files = [], [], []
    final_paths = base_paths
    if materials:
        placements = external_materials.recipes(draft, materials, len(images))
        final_paths = [folder / name for name in images]
        material_evidence = external_materials.compose_cards(
            base_paths, final_paths, materials, placements, page_count=len(images))
        material_records, material_files = external_materials.stage(folder, materials)
        recipe_files = [external_materials.write_recipe(folder, material_evidence)]
    forbidden = set((rework or {}).get("previous_card_sha256", []))
    for path in final_paths:
        if sha256(path.read_bytes()).hexdigest() in forbidden:
            raise ValueError("返工图卡不得复用退回版本的任何图片")
    audit = None
    if "xhs_visual" in draft:
        audit = xhs_visual.approved_review(
            draft, final_paths, history=history, material_evidence=material_evidence)
        if font_summary:
            reviewed_fonts = audit["review"]["rounds"][audit["review"]["chosen"] - 1].get("font_license")
            if reviewed_fonts != font_summary:
                raise ValueError("自审字体许可记录与交付目录中的实际字体证据不一致")
    visual_style = (
        f"{audit['version']}/{audit['selected']}" if audit else
        "custom" if card_images is not None else base_style
    )
    (folder / "正文.md").write_text(f"# {title}\n\n{body}\n",
                                   encoding="utf-8")
    (folder / "预览.html").write_text(
        preview_html(title, note, images, cards),
        encoding="utf-8")
    engine_files = ()
    if audit and xhs_design_engine.active(audit):
        source = xhs_design_engine.source_bytes(draft, draft_path)
        (folder / "排版源.html").write_bytes(source)
        engine_files = ("排版源.html",)
    audit_files = ("出图自审.json",) if audit else ()
    if audit:
        (folder / audit_files[0]).write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    entries = []
    for name in ("正文.md", "预览.html", *images, *audit_files, *engine_files):
        data = (folder / name).read_bytes()
        entry = {"path": name, "bytes": len(data), "sha256": sha256(data).hexdigest()}
        if name in images:
            entry.update(width=SIZE[0], height=SIZE[1])
        entries.append(entry)
    if materials:
        for path in base_paths:
            data = path.read_bytes()
            entries.append({"path": path.relative_to(folder).as_posix(), "bytes": len(data),
                            "sha256": sha256(data).hexdigest()})
    entries.extend(material_files)
    entries.extend(recipe_files)
    entries.extend(font_files)
    manifest = {
        "candidate_result": {"project_id": project, "mode": "internal", "production_status": "local_files_created",
                             "delivery_status": "not_submitted", "service_result_code": None,
                             "registered_content_ref": None, "registered_package_ref": None, "emitted_events": []},
        "package_manifest": {"internal_only": True, "inputs": {"flow_ref": flow, "work_ref": "#" + work,
                             "planning_work": "#" + item["planning_work"], "angle_ref": item["angle_ref"]},
                             "files": entries},
        "content_variant": {"project_id": project, "title": title, "format": item["format"],
                            "note_file": "正文.md", "card_order": images, "preview_file": "预览.html",
                            "visual_style": visual_style,
                            "card_titles": [card["title"].strip() for card in cards]},
        "citation_map": {"note": list(evidence.values()),
                         "cards": {name: card["claim_refs"] for name, card in zip(images, cards)}},
        "license_manifest": {"evidence_use": "原文链接和可归因事实转述",
                             "images": external_materials.license_text(card_images, materials, audit)},
        "production_check": {"files": "pass", "image_decode": "pass", "dimensions": "pass",
                             "publication_review": "pending"},
    }
    if audit:
        manifest["content_variant"]["visual_review_file"] = audit_files[0]
        manifest["content_variant"]["visual_reference"] = {
            "library": audit["version"], "style": audit["selected"], "use": "内部风格对照"
        }
        manifest["production_check"]["xhs_visual_self_review"] = "pass"
        manifest["production_check"]["concrete_structure_review"] = "pass"
        if "similarity" in audit["rendered"]:
            manifest["production_check"]["xhs_layout_diversity"] = "pass"
    elif card_images is not None:
        manifest["content_variant"]["visual_reference"] = draft["visual_reference"]
    if engine_files:
        manifest["content_variant"]["render_source_file"] = engine_files[0]
    if material_records:
        manifest["material_sources"] = material_records
        manifest["content_variant"]["material_bindings"] = [
            list(card.get("materials", [])) for card in cards
        ]
        manifest["material_composition"] = external_materials.manifest_composition(material_evidence)
    if font_summary:
        manifest["license_manifest"]["fonts"] = font_summary
    if rework:
        manifest["production_check"]["formal_rework"] = {
            "round": rework["round"], "from_manifest_sha256": rework["previous_manifest_sha256"]}
    if item.get("editorial_priority") == graphic_handoff.selection.launch_priority.MAJOR:
        manifest["package_manifest"]["inputs"].update(
            editorial_priority=item["editorial_priority"], major_launch=item["major_launch"])
    (folder / "成品清单.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def write_resubmission(folder, root, flow, work, item, draft, source_manifest, expected_sha256=None):
    """Re-deliver one unchanged verified package under a new work order.

    This is an exact-version resubmission: all previously delivered payload
    files (note, preview, cards, author self-review and attachments) are
    reused byte-for-byte. Only the manifest's work binding is renewed.
    """
    project = planning.PROJECT
    root = Path(root).resolve()
    source = Path(source_manifest)
    if not source.is_absolute():
        source = root / source
    source = source.resolve(strict=True)
    delivery_root = (root / "交付").resolve(strict=True)
    if (not source.is_relative_to(delivery_root) or source.name != "成品清单.json"):
        raise ValueError("同成品重交来源须为交付目录中的成品清单")
    raw = source.read_bytes()
    digest = sha256(raw).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise ValueError("同成品重交来源清单 SHA-256 与指定值不符")
    manifest = json.loads(raw)
    old_variant, entries = publish_archive.manifest_files(manifest)
    package = manifest["package_manifest"]
    candidate = manifest["candidate_result"]
    old_inputs = package["inputs"]
    old_work = old_inputs["work_ref"].lstrip("#")
    if (not re.fullmatch(r"W\d+", old_work) or old_work == work
            or old_inputs["flow_ref"] != flow
            or old_inputs["planning_work"] != "#" + item["planning_work"]
            or old_inputs["angle_ref"] != item["angle_ref"]
            or old_variant["format"] != item["format"]
            or package.get("internal_only") is not True
            or candidate.get("project_id") != project
            or candidate.get("mode") != "internal"
            or candidate.get("production_status") != "local_files_created"
            or candidate.get("delivery_status") != "not_submitted"):
        raise ValueError("同成品重交来源与本工单的项目、范围、格式或状态不一致")
    source_dir = source.parent
    if source_dir.name != f"{old_work}-{flow}":
        raise ValueError("同成品重交来源目录与来源清单工单不符")
    if publish_archive.actual_package_files(source_dir, source.name) != set(entries):
        raise ValueError("同成品重交来源目录包含清单外文件或缺失文件")
    for name, (size, expected) in entries.items():
        path = publish_archive.confined(source_dir, source_dir / name)
        data = path.read_bytes()
        if len(data) != size or sha256(data).hexdigest() != expected:
            raise ValueError(f"同成品重交来源文件字节或哈希不符：{name}")

    title, note, cards = content(draft, item)
    images = [f"card-{pos:02d}.png" for pos in range(1, len(cards) + 1)]
    if (title != old_variant["title"]
            or old_variant["note_file"] != "正文.md"
            or old_variant.get("preview_file") != "预览.html"
            or old_variant["card_order"] != images
            or old_variant["card_titles"] != [card["title"].strip() for card in cards]
            or entries["正文.md"][0] == 0
            or (source_dir / "正文.md").read_bytes() != f"# {title}\n\n{note}\n".encode("utf-8")
            or (source_dir / "预览.html").read_bytes() != preview_html(title, note, images, cards).encode("utf-8")):
        raise ValueError("当前草稿内容与原交付不一致，不能作为同成品重交")

    folder = Path(folder)
    for name in entries:
        destination = folder / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_dir / name, destination)
        if sha256(destination.read_bytes()).hexdigest() != entries[name][1]:
            raise ValueError(f"同成品重交复制后哈希不符：{name}")
    renewed = json.loads(raw)
    renewed["package_manifest"]["inputs"]["work_ref"] = "#" + work
    (folder / "成品清单.json").write_text(json.dumps(renewed, ensure_ascii=False, indent=2), encoding="utf-8")
    if publish_archive.actual_package_files(folder) != set(entries):
        raise ValueError("同成品重交暂存包文件集合与清单不一致")


def deliver(root, home, flow, work, draft, *, card_images=None, draft_path=None,
            resubmit_from=None, resubmit_sha256=None):
    gate = ProjectGate(root)

    def verify():
        result = graphic_handoff.run(root, home, datetime.now(timezone.utc), "verify", flow, work)
        if result["status"] != "ready":
            raise ValueError(f"图文工单当前不可交付：{result['status']}")
        return result["item"]

    with file_lock(gate.directory / "graphic-delivery.lock", fcntl.LOCK_EX), gate.work() as running:
        if not running:
            raise ValueError("项目已暂停")
        item = verify()
        target = root / "交付" / f"{work}-{flow}"
        if resubmit_from is not None:
            if target.exists():
                raise ValueError("同成品重交目标目录已存在，拒绝覆盖")
            staged = Path(tempfile.mkdtemp(prefix=".图文-", dir=target.parent))
            try:
                write_resubmission(staged, root, flow, work, item, draft, resubmit_from, resubmit_sha256)
                verify()
                staged.rename(target)
            finally:
                if staged.exists():
                    shutil.rmtree(staged)
            return {"manifest": str((target / "成品清单.json").relative_to(root))}
        if target.is_dir():
            manifest = json.loads((target / "成品清单.json").read_text(encoding="utf-8"))
            inputs = manifest["package_manifest"]["inputs"]
            if (inputs["flow_ref"] != flow or inputs["work_ref"] != "#" + work
                    or inputs["planning_work"] != "#" + item["planning_work"]
                    or inputs["angle_ref"] != item["angle_ref"]):
                raise ValueError("同名交付目录与本工单不符")
        else:
            editorial_copy.check_delivery(root, item, work, draft)
            rework = item.get("rework")
            if item["format"] == "image_note" and "xhs_visual" not in draft:
                raise ValueError("新的小红书图文须按现行视觉选型方案完成选型与实图自审")
            history = None
            if item["format"] == "image_note":
                protocol = draft["xhs_visual"]
                engine_enabled = root / xhs_design_engine.LIBRARY / "启用.json"
                strict_contract = rework or not any((root / "交付").glob(f"W*-{flow}/成品清单.json"))
                if (strict_contract and engine_enabled.is_file()
                        and item["assignment_created_at"] >= json.loads(engine_enabled.read_text())["assignments_from_ms"]
                        and not xhs_design_engine.active(protocol)):
                    raise ValueError("新小红书图文须使用 AI 设计引擎，并完成本版确认与实图自审")
                if xhs_design_engine.active(protocol):
                    xhs_design_engine.source_bytes(draft, draft_path)
                elif rework or item["assignment_created_at"] >= xhs_visual.MATCH_REQUIRED_FROM_MS:
                    xhs_visual.match_context(protocol, draft)
                strict_contract = strict_contract and not xhs_design_engine.active(protocol)
                if (strict_contract and item["assignment_created_at"] >= xhs_visual.DIVERSITY_REQUIRED_FROM_MS
                        and not xhs_visual.diversity_enabled(protocol)):
                    raise ValueError("新选题和返工稿须用 content-first-v2 和近期实图构图对照")
                if (strict_contract and item["assignment_created_at"] >= xhs_visual.DIVERSITY_REQUIRED_FROM_MS
                        and protocol.get("version") != xhs_visual.OPEN_VERSION):
                    raise ValueError("新选题和返工稿须用 xhs-open-v3 开放风格库，含 W111 与早期科技薯案例")
                if (strict_contract
                        and item["assignment_created_at"] >= xhs_visual.COVER_MATCH_REQUIRED_FROM_MS
                        and not xhs_visual.cover_check_enabled(protocol)):
                    raise ValueError("新选题和返工稿须用 content-first-v3 复核风格与封面实图")
                if xhs_visual.diversity_enabled(protocol):
                    history = xhs_diversity.recent(root, planning.PROJECT, flow)
                    xhs_visual.validate_composition(draft, history)
            staged = Path(tempfile.mkdtemp(prefix=".图文-", dir=target.parent))
            try:
                write_package(staged, planning.PROJECT, flow, work, item, draft, card_images=card_images,
                              history=history, draft_path=draft_path, rework=rework)
                editorial_copy.check_delivery(root, verify(), work, draft)
                staged.rename(target)
            finally:
                if staged.exists():
                    shutil.rmtree(staged)
    return {"manifest": str((target / "成品清单.json").relative_to(root))}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--flow", required=True)
    parser.add_argument("--work", required=True)
    parser.add_argument("--draft", required=True, type=Path)
    parser.add_argument("--resubmit-from", type=Path,
                        help="同一成品合规重交：旧交付成品清单路径；全部受登记文件逐字节复用，仅更新清单工单绑定")
    parser.add_argument("--resubmit-sha256",
                        help="同成品重交来源清单的预期 SHA-256，用于防止取错来源版本")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"FLOW-\d{8}-\d{16}", args.flow) or not re.fullmatch(r"W\d+", args.work):
        parser.error("flow 或工单编号无效")
    if args.resubmit_sha256 and not args.resubmit_from:
        parser.error("--resubmit-sha256 须与 --resubmit-from 一起使用")
    try:
        draft = json.loads(args.draft.read_text(encoding="utf-8"))
        receipt = deliver(planning.ROOT, planning.HARNESS_HOME, args.flow, args.work, draft,
                          card_images=(None if args.resubmit_from else custom_cards(draft, args.draft)),
                          draft_path=args.draft, resubmit_from=args.resubmit_from,
                          resubmit_sha256=args.resubmit_sha256)
        editorial_copy.content_evolution.index_after_work(planning.ROOT)
        print("图文回执 " + selection.encode(receipt))
    except (OSError, KeyError, TypeError, ValueError, ImportError) as error:
        print(selection.encode({"status": "blocked", "reason": str(error)}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
