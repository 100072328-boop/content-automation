"""Validate the design-engine handoff for new Xiaohongshu image notes."""

from hashlib import sha256
from pathlib import Path

from . import concrete_structure

VERSION = "xhs-design-engine-v2"
LIBRARY = Path("data/ai-design-engine")
DIMENSIONS = ("content_type", "tone", "density", "assets")
CHECKS = ("match", "layout", "visual")


def active(protocol):
    return isinstance(protocol, dict) and protocol.get("version") == VERSION


def package_uses_engine(variant):
    reference = variant.get("visual_reference")
    return isinstance(reference, dict) and reference.get("library") == VERSION


def require_text(mapping, key):
    value = mapping.get(key) if isinstance(mapping, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"设计引擎须记录 {key}")
    return value.strip()


def content_layout(protocol):
    design = protocol.get("design")
    return active(protocol) and isinstance(design, dict) and "pages" in design


def select(protocol, base, library):
    design = protocol.get("design")
    for key in ("purpose", "disclosure", "page_count_reason", "decision"):
        require_text(design, key)
    candidates = protocol.get("candidates")
    if not isinstance(candidates, dict) or not candidates or set(candidates) - library.keys():
        raise ValueError("候选必须来自设计引擎的具体子风格")
    compare_layouts = content_layout(protocol)
    if compare_layouts and len({style[0] for style in candidates}) < 3:
        raise ValueError("须选择三个不同风格家族的参考，比较独立构图")
    scores, treatments = {}, set()
    for style, candidate in candidates.items():
        grades = candidate.get("grades", {}) if isinstance(candidate, dict) else {}
        if not isinstance(grades, dict) or set(grades) != set(DIMENSIONS) or any(
                type(value) is not int or not 0 <= value <= 5 for value in grades.values()):
            raise ValueError(f"{style} 须按内容类型、情绪、信息密度和配图条件四维打分")
        require_text(candidate, "evidence")
        if compare_layouts:
            treatment = " ".join(require_text(candidate, "treatment").split())
            if treatment in treatments:
                raise ValueError("候选须分别说明封面构图和读序")
            treatments.add(treatment)
        scores[style] = sum(grades.values())
    selected = protocol.get("selected")
    if selected not in candidates:
        raise ValueError("须锁定一套已评估的子风格")
    reference = protocol.get("reference")
    path = require_text(reference, "path")
    require_text(reference, "region")
    require_text(reference, "avoid")
    rules = reference.get("rules")
    if (not isinstance(rules, list) or len(rules) < 3
            or any(not isinstance(rule, str) or not rule.strip() for rule in rules)
            or len({rule.strip() for rule in rules}) != len(rules)):
        raise ValueError("须记录至少三条从实际参考取出的不同版式或质感特征")
    style = library[selected]
    sample = next((sample for sample in style["samples"] if sample["path"] == path), None)
    if sample is None or sha256((base / path).read_bytes()).hexdigest() != sample["sha256"]:
        raise ValueError("锁定参考及哈希必须与所选子风格登记的实图一致")
    if not (base / style["analysis"]).is_file():
        raise ValueError("未找到子风格原始解析")
    return scores, selected


def check_delivery(draft, rendered):
    protocol = draft["xhs_visual"]
    design = protocol["design"]
    images = [image["sha256"] for image in rendered["images"]]
    if "pages" in design:
        pages = design["pages"]
        if type(pages) is not int or pages < 1 or pages != len(images):
            raise ValueError("交付张数与本稿确定的页数不一致")
        return

    # Preserve the delivery contract for historical drafts based on split approval.
    approvals = protocol.get("approvals")
    if not isinstance(approvals, dict):
        raise ValueError("等待当前稿件的样图和终审确认")
    sample, final = (approvals.get(stage) for stage in ("sample", "final"))
    split = approvals.get("split")
    if not isinstance(split, dict):
        raise ValueError("须记录本稿按内容确定的页数")
    refs = [require_text(approval, "user_ref") for approval in (split, sample, final)]
    if len(set(refs)) != len(refs):
        raise ValueError("各确认阶段须分别记录对应的用户回复")
    pages = split.get("pages")
    if type(pages) is not int or pages < 1 or pages != len(images):
        raise ValueError("交付张数与本稿确定的页数不一致")
    page = sample.get("page")
    if type(page) is not int or not 1 <= page <= len(images) or sample.get("sha256") != images[page - 1]:
        raise ValueError("代表样图未确认或已修改，须核对本版样图")
    if final.get("snapshot") != rendered["snapshot"] or final.get("image_sha256") != images:
        raise ValueError("用户终审未绑定本版正文、排版计划和全部实图")


def check_review(draft, rendered):
    protocol = draft["xhs_visual"]
    review = protocol.get("review")
    rounds = review.get("rounds") if isinstance(review, dict) else None
    chosen = review.get("chosen") if isinstance(review, dict) else None
    if not isinstance(rounds, list) or type(chosen) is not int or not 1 <= chosen <= len(rounds):
        raise ValueError("须选择完成三层自审的实渲轮次")
    checked = rounds[chosen - 1]
    images = [image["sha256"] for image in rendered["images"]]
    if (not isinstance(checked, dict) or checked.get("snapshot") != rendered["snapshot"]
            or checked.get("image_sha256") != images
            or checked.get("reference_path") != protocol["reference"]["path"]
            or checked.get("blockers") != []):
        raise ValueError("自审须绑定无阻断的本版实图与参考")
    check_pages(checked.get("cards"), len(images))
    structure = concrete_structure.validate_structure_review(
        checked.get("structure_review"), images, label="制作 Bot 具象主体结构审查")
    if structure["blocking"]:
        raise ValueError("具象物体自审存在结构阻断")
    return review


def check_pages(cards, count):
    if not isinstance(cards, list) or len(cards) != count:
        raise ValueError("须逐页登记三层自审结果")
    for page, card in enumerate(cards, 1):
        if not isinstance(card, dict) or card.get("page") != page:
            raise ValueError("三层自审页序无效")
        for name in CHECKS:
            check = card.get(name)
            if not isinstance(check, dict) or check.get("result") != "pass":
                raise ValueError(f"第 {page} 页的 {name} 自审未通过")
            require_text(check, "evidence")


def source_bytes(draft, draft_path):
    info = draft.get("render_source")
    name = require_text(info, "path")
    expected = require_text(info, "sha256")
    if draft_path is None or Path(name).name != name or Path(name).suffix.lower() != ".html":
        raise ValueError("排版源须为草稿同目录的离线 HTML")
    path = draft_path.parent / name
    if not path.is_file() or path.is_symlink():
        raise ValueError("排版源须为实际普通文件")
    raw = path.read_bytes()
    if not raw.strip() or sha256(raw).hexdigest() != expected:
        raise ValueError("排版源与已登记的 SHA-256 不符")
    return raw
