"""Validate, compose and replay sourced logos, product images and photos.

Real assets are evidence only after they have been placed into the final card.
This module keeps the authored recipe small and deterministic: a PNG/JPEG/WebP
original is fitted with ``contain`` into an integer box on a 1080×1440 PNG,
then the final PNG is saved with fixed Pillow parameters.  Validation replays
that exact recipe from the packaged original and pre-composition base card.
"""

from datetime import datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit
import json
import re
import stat

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_MATERIALS = 12
MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 18
MAX_IMAGE_PIXELS = 40_000_000
WIDTH, HEIGHT = 1080, 1440
EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
IMAGE_FORMATS = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "webp": "WEBP"}
KINDS = {"logo", "product_image", "official_screenshot", "photo", "other"}
RENDERER = "xhs-material-contain-v1"
RECIPE_VERSION = 1
RECIPE_FILE = "素材配方.json"
BASE_DIR = "底图"
FITS = {"contain"}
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


def _relative_name(value, label, *, limit=300):
    """Reject malformed paths before touching the filesystem."""
    if (not isinstance(value, str) or not 0 < len(value) <= limit
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
            or "\\" in value or value.startswith("/") or re.match(r"^[A-Za-z]:", value)):
        raise ValueError(f"{label}路径无效")
    parts = value.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"{label}路径无效")
    return parts


def _regular(root, parts, label):
    """Return a non-symlink regular file beneath an already resolved root."""
    current = root
    for part in parts:
        current = current / part
        try:
            info = current.lstat()
        except OSError as error:
            raise ValueError(f"{label}不存在") from error
        if stat.S_ISLNK(info.st_mode):
            raise ValueError(f"{label}路径不得包含符号链接")
    if not stat.S_ISREG(current.lstat().st_mode):
        raise ValueError(f"{label}须为普通文件")
    if current.resolve(strict=True) != current:
        raise ValueError(f"{label}路径无效")
    return current


def _image_size(raw, label, extension=None):
    try:
        with Image.open(BytesIO(raw)) as image:
            if extension is not None and image.format != IMAGE_FORMATS[extension.lower().lstrip(".")]:
                raise ValueError(f"{label}扩展名与实际图片格式不符")
            if getattr(image, "n_frames", 1) != 1:
                raise ValueError(f"{label}须为单帧图片")
            width, height = image.size
            if not 0 < width <= 20000 or not 0 < height <= 20000 or width * height > MAX_IMAGE_PIXELS:
                raise ValueError(f"{label}图片尺寸无效或过大")
            image.load()
    except (UnidentifiedImageError, OSError, SyntaxError) as error:
        raise ValueError(f"{label}不是可解码的图片") from error
    return width, height


def _file(base, material):
    if not isinstance(base, Path) or not base.is_dir() or base.is_symlink():
        raise ValueError(f"素材 {material['id']} 草稿目录无效")
    root = base.resolve(strict=True)
    parts = _relative_name(material["original_file"], f"素材 {material['id']} 原始文件")
    source = _regular(root, parts, f"素材 {material['id']} 原始文件")
    if not source.is_relative_to(root):
        raise ValueError(f"素材 {material['id']} 原始文件须位于草稿目录内")
    extension = source.suffix.lower()
    if extension not in EXTENSIONS:
        raise ValueError(f"素材 {material['id']} 仅支持 PNG、JPEG 或 WebP")
    size = source.stat().st_size
    if not 0 < size <= MAX_BYTES:
        raise ValueError(f"素材 {material['id']} 原始文件为空或超过 10 MiB")
    raw = source.read_bytes()
    if len(raw) != size or sha256(raw).hexdigest() != material["original_sha256"]:
        raise ValueError(f"素材 {material['id']} 原始文件哈希与登记不符")
    _image_size(raw, f"素材 {material['id']} 原始文件", extension)
    return source


def _public_record(material):
    record = {key: material[key] for key in FIELDS}
    record["used_in"] = list(material["used_in"])
    record["package_file"] = material["package_file"]
    return record


def _evidence_record(material):
    record = _public_record(material)
    record["package_pages"] = list(material.get("package_pages", material["used_in"]))
    return record


def normalized(draft, draft_path):
    """Return checked material evidence with internal source bytes for staging."""
    raw = draft.get("materials", [])
    if raw is None:
        raw = []
    if not isinstance(raw, list) or len(raw) > MAX_MATERIALS:
        raise ValueError(f"materials 须为不超过 {MAX_MATERIALS} 项的列表")
    cards = draft.get("cards", [])
    if not isinstance(cards, list) or len(cards) > MAX_PAGES:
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
        raw_source = _file(base, material)
        material["_source"] = raw_source
        material["_extension"] = raw_source.suffix.lower()
        material["package_file"] = f"素材/{material['id']}{material['_extension']}"
        material["_bytes"] = raw_source.read_bytes()
        if sha256(material["_bytes"]).hexdigest() != material["original_sha256"]:
            raise ValueError(f"素材 {material['id']} 原始证据在校验后发生变化")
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
        material["package_pages"] = pages
    return items


def _placement_rows(raw, materials, cards, page_count):
    if raw is None:
        raw = []
    if not isinstance(raw, list) or len(raw) > MAX_MATERIALS * MAX_PAGES:
        raise ValueError("material_recipes 须为素材摆放配方列表")
    by_id = {item["id"]: item for item in materials}
    bindings = {}
    placements = []
    seen_targets, seen_boxes = set(), set()
    for entry in raw:
        if not isinstance(entry, dict) or set(entry) != {"page", "material_id", "box", "fit"}:
            raise ValueError("每条素材配方须且仅包含 page、material_id、box、fit")
        page, material_id, box, fit = (entry[key] for key in ("page", "material_id", "box", "fit"))
        if type(page) is not int or not 1 <= page <= page_count:
            raise ValueError("素材配方页码无效")
        if not isinstance(material_id, str) or material_id not in by_id:
            raise ValueError("素材配方引用了未登记的素材")
        if (not isinstance(box, list) or len(box) != 4
                or any(type(value) is not int for value in box)):
            raise ValueError("素材配方 box 须为四个整数 [x,y,宽,高]")
        x, y, width, height = box
        if (x < 0 or y < 0 or width <= 0 or height <= 0
                or x + width > WIDTH or y + height > HEIGHT):
            raise ValueError("素材配方越界、空框或坐标无效")
        if fit not in FITS:
            raise ValueError("素材配方仅支持等比 contain 模式")
        target = (page, material_id)
        position = (page, x, y, width, height)
        if target in seen_targets:
            raise ValueError("同一张图卡的同一素材只能有一个合成目标")
        if position in seen_boxes:
            raise ValueError("素材配方包含重复位置")
        seen_targets.add(target)
        seen_boxes.add(position)
        card = cards[page - 1] if isinstance(cards[page - 1], dict) else {}
        referenced = card.get("materials", [])
        if material_id not in referenced:
            raise ValueError("素材配方与图卡 materials 引用不一致")
        item = by_id[material_id]
        package_file = item.get("package_file") or f"素材/{material_id}{item['_extension']}"
        placements.append({"page": page, "material_id": material_id,
                           "package_file": package_file, "box": list(box), "fit": fit})
        bindings.setdefault(page, set()).add(material_id)
    for page, card in enumerate(cards, 1):
        referenced = card.get("materials", []) if isinstance(card, dict) else []
        if set(referenced) != bindings.get(page, set()):
            raise ValueError(f"第 {page} 张图卡的真实素材没有完整合成配方")
    return placements


def recipes(draft, materials, page_count=None):
    """Validate draft material_recipes and return canonical, serialisable placements."""
    cards = draft.get("cards", [])
    if page_count is None:
        page_count = len(cards)
    if not isinstance(cards, list) or len(cards) != page_count or not 1 <= page_count <= MAX_PAGES:
        raise ValueError("素材配方图卡数量无效")
    raw = draft.get("material_recipes")
    placements = _placement_rows(raw, materials, cards, page_count)
    if materials and not placements:
        raise ValueError("登记了真实素材却没有逐页合成配方；只登记或复制原件不合格")
    if not materials and placements:
        raise ValueError("没有真实素材登记却提供了素材配方")
    return placements


def _recipe_document(materials, placements, page_count):
    by_id = {item["id"]: item for item in materials}
    cards = []
    for page in range(1, page_count + 1):
        rows = [{"material_id": row["material_id"], "package_file": row["package_file"],
                 "box": list(row["box"]), "fit": row["fit"]}
                for row in placements if row["page"] == page]
        # Validate every package file rather than trusting the caller's recipe.
        for row in rows:
            item = by_id[row["material_id"]]
            expected = item.get("package_file") or f"素材/{row['material_id']}{item['_extension']}"
            if row["package_file"] != expected:
                raise ValueError("素材配方包内路径无效")
        cards.append({"page": page, "base": f"{BASE_DIR}/card-{page:02d}.png",
                      "card": f"card-{page:02d}.png", "placements": rows})
    return {"version": RECIPE_VERSION, "cards": cards}


def _recipe_bytes(document):
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _load_image(raw, label, *, expected_format=None, expected_size=None):
    try:
        with Image.open(BytesIO(raw)) as source:
            if expected_format is not None and source.format != expected_format:
                raise ValueError(f"{label}格式无效")
            if getattr(source, "n_frames", 1) != 1:
                raise ValueError(f"{label}须为单帧图片")
            size = source.size
            if (not 0 < size[0] <= 20000 or not 0 < size[1] <= 20000
                    or size[0] * size[1] > MAX_IMAGE_PIXELS):
                raise ValueError(f"{label}图片尺寸无效或过大")
            if expected_size is not None and size != expected_size:
                raise ValueError(f"{label}须为 1080×1440 PNG")
            source.load()
            oriented = ImageOps.exif_transpose(source)
            return oriented.convert("RGBA")
    except (UnidentifiedImageError, OSError, SyntaxError) as error:
        raise ValueError(f"{label}不是可解码的图片") from error


def _png_bytes(image):
    output = BytesIO()
    image.save(output, format="PNG", optimize=False, compress_level=6)
    return output.getvalue()


def _compose_bytes(base_raw, placements, lookup):
    base = _load_image(base_raw, "底图", expected_format="PNG", expected_size=(WIDTH, HEIGHT))
    for row in placements:
        source = _load_image(lookup[row["package_file"]], f"素材 {row['material_id']}")
        x, y, box_width, box_height = row["box"]
        scale = min(box_width / source.width, box_height / source.height)
        new_width = max(1, min(box_width, int(round(source.width * scale))))
        new_height = max(1, min(box_height, int(round(source.height * scale))))
        fitted = source.resize((new_width, new_height), Image.Resampling.LANCZOS)
        left = x + (box_width - new_width) // 2
        top = y + (box_height - new_height) // 2
        base.alpha_composite(fitted, (left, top))
    final = _png_bytes(base)
    _image_size(final, "合成成品", ".png")
    if _load_image(final, "合成成品", expected_format="PNG", expected_size=(WIDTH, HEIGHT)).size != (WIDTH, HEIGHT):
        raise ValueError("合成成品尺寸无效")
    return final


def _material_bytes(material):
    if "_bytes" in material:
        raw = material["_bytes"]
    elif "_source" in material:
        raw = material["_source"].read_bytes()
    else:
        raise ValueError("素材缺少可读取的原始证据")
    if (not 0 < len(raw) <= MAX_BYTES
            or sha256(raw).hexdigest() != material["original_sha256"]):
        raise ValueError(f"素材 {material['id']} 原始证据在校验后发生变化")
    extension = material.get("_extension")
    if not isinstance(extension, str) or extension.lower().lstrip(".") not in IMAGE_FORMATS:
        extension = Path(material.get("package_file") or material.get("original_file") or "").suffix
    extension = extension.lower().lstrip(".")
    if extension not in IMAGE_FORMATS:
        raise ValueError(f"素材 {material['id']} 原始文件格式无效")
    _image_size(raw, f"素材 {material['id']} 原始证据", "." + extension)
    return raw


def compose_cards(base_paths, output_paths, materials, placements, *, page_count=None):
    """Compose final PNGs from base PNGs and return public replay evidence."""
    if page_count is None:
        page_count = len(base_paths)
    if len(base_paths) != page_count or len(output_paths) != page_count or not 1 <= page_count <= MAX_PAGES:
        raise ValueError("素材合成图卡数量无效")
    lookup = {material["package_file"]: _material_bytes(material) for material in materials}
    document = _recipe_document(materials, placements, page_count)
    pages = []
    for page, (base_path, output_path) in enumerate(zip(base_paths, output_paths), 1):
        base_path, output_path = Path(base_path), Path(output_path)
        base_raw = base_path.read_bytes()
        _load_image(base_raw, f"第 {page} 张底图", expected_format="PNG", expected_size=(WIDTH, HEIGHT))
        rows = document["cards"][page - 1]["placements"]
        final = _compose_bytes(base_raw, rows, lookup)
        with output_path.open("xb") as handle:
            handle.write(final)
        if output_path.read_bytes() != final:
            raise ValueError(f"第 {page} 张合成成品写入校验失败")
        pages.append({"page": page, "base": f"{BASE_DIR}/card-{page:02d}.png",
                      "base_sha256": sha256(base_raw).hexdigest(),
                      "card": f"card-{page:02d}.png", "card_sha256": sha256(final).hexdigest()})
    return {
        "renderer": RENDERER,
        "recipe": document,
        "recipe_sha256": sha256(_recipe_bytes(document)).hexdigest(),
        "materials": [_evidence_record(material) for material in materials],
        "pages": pages,
    }


def write_recipe(folder, evidence):
    """Write the canonical recipe file and return its manifest record."""
    folder = Path(folder)
    if folder.resolve(strict=True) != folder or not folder.is_dir():
        raise ValueError("素材配方目标目录无效")
    raw = _recipe_bytes(evidence["recipe"])
    if sha256(raw).hexdigest() != evidence["recipe_sha256"]:
        raise ValueError("素材配方证据哈希不符")
    target = folder / RECIPE_FILE
    with target.open("xb") as handle:
        handle.write(raw)
    if target.read_bytes() != raw:
        raise ValueError("素材配方写入后校验失败")
    return {"path": RECIPE_FILE, "bytes": len(raw), "sha256": evidence["recipe_sha256"]}


def validate_evidence(evidence, page_count=None):
    """Check the public shape shared by preview, self-review and manifests."""
    required = {"renderer", "recipe", "recipe_sha256", "materials", "pages"}
    if not isinstance(evidence, dict) or set(evidence) != required or evidence.get("renderer") != RENDERER:
        raise ValueError("真实素材合成证据无效")
    if (not isinstance(evidence["recipe_sha256"], str)
            or not HEX.fullmatch(evidence["recipe_sha256"])):
        raise ValueError("真实素材配方摘要无效")
    if sha256(_recipe_bytes(evidence["recipe"])).hexdigest() != evidence["recipe_sha256"]:
        raise ValueError("真实素材配方摘要与内容不符")
    pages = evidence["pages"]
    materials = evidence["materials"]
    if not isinstance(pages, list) or not pages or len(pages) > MAX_PAGES:
        raise ValueError("真实素材合成页面证据无效")
    if page_count is not None and len(pages) != page_count:
        raise ValueError("真实素材合成页数与图卡数量不符")
    for expected_page, row in enumerate(pages, 1):
        if (not isinstance(row, dict)
                or set(row) != {"page", "base", "base_sha256", "card", "card_sha256"}
                or row["page"] != expected_page
                or row["base"] != f"{BASE_DIR}/card-{expected_page:02d}.png"
                or row["card"] != f"card-{expected_page:02d}.png"
                or not isinstance(row["base_sha256"], str) or not HEX.fullmatch(row["base_sha256"])
                or not isinstance(row["card_sha256"], str) or not HEX.fullmatch(row["card_sha256"])):
            raise ValueError("真实素材合成页面证据无效")
    if not isinstance(materials, list) or not materials:
        raise ValueError("真实素材合成缺少原件证据")
    ids = set()
    for item in materials:
        if (not isinstance(item, dict)
                or set(item) != set(FIELDS) | {"used_in", "package_file", "package_pages"}
                or not ID.fullmatch(item.get("id", "")) or item["id"] in ids
                or not HEX.fullmatch(item.get("original_sha256", ""))):
            raise ValueError("真实素材原件证据无效")
        ids.add(item["id"])
    return evidence


def stage(folder, materials):
    """Copy original evidence files into the package and return manifest records."""
    if not materials:
        return [], []
    folder = Path(folder)
    evidence_dir = folder / "素材"
    try:
        evidence_dir.mkdir(exist_ok=False)
    except FileExistsError:
        if evidence_dir.is_symlink() or evidence_dir.resolve(strict=True) != evidence_dir:
            raise ValueError("素材目录不得使用符号链接")
    records, files, seen = [], [], set()
    for material in materials:
        name = material["package_file"]
        parts = _relative_name(name, "素材包内文件名")
        if len(parts) != 2 or parts[0] != "素材" or not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,39}\.[a-z0-9]+", parts[1]):
            raise ValueError("素材包内文件名无效")
        if name.casefold() in seen:
            raise ValueError("素材包内文件名重复或大小写冲突")
        seen.add(name.casefold())
        data = _material_bytes(material)
        target = folder / name
        with target.open("xb") as output:
            output.write(data)
        written = target.read_bytes()
        if len(written) != len(data) or sha256(written).hexdigest() != material["original_sha256"]:
            raise ValueError(f"素材 {material['id']} 写入后校验未通过")
        records.append(_public_record(material))
        files.append({"path": name, "bytes": len(data), "sha256": sha256(data).hexdigest()})
    return records, files


def _pages(value, total, label):
    if (not isinstance(value, list) or not value
            or any(type(page) is not int or not 1 <= page <= total for page in value)
            or value != sorted(set(value))):
        raise ValueError(label)
    return value


def _package_bytes(folder, name, records):
    parts = _relative_name(name, "成品包文件")
    if len(parts) == 1:
        if parts[0] in {"成品清单.json"}:
            raise ValueError("成品包引用清单自身")
    elif len(parts) == 2:
        if parts[0] not in {BASE_DIR, "素材"} or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,80}", parts[1]):
            raise ValueError("成品包文件路径无效")
    else:
        raise ValueError("成品包文件路径无效")
    path = _regular(folder, parts, "成品包文件")
    record = records.get(name)
    data = path.read_bytes()
    if (not isinstance(record, (tuple, list)) or len(record) < 2
            or type(record[0]) is not int or len(data) != record[0]
            or sha256(data).hexdigest() != record[1]):
        raise ValueError("成品包文件与清单哈希不符")
    return data


def _manifest_materials(manifest, records, folder, card_order, bindings):
    items = manifest["material_sources"]
    if not isinstance(items, list) or not items or len(items) > MAX_MATERIALS:
        raise ValueError("成品清单素材来源记录无效")
    seen, public = set(), []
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
        suffix = Path(item["package_file"]).suffix.lower() if isinstance(item["package_file"], str) else ""
        if (item["package_file"] != f"素材/{material['id']}{suffix}" or suffix not in EXTENSIONS):
            raise ValueError("成品素材包内路径无效")
        material["package_file"] = item["package_file"]
        raw = _package_bytes(folder, material["package_file"], records)
        if sha256(raw).hexdigest() != material["original_sha256"]:
            raise ValueError("成品素材证据哈希与登记不符")
        _image_size(raw, f"素材 {material['id']} 成品证据", suffix)
        material["_bytes"] = raw
        material["_extension"] = suffix
        public.append(material)
    for row in bindings:
        if any(material_id not in seen for material_id in row):
            raise ValueError("成品图卡引用了未登记的素材")
    return public


def _parse_recipe(raw, materials, bindings, page_count):
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise ValueError("素材配方不是有效 JSON") from error
    if _recipe_bytes(document) != raw:
        raise ValueError("素材配方不是固定的规范写法")
    by_id = {item["id"]: item for item in materials}
    if (not isinstance(document, dict) or set(document) != {"version", "cards"}
            or document.get("version") != RECIPE_VERSION
            or not isinstance(document.get("cards"), list) or len(document["cards"]) != page_count):
        raise ValueError("素材配方结构无效")
    placements = []
    seen_targets, seen_boxes = set(), set()
    for page, card in enumerate(document["cards"], 1):
        if (not isinstance(card, dict)
                or set(card) != {"page", "base", "card", "placements"}
                or card["page"] != page or card["base"] != f"{BASE_DIR}/card-{page:02d}.png"
                or card["card"] != f"card-{page:02d}.png"
                or not isinstance(card["placements"], list)):
            raise ValueError("素材配方页面结构无效")
        page_ids = set()
        for row in card["placements"]:
            if (not isinstance(row, dict)
                    or set(row) != {"material_id", "package_file", "box", "fit"}
                    or row["material_id"] not in by_id or row["fit"] not in FITS
                    or row["package_file"] != by_id[row["material_id"]]["package_file"]):
                raise ValueError("素材配方条目无效")
            box = row["box"]
            if (not isinstance(box, list) or len(box) != 4
                    or any(type(value) is not int for value in box)):
                raise ValueError("素材配方 box 无效")
            x, y, width, height = box
            if (x < 0 or y < 0 or width <= 0 or height <= 0
                    or x + width > WIDTH or y + height > HEIGHT):
                raise ValueError("素材配方坐标越界或为空框")
            target, position = (page, row["material_id"]), (page, *box)
            if target in seen_targets or position in seen_boxes:
                raise ValueError("素材配方包含重复目标或位置")
            seen_targets.add(target)
            seen_boxes.add(position)
            page_ids.add(row["material_id"])
            placements.append({"page": page, **row})
        if page_ids != set(bindings[page - 1]):
            raise ValueError("素材配方与图卡素材绑定不一致")
    return document, placements


def verify_manifest(manifest, folder, entries):
    """Replay packaged composition byte-for-byte.

    Historical packages with no material registry keep the legacy path and pass.
    """
    if "material_sources" not in manifest:
        if "material_composition" in manifest:
            raise ValueError("成品清单含孤立素材合成记录")
        return []
    folder = Path(folder).resolve(strict=True)
    items = manifest["material_sources"]
    variant = manifest.get("content_variant", {})
    card_order = variant.get("card_order", [])
    bindings = variant.get("material_bindings")
    if (not isinstance(card_order, list) or not 1 <= len(card_order) <= MAX_PAGES
            or len(set(card_order)) != len(card_order)
            or not isinstance(bindings, list) or len(bindings) != len(card_order)
            or any(not isinstance(row, list) or any(not isinstance(name, str) for name in row)
                   or len(set(row)) != len(row) for row in bindings)):
        raise ValueError("成品素材图卡绑定无效")
    if not isinstance(entries, dict):
        raise ValueError("成品包文件记录无效")
    folded = set()
    for name in entries:
        _relative_name(name, "成品包文件")
        if name.casefold() in folded:
            raise ValueError("成品包文件路径大小写冲突")
        folded.add(name.casefold())
    materials = _manifest_materials(manifest, entries, folder, card_order, bindings)
    composition = manifest.get("material_composition")
    if (not isinstance(composition, dict)
            or set(composition) != {"renderer", "recipe_file", "recipe_sha256", "pages"}
            or composition.get("renderer") != RENDERER or composition.get("recipe_file") != RECIPE_FILE):
        raise ValueError("成品清单素材合成证据无效")
    recipe_raw = _package_bytes(folder, RECIPE_FILE, entries)
    if (not isinstance(composition.get("recipe_sha256"), str)
            or sha256(recipe_raw).hexdigest() != composition["recipe_sha256"]):
        raise ValueError("成品素材配方哈希不符")
    document, placements = _parse_recipe(recipe_raw, materials, bindings, len(card_order))
    lookup = {item["package_file"]: _material_bytes(item) for item in materials}
    expected_pages = []
    for page, card in enumerate(card_order, 1):
        base_name = f"{BASE_DIR}/card-{page:02d}.png"
        base_raw = _package_bytes(folder, base_name, entries)
        _load_image(base_raw, f"第 {page} 张底图", expected_format="PNG", expected_size=(WIDTH, HEIGHT))
        final_name = f"card-{page:02d}.png"
        if card != final_name:
            raise ValueError("成品图卡页序与素材合成目标不符")
        final_raw = _package_bytes(folder, card, entries)
        replayed = _compose_bytes(base_raw, document["cards"][page - 1]["placements"], lookup)
        if replayed != final_raw:
            raise ValueError(f"第 {page} 张最终图与素材合成重放结果不一致")
        expected_pages.append({"page": page, "base": base_name,
                               "base_sha256": sha256(base_raw).hexdigest(),
                               "card": card, "card_sha256": sha256(final_raw).hexdigest()})
    if composition.get("pages") != expected_pages:
        raise ValueError("成品清单素材合成页面证据与文件不符")
    expected_names = {RECIPE_FILE, *(row["base"] for row in expected_pages), *card_order,
                      *(item["package_file"] for item in materials)}
    material_names = {name for name in entries
                      if name in expected_names or name.startswith((BASE_DIR + "/", "素材/"))}
    if material_names != expected_names:
        raise ValueError("成品包素材证据文件不完整或包含多余文件")
    return [_public_record(item) for item in materials]


def manifest_composition(evidence):
    """Return the small composition summary allowed in a package manifest."""
    validate_evidence(evidence)
    return {
        "renderer": evidence["renderer"],
        "recipe_file": RECIPE_FILE,
        "recipe_sha256": evidence["recipe_sha256"],
        "pages": [dict(row) for row in evidence["pages"]],
    }


def evidence_summary(evidence):
    """Return a stable digest-bound view for self-review and QC receipts."""
    validate_evidence(evidence)
    return {
        "renderer": evidence["renderer"],
        "recipe_sha256": evidence["recipe_sha256"],
        "materials": [
            {"id": item["id"], "original_sha256": item["original_sha256"],
             "package_file": item["package_file"]}
            for item in evidence["materials"]
        ],
        "pages": [dict(row) for row in evidence["pages"]],
    }


def composition_digest(composition):
    """Hash a manifest composition summary in its canonical JSON form."""
    if not isinstance(composition, dict):
        raise ValueError("成品清单素材合成证据无效")
    return sha256(json.dumps(composition, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":")).encode("utf-8")).hexdigest()


def license_text(card_images, materials, audit):
    if materials:
        return "本地排版图卡已按固定配方合成登记的真实外部素材；原件、底图、配方、最终图与哈希见 material_sources 和 material_composition"
    if audit or card_images is not None:
        return "本地排版图卡；风格参考和自审记录不构成外部素材登记，成品中使用的品牌、产品或现实对象素材须逐项登记并合成"
    return "本地文字排版与原创版式，未登记外部图片素材"
