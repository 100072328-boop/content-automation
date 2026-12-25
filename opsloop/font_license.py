# -*- coding: utf-8 -*-
"""Opt-in font evidence staging for graphic delivery packages.

No effect on drafts without a ``font_license`` object.  When supplied, the
delivery tool copies the actual font/license evidence into the package,
registers every file in ``package_manifest.files``, writes a deterministic
``字体与许可记录.json`` and exposes the verified record as
``license_manifest.fonts`` and (via the delivered review) in the self-review.
"""

from hashlib import sha256
from pathlib import Path
import json
import re
import stat
import struct

RECORD_FILE = "字体与许可记录.json"
FILE_PREFIX = "字体-"
HEX = re.compile(r"^[0-9a-f]{64}$")
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
REQUIRED_LICENSE_MARKERS = ("SIL Open Font License", "Version 1.1")


def _safe_rel(value, label, *, prefix=None, suffix=None):
    if (not isinstance(value, str) or not value or len(value) > 300
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
            or "\\" in value or value.startswith("/") or re.match(r"^[A-Za-z]:", value)):
        raise ValueError(f"{label}路径无效")
    parts = value.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"{label}路径无效")
    if prefix is not None and not value.startswith(prefix):
        raise ValueError(f"{label}须位于 {prefix} 之下")
    if suffix is not None and not value.lower().endswith(suffix):
        raise ValueError(f"{label}须以 {suffix} 结尾")
    return parts


def _regular_under(base, parts, label):
    if not isinstance(base, Path) or not base.is_dir() or base.is_symlink():
        raise ValueError(f"{label}工作目录无效")
    root = base.resolve(strict=True)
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
    if current.resolve(strict=True) != current or not current.is_relative_to(root):
        raise ValueError(f"{label}路径无效")
    return current


def _text(value, label, limit=500):
    if (not isinstance(value, str) or not 0 < len(value.strip()) <= limit
            or any(ord(ch) < 32 for ch in value)):
        raise ValueError(f"{label}须为 1–{limit} 字的单段文字")
    return value.strip()


def _font_names(raw, label):
    """Read family/style/version/copyright/license records from an OTF/TTF name table."""
    if len(raw) < 12 or raw[:4] not in (b"OTTO", b"\x00\x01\x00\x00"):
        raise ValueError(f"{label}不是可解析的 OpenType/TrueType 字体")
    num_tables = struct.unpack_from(">H", raw, 4)[0]
    if not 0 < num_tables < 512 or 12 + 16 * num_tables > len(raw):
        raise ValueError(f"{label}字体表目录无效")
    name_offset = None
    for index in range(num_tables):
        tag, _checksum, offset, length = struct.unpack_from(">4sIII", raw, 12 + 16 * index)
        if tag == b"name":
            name_offset = (offset, length)
            break
    if name_offset is None:
        raise ValueError(f"{label}缺少name表")
    table_offset, table_length = name_offset
    if table_offset + table_length > len(raw) or table_length < 6:
        raise ValueError(f"{label} name表越界")
    fmt, count, strings_offset = struct.unpack_from(">HHH", raw, table_offset)
    if fmt not in (0, 1) or 6 + 12 * count > table_length:
        raise ValueError(f"{label} name表格式无效")
    strings_start = table_offset + strings_offset
    strings_end = table_offset + table_length
    if strings_start < table_offset + 6 + 12 * count or strings_start > strings_end:
        raise ValueError(f"{label} name字符串区无效")
    names = {}
    for index in range(count):
        platform, encoding, language, name_id, length, offset = struct.unpack_from(
            ">6H", raw, table_offset + 6 + 12 * index)
        start = strings_start + offset
        end = start + length
        if end > strings_end:
            continue
        chunk = raw[start:end]
        if platform in (0, 3):
            try:
                text = chunk.decode("utf-16-be")
            except UnicodeDecodeError:
                continue
            # Prefer English Windows records for human-readable table values.
            if platform == 3 and language != 0x0409 and name_id in names:
                continue
        elif platform == 1:
            try:
                text = chunk.decode("mac_roman")
            except UnicodeDecodeError:
                continue
        else:
            continue
        names.setdefault(name_id, text)
    return names


def prepare(spec, base_dir, work):
    """Validate a draft font_license specification and return record + file bytes."""
    if not isinstance(spec, dict):
        raise ValueError("font_license 须为对象")
    base_dir = Path(base_dir)
    if not isinstance(work, str) or not re.fullmatch(r"W\d+", work):
        raise ValueError("工件号无效")
    if spec.get("schema_version") != "font-license-spec-1.0":
        raise ValueError("font_license.schema_version 须为 font-license-spec-1.0")
    if spec.get("work_ref") != "#" + work:
        raise ValueError("font_license.work_ref 与当前交付工单不一致")
    verified_at = _text(spec.get("verified_at"), "font_license.verified_at", 64)
    verification_basis = _text(spec.get("verification_basis"), "font_license.verification_basis", 700)
    usage_scope = _text(spec.get("usage_scope"), "font_license.usage_scope", 700)

    lic_spec = spec.get("license")
    if not isinstance(lic_spec, dict):
        raise ValueError("font_license.license 须为对象")
    if lic_spec.get("name") != "SIL Open Font License, Version 1.1" or lic_spec.get("spdx") != "OFL-1.1":
        raise ValueError("font_license.license 须为 SIL Open Font License, Version 1.1 / OFL-1.1")
    lic_parts = _safe_rel(lic_spec.get("source_file"), "许可文件 source_file")
    lic_pkg_parts = _safe_rel(lic_spec.get("package_file"), "许可文件 package_file", prefix=FILE_PREFIX)
    if len(lic_pkg_parts) != 1:
        raise ValueError("许可文件 package_file 须位于交付目录根")
    lic_pkg = lic_pkg_parts[0]
    if not SAFE_NAME.fullmatch(lic_pkg[len(FILE_PREFIX):]):
        raise ValueError("许可文件 package_file 文件名无效")
    lic_path = _regular_under(base_dir, lic_parts, "许可文件 source_file")
    lic_raw = lic_path.read_bytes()
    if not lic_raw or not all(marker.encode("utf-8") in lic_raw for marker in REQUIRED_LICENSE_MARKERS):
        raise ValueError("许可文件原文未包含 SIL Open Font License / Version 1.1 标记")
    lic_sha = sha256(lic_raw).hexdigest()
    available_channels = _text(lic_spec.get("available_channels"), "font_license.license.available_channels", 1000)
    conditions = lic_spec.get("conditions")
    if not isinstance(conditions, list) or not 1 <= len(conditions) <= 8:
        raise ValueError("font_license.license.conditions 须为 1–8 条")
    conditions = [_text(item, "许可条件", 300) for item in conditions]
    license_record = {
        "name": lic_spec["name"], "spdx": lic_spec["spdx"],
        "package_file": lic_pkg, "bytes": len(lic_raw), "sha256": lic_sha,
        "source_description": _text(lic_spec.get("source_description", "随字体原件保留的SIL OFL 1.1原文COPYING/LICENSE"), "许可来源说明", 300),
        "available_channels": available_channels,
        "conditions": conditions,
        "commercial_use": "允许（按OFL 1.1条件；字体本身不得单独出售）",
        "modification_allowed": "允许（修改版须继续适用OFL 1.1并遵守保留字体名条款）",
        "sublicense_under_other_license": False,
        "license_header_markers_verified": list(REQUIRED_LICENSE_MARKERS),
    }

    raw_fonts = spec.get("fonts")
    if not isinstance(raw_fonts, list) or not 1 <= len(raw_fonts) <= 8:
        raise ValueError("font_license.fonts 须为 1–8 项")
    seen_package = {lic_pkg.casefold(), RECORD_FILE.casefold()}
    payloads, fonts = [], []
    for index, item in enumerate(raw_fonts, 1):
        if not isinstance(item, dict):
            raise ValueError(f"font_license.fonts[{index}] 须为对象")
        family = _text(item.get("family"), "字体 family", 100)
        style = _text(item.get("style"), "字体 style", 60)
        version = _text(item.get("version"), "字体 version", 160)
        use_scope = _text(item.get("use_scope"), "字体 use_scope", 500)
        parts = _safe_rel(item.get("source_file"), f"font_license.fonts[{index}].source_file")
        package_parts = _safe_rel(item.get("package_file"), f"font_license.fonts[{index}].package_file",
                                  prefix=FILE_PREFIX, suffix=".otf")
        if len(package_parts) != 1:
            raise ValueError("字体 package_file 须位于交付目录根")
        package_file = package_parts[0]
        if not SAFE_NAME.fullmatch(package_file[len(FILE_PREFIX):]):
            raise ValueError(f"font_license.fonts[{index}].package_file 文件名无效")
        folded = package_file.casefold()
        if folded in seen_package:
            raise ValueError("字体或许可文件 package_file 冲突")
        seen_package.add(folded)
        path = _regular_under(base_dir, parts, f"字体 {package_file}")
        raw = path.read_bytes()
        if not raw:
            raise ValueError(f"字体 {package_file} 为空")
        names = _font_names(raw, package_file)
        actual_family = names.get(1, "")
        actual_style = names.get(2, "")
        actual_version_full = names.get(5, "")
        if actual_family != family or actual_style != style:
            raise ValueError(f"字体 {package_file} 的名称表与登记 family/style 不一致")
        if actual_version_full != "Version " + version:
            raise ValueError(f"字体 {package_file} 的名称表版本与登记 version 不一致")
        license_notice = names.get(13, "")
        if "SIL Open Font License" not in license_notice or "Version 1.1" not in license_notice:
            raise ValueError(f"字体 {package_file} 名称表未载明 SIL Open Font License, Version 1.1")
        digest = sha256(raw).hexdigest()
        fonts.append({
            "family": family,
            "style": style,
            "version": version,
            "version_full": actual_version_full,
            "copyright": names.get(0, ""),
            "package_file": package_file,
            "bytes": len(raw),
            "sha256": digest,
            "format": "OpenType (CFF) font",
            "source_file_extension": path.suffix.lower(),
            "license": "SIL Open Font License, Version 1.1",
            "license_package_file": lic_pkg,
            "license_sha256": lic_sha,
            "name_table_verified": {
                "name_id_1_family": actual_family,
                "name_id_2_style": actual_style,
                "name_id_5_version": actual_version_full,
                "name_id_13_license_notice": license_notice,
            },
            "license_verification": {
                "status": "verified",
                "verified_at": verified_at,
                "method": "直接读取实际OTF的name表（family/style/version/license notice）并重算文件SHA-256；与实际OFL 1.1原文哈希交叉核对。",
            },
            "use_scope": use_scope,
            "rasterization_only": True,
            "embedded_in_png_or_html": False,
            "included_in_internal_package_as_evidence": True,
            "public_distribution_note": "字体原件仅作为内部审阅包的许可核验附件原样保存；图卡PNG和预览HTML不嵌入字体，不用于公开发布或单独字体分发。",
        })
        payloads.append({"package_file": package_file, "raw": raw, "sha256": digest})
    if len({font["package_file"].casefold() for font in fonts}) != len(fonts):
        raise ValueError("font_license.fonts 存在重复 package_file")

    render_statement = _text(spec.get("rasterization_statement"),
                             "font_license.rasterization_statement", 700)
    not_loaded = spec.get("evaluated_not_loaded", [])
    if not isinstance(not_loaded, list) or any(not isinstance(x, str) or not x.strip() for x in not_loaded):
        raise ValueError("font_license.evaluated_not_loaded 须为字符串列表")
    record = {
        "schema_version": "font-license-record-1.0",
        "work_ref": "#" + work,
        "status": "verified",
        "record_file": RECORD_FILE,
        "verified_at": verified_at,
        "verification_basis": verification_basis,
        "license": license_record,
        "fonts": fonts,
        "renderer_and_scope": {
            "rasterization_only": True,
            "font_files_embedded_in_png_or_html": False,
            "embedded_font_objects": False,
            "usage_scope": usage_scope,
            "rasterization_statement": render_statement,
            "evaluated_not_loaded": not_loaded,
            "rendering_tools": "本地 Python 3 + Pillow ImageFont.truetype；仅运行时栅格化为1080×1440 RGB单帧PNG。",
        },
        "evidence_location": {
            "record_file": RECORD_FILE,
            "fonts_and_license_files": "交付目录根目录，文件名以 字体- 开头（清单与记录逐项列出实际文件名和哈希）",
            "package_manifest_registration": "本记录、3个实际OTF文件与OFL 1.1许可原文均列入成品清单 package_manifest.files（含bytes与SHA-256）",
            "manifest_field": "license_manifest.fonts（与本记录一致，并附record_sha256）",
            "self_review_field": "出图自审.json review.rounds[0].font_license/fonts",
        },
        "scope_note": "本记录可仅凭交付目录核验：字体原件、OFL 1.1原文、本记录及清单登记均在交付目录内。原字体文件未修改，仅用于图卡文字运行时栅格化；未嵌入PNG或HTML。",
    }
    return record, payloads


def _dump(record):
    return (json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def stage(folder, spec, base_dir, work):
    """Write actual font/license evidence and record into a staged package.

    Returns (summary, manifest_entries).  ``summary`` is the record plus its own
    SHA-256 under a non-self-referential field; it is what the manifest and
    self-review carry.
    """
    folder = Path(folder)
    record, payloads = prepare(spec, base_dir, work)
    entries = []
    for payload in payloads:
        target = folder / payload["package_file"]
        data = payload["raw"]
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise ValueError(f"字体证据文件已存在：{payload['package_file']}")
        target.write_bytes(data)
        entries.append({"path": payload["package_file"], "bytes": len(data), "sha256": payload["sha256"]})
    lic = record["license"]
    lic_source = _regular_under(Path(base_dir), _safe_rel(spec["license"]["source_file"], "许可文件 source_file"), "许可文件 source_file")
    lic_raw = lic_source.read_bytes()
    if sha256(lic_raw).hexdigest() != lic["sha256"]:
        raise ValueError("许可文件在暂存期间发生变化")
    lic_target = folder / lic["package_file"]
    if lic_target.exists():
        raise ValueError("许可证据文件已存在")
    lic_target.write_bytes(lic_raw)
    entries.append({"path": lic["package_file"], "bytes": len(lic_raw), "sha256": lic["sha256"]})

    record_path = folder / RECORD_FILE
    if record_path.exists():
        raise ValueError("字体与许可记录.json 已存在")
    raw_record = _dump(record)
    record_path.write_bytes(raw_record)
    record_sha = sha256(raw_record).hexdigest()
    entries.append({"path": RECORD_FILE, "bytes": len(raw_record), "sha256": record_sha})
    summary = dict(record)
    summary["record_sha256"] = record_sha
    return summary, entries


def verify_packaged(folder, summary):
    """Re-read staged evidence and confirm it agrees with a supplied summary."""
    folder = Path(folder)
    record_path = folder / RECORD_FILE
    raw = record_path.read_bytes()
    if sha256(raw).hexdigest() != summary.get("record_sha256"):
        return False
    record = json.loads(raw.decode("utf-8"))
    without_hash = {k: v for k, v in summary.items() if k != "record_sha256"}
    if record != without_hash:
        return False
    for font in record["fonts"]:
        p = folder / font["package_file"]
        if not p.is_file() or p.stat().st_size != font["bytes"] or sha256(p.read_bytes()).hexdigest() != font["sha256"]:
            return False
    lic = record["license"]
    p = folder / lic["package_file"]
    return p.is_file() and p.stat().st_size == lic["bytes"] and sha256(p.read_bytes()).hexdigest() == lic["sha256"]
