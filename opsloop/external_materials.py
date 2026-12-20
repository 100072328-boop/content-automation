"""Validate real logos, product images and other sourced material used in cards.

The generator remains unchanged.  This module closes the evidence gap between a
draft that uses a real brand asset and the signed delivery package that C05
inspects: every asset must point to a local source file, a public source URL,
a retrieval time, a usage basis and the pages on which it is used.
"""

from datetime import datetime
from hashlib import sha256
from pathlib import Path
import re
from urllib.parse import urlsplit

MAX_MATERIALS = 12
MAX_BYTES = 10 * 1024 * 1024
EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".svg"}
KINDS = {"logo", "product_image", "official_screenshot", "photo", "other"}
ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
HEX = re.compile(r"^[0-9a-f]{64}$")
FIELDS = ("id", "kind", "name", "owner", "source_url", "source_name", "retrieved_at",
          "usage_basis", "original_file", "original_sha256", "changes")
LIMITS = {"name": 80, "owner": 80, "source_url": 600, "source_name": 80,
          "usage_basis": 300, "original_file": 200, "changes": 300}
PLACEHOLDERS = {"待补", "待补充", "todo", "tbd", "none", "n/a", "未知", "以后补", "见附件"}


def _text(value, label, limit):
    if (not isinstance(value, str) or not 0 < len(value.strip()) <= limit
            or any(ord(ch) < 32 for ch in value)):
        raise ValueError(f"{label}须为 1–{limit} 字的单段文字")
    cleaned = value.strip()
    if cleaned.casefold() in PLACEHOLDERS or cleaned.startswith("http") and label != "source_url":
        raise ValueError(f"{label}不能使用占位内容")
    return cleaned


def _url(value):
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or any(ch.isspace() for ch in value)):
        raise ValueError("素材 source_url 须为可公开访问的 https 链接")
    return value


def _time(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("素材 retrieved_at 须为带时区的完整 ISO 时间")
    text = value.strip()
    normalized = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as error:
        raise ValueError("素材 retrieved_at 须为带时区的完整 ISO 时间") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("素材 retrieved_at 须包含明确时区")
    if parsed.year < 2000 or parsed.year > 2100:
        raise ValueError("素材 retrieved_at 时间无效")
    return text


def _file(base, material):
    name = material["original_file"]
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"素材 {material['id']} 原始文件须位于草稿目录内")
    candidate = base
    try:
        for part in relative.parts:
            candidate = candidate / part
            if candidate.is_symlink():
                raise ValueError(f"素材 {material['id']} 原始文件路径不得包含符号链接")
        resolved = candidate.resolve(strict=True)
        root = base.resolve(strict=True)
    except OSError as error:
        raise ValueError(f"素材 {material['id']} 原始文件不存在") from error
    if (not resolved.is_relative_to(root) or not resolved.is_file()
            or candidate.resolve(strict=True) != resolved):
        raise ValueError(f"素材 {material['id']} 原始文件须为草稿目录内的普通文件")
    if resolved.suffix.lower() not in EXTENSIONS:
        raise ValueError(f"素材 {material['id']} 仅支持 PNG、JPEG、WebP 或 SVG")
    size = resolved.stat().st_size
    if not 0 < size <= MAX_BYTES:
        raise ValueError(f"素材 {material['id']} 原始文件为空或超过 10 MiB")
    return resolved


def normalized(draft, draft_path):
    """Return a checked, serialisable evidence list for the draft."""
    raw = draft.get("materials", [])
    if raw is None:
        raw = []
    if not isinstance(raw, list) or len(raw) > MAX_MATERIALS:
        raise ValueError(f"materials 须为不超过 {MAX_MATERIALS} 项的列表")
    cards = draft.get("cards", [])
    if not isinstance(cards, list):
        raise ValueError("cards 无效")
    references = []
    for page, card in enumerate(cards, 1):
        used = card.get("materials", []) if isinstance(card, dict) else []
        if not isinstance(used, list) or any(not isinstance(item, str) for item in used):
            raise ValueError(f"第 {page} 张图卡的 materials 引用无效")
        references.append((page, used))
        for key in ("image", "title", "visual_plan"):
            if key in card and not isinstance(card[key], (str, dict)):
                raise ValueError(f"第 {page} 张图卡字段 {key} 无效")
    base = draft_path.expanduser().absolute().parent if draft_path is not None else None
    items, seen = [], set()
    for entry in raw:
        if not isinstance(entry, dict) or set(entry) - set(FIELDS):
            raise ValueError("素材登记包含未知字段或格式无效")
        if any(key not in entry for key in FIELDS):
            raise ValueError("素材登记缺少来源、时间、使用依据、原始文件或变更说明")
        material = {key: _text(entry[key], f"素材 {key}", LIMITS.get(key, 80))
                    for key in FIELDS if key != "kind"}
        material["kind"] = entry["kind"]
        if material["kind"] not in KINDS:
            raise ValueError("素材类型无效")
        if not ID.fullmatch(material["id"]) or material["id"] in seen:
            raise ValueError("素材编号无效或重复")
        seen.add(material["id"])
        material["source_url"] = _url(material["source_url"])
        material["retrieved_at"] = _time(material["retrieved_at"])
        if not HEX.fullmatch(material["original_sha256"]):
            raise ValueError(f"素材 {material['id']} original_sha256 无效")
        if base is None:
            raise ValueError("使用真实外部素材须提供草稿文件路径以核对原始证据")
        source = _file(base, material)
        data = source.read_bytes()
        if sha256(data).hexdigest() != material["original_sha256"]:
            raise ValueError(f"素材 {material['id']} 原始文件哈希与登记不符")
        material["_source"] = source
        material["_extension"] = source.suffix.lower()
        items.append(material)
    used_pages = {material["id"]: [] for material in items}
    for page, used in references:
        if len(set(used)) != len(used):
            raise ValueError(f"第 {page} 张图卡重复引用同一素材")
        for material_id in used:
            if material_id not in used_pages:
                raise ValueError(f"第 {page} 张图卡引用了未登记的素材 {material_id}")
            used_pages[material_id].append(page)
    for material in items:
        pages = used_pages[material["id"]]
        if not pages:
            raise ValueError(f"素材 {material['id']} 未绑定任何图卡")
        material["used_in"] = pages
    return items


def stage(folder, materials):
    """Copy original evidence files into the package and return manifest records."""
    if not materials:
        return [], []
    evidence_dir = folder / "素材"
    evidence_dir.mkdir(exist_ok=True)
    if evidence_dir.is_symlink() or evidence_dir.resolve(strict=True) != evidence_dir:
        raise ValueError("素材目录不得使用符号链接")
    records, files, seen = [], [], set()
    for material in materials:
        name = f"素材/{material['id']}{material['_extension']}"
        if name.casefold() in seen:
            raise ValueError("素材包内文件名重复或大小写冲突")
        seen.add(name.casefold())
        data = material["_source"].read_bytes()
        if (not data or len(data) > MAX_BYTES
                or sha256(data).hexdigest() != material["original_sha256"]):
            raise ValueError(f"素材 {material['id']} 原始证据在校验后发生变化")
        target = folder / name
        with target.open("xb") as output:
            output.write(data)
        written = target.read_bytes()
        if len(written) != len(data) or sha256(written).hexdigest() != material["original_sha256"]:
            raise ValueError(f"素材 {material['id']} 写入后校验未通过")
        record = {key: material[key] for key in FIELDS}
        record["used_in"] = list(material["used_in"])
        record["package_file"] = name
        records.append(record)
        files.append({"path": name, "bytes": len(data), "sha256": sha256(data).hexdigest()})
    return records, files


def _pages(value, total, label):
    if (not isinstance(value, list) or not value
            or any(type(page) is not int or not 1 <= page <= total for page in value)
            or value != sorted(set(value))):
        raise ValueError(label)
    return value


def verify_manifest(manifest, folder, entries):
    """Recheck a packaged delivery; historical packages without materials pass."""
    if "material_sources" not in manifest:
        return []
    items = manifest["material_sources"]
    if not isinstance(items, list) or not items or len(items) > MAX_MATERIALS:
        raise ValueError("成品清单素材来源记录无效")
    variant = manifest.get("content_variant", {})
    card_order = variant.get("card_order", [])
    bindings = variant.get("material_bindings")
    if (not isinstance(card_order, list) or not card_order or len(set(card_order)) != len(card_order)
            or not isinstance(bindings, list) or len(bindings) != len(card_order)
            or any(not isinstance(row, list) or any(not isinstance(name, str) for name in row)
                   or len(set(row)) != len(row) for row in bindings)):
        raise ValueError("成品素材图卡绑定无效")
    if not isinstance(entries, dict):
        raise ValueError("成品包文件记录无效")
    folded = set()
    for name in entries:
        if not isinstance(name, str) or not name or "\\" in name or name.startswith("/"):
            raise ValueError("成品包文件路径无效")
        if name.casefold() in folded:
            raise ValueError("成品包文件路径大小写冲突")
        folded.add(name.casefold())
    seen, package_files = set(), set()
    staged_names = {name for name in entries if isinstance(name, str) and name.startswith("素材/")}
    if any(not re.fullmatch(r"素材/[a-z0-9][a-z0-9-]{1,39}\.[a-z0-9]+", name) for name in staged_names):
        raise ValueError("成品包素材子目录文件命名无效")
    for item in items:
        if (not isinstance(item, dict)
                or set(item) != set(FIELDS) | {"used_in", "package_file"}):
            raise ValueError("成品清单素材来源字段不完整或包含未知字段")
        material = {key: _text(item[key], f"素材 {key}", LIMITS.get(key, 80))
                    for key in FIELDS if key != "kind"}
        material["kind"] = item["kind"]
        if material["kind"] not in KINDS or not ID.fullmatch(material["id"]) or material["id"] in seen:
            raise ValueError("成品素材编号或类型无效")
        seen.add(material["id"])
        _url(material["source_url"])
        _time(material["retrieved_at"])
        if not HEX.fullmatch(material["original_sha256"]):
            raise ValueError("成品素材哈希登记无效")
        pages = _pages(item["used_in"], len(card_order), "成品素材页面绑定无效")
        expected_pages = [page for page, row in enumerate(bindings, 1) if material["id"] in row]
        if pages != expected_pages:
            raise ValueError("成品素材页面绑定与图卡引用不一致")
        name = item["package_file"]
        suffix = Path(name).suffix.lower() if isinstance(name, str) else ""
        if (not isinstance(name, str) or name != f"素材/{material['id']}{suffix}"
                or suffix not in EXTENSIONS or name in package_files):
            raise ValueError("成品素材包内路径无效")
        package_files.add(name)
        record = entries.get(name)
        if (not isinstance(record, (tuple, list)) or len(record) < 2
                or type(record[0]) is not int or record[0] <= 0 or record[0] > MAX_BYTES
                or record[1] != material["original_sha256"]):
            raise ValueError("成品素材证据未登记或哈希不符")
    for row in bindings:
        if any(material_id not in seen for material_id in row):
            raise ValueError("成品图卡引用了未登记的素材")
    if package_files != staged_names:
        raise ValueError("成品包内素材文件与清单不一一对应")
    return items


def license_text(card_images, materials, audit):
    if materials:
        return "本地排版图卡含已登记外部素材；原始证据与用途见 material_sources，身份、内容与使用依据须经质检核验"
    if audit or card_images is not None:
        return "本地排版图卡；风格参考和自审记录不构成外部素材登记，成品中使用的品牌、产品或现实对象素材须逐项登记并经质检核验"
    return "本地文字排版与原创版式，未登记外部图片素材"
