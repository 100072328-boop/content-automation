"""Restricted Xiaohongshu creator observation evidence for D02.

This module records creator-backend XLSX files, creator page observations and
single-note page observations in a dedicated observation database.  The data
is retained as restricted evidence: it is not an authorized production export,
not a production metric snapshot and cannot be promoted to a comparable window
result.  The standard metric-import database is never read or written here.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import posixpath
import re
import sqlite3
import stat
import sys
import zipfile
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from xml.etree import ElementTree as ET

from .metric_import import (
    EXPORT_LIMIT,
    MetricError,
    _canonical,
    _check_sensitive,
    _digest,
    _now,
    _parse_time,
    _safe_text,
)
from .project_control import PROJECT, ROOT, ProjectGate
from .publish_archive import RECEIPTS, read_json, validate_receipt


SCHEMA_VERSION = "1.0"
EVIDENCE_VERSION = "xhs-creator-observation@1"
PLATFORM = "xiaohongshu"
SOURCE_XLSX = "XHS_CREATOR_XLSX"
SOURCE_PAGE = "XHS_CREATOR_PAGE_OBSERVATION"
SOURCE_NOTE = "XHS_CREATOR_NOTE_OBSERVATION"
UNBOUND = "UNBOUND"

OBSERVATION_DB = Path("data/metric-observation/observation.db")
OBSERVATION_ROOT = Path("data/metric-observation")
EXPORT_ROOT = OBSERVATION_ROOT / "exports"
STANDARD_METRIC_DB = Path("data/metric-import/metrics.db")

OBSERVATION_LIMIT = 512 * 1024
MAX_ZIP_MEMBERS = 64
MAX_MEMBER_SIZE = 4 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED = 8 * 1024 * 1024
MAX_COMPRESSION_RATIO = 200
MIN_RATIO_CHECK_SIZE = 64 * 1024

DIGEST = re.compile(r"[a-f0-9]{64}")
ASCII_DIGITS = re.compile(r"[0-9]+")
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:@/-]{0,159}")
CELL_REF = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
INLINE_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")

SPREADSHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
WORKSHEET_REL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
SHARED_STRINGS_REL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings"
STYLES_REL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"

ALLOWED_EXACT_MEMBERS = {
    "[Content_Types].xml",
    "_rels/.rels",
    "docProps/app.xml",
    "docProps/core.xml",
    "xl/sharedStrings.xml",
    "xl/styles.xml",
    "xl/workbook.xml",
    "xl/_rels/workbook.xml.rels",
}
SHEET_MEMBER = re.compile(r"xl/worksheets/sheet[0-9]+\.xml\Z")
UNAVAILABLE_DISPLAY_VALUES = {"", "-", "—", "–", "N/A", "n/a", "暂无"}

COMMON_RESTRICTIONS = [
    "RESTRICTED_CREATOR_OBSERVATION",
    "NOT_AUTHORIZED_EXPORT",
    "NOT_PRODUCTION_ELIGIBLE",
    "ORGANIC_PAID_SCOPE_UNKNOWN",
    "PRODUCTION_DICTIONARY_NOT_APPROVED",
    "M3_NOT_ACCEPTED",
    "NO_STANDARD_METRIC_SNAPSHOT",
]


class _ProjectPaused(Exception):
    """Internal signal used to roll back a multi-record write when paused."""


def _dedupe(values: Iterable[str]) -> List[str]:
    output: List[str] = []
    seen = set()
    for value in values:
        if value and value not in seen:
            seen.add(value)
            output.append(value)
    return output


def _json_canonical(value: Any, label: str = "观察数据") -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as error:
        raise MetricError("METRIC_OBSERVATION_INVALID", f"{label}不是有效 JSON") from error


def _json_size(value: Any) -> int:
    return len(_json_canonical(value).encode("utf-8"))


def _validate_observation_size(value: Any) -> None:
    if _json_size(value) > OBSERVATION_LIMIT:
        raise MetricError("METRIC_OBSERVATION_TOO_LARGE", "观察数据超过大小限制")


def _project_root(root: Any) -> Path:
    path = Path(root).expanduser()
    try:
        resolved = path.resolve(strict=True)
    except (FileNotFoundError, OSError) as error:
        raise MetricError("METRIC_ROOT_INVALID", "项目根目录不存在") from error
    if not resolved.is_dir():
        raise MetricError("METRIC_ROOT_INVALID", "项目根目录无效")
    return resolved


def _has_symlink_component(path: Path, root: Path) -> bool:
    try:
        relative = path.relative_to(root)
    except ValueError:
        return True
    current = root
    for part in relative.parts:
        current = current / part
        if current.exists() and current.is_symlink():
            return True
    return False


def _resolve_db_path(root: Path, db_path: Any) -> Path:
    if db_path is None:
        candidate = root / OBSERVATION_DB
    else:
        raw = Path(db_path).expanduser()
        candidate = raw if raw.is_absolute() else root / raw
    absolute = Path(os.path.abspath(str(candidate)))
    if ".." in Path(str(candidate)).parts:
        raise MetricError("METRIC_DB_PATH_INVALID", "观察数据库路径不能包含上级目录")
    if _has_symlink_component(absolute, root):
        raise MetricError("METRIC_DB_PATH_INVALID", "观察数据库路径不能使用符号链接")
    try:
        resolved = absolute.resolve(strict=False)
    except OSError as error:
        raise MetricError("METRIC_DB_PATH_INVALID", "观察数据库路径无效") from error
    try:
        resolved.relative_to(root)
    except ValueError as error:
        raise MetricError("METRIC_DB_PATH_INVALID", "观察数据库路径必须位于项目内") from error
    standard = (root / STANDARD_METRIC_DB).resolve(strict=False)
    if resolved == standard:
        raise MetricError("METRIC_STANDARD_DB_FORBIDDEN", "禁止将观察数据库指向标准指标库")
    if resolved.exists():
        if resolved.is_symlink() or not resolved.is_file():
            raise MetricError("METRIC_DB_PATH_INVALID", "观察数据库必须是常规文件")
    return resolved


def _connect_read_only(path: Path) -> sqlite3.Connection:
    uri = path.as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    return connection


def _table_exists(connection: sqlite3.Connection, name: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def _relative_label(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.name


def _timestamp(value: datetime) -> str:
    return value.isoformat()


def _utc_timestamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _account_identity(value: Any) -> Tuple[str, str]:
    if value is None:
        return UNBOUND, UNBOUND
    text = _safe_text(value, "account_id", maximum=160)
    if text == UNBOUND:
        return UNBOUND, UNBOUND
    if not SAFE_ID.fullmatch(text):
        raise MetricError("METRIC_ACCOUNT_ID_INVALID", "account_id 格式无效")
    return text, "CALLER_SUPPLIED_UNVERIFIED"


def _content_identity(value: Any) -> str:
    text = _safe_text(value, "content_id", maximum=160)
    if not SAFE_ID.fullmatch(text):
        raise MetricError("METRIC_CONTENT_ID_INVALID", "content_id 格式无效")
    return text


def _window_text(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise MetricError("METRIC_WINDOW_INVALID", f"{field} 缺失")
    text = value.strip()
    if not text or len(text) > 80:
        raise MetricError("METRIC_WINDOW_INVALID", f"{field} 无效")
    return text


def _parse_iso_date(value: str) -> Optional[date]:
    if not ISO_DATE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _period_days(value: Any, field: str = "period_days") -> Optional[int]:
    if value is None:
        return None
    if type(value) is int:
        days = value
    elif isinstance(value, str) and ASCII_DIGITS.fullmatch(value.strip()):
        days = int(value.strip())
    else:
        raise MetricError("METRIC_PAGE_PERIOD_INVALID", f"{field} 必须是正整数")
    if not 1 <= days <= 3660:
        raise MetricError("METRIC_PAGE_PERIOD_INVALID", f"{field} 超出允许范围")
    return days


def _window_fields(observation: Dict[str, Any]) -> Tuple[str, str, Optional[str]]:
    window = observation.get("window")
    if window is not None and not isinstance(window, dict):
        raise MetricError("METRIC_WINDOW_INVALID", "window 必须是对象")
    window = window or {}
    start = observation.get("window_start", observation.get("start_date", window.get("start")))
    end = observation.get("window_end", observation.get("end_date", window.get("end")))
    start_text = _window_text(start, "window_start")
    end_text = _window_text(end, "window_end")
    start_date = _parse_iso_date(start_text)
    end_date = _parse_iso_date(end_text)
    if start_date is None or end_date is None:
        raise MetricError("METRIC_WINDOW_INVALID", "window_start 与 window_end 必须是有效日期（YYYY-MM-DD）")
    if end_date < start_date:
        raise MetricError("METRIC_WINDOW_INVALID", "window_end 不能早于 window_start")
    display = observation.get("window_display", observation.get("date_range"))
    if display is not None:
        if not isinstance(display, str) or not display.strip() or len(display.strip()) > 120:
            raise MetricError("METRIC_WINDOW_INVALID", "window_display 无效")
        display = display.strip()
    return start_text, end_text, display


def _display_number(value: Any) -> Tuple[Optional[float], Optional[str]]:
    if isinstance(value, bool) or value is None:
        return None, None
    if isinstance(value, int):
        return float(value), None
    if isinstance(value, float):
        return (value, None) if math.isfinite(value) else (None, None)
    if not isinstance(value, str):
        return None, None
    text = value.strip()
    if text in UNAVAILABLE_DISPLAY_VALUES:
        return None, None
    suffix = None
    numeric_text = text.replace(",", "")
    if numeric_text.endswith("%"):
        suffix = "%"
        numeric_text = numeric_text[:-1]
    if not INLINE_NUMBER.fullmatch(numeric_text):
        return None, suffix
    try:
        number = float(numeric_text)
    except ValueError:
        return None, suffix
    return (number, suffix) if math.isfinite(number) else (None, suffix)


def _normalize_metric_item(name: Any, raw_value: Any) -> Dict[str, Any]:
    if not isinstance(name, str) or not name.strip() or len(name) > 160:
        raise MetricError("METRIC_OBSERVATION_INVALID", "指标原生名称无效")
    text_value = raw_value if isinstance(raw_value, str) else str(raw_value)
    trimmed = text_value.strip()
    unavailable = raw_value is None or (isinstance(raw_value, str) and trimmed in UNAVAILABLE_DISPLAY_VALUES)
    number_hint, suffix = _display_number(raw_value)
    return {
        "native_name": name,
        "raw_display_value": raw_value,
        "display_text": None if raw_value is None else text_value,
        "unavailable": unavailable,
        "unavailable_reason": (
            "UNAVAILABLE_DISPLAY_DASH"
            if unavailable and isinstance(raw_value, str) and raw_value.strip() in {"-", "—", "–"}
            else "UNAVAILABLE_DISPLAY_EMPTY"
            if unavailable
            else None
        ),
        "numeric_hint": number_hint,
        "display_suffix": suffix,
        "mapped_metric_key": None,
        "mapping_status": "UNMAPPED_REQUIRES_M0",
    }


def _normalize_metrics(metrics: Any) -> Tuple[List[Dict[str, Any]], Any]:
    if isinstance(metrics, dict):
        source = metrics
        raw = dict(metrics)
        items = [_normalize_metric_item(name, value) for name, value in metrics.items()]
    elif isinstance(metrics, list):
        if not metrics:
            raise MetricError("METRIC_OBSERVATION_INVALID", "观察指标不能为空")
        source = metrics
        raw = []
        items = []
        for index, item in enumerate(metrics):
            if not isinstance(item, dict):
                raise MetricError("METRIC_OBSERVATION_INVALID", f"metrics[{index}] 必须是对象")
            name = item.get("native_name", item.get("name", item.get("metric_name")))
            if "raw_display_value" in item:
                raw_value = item["raw_display_value"]
            elif "raw_value" in item:
                raw_value = item["raw_value"]
            elif "display_value" in item:
                raw_value = item["display_value"]
            else:
                raw_value = item.get("value")
            items.append(_normalize_metric_item(name, raw_value))
            raw.append({"native_name": name, "raw_display_value": raw_value})
    else:
        raise MetricError("METRIC_OBSERVATION_INVALID", "metrics 必须是对象或数组")
    if not items:
        raise MetricError("METRIC_OBSERVATION_INVALID", "观察指标不能为空")
    return items, raw


def _business_key(account_id: str, source_type: str, scope: Dict[str, Any]) -> str:
    value = {
        "project_id": PROJECT,
        "account_id": account_id,
        "platform": PLATFORM,
        "source_type": source_type,
        "scope": scope,
    }
    return _json_canonical(value, "业务键")


def _evidence_id(source_type: str, business_key: str, evidence_sha256: str) -> str:
    material = f"{source_type}\n{business_key}\n{evidence_sha256}".encode("utf-8")
    return "xhs_" + sha256(material).hexdigest()


def _quarantine_id(business_key: str, evidence_sha256: str) -> str:
    material = f"{business_key}\n{evidence_sha256}".encode("utf-8")
    return "xhs_q_" + sha256(material).hexdigest()


def _base_result(
    *,
    source_type: str,
    account_id: str,
    account_binding_status: str,
    object_type: str,
    object_id: str,
    business_key: str,
    evidence_sha256: str,
    evidence_id: str,
    restriction_reasons: List[str],
) -> Dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "evidence_version": EVIDENCE_VERSION,
        "source_type": source_type,
        "platform": PLATFORM,
        "project_id": PROJECT,
        "account_id": account_id,
        "account_binding_status": account_binding_status,
        "object_type": object_type,
        "object_id": object_id,
        "business_key": business_key,
        "evidence_sha256": evidence_sha256,
        "evidence_id": evidence_id,
        "production_eligible": False,
        "authorized_export": False,
        "sensitive_content_excluded": True,
        "restricted_observation": True,
        "mapped_to_standard_snapshot": False,
        "standard_metric_snapshot_written": False,
        "organic_paid_scope": "UNKNOWN",
        "comparability": "NOT_COMPARABLE",
        "window_match": "UNVERIFIED",
        "restriction_reasons": _dedupe(restriction_reasons),
    }


def _database_exists(root: Path, db_path: Any) -> bool:
    try:
        return _resolve_db_path(root, db_path).exists()
    except MetricError:
        return False


def _paused_result(
    source_type: str, root: Path, account_id: str = UNBOUND, db_path: Any = None
) -> Dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "evidence_version": EVIDENCE_VERSION,
        "status": "PAUSED",
        "code": "METRIC_PROJECT_PAUSED",
        "storage_status": "NOT_WRITTEN",
        "written": False,
        "idempotent": False,
        "source_type": source_type,
        "platform": PLATFORM,
        "project_id": PROJECT,
        "account_id": account_id,
        "production_eligible": False,
        "authorized_export": False,
        "organic_paid_scope": "UNKNOWN",
        "comparability": "NOT_COMPARABLE",
        "restricted_observation": True,
        "mapped_to_standard_snapshot": False,
        "standard_metric_snapshot_written": False,
        "reasons": ["METRIC_PROJECT_PAUSED"],
        "restriction_reasons": ["METRIC_PROJECT_PAUSED"],
        "database_exists": _database_exists(root, db_path),
    }


def _resolve_export_file(root: Path, file_ref: Any, export_root: Any) -> Tuple[Path, str]:
    if file_ref is None:
        raise MetricError("METRIC_PATH_INVALID", "导出文件引用缺失")
    raw = Path(file_ref).expanduser()
    if raw.is_absolute() or ".." in raw.parts or str(file_ref).strip() == "":
        raise MetricError("METRIC_PATH_INVALID", "导出文件引用必须是允许目录内的相对路径")

    if export_root is None:
        base_candidate = root / EXPORT_ROOT
    else:
        base_raw = Path(export_root).expanduser()
        base_candidate = base_raw if base_raw.is_absolute() else root / base_raw
    base_abs = Path(os.path.abspath(str(base_candidate)))
    if _has_symlink_component(base_abs, root):
        raise MetricError("METRIC_EXPORT_ROOT_INVALID", "导出目录不能使用符号链接")
    try:
        base = base_abs.resolve(strict=True)
    except (FileNotFoundError, OSError) as error:
        raise MetricError("METRIC_EXPORT_ROOT_INVALID", "导出目录不存在") from error
    try:
        base.relative_to(root)
    except ValueError as error:
        raise MetricError("METRIC_EXPORT_ROOT_INVALID", "导出目录必须位于项目内") from error
    if base != base_abs or not base.is_dir():
        raise MetricError("METRIC_EXPORT_ROOT_INVALID", "导出目录无效")

    target = base / raw
    if target.is_symlink():
        raise MetricError("METRIC_PATH_INVALID", "导出文件不能是符号链接")
    try:
        resolved = target.resolve(strict=True)
    except (FileNotFoundError, OSError) as error:
        raise MetricError("METRIC_FILE_NOT_FOUND", "导出文件不存在") from error
    try:
        resolved.relative_to(base)
    except ValueError as error:
        raise MetricError("METRIC_PATH_INVALID", "导出文件超出允许目录") from error
    if resolved != target or not resolved.is_file():
        raise MetricError("METRIC_PATH_INVALID", "导出文件必须是目录内常规文件")
    return resolved, resolved.relative_to(base).as_posix()


def _check_export_file(root: Path, path: Path) -> Tuple[bytes, Dict[str, Any]]:
    try:
        root_stat = root.stat()
        file_stat = path.stat()
        raw = path.read_bytes()
    except OSError as error:
        raise MetricError("METRIC_FILE_NOT_FOUND", "导出文件无法读取") from error
    if not stat.S_ISREG(file_stat.st_mode):
        raise MetricError("METRIC_PATH_INVALID", "导出文件不是常规文件")
    if file_stat.st_uid != root_stat.st_uid:
        raise MetricError("METRIC_OWNER_MISMATCH", "导出文件不属于项目所有者")
    if stat.S_IMODE(file_stat.st_mode) != 0o600:
        raise MetricError("METRIC_PERMISSION_INVALID", "导出文件权限必须为 0600")
    if len(raw) > EXPORT_LIMIT:
        raise MetricError("METRIC_FILE_TOO_LARGE", "导出文件超过大小限制")
    metadata = {
        "file_name": path.name,
        "file_size": len(raw),
        "file_sha256": sha256(raw).hexdigest(),
        "file_mode": format(stat.S_IMODE(file_stat.st_mode), "04o"),
        "file_uid": file_stat.st_uid,
        "root_uid": root_stat.st_uid,
        "source_mtime": datetime.fromtimestamp(file_stat.st_mtime, timezone.utc).isoformat(),
    }
    return raw, metadata


def _local_name(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _read_zip_xml(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> ET.Element:
    if info.encrypted if hasattr(info, "encrypted") else (info.flag_bits & 0x1):
        raise MetricError("METRIC_XLSX_ENCRYPTED", "不支持加密的 XLSX 成员")
    if info.file_size > MAX_MEMBER_SIZE:
        raise MetricError("METRIC_XLSX_MEMBER_TOO_LARGE", "XLSX 成员超过解压大小限制")
    try:
        with archive.open(info, "r") as source:
            raw = source.read(MAX_MEMBER_SIZE + 1)
    except (zipfile.BadZipFile, RuntimeError, OSError, ValueError) as error:
        raise MetricError("METRIC_XLSX_INVALID", "XLSX 成员无法安全读取") from error
    if len(raw) > MAX_MEMBER_SIZE or len(raw) != info.file_size:
        raise MetricError("METRIC_XLSX_MEMBER_TOO_LARGE", "XLSX 实际解压大小超过限制")
    normalized = raw.replace(b"\x00", b"").upper()
    upper = raw.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper or b"<!DOCTYPE" in normalized or b"<!ENTITY" in normalized:
        raise MetricError("METRIC_XLSX_XML_UNSAFE", "XLSX 包含禁止的 DTD 或实体声明")
    try:
        return ET.fromstring(raw)
    except ET.ParseError as error:
        raise MetricError("METRIC_XLSX_XML_INVALID", "XLSX XML 无法解析") from error


def _text_content(container: ET.Element) -> str:
    pieces: List[str] = []

    def visit(node: ET.Element, *, root: bool = False) -> None:
        for child in list(node):
            name = _local_name(child.tag)
            if name == "rPh":
                continue
            if name == "t":
                pieces.append(child.text or "")
            else:
                visit(child)
        if root and not list(node) and _local_name(node.tag) == "t":
            pieces.append(node.text or "")

    if _local_name(container.tag) == "t":
        return container.text or ""
    visit(container, root=True)
    return "".join(pieces)


def _parse_shared_strings(root: ET.Element) -> Tuple[List[str], Optional[int], Optional[int]]:
    if root.tag != f"{{{SPREADSHEET_NS}}}sst":
        raise MetricError("METRIC_XLSX_XML_INVALID", "sharedStrings.xml 根节点无效")
    values: List[str] = []
    for child in list(root):
        if _local_name(child.tag) == "si":
            values.append(_text_content(child))
    count = root.attrib.get("count")
    unique = root.attrib.get("uniqueCount")
    count_int = int(count) if isinstance(count, str) and ASCII_DIGITS.fullmatch(count) else None
    unique_int = int(unique) if isinstance(unique, str) and ASCII_DIGITS.fullmatch(unique) else None
    return values, count_int, unique_int


def _column_letters(index: int) -> str:
    output = []
    current = index
    while current > 0:
        current, remainder = divmod(current - 1, 26)
        output.append(chr(65 + remainder))
    return "".join(reversed(output))


def _column_number(letters: str) -> int:
    total = 0
    for character in letters:
        total = total * 26 + (ord(character) - 64)
    return total


def _parse_cell(
    cell: ET.Element,
    *,
    default_row: int,
    default_column: int,
    shared_strings: Sequence[str],
    sentinel_check: bool,
) -> Tuple[Dict[str, Any], int]:
    ref = cell.attrib.get("r")
    if ref is not None:
        match = CELL_REF.fullmatch(ref)
        if not match:
            raise MetricError("METRIC_XLSX_CELL_REF_INVALID", "XLSX 单元格引用无效")
        column_letters = match.group(1)
        row_number = int(match.group(2))
        if row_number != default_row:
            raise MetricError("METRIC_XLSX_CELL_REF_INVALID", "XLSX 单元格行号与所在行不一致")
        column_number = _column_number(column_letters)
        ref_value = ref
    else:
        column_number = default_column
        column_letters = _column_letters(column_number)
        ref_value = f"{column_letters}{default_row}"

    cell_type = cell.attrib.get("t", "n")
    value_el = cell.find(f"{{{SPREADSHEET_NS}}}v")
    inline_el = cell.find(f"{{{SPREADSHEET_NS}}}is")
    source_value = value_el.text if value_el is not None else None

    unavailable = False
    unavailable_reason: Optional[str] = None
    value_type = "string"
    value: Any = None
    raw_value: Any = None

    if cell_type == "inlineStr":
        raw_value = _text_content(inline_el) if inline_el is not None else ""
        value = raw_value
        value_type = "string"
        source_value = raw_value
    elif cell_type == "s":
        if source_value is None or not ASCII_DIGITS.fullmatch(source_value.strip()):
            raise MetricError("METRIC_XLSX_SHARED_STRING_INVALID", "共享字符串索引无效")
        index = int(source_value.strip())
        if index < 0 or index >= len(shared_strings):
            raise MetricError("METRIC_XLSX_SHARED_STRING_INVALID", "共享字符串索引越界")
        raw_value = shared_strings[index]
        value = raw_value
        value_type = "string"
    elif cell_type == "str":
        raw_value = source_value if source_value is not None else ""
        value = raw_value
        value_type = "string"
    elif cell_type == "b":
        raw = (source_value or "").strip()
        if raw not in {"0", "1", "true", "false", "TRUE", "FALSE"}:
            raise MetricError("METRIC_XLSX_CELL_INVALID", "布尔单元格值无效")
        raw_value = source_value
        value = raw in {"1", "true", "TRUE"}
        value_type = "boolean"
    elif cell_type == "e":
        raw_value = source_value if source_value is not None else ""
        value_type = "error"
        value = None
        unavailable = True
        unavailable_reason = "CELL_ERROR"
    elif cell_type == "d":
        raw_value = source_value if source_value is not None else ""
        value = raw_value
        value_type = "date_string"
    elif cell_type == "n":
        raw_value = source_value
        if source_value is None or not source_value.strip():
            value_type = "empty"
            value = None
            unavailable = True
            unavailable_reason = "EMPTY_CELL"
        else:
            stripped = source_value.strip()
            try:
                if re.fullmatch(r"[+-]?[0-9]+", stripped):
                    value = int(stripped)
                else:
                    value = float(stripped)
            except ValueError as error:
                raise MetricError("METRIC_XLSX_CELL_INVALID", "数值单元格值无效") from error
            if not isinstance(value, int) and not math.isfinite(value):
                raise MetricError("METRIC_XLSX_CELL_INVALID", "数值单元格不是有限数")
            value_type = "number"
            if sentinel_check and value == -1:
                unavailable = True
                unavailable_reason = "UNAVAILABLE_SENTINEL"
    else:
        raise MetricError("METRIC_XLSX_CELL_TYPE_INVALID", "不支持的 XLSX 单元格类型")

    detail = {
        "ref": ref_value,
        "column": column_letters,
        "header": None,
        "raw_value": raw_value,
        "raw_source_value": source_value,
        "cell_type": cell_type,
        "value_type": value_type,
        "value": value,
        "unavailable": unavailable,
        "unavailable_reason": unavailable_reason,
    }
    return detail, column_number


def _parse_sheet(
    root: ET.Element,
    *,
    shared_strings: Sequence[str],
    name: str,
    sheet_index: int,
) -> Dict[str, Any]:
    if root.tag != f"{{{SPREADSHEET_NS}}}worksheet":
        raise MetricError("METRIC_XLSX_XML_INVALID", "工作表根节点无效")
    dimension_el = root.find(f"{{{SPREADSHEET_NS}}}dimension")
    dimension = dimension_el.attrib.get("ref") if dimension_el is not None else None
    data_el = root.find(f"{{{SPREADSHEET_NS}}}sheetData")
    raw_rows = data_el.findall(f"{{{SPREADSHEET_NS}}}row") if data_el is not None else []

    header_cells: List[Dict[str, Any]] = []
    preamble_rows: List[Dict[str, Any]] = []
    rows: List[Dict[str, Any]] = []
    headers_by_column: Dict[int, str] = {}
    header_row_index: Optional[int] = None
    previous_row = 0

    for row_el in raw_rows:
        row_attr = row_el.attrib.get("r")
        if row_attr is not None:
            if not ASCII_DIGITS.fullmatch(row_attr) or int(row_attr) < 1:
                raise MetricError("METRIC_XLSX_ROW_INVALID", "XLSX 行号无效")
            row_index = int(row_attr)
        else:
            row_index = previous_row + 1
        if row_index <= previous_row:
            raise MetricError("METRIC_XLSX_ROW_INVALID", "XLSX 行顺序无效")
        previous_row = row_index

        is_header = header_row_index is None
        parsed_cells: List[Dict[str, Any]] = []
        used_columns = set()
        previous_column = 0
        for cell_el in row_el.findall(f"{{{SPREADSHEET_NS}}}c"):
            detail, column_number = _parse_cell(
                cell_el,
                default_row=row_index,
                default_column=previous_column + 1,
                shared_strings=shared_strings,
                sentinel_check=not is_header,
            )
            if column_number in used_columns:
                raise MetricError("METRIC_XLSX_CELL_DUPLICATE", "同一行存在重复列")
            used_columns.add(column_number)
            previous_column = column_number
            parsed_cells.append(detail)

        if is_header:
            values = [str(cell["raw_value"]) for cell in parsed_cells if cell["raw_value"] not in ("", None)]
            if not preamble_rows and values and all(value == "最多导出排序后前1000条笔记" for value in values):
                preamble_rows.append({"row_index": row_index, "cells": parsed_cells})
                continue
            if preamble_rows and values[:3] != ["笔记标题", "首次发布时间", "体裁"]:
                raise MetricError("METRIC_XLSX_HEADER_INVALID", "笔记明细导出缺少预期表头")
            for detail in parsed_cells:
                header_text = "" if detail["raw_value"] is None else str(detail["raw_value"])
                headers_by_column[_column_number(detail["column"])] = header_text
                detail["header"] = header_text
                header_cells.append(detail)
            header_row_index = row_index
        else:
            for detail in parsed_cells:
                column_number = _column_number(detail["column"])
                detail["header"] = headers_by_column.get(column_number)
            rows.append({
                "row_index": row_index,
                "cells": parsed_cells,
            })

    if header_cells:
        max_header_column = max(_column_number(item["column"]) for item in header_cells)
        headers = [headers_by_column.get(index, "") for index in range(1, max_header_column + 1)]
    else:
        headers = []

    unavailable_count = 0
    available_count = 0
    for row in rows:
        for cell in row["cells"]:
            if cell["unavailable"]:
                unavailable_count += 1
            elif cell["value_type"] not in {"empty", "error"}:
                available_count += 1

    return {
        "sheet_index": sheet_index,
        "name": name,
        "dimension": dimension,
        "header_row_index": header_row_index,
        "headers": headers,
        "header_cells": header_cells,
        "preamble_rows": preamble_rows,
        "rows": rows,
        "data_row_count": len(rows),
        "empty": len(rows) == 0,
        "empty_reason": "NO_DATA_ROWS" if len(rows) == 0 else None,
        "available_cell_count": available_count,
        "unavailable_cell_count": unavailable_count,
    }


def _parse_xlsx(raw: bytes) -> Dict[str, Any]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw), "r")
    except (zipfile.BadZipFile, OSError) as error:
        raise MetricError("METRIC_XLSX_INVALID", "导出文件不是有效 XLSX") from error
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_MEMBERS:
            raise MetricError("METRIC_XLSX_TOO_MANY_MEMBERS", "XLSX 成员数量超过限制")
        names: List[str] = []
        seen_names = set()
        total_size = 0
        for info in infos:
            name = info.filename
            if not name or "\x00" in name or "\\" in name or name.startswith("/"):
                raise MetricError("METRIC_XLSX_MEMBER_PATH_INVALID", "XLSX 成员路径无效")
            pure = PurePosixPath(name)
            if pure.is_absolute() or ".." in pure.parts or name.endswith("/"):
                raise MetricError("METRIC_XLSX_MEMBER_PATH_INVALID", "XLSX 成员路径越界")
            if name in seen_names:
                raise MetricError("METRIC_XLSX_DUPLICATE_MEMBER", "XLSX 包含重复成员")
            seen_names.add(name)
            names.append(name)
            if not (name in ALLOWED_EXACT_MEMBERS or SHEET_MEMBER.fullmatch(name)):
                raise MetricError("METRIC_XLSX_MEMBER_FORBIDDEN", "XLSX 包含非白名单成员")
            if info.flag_bits & 0x1:
                raise MetricError("METRIC_XLSX_ENCRYPTED", "不支持加密的 XLSX 成员")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise MetricError("METRIC_XLSX_SYMLINK", "XLSX 成员不能是符号链接")
            if info.file_size > MAX_MEMBER_SIZE:
                raise MetricError("METRIC_XLSX_MEMBER_TOO_LARGE", "XLSX 成员超过解压大小限制")
            total_size += info.file_size
            if total_size > MAX_TOTAL_UNCOMPRESSED:
                raise MetricError("METRIC_XLSX_TOTAL_TOO_LARGE", "XLSX 总解压大小超过限制")
            if info.file_size >= MIN_RATIO_CHECK_SIZE:
                if info.compress_size <= 0:
                    raise MetricError("METRIC_XLSX_COMPRESSION_RATIO_INVALID", "XLSX 压缩比异常")
                ratio = info.file_size / float(info.compress_size)
                if ratio > MAX_COMPRESSION_RATIO:
                    raise MetricError("METRIC_XLSX_COMPRESSION_RATIO_INVALID", "XLSX 压缩比异常")

        member_map = {info.filename: info for info in infos}
        for required in ("xl/workbook.xml", "xl/_rels/workbook.xml.rels"):
            if required not in member_map:
                raise MetricError("METRIC_XLSX_REQUIRED_MEMBER_MISSING", f"XLSX 缺少必需成员：{required}")

        workbook = _read_zip_xml(archive, member_map["xl/workbook.xml"])
        if workbook.tag != f"{{{SPREADSHEET_NS}}}workbook":
            raise MetricError("METRIC_XLSX_XML_INVALID", "workbook.xml 根节点无效")

        workbook_props = workbook.find(f"{{{SPREADSHEET_NS}}}workbookPr")
        date1904_raw = workbook_props.attrib.get("date1904") if workbook_props is not None else None
        if date1904_raw is None:
            date1904 = False
        elif date1904_raw.lower() in {"1", "true"}:
            date1904 = True
        elif date1904_raw.lower() in {"0", "false"}:
            date1904 = False
        else:
            raise MetricError("METRIC_XLSX_METADATA_INVALID", "workbookPr date1904 值无效")

        rel_root = _read_zip_xml(archive, member_map["xl/_rels/workbook.xml.rels"])
        if rel_root.tag != f"{{{PKG_REL_NS}}}Relationships":
            raise MetricError("METRIC_XLSX_XML_INVALID", "workbook 关系文件根节点无效")
        relationships: Dict[str, Dict[str, str]] = {}
        for rel in list(rel_root):
            if _local_name(rel.tag) != "Relationship":
                continue
            rel_id = rel.attrib.get("Id")
            rel_type = rel.attrib.get("Type")
            target = rel.attrib.get("Target")
            if not rel_id or not rel_type or not target or rel_id in relationships:
                raise MetricError("METRIC_XLSX_RELATION_INVALID", "XLSX 关系定义无效或重复")
            if target.startswith("/") or "\\" in target or ".." in PurePosixPath(target).parts:
                raise MetricError("METRIC_XLSX_RELATION_INVALID", "XLSX 关系目标路径无效")
            if rel_type == WORKSHEET_REL_TYPE:
                resolved_target = posixpath.normpath(posixpath.join("xl", target))
                if not SHEET_MEMBER.fullmatch(resolved_target) or resolved_target not in member_map:
                    raise MetricError("METRIC_XLSX_SHEET_MISSING", "XLSX 工作表关系目标缺失")
            elif rel_type in {SHARED_STRINGS_REL_TYPE, STYLES_REL_TYPE}:
                resolved_target = posixpath.normpath(posixpath.join("xl", target))
                if resolved_target.startswith("../") or resolved_target not in member_map:
                    raise MetricError("METRIC_XLSX_RELATION_INVALID", "XLSX 关系目标路径无效")
            else:
                raise MetricError("METRIC_XLSX_RELATION_INVALID", "XLSX 包含不支持的关系类型")
            relationships[rel_id] = {"type": rel_type, "target": target}

        sheets_el = workbook.find(f"{{{SPREADSHEET_NS}}}sheets")
        if sheets_el is None:
            raise MetricError("METRIC_XLSX_SHEET_MISSING", "XLSX 缺少工作表定义")
        sheet_specs: List[Tuple[str, str]] = []
        used_targets = set()
        for sheet_el in list(sheets_el):
            if _local_name(sheet_el.tag) != "sheet":
                continue
            sheet_name = sheet_el.attrib.get("name")
            rel_id = sheet_el.attrib.get(f"{{{REL_NS}}}id")
            if sheet_name is None or not sheet_name or rel_id is None:
                raise MetricError("METRIC_XLSX_SHEET_INVALID", "工作表名称或关系 ID 缺失")
            relation = relationships.get(rel_id)
            if relation is None or relation["type"] != WORKSHEET_REL_TYPE:
                raise MetricError("METRIC_XLSX_RELATION_INVALID", "工作表关系 ID 无法解析")
            target = posixpath.normpath(posixpath.join("xl", relation["target"]))
            if target in used_targets:
                raise MetricError("METRIC_XLSX_RELATION_DUPLICATE_TARGET", "多个工作表指向同一目标")
            used_targets.add(target)
            sheet_specs.append((sheet_name, target))
        if not sheet_specs:
            raise MetricError("METRIC_XLSX_SHEET_MISSING", "XLSX 未定义工作表")

        shared_values: List[str] = []
        shared_count: Optional[int] = None
        shared_unique_count: Optional[int] = None
        if "xl/sharedStrings.xml" in member_map:
            shared_root = _read_zip_xml(archive, member_map["xl/sharedStrings.xml"])
            shared_values, shared_count, shared_unique_count = _parse_shared_strings(shared_root)

        creator = None
        created_at = None
        if "docProps/core.xml" in member_map:
            core_root = _read_zip_xml(archive, member_map["docProps/core.xml"])
            for node in core_root.iter():
                local = _local_name(node.tag)
                if local == "creator" and creator is None:
                    creator = node.text
                elif local == "created" and created_at is None:
                    created_at = node.text

        sheets: List[Dict[str, Any]] = []
        for index, (sheet_name, target) in enumerate(sheet_specs, start=1):
            root = _read_zip_xml(archive, member_map[target])
            sheets.append(_parse_sheet(root, shared_strings=shared_values, name=sheet_name, sheet_index=index))

        workbook_metadata = {
            "creator": creator,
            "created_at": created_at,
            "date1904": date1904,
            "date1904_raw": date1904_raw,
            "shared_strings_count": shared_count,
            "shared_strings_unique_count": shared_unique_count,
            "shared_strings_parsed_count": len(shared_values),
            "sheet_count": len(sheets),
            "sheet_names": [sheet["name"] for sheet in sheets],
        }
        return {
            "workbook_metadata": workbook_metadata,
            "workbook_creator": creator,
            "workbook_created_at": created_at,
            "workbook_date1904": date1904,
            "shared_strings_count": shared_count,
            "sheets": sheets,
        }


def _prepare_xlsx_spec(
    root: Path,
    *,
    raw: bytes,
    file_metadata: Dict[str, Any],
    relative_file: str,
    expected_sha256: Optional[str],
    account_id: Optional[str],
    now_dt: datetime,
    captured_at: Optional[datetime],
) -> Dict[str, Any]:
    file_sha = file_metadata["file_sha256"]
    expected = None
    if expected_sha256 is not None:
        if not isinstance(expected_sha256, str) or not DIGEST.fullmatch(expected_sha256.lower()):
            raise MetricError("METRIC_HASH_INVALID", "预期文件哈希格式无效")
        expected = expected_sha256.lower()
        if file_sha != expected:
            raise MetricError("METRIC_HASH_MISMATCH", "导出文件哈希不匹配")

    workbook = _parse_xlsx(raw)
    account, binding_status = _account_identity(account_id)
    captured = captured_at if captured_at is not None else now_dt
    parsed_at = now_dt.astimezone(timezone.utc)
    business_key = _business_key(
        account,
        SOURCE_XLSX,
        {"object_type": "ACCOUNT", "scope": "creator_summary"},
    )
    evidence_sha = file_sha
    evidence_id = _evidence_id(SOURCE_XLSX, business_key, evidence_sha)
    restrictions = list(COMMON_RESTRICTIONS) + [
        "RESTRICTED_CREATOR_BACKEND_EXPORT",
        "NATIVE_FIELDS_NOT_IN_PRODUCTION_DICTIONARY",
        "STATISTICAL_WINDOW_UNVERIFIED",
        "CREATOR_EXPORT_SUMMARY_NOT_CONTENT_WINDOW",
    ]
    if account == UNBOUND:
        restrictions.append("ACCOUNT_BINDING_UNVERIFIED")

    unavailable_cells = sum(sheet["unavailable_cell_count"] for sheet in workbook["sheets"])
    available_cells = sum(sheet["available_cell_count"] for sheet in workbook["sheets"])
    quality_flags = [
        "NATIVE_XLSX_FIELDS_UNMAPPED",
        "ORGANIC_PAID_SCOPE_UNKNOWN",
        "STATISTICAL_WINDOW_UNVERIFIED",
    ]
    if any(sheet["empty"] for sheet in workbook["sheets"]):
        quality_flags.append("EMPTY_WORKSHEET_NO_DATA_ROWS")
    if unavailable_cells:
        quality_flags.append("UNAVAILABLE_SENTINEL_PRESENT")

    metadata = dict(file_metadata)
    metadata.update({
        "relative_path": relative_file,
        "expected_sha256": expected,
        "hash_verified": expected is not None,
        "captured_at": _timestamp(captured),
        "parsed_at": _timestamp(parsed_at),
    })
    result = _base_result(
        source_type=SOURCE_XLSX,
        account_id=account,
        account_binding_status=binding_status,
        object_type="ACCOUNT",
        object_id=account,
        business_key=business_key,
        evidence_sha256=evidence_sha,
        evidence_id=evidence_id,
        restriction_reasons=restrictions,
    )
    result.update({
        "status": "RECORDED",
        "storage_status": "INSERTED",
        "written": True,
        "idempotent": False,
        "captured_at": _timestamp(captured),
        "parsed_at": _timestamp(parsed_at),
        "source_file_name": relative_file,
        "source_file_size": file_metadata["file_size"],
        "source_file_sha256": file_sha,
        "source_file_mode": file_metadata["file_mode"],
        "source_file_uid": file_metadata["file_uid"],
        "source_mtime": file_metadata["source_mtime"],
        "expected_sha256": expected,
        "hash_verified": expected is not None,
        "file_metadata": metadata,
        "workbook_metadata": workbook["workbook_metadata"],
        "workbook_creator": workbook["workbook_creator"],
        "workbook_created_at": workbook["workbook_created_at"],
        "workbook_date1904": workbook["workbook_date1904"],
        "shared_strings_count": workbook["shared_strings_count"],
        "workbook_sheet_count": len(workbook["sheets"]),
        "sheets": workbook["sheets"],
        "task_status": "RESTRICTED_OBSERVATION",
        "window_status": "UNVERIFIED",
        "quality_flags": _dedupe(quality_flags),
        "summary": {
            "sheet_count": len(workbook["sheets"]),
            "sheet_names": [sheet["name"] for sheet in workbook["sheets"]],
            "data_sheet_count": sum(1 for sheet in workbook["sheets"] if not sheet["empty"]),
            "empty_sheet_count": sum(1 for sheet in workbook["sheets"] if sheet["empty"]),
            "available_cell_count": available_cells,
            "unavailable_cell_count": unavailable_cells,
        },
    })
    payload = {
        "source_type": SOURCE_XLSX,
        "file_metadata": metadata,
        "workbook_metadata": workbook["workbook_metadata"],
        "sheets": workbook["sheets"],
    }
    _check_sensitive(payload)
    return {
        "source_type": SOURCE_XLSX,
        "evidence_version": EVIDENCE_VERSION,
        "business_key": business_key,
        "evidence_sha256": evidence_sha,
        "evidence_id": evidence_id,
        "account_id": account,
        "account_binding_status": binding_status,
        "object_type": "ACCOUNT",
        "object_id": account,
        "captured_at": _timestamp(captured),
        "parsed_at": _timestamp(parsed_at),
        "organic_paid_scope": "UNKNOWN",
        "comparability": "NOT_COMPARABLE",
        "task_status": "RESTRICTED_OBSERVATION",
        "window_status": "UNVERIFIED",
        "receipt_status": None,
        "receipt_ref": None,
        "restriction_reasons": result["restriction_reasons"],
        "payload": payload,
        "result": result,
    }


def _prepare_page_spec(
    root: Path,
    observation: Dict[str, Any],
    *,
    account_id: Optional[str],
    account_binding_status: Optional[str],
    now_dt: datetime,
    captured_override: Optional[datetime] = None,
) -> Dict[str, Any]:
    account = account_id or UNBOUND
    binding_status = account_binding_status or ("UNBOUND" if account == UNBOUND else "CALLER_SUPPLIED_UNVERIFIED")
    captured_value = observation.get("captured_at")
    if captured_override is not None:
        captured = captured_override
    elif captured_value is not None:
        captured = _parse_time(captured_value, "captured_at", optional=False)
    else:
        captured = now_dt
    assert captured is not None
    parsed_at = now_dt.astimezone(timezone.utc)

    label_value = observation.get("period_label", observation.get("label"))
    if label_value is not None:
        if not isinstance(label_value, str) or not label_value.strip() or len(label_value.strip()) > 80:
            raise MetricError("METRIC_PAGE_PERIOD_INVALID", "周期名称无效")
        label = label_value.strip()
    else:
        label = None

    days = _period_days(observation.get("period_days", observation.get("days")))
    start_text, end_text, display = _window_fields(observation)
    start_date = _parse_iso_date(start_text)
    end_date = _parse_iso_date(end_text)
    if start_date is None or end_date is None:
        raise MetricError("METRIC_WINDOW_INVALID", "页面观察必须提供有效日期")
    calculated_days = (end_date - start_date).days + 1
    if days is None:
        days = calculated_days
    elif days != calculated_days:
        raise MetricError(
            "METRIC_PAGE_PERIOD_INVALID",
            f"period_days 与起止日期不一致：声明 {days} 天，日期跨度 {calculated_days} 天",
        )
    if label is None:
        label = f"{days}日"
    if display is None:
        display = f"{start_text} 至 {end_text}"

    metrics, raw_metrics = _normalize_metrics(observation.get("metrics"))
    business_key = _business_key(
        account,
        SOURCE_PAGE,
        {
            "object_type": "ACCOUNT",
            "scope": "creator_page_observation",
            "period_days": days,
            "window_start": start_text,
            "window_end": end_text,
        },
    )
    canonical_source = {
        "period_label": label,
        "period_days": days,
        "window_start": start_text,
        "window_end": end_text,
        "window_display": display,
        "metrics": raw_metrics,
    }
    evidence_sha = sha256(_json_canonical(canonical_source).encode("utf-8")).hexdigest()
    evidence_id = _evidence_id(SOURCE_PAGE, business_key, evidence_sha)

    restrictions = list(COMMON_RESTRICTIONS) + [
        "RESTRICTED_CREATOR_BACKEND_PAGE_OBSERVATION",
        "IMPRESSION_DEFINITION_UNVERIFIED",
        "TIMEZONE_UNVERIFIED",
        "STATISTICAL_BOUNDARY_UNVERIFIED",
        "PERIOD_SUMMARY_NOT_SINGLE_CONTENT_WINDOW",
    ]
    if account == UNBOUND:
        restrictions.append("ACCOUNT_BINDING_UNVERIFIED")

    result = _base_result(
        source_type=SOURCE_PAGE,
        account_id=account,
        account_binding_status=binding_status,
        object_type="ACCOUNT",
        object_id=account,
        business_key=business_key,
        evidence_sha256=evidence_sha,
        evidence_id=evidence_id,
        restriction_reasons=restrictions,
    )
    result.update({
        "status": "RECORDED",
        "storage_status": "INSERTED",
        "written": True,
        "idempotent": False,
        "captured_at": _timestamp(captured),
        "parsed_at": _timestamp(parsed_at),
        "period_label": label,
        "period_days": days,
        "window_start": start_text,
        "window_end": end_text,
        "window_display": display,
        "calculated_inclusive_days": calculated_days,
        "period_days_match_dates": (calculated_days == days) if calculated_days is not None else None,
        "timezone_status": "UNVERIFIED",
        "statistical_boundary_status": "UNVERIFIED",
        "impression_definition_status": "UNVERIFIED",
        "task_status": "RESTRICTED_OBSERVATION",
        "window_status": "UNVERIFIED",
        "metrics": metrics,
        "source_metrics": raw_metrics,
        "page_scope": observation.get("page_scope") if isinstance(observation.get("page_scope"), str) else None,
        "page_notice": observation.get("page_notice") if isinstance(observation.get("page_notice"), str) else None,
        "quality_flags": _dedupe([
            "ORGANIC_PAID_SCOPE_UNKNOWN",
            "IMPRESSION_DEFINITION_UNVERIFIED",
            "TIMEZONE_UNVERIFIED",
            "STATISTICAL_BOUNDARY_UNVERIFIED",
            "PERIOD_SUMMARY_NOT_SINGLE_CONTENT_WINDOW",
            "NATIVE_PAGE_FIELDS_UNMAPPED",
        ] + [item["unavailable_reason"] for item in metrics if item["unavailable"] and item["unavailable_reason"]]),
    })
    payload = {
        "source_type": SOURCE_PAGE,
        "period_label": label,
        "period_days": days,
        "window_start": start_text,
        "window_end": end_text,
        "window_display": display,
        "metrics": metrics,
        "source_metrics": raw_metrics,
    }
    _check_sensitive(payload)
    return {
        "source_type": SOURCE_PAGE,
        "evidence_version": EVIDENCE_VERSION,
        "business_key": business_key,
        "evidence_sha256": evidence_sha,
        "evidence_id": evidence_id,
        "account_id": account,
        "account_binding_status": binding_status,
        "object_type": "ACCOUNT",
        "object_id": account,
        "captured_at": _timestamp(captured),
        "parsed_at": _timestamp(parsed_at),
        "organic_paid_scope": "UNKNOWN",
        "comparability": "NOT_COMPARABLE",
        "task_status": "RESTRICTED_OBSERVATION",
        "window_status": "UNVERIFIED",
        "receipt_status": None,
        "receipt_ref": None,
        "restriction_reasons": result["restriction_reasons"],
        "payload": payload,
        "result": result,
    }


def _resolve_receipts_dir(root: Path, receipts_dir: Any) -> Tuple[Path, bool]:
    if receipts_dir is None:
        candidate = root / RECEIPTS
    else:
        raw = Path(receipts_dir).expanduser()
        candidate = raw if raw.is_absolute() else root / raw
    absolute = Path(os.path.abspath(str(candidate)))
    if _has_symlink_component(absolute, root):
        raise MetricError("METRIC_RECEIPT_PATH_INVALID", "发布回执目录不能使用符号链接")
    try:
        resolved = absolute.resolve(strict=False)
    except OSError as error:
        raise MetricError("METRIC_RECEIPT_PATH_INVALID", "发布回执目录无效") from error
    try:
        resolved.relative_to(root)
    except ValueError as error:
        raise MetricError("METRIC_RECEIPT_PATH_INVALID", "发布回执目录必须位于项目内") from error
    if not resolved.exists():
        return resolved, False
    if not resolved.is_dir():
        raise MetricError("METRIC_RECEIPT_PATH_INVALID", "发布回执路径不是目录")
    return resolved, True


def _find_publish_receipt(
    root: Path,
    *,
    content_id: str,
    account_id: str,
    receipts_dir: Any = None,
) -> Dict[str, Any]:
    base, exists = _resolve_receipts_dir(root, receipts_dir)
    if not exists:
        return {
            "status": "RECEIPT_MISSING",
            "verified": False,
            "receipt_ref": None,
            "receipt_file": None,
            "reasons": ["RECEIPT_MISSING"],
        }
    matches: List[Dict[str, Any]] = []
    invalid_count = 0
    for path in sorted(base.iterdir(), key=lambda item: item.name):
        if path.suffix != ".json" or path.is_symlink() or not path.is_file():
            continue
        try:
            receipt, digest = read_json(path)
            if not isinstance(receipt, dict):
                raise ValueError("回执不是对象")
            validate_receipt(receipt)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError):
            invalid_count += 1
            continue
        if receipt.get("platform") != PLATFORM or receipt.get("platform_content_id") != content_id:
            continue
        matches.append({
            "receipt": receipt,
            "digest": digest,
            "file": path.relative_to(root).as_posix(),
        })
    if not matches:
        return {
            "status": "RECEIPT_MISSING",
            "verified": False,
            "receipt_ref": None,
            "receipt_file": None,
            "invalid_receipt_count": invalid_count,
            "reasons": ["RECEIPT_MISSING"],
        }
    identities = {
        (item["receipt"].get("receipt_ref"), item["receipt"].get("platform_content_id"), item["digest"])
        for item in matches
    }
    if len(identities) > 1:
        return {
            "status": "RECEIPT_CONFLICT",
            "verified": False,
            "receipt_ref": None,
            "receipt_file": None,
            "match_count": len(matches),
            "reasons": ["RECEIPT_CONFLICT"],
        }
    match = matches[0]
    receipt = match["receipt"]
    if account_id == UNBOUND:
        return {
            "status": "RECEIPT_FOUND_ACCOUNT_UNBOUND",
            "verified": False,
            "receipt_ref": receipt.get("receipt_ref"),
            "receipt_file": match["file"],
            "receipt_account_id": receipt.get("account_id"),
            "reasons": ["ACCOUNT_BINDING_UNVERIFIED", "RECEIPT_ACCOUNT_UNVERIFIED"],
        }
    if receipt.get("account_id") != account_id:
        return {
            "status": "RECEIPT_ACCOUNT_MISMATCH",
            "verified": False,
            "receipt_ref": receipt.get("receipt_ref"),
            "receipt_file": match["file"],
            "receipt_account_id": receipt.get("account_id"),
            "reasons": ["RECEIPT_ACCOUNT_MISMATCH"],
        }
    return {
        "status": "VERIFIED_PUBLIC",
        "verified": True,
        "receipt_ref": receipt.get("receipt_ref"),
        "receipt_file": match["file"],
        "receipt_digest": match["digest"],
        "published_at": receipt.get("published_at"),
        "verified_at": receipt.get("verified_at"),
        "reasons": [],
    }


def _prepare_note_spec(
    root: Path,
    observation: Dict[str, Any],
    *,
    account_id: Optional[str],
    account_binding_status: Optional[str],
    now_dt: datetime,
    receipts_dir: Any = None,
) -> Dict[str, Any]:
    account = account_id or UNBOUND
    binding_status = account_binding_status or ("UNBOUND" if account == UNBOUND else "CALLER_SUPPLIED_UNVERIFIED")
    content_id = _content_identity(
        observation.get("content_id", observation.get("platform_content_id", observation.get("object_id")))
    )
    title = observation.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) > 300:
        raise MetricError("METRIC_NOTE_TITLE_INVALID", "笔记标题无效")
    published_raw = observation.get("published_at")
    published_at = _parse_time(published_raw, "published_at", optional=False)
    assert published_at is not None
    target_window = observation.get("target_window", "24h")
    windows = {"24h": 24, "72h": 72, "7d": 168}
    if target_window not in windows:
        raise MetricError("METRIC_TARGET_WINDOW_INVALID", "目标窗口必须是 24h、72h 或 7d")
    window_hours = windows[target_window]
    due_at = published_at + timedelta(hours=window_hours)
    captured_value = observation.get("captured_at")
    captured = _parse_time(captured_value, "captured_at", optional=False) if captured_value is not None else now_dt
    assert captured is not None
    parsed_at = now_dt.astimezone(timezone.utc)
    elapsed_seconds = int((captured - published_at).total_seconds())
    due = captured >= due_at
    metrics, raw_metrics = _normalize_metrics(observation.get("metrics"))
    receipt = _find_publish_receipt(
        root,
        content_id=content_id,
        account_id=account,
        receipts_dir=receipts_dir,
    )

    restrictions = list(COMMON_RESTRICTIONS) + [
        "RESTRICTED_CREATOR_NOTE_PAGE_OBSERVATION",
        "SINGLE_PAGE_CURRENT_OBSERVATION",
        "PAGE_OBSERVATION_NOT_EXACT_TARGET_WINDOW_SNAPSHOT",
        "PAGE_DATA_CAN_BE_DELAYED_OR_INCOMPLETE",
    ]
    if account == UNBOUND:
        restrictions.append("ACCOUNT_BINDING_UNVERIFIED")
    if not due:
        task_status = "PENDING"
        window_status = "NOT_YET_DUE"
        receipt_verified = False
        restrictions.extend(["TARGET_WINDOW_NOT_DUE"])
        if receipt["status"] == "RECEIPT_MISSING":
            restrictions.append("RECEIPT_MISSING")
    else:
        if receipt["status"] == "VERIFIED_PUBLIC":
            task_status = "RESTRICTED_OBSERVATION"
            window_status = "UNVERIFIED"
            receipt_verified = True
            restrictions.append("TARGET_WINDOW_DUE_BUT_PAGE_OBSERVATION_UNVERIFIED")
        else:
            task_status = "PENDING_VERIFICATION"
            window_status = "PENDING_VERIFICATION"
            receipt_verified = False
            restrictions.extend(receipt["reasons"])
            restrictions.append("METRIC_PENDING_VERIFICATION")
    restrictions.extend(reason for reason in receipt.get("reasons", []) if reason not in restrictions)
    if not receipt_verified:
        restrictions.append("NO_VERIFIED_PUBLIC_CONTENT_SNAPSHOT")

    note_scope = {
        "object_type": "CONTENT",
        "object_id": content_id,
        "scope": "creator_note_observation",
        "target_window": target_window,
    }
    legacy_business_key = _business_key(account, SOURCE_NOTE, note_scope)
    business_key = _business_key(account, SOURCE_NOTE, {**note_scope, "captured_at": _utc_timestamp(captured)})
    canonical_source = {
        "content_id": content_id,
        "title": title,
        "published_at": _timestamp(published_at),
        "target_window": target_window,
        "metrics": raw_metrics,
    }
    evidence_sha = sha256(_json_canonical(canonical_source).encode("utf-8")).hexdigest()
    evidence_id = _evidence_id(SOURCE_NOTE, business_key, evidence_sha)

    result = _base_result(
        source_type=SOURCE_NOTE,
        account_id=account,
        account_binding_status=binding_status,
        object_type="CONTENT",
        object_id=content_id,
        business_key=business_key,
        evidence_sha256=evidence_sha,
        evidence_id=evidence_id,
        restriction_reasons=restrictions,
    )
    result.update({
        "status": "RECORDED",
        "storage_status": "INSERTED",
        "written": True,
        "idempotent": False,
        "captured_at": _timestamp(captured),
        "parsed_at": _timestamp(parsed_at),
        "content_id": content_id,
        "title": title,
        "published_at": _timestamp(published_at),
        "target_window": target_window,
        "target_window_due_at": _timestamp(due_at),
        "elapsed_seconds": elapsed_seconds,
        "target_window_not_due": not due,
        "target_window_due": due,
        "task_status": task_status,
        "window_status": window_status,
        "receipt_status": receipt["status"],
        "receipt_verified_public": receipt_verified,
        "receipt_ref": receipt.get("receipt_ref"),
        "receipt_file": receipt.get("receipt_file"),
        "receipt_reasons": receipt.get("reasons", []),
        "metrics": metrics,
        "source_metrics": raw_metrics,
        "page_notice": observation.get("page_notice") if isinstance(observation.get("page_notice"), str) else None,
        "quality_flags": _dedupe([
            "ORGANIC_PAID_SCOPE_UNKNOWN",
            "SINGLE_PAGE_OBSERVATION",
            "NATIVE_PAGE_FIELDS_UNMAPPED",
            "PAGE_DATA_UPDATE_DELAY_POSSIBLE",
        ] + (["TARGET_WINDOW_NOT_DUE"] if not due else [])
          + (["RECEIPT_MISSING"] if receipt["status"] == "RECEIPT_MISSING" else [])
          + [item["unavailable_reason"] for item in metrics if item["unavailable"] and item["unavailable_reason"]]),
    })
    payload = {
        "source_type": SOURCE_NOTE,
        "content_id": content_id,
        "title": title,
        "published_at": _timestamp(published_at),
        "target_window": target_window,
        "metrics": metrics,
        "source_metrics": raw_metrics,
        "page_notice": result["page_notice"],
    }
    _check_sensitive(payload)
    return {
        "source_type": SOURCE_NOTE,
        "evidence_version": EVIDENCE_VERSION,
        "legacy_business_key": legacy_business_key,
        "business_key": business_key,
        "evidence_sha256": evidence_sha,
        "evidence_id": evidence_id,
        "account_id": account,
        "account_binding_status": binding_status,
        "object_type": "CONTENT",
        "object_id": content_id,
        "captured_at": _timestamp(captured),
        "parsed_at": _timestamp(parsed_at),
        "organic_paid_scope": "UNKNOWN",
        "comparability": "NOT_COMPARABLE",
        "task_status": task_status,
        "window_status": window_status,
        "receipt_status": receipt["status"],
        "receipt_ref": receipt.get("receipt_ref"),
        "restriction_reasons": result["restriction_reasons"],
        "payload": payload,
        "result": result,
    }


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS observation_evidence (
    evidence_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL,
    evidence_version TEXT NOT NULL,
    source_type TEXT NOT NULL,
    business_key TEXT NOT NULL UNIQUE,
    evidence_sha256 TEXT NOT NULL,
    account_id TEXT NOT NULL,
    account_binding_status TEXT NOT NULL,
    object_type TEXT NOT NULL,
    object_id TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    parsed_at TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    production_eligible INTEGER NOT NULL CHECK (production_eligible = 0),
    authorized_export INTEGER NOT NULL CHECK (authorized_export = 0),
    sensitive_content_excluded INTEGER NOT NULL CHECK (sensitive_content_excluded = 1),
    organic_paid_scope TEXT NOT NULL,
    comparability TEXT NOT NULL,
    task_status TEXT,
    window_status TEXT,
    receipt_status TEXT,
    receipt_ref TEXT,
    restriction_reasons_json TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    result_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS observation_evidence_source_idx
    ON observation_evidence(source_type, evidence_sha256);
CREATE TABLE IF NOT EXISTS observation_quarantine (
    quarantine_id TEXT PRIMARY KEY,
    source_type TEXT NOT NULL,
    business_key TEXT NOT NULL,
    incoming_evidence_sha256 TEXT NOT NULL,
    existing_evidence_id TEXT,
    existing_evidence_sha256 TEXT,
    reason TEXT NOT NULL,
    status TEXT NOT NULL,
    restriction_reasons_json TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(business_key, incoming_evidence_sha256)
);
"""


def _open_write_database(root: Path, db_path: Any) -> sqlite3.Connection:
    path = _resolve_db_path(root, db_path)
    parent = path.parent
    if not parent.exists():
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(parent, 0o700)
    elif parent == root / OBSERVATION_ROOT:
        os.chmod(parent, 0o700)
    if path.exists():
        file_stat = path.stat()
        root_stat = root.stat()
        if not stat.S_ISREG(file_stat.st_mode):
            raise MetricError("METRIC_DB_PATH_INVALID", "观察数据库不是常规文件")
        if file_stat.st_uid != root_stat.st_uid:
            raise MetricError("METRIC_OWNER_MISMATCH", "观察数据库不属于项目所有者")
        os.chmod(path, 0o600)
    else:
        descriptor = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
        os.close(descriptor)
        os.chmod(path, 0o600)
    connection = sqlite3.connect(str(path), timeout=5, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = DELETE")
    connection.execute("PRAGMA synchronous = FULL")
    return connection


def _row_to_result(row: sqlite3.Row) -> Dict[str, Any]:
    result = json.loads(row["result_json"])
    result["storage_status"] = "STORED"
    result["written"] = True
    result["idempotent"] = False
    return result


def _apply_spec(
    connection: sqlite3.Connection,
    spec: Dict[str, Any],
    *,
    imported_at: str,
    gate: ProjectGate,
) -> Tuple[Dict[str, Any], bool]:
    result = dict(spec["result"])
    result["production_eligible"] = False
    result["authorized_export"] = False
    if result.get("production_eligible") is not False or result.get("authorized_export") is not False:
        raise MetricError("METRIC_RESTRICTED_FLAG_INVALID", "受限证据不能标记为生产或授权导出")

    existing = connection.execute(
        "SELECT * FROM observation_evidence WHERE business_key = ?", (spec["business_key"],)
    ).fetchone()
    if existing is None and spec.get("legacy_business_key"):
        legacy = connection.execute(
            "SELECT * FROM observation_evidence WHERE business_key = ?", (spec["legacy_business_key"],)
        ).fetchone()
        if legacy and _parse_time(legacy["captured_at"], "captured_at") == _parse_time(spec["captured_at"], "captured_at"):
            # Replays of the original observation retain its historical identity; a different
            # acquisition time is independent evidence even within the same target window.
            legacy_key = legacy["business_key"]
            identity = _evidence_id(spec["source_type"], legacy_key, spec["evidence_sha256"])
            spec = {**spec, "business_key": legacy_key, "evidence_id": identity}
            result.update(business_key=legacy_key, evidence_id=identity)
            existing = legacy
    if existing is not None:
        if existing["evidence_sha256"] == spec["evidence_sha256"]:
            stored = json.loads(existing["result_json"])
            stored.update({
                "storage_status": "ALREADY_RECORDED",
                "written": False,
                "idempotent": True,
                "evidence_id": existing["evidence_id"],
                "evidence_sha256": existing["evidence_sha256"],
                "business_key": existing["business_key"],
            })
            return stored, False

        quarantine_id = _quarantine_id(spec["business_key"], spec["evidence_sha256"])
        existing_quarantine = connection.execute(
            "SELECT * FROM observation_quarantine WHERE business_key = ? AND incoming_evidence_sha256 = ?",
            (spec["business_key"], spec["evidence_sha256"]),
        ).fetchone()
        if existing_quarantine is not None:
            stored = json.loads(existing_quarantine["result_json"])
            stored.update({
                "storage_status": "ALREADY_QUARANTINED",
                "written": False,
                "idempotent": True,
                "quarantine_id": existing_quarantine["quarantine_id"],
            })
            return stored, False

        quarantined = dict(result)
        quarantined.update({
            "status": "QUARANTINED",
            "storage_status": "QUARANTINED",
            "written": True,
            "idempotent": False,
            "quarantine_id": quarantine_id,
            "reason": "METRIC_REVISION_CONFLICT",
            "reasons": ["METRIC_REVISION_CONFLICT"],
            "existing_evidence_id": existing["evidence_id"],
            "existing_evidence_sha256": existing["evidence_sha256"],
            "incoming_evidence_id": spec["evidence_id"],
            "incoming_evidence_sha256": spec["evidence_sha256"],
            "task_status": "PENDING_VERIFICATION",
            "window_status": "PENDING_VERIFICATION",
            "restriction_reasons": _dedupe(list(spec["restriction_reasons"]) + ["METRIC_REVISION_CONFLICT"]),
        })
        quarantined["quality_flags"] = _dedupe(list(quarantined.get("quality_flags", [])) + ["METRIC_REVISION_CONFLICT"])
        connection.execute(
            "INSERT INTO observation_quarantine (quarantine_id, source_type, business_key, "
            "incoming_evidence_sha256, existing_evidence_id, existing_evidence_sha256, reason, status, "
            "restriction_reasons_json, payload_json, result_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                quarantine_id,
                spec["source_type"],
                spec["business_key"],
                spec["evidence_sha256"],
                existing["evidence_id"],
                existing["evidence_sha256"],
                "METRIC_REVISION_CONFLICT",
                "QUARANTINED",
                _json_canonical(quarantined["restriction_reasons"]),
                _json_canonical(spec["payload"]),
                _json_canonical(quarantined),
                imported_at,
            ),
        )
        return quarantined, True

    connection.execute(
        "INSERT INTO observation_evidence (evidence_id, schema_version, evidence_version, source_type, "
        "business_key, evidence_sha256, account_id, account_binding_status, object_type, object_id, "
        "captured_at, parsed_at, imported_at, production_eligible, authorized_export, "
        "sensitive_content_excluded, organic_paid_scope, comparability, task_status, window_status, "
        "receipt_status, receipt_ref, restriction_reasons_json, payload_json, result_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            spec["evidence_id"],
            SCHEMA_VERSION,
            spec["evidence_version"],
            spec["source_type"],
            spec["business_key"],
            spec["evidence_sha256"],
            spec["account_id"],
            spec["account_binding_status"],
            spec["object_type"],
            spec["object_id"],
            spec["captured_at"],
            spec["parsed_at"],
            imported_at,
            spec["organic_paid_scope"],
            spec["comparability"],
            spec["task_status"],
            spec["window_status"],
            spec["receipt_status"],
            spec["receipt_ref"],
            _json_canonical(spec["restriction_reasons"]),
            _json_canonical(spec["payload"]),
            _json_canonical(result),
        ),
    )
    return result, True


def _store_specs(root: Path, specs: List[Dict[str, Any]], db_path: Any) -> List[Dict[str, Any]]:
    if not specs:
        return []
    with ProjectGate(root).work() as allowed:
        if not allowed:
            return [_paused_result(spec["source_type"], root, spec["account_id"], db_path) for spec in specs]
        connection = _open_write_database(root, db_path)
        try:
            # Schema initialization is idempotent and must run outside the atomic
            # evidence transaction: sqlite3.executescript commits any open transaction.
            connection.executescript(SCHEMA_SQL)
            connection.execute("BEGIN IMMEDIATE")
            imported_at = datetime.now(timezone.utc).isoformat()
            results: List[Dict[str, Any]] = []
            gate = ProjectGate(root)
            for spec in specs:
                if gate.state()["mode"] != "running":
                    raise _ProjectPaused()
                result, _ = _apply_spec(connection, spec, imported_at=imported_at, gate=gate)
                results.append(result)
            if gate.state()["mode"] != "running":
                raise _ProjectPaused()
            connection.commit()
            return results
        except _ProjectPaused:
            connection.rollback()
            return [_paused_result(spec["source_type"], root, spec["account_id"], db_path) for spec in specs]
        except sqlite3.Error as error:
            connection.rollback()
            raise MetricError("METRIC_DATABASE_ERROR", "受限观察证据写入数据库失败") from error
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()


def import_xlsx(
    root: Any = ROOT,
    *,
    file: Any,
    expected_sha256: Optional[str] = None,
    account_id: Optional[str] = None,
    now: Any = None,
    db_path: Any = None,
    export_root: Any = None,
    captured_at: Any = None,
) -> Dict[str, Any]:
    root_path = _project_root(root)
    account, _ = _account_identity(account_id)
    with ProjectGate(root_path).work() as allowed:
        if not allowed:
            return _paused_result(SOURCE_XLSX, root_path, account, db_path)
    now_dt = _now(now)
    captured_dt = _parse_time(captured_at, "captured_at", optional=False) if captured_at is not None else now_dt
    assert captured_dt is not None
    path, relative_file = _resolve_export_file(root_path, file, export_root)
    raw, metadata = _check_export_file(root_path, path)
    spec = _prepare_xlsx_spec(
        root_path,
        raw=raw,
        file_metadata=metadata,
        relative_file=relative_file,
        expected_sha256=expected_sha256,
        account_id=account if account != UNBOUND else None,
        now_dt=now_dt,
        captured_at=captured_dt,
    )
    results = _store_specs(root_path, [spec], db_path)
    return results[0]


def import_page(
    root: Any = ROOT,
    observation: Any = None,
    *,
    account_id: Optional[str] = None,
    now: Any = None,
    db_path: Any = None,
) -> Dict[str, Any]:
    root_path = _project_root(root)
    account, binding_status = _account_identity(account_id)
    with ProjectGate(root_path).work() as allowed:
        if not allowed:
            return _paused_result(SOURCE_PAGE, root_path, account, db_path)
    if observation is None:
        raise MetricError("METRIC_OBSERVATION_INVALID", "页面观察数据缺失")
    _validate_observation_size(observation)
    _check_sensitive(observation)
    if not isinstance(observation, dict):
        raise MetricError("METRIC_OBSERVATION_INVALID", "页面观察顶层必须是对象")
    now_dt = _now(now)

    if "periods" in observation:
        periods = observation.get("periods")
        if not isinstance(periods, list) or not periods:
            raise MetricError("METRIC_OBSERVATION_INVALID", "periods 必须是非空数组")
        wrapper = dict(observation)
        wrapper.pop("periods", None)
        captured_value = wrapper.get("captured_at")
        captured_override = _parse_time(captured_value, "captured_at", optional=False) if captured_value is not None else None
        specs: List[Dict[str, Any]] = []
        for index, period in enumerate(periods):
            if not isinstance(period, dict):
                raise MetricError("METRIC_OBSERVATION_INVALID", f"periods[{index}] 必须是对象")
            merged = dict(wrapper)
            merged.update(period)
            specs.append(_prepare_page_spec(
                root_path,
                merged,
                account_id=account,
                account_binding_status=binding_status,
                now_dt=now_dt,
                captured_override=captured_override,
            ))
        results = _store_specs(root_path, specs, db_path)
        written_any = any(item.get("written") for item in results)
        if any(item.get("status") == "PAUSED" for item in results):
            top_status = "PAUSED"
        elif any(item.get("status") == "QUARANTINED" for item in results):
            top_status = "QUARANTINED"
        else:
            top_status = "RECORDED"
        return {
            "schema_version": SCHEMA_VERSION,
            "status": top_status,
            "source_type": SOURCE_PAGE,
            "platform": PLATFORM,
            "project_id": PROJECT,
            "account_id": account,
            "production_eligible": False,
            "authorized_export": False,
            "organic_paid_scope": "UNKNOWN",
            "comparability": "NOT_COMPARABLE",
            "restricted_observation": True,
            "mapped_to_standard_snapshot": False,
            "written": written_any,
            "items": results,
        }
    spec = _prepare_page_spec(
        root_path,
        observation,
        account_id=account,
        account_binding_status=binding_status,
        now_dt=now_dt,
    )
    results = _store_specs(root_path, [spec], db_path)
    return results[0]


def observe_note(
    root: Any = ROOT,
    observation: Any = None,
    *,
    account_id: Optional[str] = None,
    now: Any = None,
    db_path: Any = None,
    receipts_dir: Any = None,
) -> Dict[str, Any]:
    root_path = _project_root(root)
    account, binding_status = _account_identity(account_id)
    with ProjectGate(root_path).work() as allowed:
        if not allowed:
            return _paused_result(SOURCE_NOTE, root_path, account, db_path)
    if observation is None:
        raise MetricError("METRIC_OBSERVATION_INVALID", "单篇观察数据缺失")
    _validate_observation_size(observation)
    _check_sensitive(observation)
    if not isinstance(observation, dict):
        raise MetricError("METRIC_OBSERVATION_INVALID", "单篇观察顶层必须是对象")
    now_dt = _now(now)
    spec = _prepare_note_spec(
        root_path,
        observation,
        account_id=account,
        account_binding_status=binding_status,
        now_dt=now_dt,
        receipts_dir=receipts_dir,
    )
    results = _store_specs(root_path, [spec], db_path)
    return results[0]


def _read_database(root: Any, db_path: Any) -> Tuple[Path, Optional[sqlite3.Connection], Path]:
    root_path = _project_root(root)
    path = _resolve_db_path(root_path, db_path)
    if not path.exists():
        return root_path, None, path
    connection = _connect_read_only(path)
    return root_path, connection, path


def status(root: Any = ROOT, *, db_path: Any = None) -> Dict[str, Any]:
    root_path, connection, path = _read_database(root, db_path)
    base: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "platform": PLATFORM,
        "project_id": PROJECT,
        "database_exists": path.exists(),
        "database_path": _relative_label(path, root_path),
        "production_ready": False,
        "production_eligible": False,
        "authorized_export": False,
        "restricted_observation_only": True,
        "writes_standard_metric_database": False,
        "observation_store": _relative_label(root_path / OBSERVATION_DB, root_path),
        "standard_metric_store": _relative_label(root_path / STANDARD_METRIC_DB, root_path),
        "counts": {"evidence": 0, "quarantine": 0},
        "by_source_type": {},
        "restricted_note_observations": {"matched_public_receipts": 0, "not_yet_due": 0},
        "blocking_conditions": [
            "OFFICIAL_DATA_PERMISSION_NOT_GRANTED",
            "PRODUCTION_DICTIONARY_NOT_APPROVED",
            "ACCOUNT_BINDING_ABSENT",
            "VERIFIED_PUBLIC_RECEIPT_MISSING",
            "M3_NOT_ACCEPTED",
        ],
    }
    if connection is None:
        return base
    try:
        if not _table_exists(connection, "observation_evidence"):
            base["schema_ready"] = False
            return base
        base["schema_ready"] = True
        evidence_count = connection.execute("SELECT COUNT(*) FROM observation_evidence").fetchone()[0]
        quarantine_count = 0
        if _table_exists(connection, "observation_quarantine"):
            quarantine_count = connection.execute("SELECT COUNT(*) FROM observation_quarantine").fetchone()[0]
        base["counts"] = {"evidence": evidence_count, "quarantine": quarantine_count}
        rows = connection.execute(
            "SELECT source_type, COUNT(*) FROM observation_evidence GROUP BY source_type"
        ).fetchall()
        base["by_source_type"] = {row[0]: row[1] for row in rows}
        matched, pending = connection.execute(
            "SELECT COUNT(DISTINCT CASE WHEN receipt_status = 'VERIFIED_PUBLIC' THEN receipt_ref END), "
            "COUNT(CASE WHEN window_status = 'NOT_YET_DUE' THEN 1 END) "
            "FROM observation_evidence WHERE source_type = ?", (SOURCE_NOTE,)
        ).fetchone()
        base["restricted_note_observations"] = {"matched_public_receipts": matched, "not_yet_due": pending}
        if matched:
            base["blocking_conditions"].remove("VERIFIED_PUBLIC_RECEIPT_MISSING")
        if evidence_count:
            latest = connection.execute(
                "SELECT source_type, evidence_id, captured_at, task_status, window_status, comparability "
                "FROM observation_evidence ORDER BY imported_at DESC, rowid DESC LIMIT 1"
            ).fetchone()
            base["latest"] = dict(latest)
        return base
    except sqlite3.Error as error:
        raise MetricError("METRIC_DATABASE_ERROR", "观察数据库读取失败") from error
    finally:
        connection.close()


def evidence(root: Any = ROOT, *, db_path: Any = None) -> Dict[str, Any]:
    root_path, connection, path = _read_database(root, db_path)
    if connection is None:
        return {
            "schema_version": SCHEMA_VERSION,
            "exists": False,
            "database_path": _relative_label(path, root_path),
            "count": 0,
            "items": [],
            "production_eligible": False,
            "authorized_export": False,
        }
    try:
        if not _table_exists(connection, "observation_evidence"):
            items: List[Dict[str, Any]] = []
        else:
            rows = connection.execute(
                "SELECT * FROM observation_evidence ORDER BY imported_at ASC, rowid ASC"
            ).fetchall()
            items = []
            for row in rows:
                result = json.loads(row["result_json"])
                result.update({
                    "storage_status": "STORED",
                    "written": True,
                    "idempotent": False,
                    "imported_at": row["imported_at"],
                    "production_eligible": False,
                    "authorized_export": False,
                    "organic_paid_scope": row["organic_paid_scope"],
                    "comparability": row["comparability"],
                    "restriction_reasons": json.loads(row["restriction_reasons_json"]),
                    "payload": json.loads(row["payload_json"]),
                })
                items.append(result)
        return {
            "schema_version": SCHEMA_VERSION,
            "exists": True,
            "database_path": _relative_label(path, root_path),
            "count": len(items),
            "items": items,
            "production_eligible": False,
            "authorized_export": False,
        }
    except (sqlite3.Error, ValueError, TypeError, KeyError) as error:
        raise MetricError("METRIC_DATABASE_ERROR", "观察证据读取失败") from error
    finally:
        connection.close()


def quarantine(root: Any = ROOT, *, db_path: Any = None) -> Dict[str, Any]:
    root_path, connection, path = _read_database(root, db_path)
    if connection is None:
        return {
            "schema_version": SCHEMA_VERSION,
            "exists": False,
            "database_path": _relative_label(path, root_path),
            "count": 0,
            "items": [],
            "production_eligible": False,
            "authorized_export": False,
        }
    try:
        if not _table_exists(connection, "observation_quarantine"):
            items: List[Dict[str, Any]] = []
        else:
            rows = connection.execute(
                "SELECT * FROM observation_quarantine ORDER BY created_at ASC, rowid ASC"
            ).fetchall()
            items = []
            for row in rows:
                result = json.loads(row["result_json"])
                result.update({
                    "quarantine_id": row["quarantine_id"],
                    "status": "QUARANTINED",
                    "reason": row["reason"],
                    "incoming_evidence_sha256": row["incoming_evidence_sha256"],
                    "existing_evidence_id": row["existing_evidence_id"],
                    "existing_evidence_sha256": row["existing_evidence_sha256"],
                    "created_at": row["created_at"],
                    "production_eligible": False,
                    "authorized_export": False,
                    "restriction_reasons": json.loads(row["restriction_reasons_json"]),
                    "payload": json.loads(row["payload_json"]),
                })
                items.append(result)
        return {
            "schema_version": SCHEMA_VERSION,
            "exists": True,
            "database_path": _relative_label(path, root_path),
            "count": len(items),
            "items": items,
            "production_eligible": False,
            "authorized_export": False,
        }
    except (sqlite3.Error, ValueError, TypeError, KeyError) as error:
        raise MetricError("METRIC_DATABASE_ERROR", "隔离证据读取失败") from error
    finally:
        connection.close()


def _load_observation_input(input_ref: str) -> Any:
    if input_ref == "-":
        raw = sys.stdin.buffer.read(OBSERVATION_LIMIT + 1)
    else:
        path = Path(input_ref).expanduser()
        if not path.exists() or not path.is_file():
            raise MetricError("METRIC_INPUT_FILE_NOT_FOUND", "观察输入文件不存在")
        if path.stat().st_size > OBSERVATION_LIMIT:
            raise MetricError("METRIC_OBSERVATION_TOO_LARGE", "观察输入超过大小限制")
        raw = path.read_bytes()
    if len(raw) > OBSERVATION_LIMIT:
        raise MetricError("METRIC_OBSERVATION_TOO_LARGE", "观察输入超过大小限制")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise MetricError("METRIC_OBSERVATION_INVALID", "观察输入不是有效 JSON") from error


def _write_output(value: Dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2))
    else:
        print(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="小红书创作者后台受限观察证据")
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_root_db(command: argparse.ArgumentParser) -> None:
        command.add_argument("--root", default=str(ROOT), help="项目根目录")
        command.add_argument("--db", dest="db_path", default=None, help="项目内的观察数据库路径")
        command.add_argument("--json", action="store_true", help="格式化输出 JSON")

    p = subparsers.add_parser("import-xlsx", help="解析并保存创作者后台原生 XLSX 受限证据")
    add_root_db(p)
    p.add_argument("--file", required=True, help="导出目录内的 XLSX 相对文件名")
    p.add_argument("--expected-sha256", default=None)
    p.add_argument("--account-id", default=None)
    p.add_argument("--now", default=None)
    p.add_argument("--captured-at", default=None)
    p.add_argument("--export-root", default=None)

    p = subparsers.add_parser("import-page", help="保存创作者后台页面周期观察受限证据")
    add_root_db(p)
    p.add_argument("--input", required=True, help="JSON 文件或 - 标准输入")
    p.add_argument("--account-id", default=None)
    p.add_argument("--now", default=None)

    p = subparsers.add_parser("observe-note", help="保存单篇笔记页面观察受限证据")
    add_root_db(p)
    p.add_argument("--input", required=True, help="JSON 文件或 - 标准输入")
    p.add_argument("--account-id", default=None)
    p.add_argument("--now", default=None)
    p.add_argument("--receipts-dir", default=None)

    for name in ("status", "evidence", "quarantine"):
        p = subparsers.add_parser(name, help=f"只读查询 {name}")
        add_root_db(p)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "import-xlsx":
            result = import_xlsx(
                args.root,
                file=args.file,
                expected_sha256=args.expected_sha256,
                account_id=args.account_id,
                now=args.now,
                db_path=args.db_path,
                export_root=args.export_root,
                captured_at=args.captured_at,
            )
        elif args.command == "import-page":
            result = import_page(
                args.root,
                _load_observation_input(args.input),
                account_id=args.account_id,
                now=args.now,
                db_path=args.db_path,
            )
        elif args.command == "observe-note":
            result = observe_note(
                args.root,
                _load_observation_input(args.input),
                account_id=args.account_id,
                now=args.now,
                db_path=args.db_path,
                receipts_dir=args.receipts_dir,
            )
        elif args.command == "status":
            result = status(args.root, db_path=args.db_path)
        elif args.command == "evidence":
            result = evidence(args.root, db_path=args.db_path)
        elif args.command == "quarantine":
            result = quarantine(args.root, db_path=args.db_path)
        else:  # pragma: no cover - argparse prevents this
            raise MetricError("METRIC_COMMAND_INVALID", "未知命令")
    except MetricError as error:
        print(f"{error.code}: {error.message}", file=sys.stderr)
        return 2
    _write_output(result, args.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
