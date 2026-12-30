"""Controlled import of authorized Xiaohongshu metric exports for D02.

This module is deliberately a local, auditable skeleton.  It does not call a
platform API, a browser, or a cookie-backed session.  A production field map
is absent until an authorized source and the platform's native field
definitions have been verified and registered for the project.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import stat
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - Python 3.9+ always provides zoneinfo
    ZoneInfo = None  # type: ignore

from .project_control import LIVE_ROOT, PROJECT, ProjectGate
from .publish_archive import validate_receipt


SCHEMA_VERSION = "1.0"
PLATFORM = "xiaohongshu"
AUTHORIZED_EXPORT = "AUTHORIZED_EXPORT"
PRODUCTION = "PRODUCTION"
TEST_FIXTURE = "TEST_FIXTURE"
MODES = {PRODUCTION, TEST_FIXTURE}
OBJECT_TYPES = {"CONTENT", "ACCOUNT"}
CONTENT = "CONTENT"
ACCOUNT = "ACCOUNT"
MAIN_METRICS = {"account_impression", "content_view"}
REQUIRED_BY_OBJECT = {
    CONTENT: ("content_view",),
    ACCOUNT: ("account_impression",),
}
CONTENT_WINDOWS = {"24h": 24, "72h": 72, "7d": 168}
STATISTIC_TYPES = {
    "CUMULATIVE_AS_OF",
    "FIXED_INTERVAL",
    "CALENDAR_PERIOD",
    "CURRENT_VALUE",
}
TRAFFIC_SCOPES = {"ORGANIC", "PAID", "COMBINED", "UNKNOWN", "NOT_SEPARABLE"}
AVAILABILITY = {
    "AVAILABLE",
    "NOT_YET_DUE",
    "PENDING_SOURCE",
    "MISSING",
    "NOT_AUTHORIZED",
    "NOT_SUPPORTED",
    "NOT_APPLICABLE",
    "INVALID",
}
WINDOW_MATCHES = {"EXACT", "APPROXIMATE", "MISMATCH", "UNVERIFIED"}
WAIT_STATUSES = {"PENDING", "DUE", "PROCESSING", "PENDING_RETRY"}
FINAL_STATUSES = {"COMPLETE", "PARTIAL", "UNAVAILABLE", "PENDING_VERIFICATION", "BLOCKED", "SUPERSEDED"}
EXPORT_LIMIT = 2 * 1024 * 1024
RECEIPT_LIMIT = 512 * 1024
DIGEST = re.compile(r"[a-f0-9]{64}")
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:@/-]{0,239}")


class MetricError(ValueError):
    """A machine-readable contract error."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# The fixture dictionary is intentionally named as a fixture.  It must never
# be promoted to a production Xiaohongshu dictionary without platform evidence.
FIXTURE_DICTIONARY: Dict[str, Dict[str, Any]] = {
    "fixture_native_content_view": {
        "native_field_id": "fixture_native_content_view",
        "native_field_name": "fixture_native_content_view",
        "metric_name_native": "fixture_native_content_view",
        "metric_key": "content_view",
        "object_types": ["CONTENT"],
        "unit": "count",
        "value_type": "integer",
        "definition_version": "fixture-xhs-content-view@1",
        "dictionary_version": "fixture-xhs-dictionary@1",
        "aggregation_semantics": "ADDITIVE",
        "approved": True,
    },
    "fixture_native_account_impression": {
        "native_field_id": "fixture_native_account_impression",
        "native_field_name": "fixture_native_account_impression",
        "metric_name_native": "fixture_native_account_impression",
        "metric_key": "account_impression",
        "object_types": ["ACCOUNT"],
        "unit": "count",
        "value_type": "integer",
        "definition_version": "fixture-xhs-account-impression@1",
        "dictionary_version": "fixture-xhs-dictionary@1",
        "aggregation_semantics": "ADDITIVE",
        "approved": True,
    },
    "fixture_native_likes": {
        "native_field_id": "fixture_native_likes",
        "native_field_name": "fixture_native_likes",
        "metric_name_native": "fixture_native_likes",
        "metric_key": "likes",
        "object_types": ["CONTENT"],
        "unit": "count",
        "value_type": "integer",
        "definition_version": "fixture-xhs-likes@1",
        "dictionary_version": "fixture-xhs-dictionary@1",
        "aggregation_semantics": "ADDITIVE",
        "approved": True,
    },
    "fixture_native_homepage_visits": {
        "native_field_id": "fixture_native_homepage_visits",
        "native_field_name": "fixture_native_homepage_visits",
        "metric_name_native": "fixture_native_homepage_visits",
        "metric_key": "homepage_visits",
        "object_types": ["ACCOUNT"],
        "unit": "count",
        "value_type": "integer",
        "definition_version": "fixture-xhs-homepage-visits@1",
        "dictionary_version": "fixture-xhs-dictionary@1",
        "aggregation_semantics": "ADDITIVE",
        "approved": True,
    },
}

# No official Xiaohongshu field is registered here.  A real field must first
# pass G01 capability testing and M0 dictionary approval.
PRODUCTION_DICTIONARY: Dict[str, Dict[str, Any]] = {}

SENSITIVE_KEY_EXACT = {
    "authorization",
    "auth",
    "cookie",
    "cookies",
    "setcookie",
    "token",
    "accesstoken",
    "refreshtoken",
    "idtoken",
    "sessiontoken",
    "password",
    "passwd",
    "secret",
    "clientsecret",
    "secretkey",
    "apikey",
    "privatekey",
    "nickname",
    "nick",
    "phone",
    "phonenumber",
    "mobile",
    "email",
    "fanlist",
    "followerslist",
    "followers",
    "messages",
    "messagebody",
    "privateconversation",
}
SENSITIVE_KEY_FRAGMENTS = (
    "accesstoken",
    "refreshtoken",
    "idtoken",
    "sessiontoken",
    "authorizationheader",
    "clientsecret",
    "privatekey",
    "nickname",
    "phonenumber",
    "followerslist",
    "fanlist",
    "messagebody",
)
SENSITIVE_VALUE_PATTERNS = (
    re.compile(r"\bbearer\s+[A-Za-z0-9._~+/-]{8,}", re.I),
    re.compile(r"(?:^|[;\s])(?:set-cookie|cookie)\s*[:=]", re.I),
    re.compile(r"\b(?:access_token|refresh_token|password|client_secret)\s*=", re.I),
)


def _now(value: Any = None) -> datetime:
    if value is None:
        parsed = datetime.now(timezone.utc)
    elif isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        parsed = _parse_time(value, "now")
    else:
        raise MetricError("METRIC_TIME_INVALID", "处理时间无效")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise MetricError("METRIC_TIME_INVALID", "处理时间必须含时区")
    return parsed


def _parse_time(value: Any, field: str, *, optional: bool = True) -> Optional[datetime]:
    if value is None:
        if optional:
            return None
        raise MetricError("METRIC_TIME_MISSING", f"{field} 缺失")
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError as error:
            raise MetricError("METRIC_TIME_INVALID", f"{field} 不是有效时间") from error
    else:
        raise MetricError("METRIC_TIME_INVALID", f"{field} 不是有效时间")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise MetricError("METRIC_TIME_INVALID", f"{field} 必须含时区")
    return parsed


def _safe_text(value: Any, field: str, *, maximum: int = 240) -> str:
    if not isinstance(value, str):
        raise MetricError("METRIC_RESPONSE_INVALID", f"{field} 缺失或类型无效")
    text = value.strip()
    if not text or len(text) > maximum:
        raise MetricError("METRIC_RESPONSE_INVALID", f"{field} 缺失或长度无效")
    return text


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value: Any) -> str:
    return sha256(_canonical(value).encode("utf-8")).hexdigest()


def _normal_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _check_sensitive(value: Any, path: str = "export") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                raise MetricError("METRIC_RESPONSE_INVALID", "导出字段名必须为字符串")
            normalized = _normal_key(key)
            if normalized in SENSITIVE_KEY_EXACT or any(fragment in normalized for fragment in SENSITIVE_KEY_FRAGMENTS):
                raise MetricError("METRIC_SENSITIVE_FIELD", f"导出包含禁止保存的敏感字段：{path}")
            _check_sensitive(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _check_sensitive(child, f"{path}[{index}]")
    elif isinstance(value, str):
        for pattern in SENSITIVE_VALUE_PATTERNS:
            if pattern.search(value):
                raise MetricError("METRIC_SENSITIVE_FIELD", "导出包含禁止保存的凭据内容")


def _resolve_inside(root: Path, base: Path, relative: Any, *, label: str) -> Path:
    if not isinstance(relative, str) or not relative.strip():
        raise MetricError("METRIC_PATH_INVALID", f"{label} 缺失")
    candidate_relative = Path(relative)
    if candidate_relative.is_absolute() or ".." in candidate_relative.parts:
        raise MetricError("METRIC_PATH_INVALID", f"{label} 必须位于允许目录")
    target = base / candidate_relative
    try:
        resolved = target.resolve(strict=True)
    except (FileNotFoundError, OSError) as error:
        raise MetricError("METRIC_FILE_NOT_FOUND", f"{label} 不存在") from error
    try:
        resolved.relative_to(base)
    except ValueError as error:
        raise MetricError("METRIC_PATH_INVALID", f"{label} 超出允许目录") from error
    if target.is_symlink() or resolved != target or not resolved.is_file():
        raise MetricError("METRIC_PATH_INVALID", f"{label} 必须是目录内常规文件")
    return resolved


def _check_owned_file(root: Path, path: Path, *, label: str) -> None:
    try:
        root_stat = root.stat()
        file_stat = path.stat()
    except OSError as error:
        raise MetricError("METRIC_FILE_NOT_FOUND", f"{label} 无法读取") from error
    if not stat.S_ISREG(file_stat.st_mode):
        raise MetricError("METRIC_PATH_INVALID", f"{label} 不是常规文件")
    if file_stat.st_uid != root_stat.st_uid:
        raise MetricError("METRIC_OWNER_MISMATCH", f"{label} 不属于项目所有者")
    if file_stat.st_mode & 0o077:
        raise MetricError("METRIC_PERMISSION_INVALID", f"{label} 权限必须为 0600")


def _read_export(root: Path, command: Dict[str, Any], export_root: Any) -> Tuple[Dict[str, Any], str, str]:
    base = root / "data" / "metric-import" / "exports" if export_root is None else Path(export_root)
    if not base.is_absolute():
        base = root / base
    try:
        base = base.resolve(strict=True)
    except (FileNotFoundError, OSError) as error:
        raise MetricError("METRIC_EXPORT_ROOT_INVALID", "授权导出目录不存在") from error
    if not base.is_dir():
        raise MetricError("METRIC_EXPORT_ROOT_INVALID", "授权导出目录无效")
    relative = command.get("export_file", command.get("export_ref"))
    path = _resolve_inside(root, base, relative, label="授权导出文件")
    _check_owned_file(root, path, label="授权导出文件")
    try:
        size = path.stat().st_size
    except OSError as error:
        raise MetricError("METRIC_FILE_NOT_FOUND", "授权导出文件无法读取") from error
    if size > EXPORT_LIMIT:
        raise MetricError("METRIC_FILE_TOO_LARGE", "授权导出文件超过大小限制")
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise MetricError("METRIC_FILE_NOT_FOUND", "授权导出文件无法读取") from error
    digest = sha256(raw).hexdigest()
    expected = command.get("expected_sha256")
    if expected is not None:
        if not isinstance(expected, str) or not DIGEST.fullmatch(expected.lower()):
            raise MetricError("METRIC_HASH_INVALID", "预期文件哈希格式无效")
        if digest != expected.lower():
            raise MetricError("METRIC_HASH_MISMATCH", "授权导出文件哈希不匹配")
    try:
        export = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise MetricError("METRIC_EXPORT_INVALID", "授权导出不是有效 JSON") from error
    if not isinstance(export, dict):
        raise MetricError("METRIC_EXPORT_INVALID", "授权导出顶层必须是对象")
    _check_sensitive(export)
    return export, digest, str(path.relative_to(root)) if path.is_relative_to(root) else path.name


def _validate_command(command: Any, now: datetime) -> Dict[str, Any]:
    if not isinstance(command, dict):
        raise MetricError("METRIC_COMMAND_INVALID", "命令必须是对象")
    mode = command.get("mode", PRODUCTION)
    if mode not in MODES:
        raise MetricError("METRIC_MODE_INVALID", "执行模式无效")
    project_id = command.get("project_id")
    if project_id != PROJECT:
        raise MetricError("METRIC_PROJECT_MISMATCH", "项目范围不匹配")
    task_id = _safe_text(command.get("task_id"), "task_id")
    account_id = _safe_text(command.get("account_id"), "account_id")
    platform = _safe_text(command.get("platform"), "platform")
    if platform != PLATFORM:
        raise MetricError("METRIC_PLATFORM_UNSUPPORTED", "当前骨架仅支持小红书")
    execution_generation = command.get("execution_generation")
    if type(execution_generation) is not int or execution_generation < 1:
        raise MetricError("METRIC_GENERATION_INVALID", "execution_generation 必须是正整数")
    import_batch = _safe_text(command.get("import_batch"), "import_batch")
    source_type = command.get("source_type")
    if source_type is not None and source_type != AUTHORIZED_EXPORT:
        raise MetricError("METRIC_SOURCE_NOT_AUTHORIZED", "只接受平台授权导出")
    required = command.get("required_metrics")
    if not isinstance(required, list):
        raise MetricError("METRIC_REQUIRED_CONFIG_INVALID", "required_metrics 必须是数组")
    if not required:
        raise MetricError("METRIC_REQUIRED_SET_EMPTY", "必需指标集合不能为空")
    if any(not isinstance(item, str) or not item.strip() for item in required):
        raise MetricError("METRIC_REQUIRED_CONFIG_INVALID", "必需指标名称无效")
    if len(set(required)) != len(required):
        raise MetricError("METRIC_REQUIRED_CONFIG_INVALID", "必需指标不能重复")
    _authorize(command, now)
    # Optional fields such as window_rules, account_mapping, revision and
    # manual_override are consumed by later stages; keep them while the
    # validated core fields overwrite anything supplied by the caller.
    effective = dict(command)
    effective.update({
        "mode": mode,
        "task_id": task_id,
        "project_id": project_id,
        "account_id": account_id,
        "platform": platform,
        "execution_generation": execution_generation,
        "import_batch": import_batch,
        "required_metrics": list(required),
        "source_type": source_type,
    })
    return effective


def _authorize(command: Dict[str, Any], now: datetime) -> str:
    auth = command.get("authorization")
    if isinstance(auth, dict):
        status = str(auth.get("status", "")).upper()
        if status not in {"AUTHORIZED", "ACTIVE", "GRANTED"}:
            raise MetricError("METRIC_NOT_AUTHORIZED", "小红书指标授权无效或已失效")
        reference = auth.get("capability_ref") or auth.get("authorization_ref") or command.get("authorization_ref")
        if not isinstance(reference, str) or not reference.strip():
            raise MetricError("METRIC_AUTHORIZATION_INVALID", "缺少授权能力引用")
        expires = auth.get("expires_at") or command.get("authorization_expires_at")
        if expires is not None:
            expiry = _parse_time(expires, "authorization.expires_at")
            if expiry is not None and expiry <= now:
                raise MetricError("METRIC_AUTHORIZATION_EXPIRED", "小红书指标授权已过期")
        return reference.strip()
    reference = command.get("authorization_ref")
    if isinstance(reference, str) and reference.strip():
        status = str(command.get("authorization_status", "AUTHORIZED")).upper()
        if status not in {"AUTHORIZED", "ACTIVE", "GRANTED"}:
            raise MetricError("METRIC_NOT_AUTHORIZED", "小红书指标授权无效或已失效")
        expires = command.get("authorization_expires_at") or command.get("expires_at")
        if expires is not None:
            expiry = _parse_time(expires, "authorization_expires_at")
            if expiry is not None and expiry <= now:
                raise MetricError("METRIC_AUTHORIZATION_EXPIRED", "小红书指标授权已过期")
        return reference.strip()
    raise MetricError("METRIC_AUTHORIZATION_MISSING", "未提供小红书指标授权")


def _account_mapping(command: Dict[str, Any], export: Dict[str, Any]) -> Dict[str, Any]:
    mapping = command.get("account_mapping")
    if mapping is None:
        mapping = {
            "project_id": command.get("project_id"),
            "account_id": command.get("account_id"),
            "platform": command.get("platform"),
        }
    if not isinstance(mapping, dict):
        raise MetricError("METRIC_ACCOUNT_MAPPING_INVALID", "账号映射无效")
    expected = {
        "project_id": command.get("project_id"),
        "account_id": command.get("account_id"),
        "platform": command.get("platform"),
    }
    for name, value in expected.items():
        if mapping.get(name) != value:
            raise MetricError("METRIC_IDENTITY_CONFLICT", f"账号映射的 {name} 不一致")
    export_account_id = export.get("account_id")
    if export_account_id != command.get("account_id"):
        raise MetricError("METRIC_IDENTITY_CONFLICT", "导出账号与命令账号不一致")
    if export.get("project_id") != command.get("project_id"):
        raise MetricError("METRIC_PROJECT_MISMATCH", "导出项目与命令项目不一致")
    if export.get("platform") != command.get("platform"):
        raise MetricError("METRIC_PLATFORM_UNSUPPORTED", "导出平台与命令平台不一致")
    if export.get("import_batch") != command.get("import_batch"):
        raise MetricError("METRIC_IMPORT_BATCH_MISMATCH", "导出批次与命令批次不一致")
    exported_mapping = export.get("account_mapping")
    if exported_mapping is not None:
        if not isinstance(exported_mapping, dict):
            raise MetricError("METRIC_ACCOUNT_MAPPING_INVALID", "导出账号映射无效")
        for name in ("project_id", "account_id", "platform"):
            if exported_mapping.get(name) != expected[name]:
                raise MetricError("METRIC_IDENTITY_CONFLICT", "导出账号映射不一致")
        if "platform_account_id" in exported_mapping:
            if mapping.get("platform_account_id") != exported_mapping.get("platform_account_id"):
                raise MetricError("METRIC_IDENTITY_CONFLICT", "平台账号映射不一致")
    if "platform_account_id" in mapping or "platform_account_id" in export:
        left = mapping.get("platform_account_id")
        right = export.get("platform_account_id")
        if not isinstance(left, str) or not left.strip() or left != right:
            raise MetricError("METRIC_IDENTITY_CONFLICT", "缺少或冲突的平台账号映射")
    return dict(mapping)


def _validate_export_identity(command: Dict[str, Any], export: Dict[str, Any]) -> Dict[str, Any]:
    if export.get("schema_version") not in {"1.0", "1.1"}:
        raise MetricError("METRIC_EXPORT_SCHEMA_INVALID", "授权导出 schema_version 无效")
    if export.get("source_type") != AUTHORIZED_EXPORT:
        raise MetricError("METRIC_SOURCE_NOT_AUTHORIZED", "只接受 AUTHORIZED_EXPORT 来源")
    if command["mode"] == PRODUCTION and str(export.get("environment", "")).upper() in {"TEST", "TEST_FIXTURE", "FIXTURE"}:
        raise MetricError("METRIC_FIXTURE_IN_PRODUCTION", "测试夹具不得进入生产命名空间")
    if not isinstance(export.get("source_id"), str) or not export["source_id"].strip():
        raise MetricError("METRIC_SOURCE_INVALID", "缺少授权来源标识")
    _account_mapping(command, export)
    if export.get("project_id") != PROJECT:
        raise MetricError("METRIC_PROJECT_MISMATCH", "导出项目不在当前项目范围")
    return export


def _validate_required_for_object(required: Sequence[str], object_type: str) -> None:
    allowed = set(REQUIRED_BY_OBJECT[object_type])
    if set(required) != allowed:
        raise MetricError(
            "METRIC_REQUIRED_CONFIG_INVALID",
            f"{object_type} 的必需指标必须是 {sorted(allowed)}，不能把主指标混用或累加",
        )


def _dictionary_for(mode: str, dictionary: Any) -> Tuple[Dict[str, Dict[str, Any]], str]:
    if dictionary is None:
        if mode == TEST_FIXTURE:
            return {key: dict(value) for key, value in FIXTURE_DICTIONARY.items()}, "fixture-xhs-dictionary@1"
        return {}, "unregistered-production-dictionary"
    if not isinstance(dictionary, dict):
        raise MetricError("METRIC_DICTIONARY_INVALID", "指标字典必须是对象")
    entries = dictionary.get("metrics", dictionary)
    version = dictionary.get("version") if isinstance(dictionary.get("metrics"), dict) else None
    if not isinstance(entries, dict):
        raise MetricError("METRIC_DICTIONARY_INVALID", "指标字典条目无效")
    normalized: Dict[str, Dict[str, Any]] = {}
    versions = set()
    for native, entry in entries.items():
        if not isinstance(native, str) or not isinstance(entry, dict):
            raise MetricError("METRIC_DICTIONARY_INVALID", "指标字典条目无效")
        required_fields = (
            "metric_key", "metric_name_native", "unit", "value_type",
            "definition_version", "aggregation_semantics", "object_types",
        )
        if any(field not in entry for field in required_fields):
            raise MetricError("METRIC_DICTIONARY_INVALID", "指标字典缺少版本化定义字段")
        object_types = entry.get("object_types")
        if not isinstance(object_types, list) or not object_types or not set(object_types) <= OBJECT_TYPES:
            raise MetricError("METRIC_DICTIONARY_INVALID", "指标字典对象类型无效")
        if entry.get("approved") is not True and mode == PRODUCTION:
            raise MetricError("METRIC_DICTIONARY_NOT_APPROVED", "生产指标映射未经 M0 批准")
        copy = dict(entry)
        copy.setdefault("native_field_id", native)
        copy.setdefault("native_field_name", native)
        copy.setdefault("dictionary_version", version or "custom-dictionary")
        normalized[native] = copy
        versions.add(str(copy.get("dictionary_version")))
    return normalized, version or (sorted(versions)[0] if len(versions) == 1 else "custom-dictionary")


def _is_forbidden_mapping(native_field_id: str, metric_key: str) -> bool:
    normalized = _normal_key(native_field_id)
    if metric_key == "account_impression":
        if normalized in {"homepagevisits", "profilevisits", "profileviews", "homepageviews", "contentview", "noteimpression", "notecoverage"}:
            return True
        return any(token in normalized for token in ("homepage", "profilevisit", "profileview", "contentview", "click", "like", "comment", "share", "save"))
    if metric_key == "content_view":
        return any(token in normalized for token in ("accountimpression", "homepage", "fans", "followers"))
    return False


def _numeric_value(raw: Any, value_type: str) -> Any:
    if value_type == "integer":
        if type(raw) is not int:
            raise MetricError("METRIC_VALUE_INVALID", "指标值必须是非负整数")
        if raw < 0:
            raise MetricError("METRIC_VALUE_INVALID", "指标值不能为负数")
        return raw
    if value_type in {"decimal", "float", "ratio"}:
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise MetricError("METRIC_VALUE_INVALID", "指标值必须是数值")
        if not math.isfinite(float(raw)) or raw < 0:
            raise MetricError("METRIC_VALUE_INVALID", "指标值不能为负数或非有限数")
        if value_type == "ratio" and raw > 1:
            raise MetricError("METRIC_VALUE_INVALID", "比率必须在 0 到 1 之间")
        return raw
    raise MetricError("METRIC_DICTIONARY_INVALID", "不支持的指标值类型")


def _normalized_scope(observation: Dict[str, Any]) -> str:
    scope = observation.get("organic_paid_scope")
    if isinstance(scope, str) and scope.strip().upper() in TRAFFIC_SCOPES:
        return scope.strip().upper()
    return "UNKNOWN"


def _traffic_scope(observation: Dict[str, Any]) -> Tuple[str, Optional[str]]:
    scope = observation.get("organic_paid_scope")
    if scope is None:
        return "UNKNOWN", "TRAFFIC_SCOPE_UNKNOWN"
    if not isinstance(scope, str) or scope.upper() not in TRAFFIC_SCOPES:
        return "UNKNOWN", "TRAFFIC_SCOPE_INVALID"
    scope = scope.upper()
    return scope, None if scope == "ORGANIC" else "TRAFFIC_SCOPE_MISMATCH"


def _window_rule(command: Dict[str, Any], target_window: str) -> Dict[str, Any]:
    rules = command.get("window_rules", command.get("approved_window_rules"))
    rule = None
    if isinstance(rules, dict):
        rule = rules.get(target_window)
    single = command.get("window_rule")
    if rule is None and isinstance(single, dict):
        if single.get("target_window") in (None, target_window):
            rule = single
    if rule is None:
        return {"tolerance_seconds": 0, "rule_version": "strict-zero@1", "approved": True}
    if not isinstance(rule, dict):
        raise MetricError("METRIC_WINDOW_RULE_INVALID", "窗口容差规则无效")
    tolerance = rule.get("tolerance_seconds", 0)
    if type(tolerance) is not int or tolerance < 0:
        raise MetricError("METRIC_WINDOW_RULE_INVALID", "窗口容差必须是非负整数秒")
    approved = rule.get("approved") is True
    version = rule.get("rule_version")
    if tolerance > 0 and (not approved or not isinstance(version, str) or not version.strip()):
        # An unapproved tolerance is not silently accepted: keep zero tolerance.
        return {"tolerance_seconds": 0, "rule_version": "strict-zero@1", "approved": True, "unapproved_tolerance": True}
    if tolerance == 0:
        return {"tolerance_seconds": 0, "rule_version": "strict-zero@1", "approved": True}
    return {
        "tolerance_seconds": tolerance,
        "rule_version": version.strip(),
        "approved": True,
        "unapproved_tolerance": False,
    }


def _evaluate_content_window(
    observation: Dict[str, Any],
    anchor: Optional[datetime],
    target_window: str,
    target_at: Optional[datetime],
    rule: Dict[str, Any],
    now: datetime,
    captured_at: datetime,
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "window_match": "UNVERIFIED",
        "window_deviation_seconds": None,
        "window_rule_version": "strict-zero@1",
        "window_start": None,
        "window_end": None,
        "source_as_of": None,
        "target_at": None,
        "target_start": anchor,
        "target_end": target_at,
        "pending": False,
        "not_due": False,
        "reasons": [],
    }
    if anchor is None or target_at is None:
        result["pending"] = True
        result["reasons"].append("ANCHOR_UNKNOWN")
        return result
    if now < target_at:
        result["not_due"] = True
        result["reasons"].append("TARGET_WINDOW_NOT_DUE")
        return result

    stat_type = observation.get("source_statistic_type")
    if stat_type not in STATISTIC_TYPES:
        result["pending"] = True
        result["reasons"].append("METRIC_WINDOW_UNVERIFIED")
        return result

    try:
        source_as_of = _parse_time(observation.get("source_as_of"), "observation.source_as_of")
        explicit_start = _parse_time(observation.get("window_start"), "observation.window_start")
        explicit_end = _parse_time(observation.get("window_end"), "observation.window_end")
    except MetricError:
        result["pending"] = True
        result["reasons"].append("METRIC_TIME_INVALID")
        return result

    result["source_as_of"] = source_as_of
    result["window_start"] = explicit_start
    result["window_end"] = explicit_end

    if source_as_of is not None and source_as_of > captured_at:
        result["pending"] = True
        result["reasons"].append("SOURCE_CUTOFF_AFTER_CAPTURE")
        return result
    if source_as_of is not None and source_as_of > now:
        result["pending"] = True
        result["reasons"].append("SOURCE_CUTOFF_IN_FUTURE")
        return result

    effective_end: Optional[datetime]
    if stat_type == "CUMULATIVE_AS_OF":
        # A cumulative value cannot prove its cutoff from window_end alone:
        # without a source-declared source_as_of the actual statistical cutoff
        # is unknown and the observation stays UNVERIFIED.
        if source_as_of is None:
            result["pending"] = True
            result["reasons"].append("METRIC_WINDOW_UNVERIFIED")
            return result
        if explicit_end is not None and source_as_of != explicit_end:
            result["pending"] = True
            result["reasons"].append("METRIC_WINDOW_UNVERIFIED")
            return result
        effective_end = source_as_of
        if explicit_start is not None and explicit_start != anchor:
            result["window_match"] = "MISMATCH"
            result["window_deviation_seconds"] = None
            result["window_rule_version"] = "strict-zero@1"
            result["reasons"].append("WINDOW_MISMATCH")
            return result
    elif stat_type in {"FIXED_INTERVAL", "CALENDAR_PERIOD"}:
        if explicit_start is None or explicit_end is None:
            result["pending"] = True
            result["reasons"].append("METRIC_WINDOW_UNVERIFIED")
            return result
        if source_as_of is not None and source_as_of != explicit_end:
            result["pending"] = True
            result["reasons"].append("METRIC_WINDOW_UNVERIFIED")
            return result
        if explicit_start != anchor:
            result["window_match"] = "MISMATCH"
            result["window_rule_version"] = "strict-zero@1"
            result["reasons"].append("WINDOW_MISMATCH")
            return result
        effective_end = explicit_end
    else:  # CURRENT_VALUE
        if source_as_of is not None and explicit_end is not None and source_as_of != explicit_end:
            result["pending"] = True
            result["reasons"].append("METRIC_WINDOW_UNVERIFIED")
            return result
        effective_end = source_as_of or explicit_end
        if effective_end is None:
            result["pending"] = True
            result["reasons"].append("METRIC_WINDOW_UNVERIFIED")
            return result

    if effective_end > now:
        result["pending"] = True
        result["reasons"].append("SOURCE_CUTOFF_IN_FUTURE")
        return result
    result["window_end"] = effective_end
    deviation = int(abs((effective_end - target_at).total_seconds()))
    result["window_deviation_seconds"] = deviation
    if deviation == 0:
        result["window_match"] = "EXACT"
        result["window_rule_version"] = "strict-zero@1"
    elif rule["tolerance_seconds"] > 0 and deviation <= rule["tolerance_seconds"]:
        result["window_match"] = "APPROXIMATE"
        result["window_rule_version"] = rule["rule_version"]
    else:
        result["window_match"] = "MISMATCH"
        result["window_rule_version"] = "strict-zero@1"
        result["reasons"].append("WINDOW_MISMATCH")
    return result


def _evaluate_account_window(
    observation: Dict[str, Any],
    target_window: str,
    rule: Dict[str, Any],
    now: datetime,
    captured_at: datetime,
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "window_match": "UNVERIFIED",
        "window_deviation_seconds": None,
        "window_rule_version": "strict-zero@1",
        "window_start": None,
        "window_end": None,
        "source_as_of": None,
        "target_at": None,
        "target_start": None,
        "target_end": None,
        "pending": False,
        "not_due": False,
        "reasons": [],
    }
    try:
        start = _parse_time(observation.get("window_start"), "observation.window_start")
        end = _parse_time(observation.get("window_end"), "observation.window_end")
        source_as_of = _parse_time(observation.get("source_as_of"), "observation.source_as_of")
    except MetricError:
        result["pending"] = True
        result["reasons"].append("METRIC_TIME_INVALID")
        return result
    if start is None or end is None or end <= start:
        result["pending"] = True
        result["reasons"].append("METRIC_ACCOUNT_PERIOD_MISSING")
        return result
    result["window_start"] = start
    result["window_end"] = end
    result["source_as_of"] = source_as_of
    result["target_start"] = start
    result["target_end"] = end
    result["target_at"] = end
    if source_as_of is not None and source_as_of > captured_at:
        result["pending"] = True
        result["reasons"].append("SOURCE_CUTOFF_AFTER_CAPTURE")
        return result
    if source_as_of is not None and source_as_of > now:
        result["pending"] = True
        result["reasons"].append("SOURCE_CUTOFF_IN_FUTURE")
        return result
    if now < end:
        result["not_due"] = True
        result["reasons"].append("TARGET_WINDOW_NOT_DUE")
        return result
    stat_type = observation.get("source_statistic_type")
    if stat_type not in STATISTIC_TYPES:
        result["pending"] = True
        result["reasons"].append("METRIC_WINDOW_UNVERIFIED")
        return result
    if stat_type == "CURRENT_VALUE":
        effective_end = source_as_of or end
    elif stat_type in {"CALENDAR_PERIOD", "FIXED_INTERVAL"}:
        if source_as_of is not None and source_as_of != end:
            result["window_match"] = "MISMATCH"
            result["window_rule_version"] = "strict-zero@1"
            result["reasons"].append("WINDOW_MISMATCH")
            return result
        effective_end = end
    else:  # CUMULATIVE_AS_OF is allowed only with an explicit account period
        effective_end = source_as_of or end
    if effective_end > now:
        result["pending"] = True
        result["reasons"].append("SOURCE_CUTOFF_IN_FUTURE")
        return result
    deviation = int(abs((effective_end - end).total_seconds()))
    result["window_deviation_seconds"] = deviation
    if deviation == 0:
        result["window_match"] = "EXACT"
        result["window_rule_version"] = "strict-zero@1"
    elif rule["tolerance_seconds"] > 0 and deviation <= rule["tolerance_seconds"]:
        result["window_match"] = "APPROXIMATE"
        result["window_rule_version"] = rule["rule_version"]
    else:
        result["window_match"] = "MISMATCH"
        result["window_rule_version"] = "strict-zero@1"
        result["reasons"].append("WINDOW_MISMATCH")
    return result


def _resolve_receipt(root: Path, receipts_dir: Any, receipt_ref: str) -> Path:
    base = root / "data" / "publish-receipts" if receipts_dir is None else Path(receipts_dir)
    if not base.is_absolute():
        base = root / base
    try:
        base = base.resolve(strict=True)
    except (FileNotFoundError, OSError) as error:
        raise MetricError("METRIC_RECEIPT_INVALID", "发布回执目录不存在") from error
    if not base.is_dir():
        raise MetricError("METRIC_RECEIPT_INVALID", "发布回执目录无效")
    relative = Path(receipt_ref)
    if relative.is_absolute() or ".." in relative.parts:
        raise MetricError("METRIC_RECEIPT_INVALID", "发布回执路径越界")
    candidates = []
    root_candidate = root / relative
    if root_candidate.exists():
        candidates.append(root_candidate)
    candidates.append(base / relative)
    for candidate in candidates:
        try:
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(base)
        except (FileNotFoundError, OSError, ValueError):
            continue
        if candidate.is_symlink() or resolved != candidate or not resolved.is_file():
            continue
        _check_owned_file(root, resolved, label="发布回执文件")
        return resolved
    raise MetricError("METRIC_RECEIPT_INVALID", "发布回执不存在或超出授权目录")


def _read_receipt(root: Path, receipts_dir: Any, command: Dict[str, Any], export: Dict[str, Any], obj: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
    receipt_ref = _safe_text(obj.get("receipt_ref"), "object.receipt_ref")
    path = _resolve_receipt(root, receipts_dir, receipt_ref)
    try:
        size = path.stat().st_size
        if size > RECEIPT_LIMIT:
            raise MetricError("METRIC_RECEIPT_INVALID", "发布回执过大")
        raw = path.read_bytes()
        receipt = json.loads(raw.decode("utf-8"))
    except MetricError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise MetricError("METRIC_RECEIPT_INVALID", "发布回执不是有效 JSON") from error
    if not isinstance(receipt, dict):
        raise MetricError("METRIC_RECEIPT_INVALID", "发布回执格式无效")
    try:
        validate_receipt(receipt)
    except (KeyError, TypeError, ValueError, OSError) as error:
        raise MetricError("METRIC_RECEIPT_INVALID", "发布回执未通过公开回执校验") from error
    if receipt.get("project_id") != command["project_id"]:
        raise MetricError("METRIC_PROJECT_MISMATCH", "发布回执项目不匹配")
    if receipt.get("publication_status") != "VERIFIED_PUBLIC":
        raise MetricError("METRIC_CONTENT_NOT_VERIFIED_PUBLIC", "内容未取得 VERIFIED_PUBLIC 回执")
    if receipt.get("account_id") != command["account_id"]:
        raise MetricError("METRIC_IDENTITY_CONFLICT", "发布回执账号不匹配")
    if receipt.get("platform") != PLATFORM:
        raise MetricError("METRIC_PLATFORM_UNSUPPORTED", "发布回执平台不匹配")
    for field in ("publish_job_id", "platform_content_id"):
        supplied = obj.get(field)
        receipt_value = receipt.get(field)
        if not isinstance(supplied, str) or not supplied.strip() or supplied != receipt_value:
            raise MetricError("METRIC_CONTENT_RECEIPT_MISMATCH", f"{field} 与公开回执不一致")
    if receipt.get("receipt_ref") != receipt_ref:
        raise MetricError("METRIC_CONTENT_RECEIPT_MISMATCH", "receipt_ref 与公开回执不一致")
    if obj.get("content_ref") is not None and obj["content_ref"] != receipt.get("content_ref"):
        raise MetricError("METRIC_CONTENT_RECEIPT_MISMATCH", "content_ref 与公开回执不一致")
    return receipt, path.as_posix()


def _receipt_anchor(receipt: Dict[str, Any], obj: Dict[str, Any], now: datetime) -> Tuple[Optional[datetime], Optional[datetime], Optional[str]]:
    try:
        verified_at = _parse_time(receipt.get("verified_at"), "receipt.verified_at", optional=False)
        published_at = _parse_time(receipt.get("published_at"), "receipt.published_at")
    except MetricError:
        return None, None, "ANCHOR_UNKNOWN"
    assert verified_at is not None
    if verified_at > now:
        return None, verified_at, "RECEIPT_NOT_YET_VERIFIED"
    if published_at is None:
        return None, verified_at, "ANCHOR_UNKNOWN"
    if published_at > verified_at:
        return None, verified_at, "ANCHOR_AFTER_VERIFICATION"
    if published_at > now:
        return None, verified_at, "ANCHOR_FUTURE"
    if obj.get("published_at") is not None:
        try:
            object_published = _parse_time(obj.get("published_at"), "object.published_at")
        except MetricError:
            return None, verified_at, "ANCHOR_CONFLICT"
        if object_published != published_at:
            return None, verified_at, "ANCHOR_CONFLICT"
    return published_at, verified_at, None


def _metric_detail(
    entry: Dict[str, Any],
    *,
    metric_key: str,
    native_field_id: Optional[str],
    value: Any,
    status: str,
    reason: Optional[str],
    observation: Dict[str, Any],
    captured_at: datetime,
    source_as_of: Optional[datetime],
    window_start: Optional[datetime],
    window_end: Optional[datetime],
    required: bool,
) -> Dict[str, Any]:
    return {
        "metric_key": metric_key,
        "native_field_id": native_field_id,
        "native_field_name": entry.get("native_field_name") if entry else None,
        "metric_name_native": entry.get("metric_name_native") if entry else None,
        "metric_value": value if status == "AVAILABLE" else None,
        "unit": entry.get("unit") if entry else None,
        "value_type": entry.get("value_type") if entry else None,
        "definition_version": entry.get("definition_version") if entry else None,
        "source_statistic_type": observation.get("source_statistic_type"),
        "organic_paid_scope": _normalized_scope(observation),
        "platform_timezone": observation.get("platform_timezone"),
        "availability_status": status,
        "availability_reason": None if status == "AVAILABLE" else (reason or "METRIC_UNAVAILABLE"),
        "aggregation_semantics": entry.get("aggregation_semantics") if entry else None,
        "window_start": window_start.isoformat() if window_start else None,
        "window_end": window_end.isoformat() if window_end else None,
        "source_as_of": source_as_of.isoformat() if source_as_of else None,
        "captured_at": captured_at.isoformat(),
        "required": required,
    }


def _parse_metrics(
    raw_metrics: Any,
    object_type: str,
    dictionary: Dict[str, Dict[str, Any]],
    observation: Dict[str, Any],
    captured_at: datetime,
    source_as_of: Optional[datetime],
    window_start: Optional[datetime],
    window_end: Optional[datetime],
    *,
    not_due: bool,
) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]], List[Dict[str, Any]], List[str], List[Dict[str, Any]]]:
    if not isinstance(raw_metrics, list):
        raise MetricError("METRIC_EXPORT_INVALID", "metrics 必须是数组")
    issues: List[Dict[str, Any]] = []
    quality_flags: List[str] = []
    unknown: List[Dict[str, Any]] = []
    recognized: Dict[str, List[Dict[str, Any]]] = {}
    isolated: List[Dict[str, Any]] = []

    def add_issue(code: str, *, severity: str = "WARNING", blocking: bool = False, field: Optional[str] = None) -> None:
        if code not in quality_flags:
            quality_flags.append(code)
        issues.append({
            "code": code,
            "severity": severity,
            "blocks_comparison": blocking,
            "affected_fields": [field] if field else [],
            "message": code,
        })

    for index, raw in enumerate(raw_metrics):
        if not isinstance(raw, dict):
            add_issue("METRIC_RESPONSE_INVALID", severity="ERROR", blocking=True)
            continue
        native = raw.get("native_field_id")
        if not isinstance(native, str) or not native.strip():
            add_issue("METRIC_RESPONSE_INVALID", severity="ERROR", blocking=True)
            continue
        native = native.strip()
        entry = dictionary.get(native)
        if entry is None:
            add_issue("METRIC_MAPPING_UNKNOWN", severity="ERROR", blocking=True, field=native)
            unknown.append({"native_field_id": native, "index": index, "reason": "METRIC_MAPPING_UNKNOWN"})
            continue
        mapped_key = entry.get("metric_key")
        if not isinstance(mapped_key, str) or not mapped_key:
            add_issue("METRIC_MAPPING_UNKNOWN", severity="ERROR", blocking=True, field=native)
            unknown.append({"native_field_id": native, "index": index, "reason": "METRIC_MAPPING_UNKNOWN"})
            continue
        if _is_forbidden_mapping(native, mapped_key):
            add_issue("METRIC_MAPPING_FORBIDDEN", severity="ERROR", blocking=True, field=native)
            unknown.append({"native_field_id": native, "index": index, "reason": "METRIC_MAPPING_FORBIDDEN"})
            continue
        claimed_key = raw.get("metric_key")
        if claimed_key is not None and claimed_key != mapped_key:
            code = "METRIC_MAPPING_FORBIDDEN" if claimed_key in MAIN_METRICS else "METRIC_MAPPING_CONFLICT"
            add_issue(code, severity="ERROR", blocking=True, field=native)
            unknown.append({"native_field_id": native, "index": index, "reason": code})
            continue
        if object_type not in entry.get("object_types", []):
            add_issue("METRIC_OBJECT_MISMATCH", severity="ERROR", blocking=True, field=native)
            unknown.append({"native_field_id": native, "index": index, "reason": "METRIC_OBJECT_MISMATCH"})
            continue
        entry_unit = entry.get("unit")
        entry_type = entry.get("value_type")
        supplied_unit = raw.get("unit", entry_unit)
        supplied_type = raw.get("value_type", entry_type)
        supplied_definition = raw.get("definition_version", entry.get("definition_version"))
        if supplied_unit != entry_unit:
            add_issue("METRIC_UNIT_MISMATCH", severity="ERROR", blocking=True, field=native)
            detail = _metric_detail(entry, metric_key=mapped_key, native_field_id=native, value=None,
                                    status="INVALID", reason="METRIC_UNIT_MISMATCH", observation=observation,
                                    captured_at=captured_at, source_as_of=source_as_of,
                                    window_start=window_start, window_end=window_end, required=mapped_key in MAIN_METRICS)
            recognized.setdefault(mapped_key, []).append(detail)
            continue
        if supplied_type != entry_type:
            add_issue("METRIC_VALUE_TYPE_MISMATCH", severity="ERROR", blocking=True, field=native)
            detail = _metric_detail(entry, metric_key=mapped_key, native_field_id=native, value=None,
                                    status="INVALID", reason="METRIC_VALUE_TYPE_MISMATCH", observation=observation,
                                    captured_at=captured_at, source_as_of=source_as_of,
                                    window_start=window_start, window_end=window_end, required=mapped_key in MAIN_METRICS)
            recognized.setdefault(mapped_key, []).append(detail)
            continue
        if supplied_definition != entry.get("definition_version"):
            add_issue("METRIC_DEFINITION_MISMATCH", severity="ERROR", blocking=True, field=native)
            detail = _metric_detail(entry, metric_key=mapped_key, native_field_id=native, value=None,
                                    status="INVALID", reason="METRIC_DEFINITION_MISMATCH", observation=observation,
                                    captured_at=captured_at, source_as_of=source_as_of,
                                    window_start=window_start, window_end=window_end, required=mapped_key in MAIN_METRICS)
            recognized.setdefault(mapped_key, []).append(detail)
            continue
        if "raw_value" not in raw:
            add_issue("METRIC_RESPONSE_INVALID", severity="ERROR", blocking=True, field=native)
            detail = _metric_detail(entry, metric_key=mapped_key, native_field_id=native, value=None,
                                    status="INVALID", reason="METRIC_RESPONSE_INVALID", observation=observation,
                                    captured_at=captured_at, source_as_of=source_as_of,
                                    window_start=window_start, window_end=window_end, required=mapped_key in MAIN_METRICS)
            recognized.setdefault(mapped_key, []).append(detail)
            continue
        try:
            value = _numeric_value(raw.get("raw_value"), entry_type)
        except MetricError as error:
            add_issue(error.code, severity="ERROR", blocking=True, field=native)
            detail = _metric_detail(entry, metric_key=mapped_key, native_field_id=native, value=None,
                                    status="INVALID", reason=error.code, observation=observation,
                                    captured_at=captured_at, source_as_of=source_as_of,
                                    window_start=window_start, window_end=window_end, required=mapped_key in MAIN_METRICS)
            recognized.setdefault(mapped_key, []).append(detail)
            continue
        if not_due:
            detail = _metric_detail(entry, metric_key=mapped_key, native_field_id=native, value=value,
                                    status="NOT_YET_DUE", reason="TARGET_WINDOW_NOT_DUE", observation=observation,
                                    captured_at=captured_at, source_as_of=source_as_of,
                                    window_start=window_start, window_end=window_end, required=mapped_key in MAIN_METRICS)
        else:
            detail = _metric_detail(entry, metric_key=mapped_key, native_field_id=native, value=value,
                                    status="AVAILABLE", reason=None, observation=observation,
                                    captured_at=captured_at, source_as_of=source_as_of,
                                    window_start=window_start, window_end=window_end, required=mapped_key in MAIN_METRICS)
        recognized.setdefault(mapped_key, []).append(detail)

    metrics: List[Dict[str, Any]] = []
    for key, details in recognized.items():
        # A duplicate required metric is not silently summed. Equal values are
        # retained once with a quality flag; differing values invalidate both.
        if len(details) > 1:
            values = {detail["metric_value"] for detail in details if detail["availability_status"] == "AVAILABLE"}
            all_available = all(detail["availability_status"] == "AVAILABLE" for detail in details)
            add_issue("METRIC_DUPLICATE", severity="WARNING", blocking=True, field=key)
            if not all_available or len(values) > 1:
                for detail in details:
                    detail["availability_status"] = "INVALID"
                    detail["availability_reason"] = "METRIC_DUPLICATE_CONFLICT"
                    detail["metric_value"] = None
            else:
                details = [details[0]]
        metrics.extend(details)
    return metrics, recognized, issues, quality_flags, unknown


def _build_quality_report(
    *,
    report_ref: str,
    project_id: str,
    account_id: str,
    object_type: str,
    object_id: str,
    target_window: str,
    quality_flags: Sequence[str],
    issues: Sequence[Dict[str, Any]],
    evidence_refs: Sequence[str],
    blocking: bool,
    generated_at: datetime,
) -> Dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "report_id": report_ref,
        "project_id": project_id,
        "account_id": account_id,
        "object_type": object_type,
        "object_id": object_id,
        "target_window": target_window,
        "quality_flags": list(dict.fromkeys(quality_flags)),
        "issues": list(issues),
        "blocking_comparison": bool(blocking),
        "evidence_refs": list(dict.fromkeys(evidence_refs)),
        "generated_at": generated_at.isoformat(),
    }


def _issue(code: str, *, severity: str = "WARNING", blocking: bool = False, field: Optional[str] = None) -> Dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "blocks_comparison": blocking,
        "affected_fields": [field] if field else [],
        "message": code,
    }


def _base_result(
    command: Dict[str, Any],
    *,
    object_type: Optional[str] = None,
    object_id: Optional[str] = None,
    target_window: Optional[str] = None,
    required: Sequence[str] = (),
    mode: Optional[str] = None,
) -> Dict[str, Any]:
    mode = mode or command.get("mode", PRODUCTION)
    synthetic = mode == TEST_FIXTURE
    result: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "task_id": command.get("task_id"),
        "project_id": command.get("project_id"),
        "account_id": command.get("account_id"),
        "platform": command.get("platform", PLATFORM),
        "object_type": object_type,
        "object_id": object_id,
        "target_window": target_window,
        "execution_generation": command.get("execution_generation"),
        "mode": mode,
        "synthetic": synthetic,
        "production_eligible": False,
        "task_status": "BLOCKED",
        "window_status": "BLOCKED",
        "window_match": "UNVERIFIED",
        "required_count": len(required),
        "available_required_count": 0,
        "metrics": [],
        "quality_flags": [],
        "quality_report": None,
        "missing_required_metrics": list(required),
        "completeness_reason": [],
        "comparability": "NOT_COMPARABLE",
        "comparability_reasons": [],
        "comparison_group_ref": None,
        "snapshot_refs": [],
        "window_summary_ref": None,
        "quality_report_ref": None,
        "event_candidates": [],
        "external_call_count": 0,
        "review_triggered": False,
        "next_action": "FIX_INPUT",
        "error_codes": [],
        "idempotency_key": None,
        "business_key": None,
        "export_sha256": None,
        "idempotent_replay": False,
        "revision_version": None,
        "quarantine_ref": None,
        "window_result": None,
    }
    return result


def _add_error(result: Dict[str, Any], code: str) -> None:
    if code not in result["error_codes"]:
        result["error_codes"].append(code)
    if code not in result["quality_flags"]:
        result["quality_flags"].append(code)


def _blocked(command: Any, code: str, message: str, *, required: Sequence[str] = (), mode: Optional[str] = None,
             object_type: Optional[str] = None, object_id: Optional[str] = None,
             target_window: Optional[str] = None) -> Dict[str, Any]:
    if not isinstance(command, dict):
        command = {}
    result = _base_result(command, object_type=object_type, object_id=object_id,
                          target_window=target_window, required=required, mode=mode)
    result["task_status"] = "BLOCKED"
    result["window_status"] = "BLOCKED"
    result["window_match"] = "UNVERIFIED"
    result["error_codes"] = [code]
    result["quality_flags"] = [code]
    result["next_action"] = "FIX_AUTHORIZATION" if "AUTH" in code or "SOURCE" in code else "FIX_INPUT"
    result["quality_report"] = _build_quality_report(
        report_ref="",
        project_id=str(command.get("project_id", "")),
        account_id=str(command.get("account_id", "")),
        object_type=object_type or "",
        object_id=object_id or "",
        target_window=target_window or "",
        quality_flags=[code],
        issues=[_issue(code, severity="ERROR", blocking=True)],
        evidence_refs=[],
        blocking=True,
        generated_at=datetime.now(timezone.utc),
    )
    if "AUTH" in code or code == "METRIC_NOT_AUTHORIZED":
        result["event_candidates"] = [{
            "event_type": "MetricAuthorizationLost",
            "delivery_status": "CANDIDATE",
            "delivered": False,
            "reason": code,
        }]
    result["window_result"] = _window_result(result)
    return result


def _window_result(result: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "target_window": result.get("target_window"),
        "window_match": result.get("window_match"),
        "window_status": result.get("window_status"),
        "required_count": result.get("required_count", 0),
        "available_required_count": result.get("available_required_count", 0),
        "comparability": result.get("comparability", "NOT_COMPARABLE"),
        "comparability_reasons": list(result.get("comparability_reasons", [])),
    }


def _comparison_key(
    project_id: str,
    account_id: str,
    platform: str,
    content_form: str,
    native_field_id: Optional[str],
    definition_version: Optional[str],
    target_window: str,
    organic_paid_scope: str,
    window_rule_version: str,
) -> Tuple[str, Dict[str, str]]:
    fields = {
        "project_id": project_id,
        "account_id": account_id,
        "platform": platform,
        "content_form": content_form,
        "native_field_id": native_field_id or "UNKNOWN",
        "definition_version": definition_version or "UNKNOWN",
        "target_window": target_window,
        "organic_paid_scope": organic_paid_scope,
        "window_rule_version": window_rule_version,
    }
    return _digest(fields), fields


def _ref(prefix: str, seed: str, synthetic: bool) -> str:
    value = f"{prefix}-{seed[:20]}@1"
    return f"synthetic:{value}" if synthetic else value


def _open_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    connection = sqlite3.connect(str(db_path), timeout=15.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS metric_imports (
            namespace TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            business_key TEXT NOT NULL,
            execution_generation INTEGER NOT NULL,
            export_sha256 TEXT NOT NULL,
            task_id TEXT NOT NULL,
            outcome TEXT NOT NULL,
            result_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (namespace, idempotency_key)
        );
        CREATE INDEX IF NOT EXISTS idx_metric_imports_business
            ON metric_imports(namespace, business_key);
        CREATE TABLE IF NOT EXISTS metric_snapshots (
            namespace TEXT NOT NULL,
            snapshot_ref TEXT NOT NULL,
            business_key TEXT NOT NULL,
            version INTEGER NOT NULL,
            execution_generation INTEGER NOT NULL,
            object_type TEXT NOT NULL,
            object_id TEXT NOT NULL,
            target_window TEXT NOT NULL,
            window_match TEXT NOT NULL,
            window_status TEXT NOT NULL,
            version_status TEXT NOT NULL,
            is_current INTEGER NOT NULL,
            export_sha256 TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (namespace, snapshot_ref),
            UNIQUE (namespace, business_key, version)
        );
        CREATE INDEX IF NOT EXISTS idx_metric_snapshots_current
            ON metric_snapshots(namespace, business_key, is_current);
        CREATE TABLE IF NOT EXISTS metric_window_summaries (
            namespace TEXT NOT NULL,
            summary_ref TEXT NOT NULL,
            business_key TEXT NOT NULL,
            execution_generation INTEGER NOT NULL,
            status TEXT NOT NULL,
            version_status TEXT NOT NULL,
            is_current INTEGER NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (namespace, summary_ref)
        );
        CREATE INDEX IF NOT EXISTS idx_metric_summaries_business
            ON metric_window_summaries(namespace, business_key, is_current);
        CREATE TABLE IF NOT EXISTS metric_quality_reports (
            namespace TEXT NOT NULL,
            report_ref TEXT NOT NULL,
            business_key TEXT NOT NULL,
            execution_generation INTEGER NOT NULL,
            report_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (namespace, report_ref)
        );
        CREATE TABLE IF NOT EXISTS metric_quarantine (
            namespace TEXT NOT NULL,
            quarantine_ref TEXT NOT NULL,
            business_key TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            export_sha256 TEXT NOT NULL,
            reason TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            resolved INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            PRIMARY KEY (namespace, quarantine_ref)
        );
        CREATE TABLE IF NOT EXISTS metric_event_candidates (
            namespace TEXT NOT NULL,
            event_ref TEXT NOT NULL,
            business_key TEXT NOT NULL,
            event_type TEXT NOT NULL,
            delivery_status TEXT NOT NULL,
            delivered INTEGER NOT NULL DEFAULT 0,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (namespace, event_ref)
        );
        """
    )
    try:
        db_path.chmod(0o600)
    except OSError:
        pass
    return connection


def _store_result(
    connection: sqlite3.Connection,
    *,
    namespace: str,
    result: Dict[str, Any],
    command: Dict[str, Any],
    business_key: str,
    idempotency_key: str,
    export_sha256: str,
    snapshot: Optional[Dict[str, Any]],
    snapshot_ref: Optional[str],
    supersedes_ref: Optional[str],
    replace_current: bool,
    window_summary: Optional[Dict[str, Any]],
    window_summary_ref: Optional[str],
    quality_report: Optional[Dict[str, Any]],
    quality_report_ref: Optional[str],
    quarantine_payload: Optional[Dict[str, Any]],
    quarantine_ref: Optional[str],
    events: Sequence[Dict[str, Any]],
    now: datetime,
) -> None:
    created = now.isoformat()
    if snapshot is not None and snapshot_ref:
        if replace_current:
            connection.execute(
                "UPDATE metric_snapshots SET is_current=0, version_status='SUPERSEDED' "
                "WHERE namespace=? AND business_key=? AND is_current=1",
                (namespace, business_key),
            )
            connection.execute(
                "UPDATE metric_window_summaries SET is_current=0, version_status='SUPERSEDED' "
                "WHERE namespace=? AND business_key=? AND is_current=1",
                (namespace, business_key),
            )
        connection.execute(
            "INSERT INTO metric_snapshots(namespace, snapshot_ref, business_key, version, "
            "execution_generation, object_type, object_id, target_window, window_match, "
            "window_status, version_status, is_current, export_sha256, payload_json, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                namespace, snapshot_ref, business_key, snapshot["version"],
                command["execution_generation"], snapshot["object_type"], snapshot["object_id"],
                snapshot["target_window"], snapshot["window_match"], snapshot["window_status"],
                snapshot["version_status"], 1 if snapshot["version_status"] == "CURRENT" else 0,
                export_sha256, _canonical(snapshot), created,
            ),
        )
    if window_summary is not None and window_summary_ref:
        connection.execute(
            "INSERT OR IGNORE INTO metric_window_summaries(namespace, summary_ref, business_key, "
            "execution_generation, status, version_status, is_current, payload_json, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                namespace, window_summary_ref, business_key, command["execution_generation"],
                window_summary["window_status"],
                "CURRENT" if window_summary.get("is_current") else "PENDING_VERIFICATION",
                1 if window_summary.get("is_current") else 0,
                _canonical(window_summary), created,
            ),
        )
    if quality_report is not None and quality_report_ref:
        connection.execute(
            "INSERT OR IGNORE INTO metric_quality_reports(namespace, report_ref, business_key, "
            "execution_generation, report_json, created_at) VALUES (?,?,?,?,?,?)",
            (namespace, quality_report_ref, business_key, command["execution_generation"],
             _canonical(quality_report), created),
        )
    if quarantine_payload is not None and quarantine_ref:
        connection.execute(
            "INSERT OR IGNORE INTO metric_quarantine(namespace, quarantine_ref, business_key, "
            "idempotency_key, export_sha256, reason, payload_json, resolved, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                namespace, quarantine_ref, business_key, idempotency_key, export_sha256,
                result.get("error_codes", ["PENDING_VERIFICATION"])[0],
                _canonical(quarantine_payload), 0, created,
            ),
        )
    for event in events:
        event_ref = event.get("event_ref")
        if not event_ref:
            continue
        connection.execute(
            "INSERT OR IGNORE INTO metric_event_candidates(namespace, event_ref, business_key, "
            "event_type, delivery_status, delivered, payload_json, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (namespace, event_ref, business_key, event["event_type"],
             event.get("delivery_status", "CANDIDATE"), 0, _canonical(event), created),
        )
    connection.execute(
        "INSERT INTO metric_imports(namespace, idempotency_key, business_key, execution_generation, "
        "export_sha256, task_id, outcome, result_json, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            namespace, idempotency_key, business_key, command["execution_generation"],
            export_sha256, command["task_id"], result["task_status"], _canonical(result), created,
        ),
    )


def _business_key(project_id: str, account_id: str, platform: str, object_type: str,
                  object_id: str, target_window: str, import_batch: str) -> str:
    return _digest({
        "project_id": project_id,
        "account_id": account_id,
        "platform": platform,
        "object_type": object_type,
        "object_id": object_id,
        "target_window": target_window,
        "import_batch": import_batch,
    })


def _idempotency_key(export_sha256: str, mapping: Dict[str, Any], import_batch: str) -> str:
    return _digest({
        "export_sha256": export_sha256,
        "account_mapping": mapping,
        "import_batch": import_batch,
    })


def _default_db_path(root: Path, mode: str) -> Path:
    if mode == TEST_FIXTURE:
        return root / "data" / "metric-import" / "test-fixtures" / "metrics.db"
    return root / "data" / "metric-import" / "metrics.db"


def _resolve_db_path(root: Path, mode: str, db_path: Any) -> Optional[Path]:
    if db_path is None:
        path = _default_db_path(root, mode)
    else:
        path = Path(db_path)
        if not path.is_absolute():
            path = root / path
    try:
        resolved_parent = path.parent.resolve(strict=False)
    except OSError:
        return None
    try:
        resolved_parent.relative_to(root)
    except ValueError:
        return None
    return resolved_parent / path.name


def _namespace(mode: str) -> str:
    return "production" if mode == PRODUCTION else "TEST_FIXTURE"


def _validate_revision(command: Dict[str, Any], current_snapshot: Optional[sqlite3.Row], now: datetime) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if command.get("manual_override") is True or command.get("manual_change") is True:
        return None, "METRIC_MANUAL_CHANGE_REJECTED"
    revision = command.get("revision", command.get("authoritative_revision"))
    if revision is None:
        return None, None
    if not isinstance(revision, dict):
        return None, "METRIC_REVISION_PROOF_INVALID"
    if revision.get("authoritative") is not True:
        return None, "METRIC_REVISION_PROOF_INVALID"
    evidence = revision.get("evidence_ref")
    reason = revision.get("reason")
    supersedes = revision.get("supersedes_ref")
    if not isinstance(evidence, str) or not evidence.strip():
        return None, "METRIC_REVISION_PROOF_INVALID"
    if not isinstance(reason, str) or not reason.strip():
        return None, "METRIC_REVISION_PROOF_INVALID"
    if not isinstance(supersedes, str) or not supersedes.strip():
        return None, "METRIC_REVISION_PROOF_INVALID"
    try:
        effective = _parse_time(revision.get("effective_at"), "revision.effective_at", optional=False)
    except MetricError:
        return None, "METRIC_REVISION_PROOF_INVALID"
    if effective is None or effective > now:
        return None, "METRIC_REVISION_PROOF_INVALID"
    if current_snapshot is None or supersedes != current_snapshot["snapshot_ref"]:
        return None, "METRIC_REVISION_PROOF_INVALID"
    return {
        "authoritative": True,
        "evidence_ref": evidence.strip(),
        "reason": reason.strip(),
        "effective_at": effective.isoformat(),
        "supersedes_ref": supersedes,
    }, None


def _make_events(
    *,
    synthetic: bool,
    business_key: str,
    result: Dict[str, Any],
    snapshot_ref: Optional[str],
    source_as_of: Optional[str],
    window_rule_version: str,
    revision: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    status = result["window_status"]
    if status == "COMPLETE":
        event_types = ["MetricSnapshotRecorded", "MetricWindowCompleted"]
    elif status in {"PARTIAL", "UNAVAILABLE"}:
        event_types = ["MetricWindowIncomplete"]
    elif status == "PENDING_VERIFICATION":
        event_types = ["MetricWindowIncomplete"]
    else:
        event_types = []
    events: List[Dict[str, Any]] = []
    for event_type in event_types:
        seed = _digest({"business_key": business_key, "event_type": event_type, "status": status,
                        "snapshot_ref": snapshot_ref, "source_as_of": source_as_of,
                        "revision": revision})
        event_ref = _ref("metric-event", seed, synthetic)
        events.append({
            "event_ref": event_ref,
            "event_type": event_type,
            "delivery_status": "CANDIDATE",
            "delivered": False,
            "business_key": business_key,
            "snapshot_ref": snapshot_ref,
            "reason": ",".join(result.get("completeness_reason", [])) or None,
            "synthetic": synthetic,
        })
    return events


def _message_for_code(code: str) -> str:
    return {
        "METRIC_PROJECT_MISMATCH": "项目范围不匹配",
        "METRIC_NOT_AUTHORIZED": "指标权限未授权",
        "METRIC_AUTHORIZATION_EXPIRED": "指标授权已过期",
        "METRIC_AUTHORIZATION_MISSING": "未提供指标授权",
        "METRIC_SOURCE_NOT_AUTHORIZED": "来源不是授权导出",
        "METRIC_REQUIRED_SET_EMPTY": "必需指标集合为空",
        "METRIC_RECEIPT_INVALID": "公开回执无效",
        "METRIC_CONTENT_NOT_VERIFIED_PUBLIC": "内容缺少 VERIFIED_PUBLIC 回执",
        "METRIC_REVISION_CONFLICT": "同业务键存在不同导出且无权威修订证明",
        "METRIC_TASK_SUPERSEDED": "执行世代已过期",
    }.get(code, "指标处理未通过校验")


def _process_export(
    *,
    command: Dict[str, Any],
    export: Dict[str, Any],
    export_sha256: str,
    dictionary: Dict[str, Dict[str, Any]],
    dictionary_version: str,
    receipt: Optional[Dict[str, Any]],
    anchor_at: Optional[datetime],
    anchor_error: Optional[str],
    captured_at: datetime,
    now: datetime,
) -> Dict[str, Any]:
    required = command["required_metrics"]
    obj = export["object"]
    observation = export["observation"]
    object_type = obj["object_type"]
    object_id = obj["object_id"]
    target_window = observation["target_window"]
    synthetic = command["mode"] == TEST_FIXTURE
    rule = _window_rule(command, target_window)
    traffic_scope, traffic_reason = _traffic_scope(observation)

    if object_type == CONTENT:
        if anchor_at is not None and target_window in CONTENT_WINDOWS:
            target_at: Optional[datetime] = anchor_at + timedelta(hours=CONTENT_WINDOWS[target_window])
        else:
            target_at = None
        window = _evaluate_content_window(observation, anchor_at, target_window, target_at, rule, now, captured_at)
    else:
        window = _evaluate_account_window(observation, target_window, rule, now, captured_at)

    metrics, recognized, issues, quality_flags, unknown = _parse_metrics(
        export["metrics"], object_type, dictionary, observation, captured_at,
        window["source_as_of"], window["window_start"], window["window_end"],
        not_due=window["not_due"],
    )
    if rule.get("unapproved_tolerance"):
        quality_flags.append("WINDOW_TOLERANCE_UNAPPROVED")
        issues.append(_issue("WINDOW_TOLERANCE_UNAPPROVED", severity="WARNING", blocking=True))

    for reason in window.get("reasons", []):
        if reason not in quality_flags:
            quality_flags.append(reason)
            issues.append(_issue(reason, severity="WARNING", blocking=reason in {"ANCHOR_UNKNOWN", "METRIC_WINDOW_UNVERIFIED"}))
    if traffic_reason and traffic_reason not in quality_flags:
        quality_flags.append(traffic_reason)
        issues.append(_issue(traffic_reason, severity="WARNING", blocking=True))

    # Ensure every required metric appears, with null rather than a fabricated
    # zero when the source omitted it.
    result_metrics: List[Dict[str, Any]] = []
    metric_by_key: Dict[str, Dict[str, Any]] = {}
    for metric in metrics:
        key = metric["metric_key"]
        if key not in metric_by_key:
            metric_by_key[key] = metric
            result_metrics.append(metric)
    for required_key in required:
        if required_key in metric_by_key:
            metric_by_key[required_key]["required"] = True
            continue
        if window["not_due"]:
            status, reason = "NOT_YET_DUE", "TARGET_WINDOW_NOT_DUE"
        elif unknown:
            status, reason = "MISSING", "METRIC_MAPPING_UNKNOWN"
        else:
            status, reason = "MISSING", "METRIC_MISSING"
        detail = _metric_detail(
            {}, metric_key=required_key, native_field_id=None, value=None,
            status=status, reason=reason, observation=observation,
            captured_at=captured_at, source_as_of=window["source_as_of"],
            window_start=window["window_start"], window_end=window["window_end"],
            required=True,
        )
        metric_by_key[required_key] = detail
        result_metrics.append(detail)

    if window["not_due"]:
        for metric in result_metrics:
            if metric["metric_key"] in required and metric["availability_status"] == "AVAILABLE":
                metric["availability_status"] = "NOT_YET_DUE"
                metric["availability_reason"] = "TARGET_WINDOW_NOT_DUE"
                metric["metric_value"] = None
    if unknown:
        quality_flags.append("METRIC_MAPPING_UNKNOWN")
        if not any(item["code"] == "METRIC_MAPPING_UNKNOWN" for item in issues):
            issues.append(_issue("METRIC_MAPPING_UNKNOWN", severity="ERROR", blocking=True))
    available_required = [m for m in result_metrics if m["required"] and m["availability_status"] == "AVAILABLE"]
    missing_required = [m["metric_key"] for m in result_metrics if m["required"] and m["availability_status"] != "AVAILABLE"]

    pending_verification = False
    if anchor_error:
        pending_verification = True
        if anchor_error not in quality_flags:
            quality_flags.append(anchor_error)
            issues.append(_issue(anchor_error, severity="ERROR", blocking=True))
    if any(m["availability_status"] == "INVALID" and m["availability_reason"] in {"METRIC_MAPPING_CONFLICT", "METRIC_MAPPING_FORBIDDEN", "METRIC_DUPLICATE_CONFLICT"} for m in result_metrics):
        pending_verification = True
    if payload_has_mapping_conflict(unknown):
        pending_verification = True
    if window["pending"]:
        pending_verification = True

    task_status = "COMPLETED"
    window_status = "UNAVAILABLE"
    comparability = "NOT_COMPARABLE"
    comparability_reasons: List[str] = []
    completeness_reason: List[str] = []

    if window["not_due"]:
        window_status = "PENDING"
        task_status = "COMPLETED"
        comparability_reasons.append("WINDOW_NOT_MATURE")
        completeness_reason.append("TARGET_WINDOW_NOT_DUE")
        if "TARGET_WINDOW_NOT_DUE" not in quality_flags:
            quality_flags.append("TARGET_WINDOW_NOT_DUE")
    elif pending_verification:
        window_status = "PENDING_VERIFICATION"
        task_status = "PENDING_VERIFICATION"
        if anchor_error:
            comparability_reasons.append("IDENTITY_OR_TIME_UNRESOLVED")
            completeness_reason.append(anchor_error)
        elif window["pending"]:
            comparability_reasons.append("WINDOW_UNVERIFIED")
            completeness_reason.append("METRIC_WINDOW_UNVERIFIED")
        if unknown:
            comparability_reasons.append("DEFINITION_MISMATCH")
            completeness_reason.append("METRIC_MAPPING_UNKNOWN")
        if "METRIC_WINDOW_UNVERIFIED" in quality_flags and "WINDOW_UNVERIFIED" not in comparability_reasons:
            comparability_reasons.append("WINDOW_UNVERIFIED")
        if not comparability_reasons:
            comparability_reasons.append("DEFINITION_MISMATCH")
    elif window["window_match"] == "MISMATCH":
        window_status = "PARTIAL" if available_required else "UNAVAILABLE"
        task_status = "COMPLETED"
        comparability_reasons.append("WINDOW_MISMATCH")
        completeness_reason.append("WINDOW_MISMATCH")
    else:
        if len(available_required) == len(required):
            window_status = "COMPLETE"
            task_status = "COMPLETED"
        elif available_required:
            window_status = "PARTIAL"
            task_status = "COMPLETED"
            comparability_reasons.append("REQUIRED_METRIC_MISSING")
        else:
            window_status = "UNAVAILABLE"
            task_status = "COMPLETED"
            comparability_reasons.append("REQUIRED_METRIC_MISSING")
        if len(available_required) == len(required) and all(
            m["availability_status"] == "AVAILABLE" for m in result_metrics if m["required"]
        ):
            if traffic_scope != "ORGANIC":
                comparability_reasons.append("TRAFFIC_SCOPE_MISMATCH")
            else:
                comparability = "COMPARABLE"
        elif any(m["availability_status"] == "MISSING" for m in result_metrics if m["required"]):
            completeness_reason.extend([m["availability_reason"] for m in result_metrics if m["required"] and m["availability_reason"]])
        elif any(m["availability_status"] == "INVALID" for m in result_metrics if m["required"]):
            completeness_reason.extend([m["availability_reason"] for m in result_metrics if m["required"] and m["availability_reason"]])

    if window["window_match"] in {"MISMATCH", "UNVERIFIED"} and window_status == "COMPLETE":
        window_status = "PARTIAL"
    if window_status == "UNAVAILABLE" and not completeness_reason:
        completeness_reason.append("REQUIRED_METRIC_MISSING")

    required_metric = next((m for m in result_metrics if m["required"]), None)
    native_field_id = required_metric.get("native_field_id") if required_metric else None
    definition_version = required_metric.get("definition_version") if required_metric else None
    content_form = observation.get("content_form") or obj.get("content_form")
    if not isinstance(content_form, str) or not content_form.strip():
        content_form = "image_note" if object_type == CONTENT else "account"
    content_form = content_form.strip()
    comparison_digest, comparison_fields = _comparison_key(
        command["project_id"], command["account_id"], command["platform"], content_form,
        native_field_id, definition_version, target_window, traffic_scope, window["window_rule_version"],
    )
    comparison_group_ref = None
    if comparability == "COMPARABLE":
        comparison_group_ref = f"synthetic:comparison-group-{comparison_digest[:20]}@1" if synthetic else f"comparison-group-{comparison_digest[:20]}@1"

    base = _base_result(command, object_type=object_type, object_id=object_id,
                        target_window=target_window, required=required)
    base.update({
        "task_status": task_status,
        "window_status": window_status,
        "window_match": window["window_match"],
        "available_required_count": len(available_required),
        "metrics": result_metrics,
        "quality_flags": list(dict.fromkeys(quality_flags)),
        "missing_required_metrics": missing_required,
        "completeness_reason": list(dict.fromkeys(completeness_reason)),
        "comparability": comparability,
        "comparability_reasons": list(dict.fromkeys(comparability_reasons)),
        "comparison_group_ref": comparison_group_ref,
        "next_action": (
            "HANDOFF_TO_TOTAL_CONTROL" if task_status == "COMPLETED" and window_status == "COMPLETE"
            else "RETRY_OR_VERIFY_SOURCE" if window_status in {"UNAVAILABLE", "PARTIAL", "PENDING"}
            else "VERIFY_ANCHOR_AND_WINDOW" if task_status == "PENDING_VERIFICATION"
            else "FIX_INPUT"
        ),
    })
    base["window_result"] = _window_result(base)
    base["_window"] = window
    base["_issues"] = issues
    base["_unknown"] = unknown
    base["_dictionary_version"] = dictionary_version
    base["_traffic_scope"] = traffic_scope
    base["_traffic_reason"] = traffic_reason
    base["_comparison_fields"] = comparison_fields
    base["_comparison_digest"] = comparison_digest
    base["_content_form"] = content_form
    base["_recognized"] = recognized
    return base


def payload_has_mapping_conflict(unknown: Sequence[Dict[str, Any]]) -> bool:
    return any(item.get("reason") in {"METRIC_MAPPING_CONFLICT", "METRIC_MAPPING_FORBIDDEN", "METRIC_OBJECT_MISMATCH"} for item in unknown)


def handoff_b04(business_key, version, result, snapshot):
    try:
        from . import topic_learning
        topic_learning.record_import(business_key, version, result, snapshot)
    except (ImportError, OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        return "pending_retry"
    return "recorded"


def import_authorized_metric_export(
    root: Path,
    command: Dict[str, Any],
    *,
    export_root: Optional[Path] = None,
    receipts_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
    now: Optional[datetime] = None,
    dictionary: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Import one authorized Xiaohongshu metric export.

    The function never performs an external network call.  It returns a
    structured D02 result even for invalid or blocked input.  A SQLite
    transaction is opened only after the command, project gate, export file,
    and identity preflight have passed.
    """

    root = Path(root).resolve()
    current = _now(now)
    command_value: Dict[str, Any] = command if isinstance(command, dict) else {}
    required_value = command_value.get("required_metrics") if isinstance(command_value.get("required_metrics"), list) else []
    mode_value = command_value.get("mode", PRODUCTION) if isinstance(command_value.get("mode", PRODUCTION), str) else PRODUCTION

    # Preflight checks happen before any database creation or write.
    try:
        normalized = _validate_command(command, current)
    except MetricError as error:
        result = _blocked(command, error.code, error.message, required=required_value, mode=mode_value)
        return result
    mode = normalized["mode"]
    required = normalized["required_metrics"]
    gate = ProjectGate(root)
    with gate.work() as running:
        if not running:
            result = _blocked(command, "METRIC_PROJECT_PAUSED", "项目已暂停或重置，禁止指标导入", required=required,
                              mode=mode, target_window=(command.get("target_window") if isinstance(command.get("target_window"), str) else None))
            result["next_action"] = "WAIT_FOR_PROJECT_RESUME"
            return result
    try:
        export, export_sha256, export_ref = _read_export(root, normalized, export_root)
        _validate_export_identity(normalized, export)
        obj = export.get("object")
        observation = export.get("observation")
        if not isinstance(obj, dict) or not isinstance(observation, dict):
            raise MetricError("METRIC_EXPORT_INVALID", "导出缺少 object 或 observation")
        object_type = str(obj.get("object_type", "")).upper()
        if object_type not in OBJECT_TYPES:
            raise MetricError("METRIC_OBJECT_INVALID", "不支持的对象类型")
        object_id = _safe_text(obj.get("object_id", obj.get("content_id", normalized["account_id"] if object_type == ACCOUNT else None)), "object.object_id")
        if obj.get("platform") not in (None, PLATFORM) or obj.get("platform") not in (None, normalized["platform"]):
            raise MetricError("METRIC_PLATFORM_UNSUPPORTED", "对象平台不匹配")
        if obj.get("account_id") not in (None, normalized["account_id"]):
            raise MetricError("METRIC_IDENTITY_CONFLICT", "对象账号不匹配")
        target_window = _safe_text(observation.get("target_window"), "observation.target_window", maximum=80)
        if object_type == CONTENT and target_window not in CONTENT_WINDOWS:
            raise MetricError("METRIC_TARGET_WINDOW_INVALID", "内容目标窗必须是 24h、72h 或 7d")
        _validate_required_for_object(required, object_type)
        raw_metrics = export.get("metrics")
        if not isinstance(raw_metrics, list):
            raise MetricError("METRIC_EXPORT_INVALID", "metrics 必须是数组")
        try:
            platform_timezone = _safe_text(observation.get("platform_timezone"), "observation.platform_timezone", maximum=64)
        except MetricError:
            platform_timezone = "UTC"
        if ZoneInfo is not None:
            try:
                ZoneInfo(platform_timezone)
            except Exception as error:
                result = _blocked(command, "METRIC_TIMEZONE_INVALID", "平台时区无效", required=required, mode=mode,
                                  object_type=object_type, object_id=object_id, target_window=target_window)
                return result
        try:
            captured_at = _parse_time(observation.get("captured_at"), "observation.captured_at") or current
        except MetricError as error:
            result = _blocked(command, error.code, error.message, required=required, mode=mode,
                              object_type=object_type, object_id=object_id, target_window=target_window)
            return result
        if captured_at > current:
            result = _blocked(command, "METRIC_CAPTURE_IN_FUTURE", "采集时间晚于当前处理时间", required=required,
                              mode=mode, object_type=object_type, object_id=object_id, target_window=target_window)
            return result

        receipt: Optional[Dict[str, Any]] = None
        anchor_at: Optional[datetime] = None
        anchor_error: Optional[str] = None
        if object_type == CONTENT:
            receipt, receipt_path = _read_receipt(root, receipts_dir, normalized, export, obj)
            anchor_at, _verified_at, anchor_error = _receipt_anchor(receipt, obj, current)
        else:
            if "published_at" in obj or "platform_content_id" in obj or "publish_job_id" in obj:
                # Account metrics never borrow content identity or a content
                # receipt; a stray content marker is a conflict, not a fallback.
                raise MetricError("METRIC_IDENTITY_CONFLICT", "账号对象不能绑定内容回执或内容标识")
            try:
                _parse_time(observation.get("window_start"), "observation.window_start", optional=False)
                _parse_time(observation.get("window_end"), "observation.window_end", optional=False)
            except MetricError as error:
                result = _blocked(command, error.code, error.message, required=required, mode=mode,
                                  object_type=object_type, object_id=object_id, target_window=target_window)
                return result
        dictionary_entries, dictionary_version = _dictionary_for(mode, dictionary)
        processed = _process_export(
            command=normalized, export=export, export_sha256=export_sha256,
            dictionary=dictionary_entries, dictionary_version=dictionary_version,
            receipt=receipt, anchor_at=anchor_at, anchor_error=anchor_error,
            captured_at=captured_at, now=current,
        )
    except MetricError as error:
        return _blocked(command, error.code, error.message, required=required, mode=mode)
    except (KeyError, TypeError, ValueError, OSError) as error:
        return _blocked(command, "METRIC_EXPORT_INVALID", "授权导出字段或结构无效", required=required, mode=mode)

    business_key = _business_key(
        normalized["project_id"], normalized["account_id"], normalized["platform"],
        processed["object_type"], processed["object_id"], processed["target_window"], normalized["import_batch"],
    )
    mapping = _account_mapping(normalized, export)
    idempotency_key = _idempotency_key(export_sha256, mapping, normalized["import_batch"])
    namespace = _namespace(mode)
    synthetic = mode == TEST_FIXTURE
    resolved_db = _resolve_db_path(root, mode, db_path)
    if resolved_db is None:
        result = _blocked(command, "METRIC_PROJECT_MISMATCH", "指标数据库必须位于项目范围", required=required, mode=mode,
                          object_type=processed["object_type"], object_id=processed["object_id"],
                          target_window=processed["target_window"])
        return result

    connection: Optional[sqlite3.Connection] = None
    try:
        connection = _open_db(resolved_db)
        connection.execute("BEGIN IMMEDIATE")
        max_row = connection.execute(
            "SELECT MAX(execution_generation) AS maximum, MAX(created_at) AS latest_at "
            "FROM metric_imports WHERE namespace=? AND business_key=?",
            (namespace, business_key),
        ).fetchone()
        max_generation = max_row["maximum"] if max_row and max_row["maximum"] is not None else 0
        if max_generation > normalized["execution_generation"]:
            connection.rollback()
            result = _base_result(normalized, object_type=processed["object_type"], object_id=processed["object_id"],
                                  target_window=processed["target_window"], required=required, mode=mode)
            result.update({
                "task_status": "SUPERSEDED",
                "window_status": "SUPERSEDED",
                "window_match": processed["window_match"],
                "available_required_count": processed["available_required_count"],
                "metrics": processed["metrics"],
                "missing_required_metrics": processed["missing_required_metrics"],
                "completeness_reason": processed["completeness_reason"],
                "comparability": "NOT_COMPARABLE",
                "comparability_reasons": ["REVISION_UNRESOLVED"],
                "error_codes": ["METRIC_TASK_SUPERSEDED"],
                "quality_flags": ["METRIC_TASK_SUPERSEDED"],
                "next_action": "USE_AUTHORITATIVE_GENERATION",
                "idempotency_key": idempotency_key,
                "business_key": business_key,
                "export_sha256": export_sha256,
                "window_result": None,
            })
            result["window_result"] = _window_result(result)
            return result

        existing_import = connection.execute(
            "SELECT * FROM metric_imports WHERE namespace=? AND idempotency_key=?",
            (namespace, idempotency_key),
        ).fetchone()
        if existing_import is not None:
            stored = json.loads(existing_import["result_json"])
            stored["idempotent_replay"] = True
            connection.rollback()
            if root == LIVE_ROOT and mode == PRODUCTION and processed["object_type"] == CONTENT:
                row = connection.execute(
                    "SELECT payload_json FROM metric_snapshots WHERE namespace=? AND business_key=? AND is_current=1",
                    (namespace, business_key),
                ).fetchone()
                payload = json.loads(row[0]) if row else None
                version = stored.get("revision_version")
                if version and (payload is None or version == payload["version"]):
                    stored["b04_feedback"] = handoff_b04(business_key, version, stored, payload)
            return stored

        current_snapshot = connection.execute(
            "SELECT * FROM metric_snapshots WHERE namespace=? AND business_key=? AND is_current=1 "
            "ORDER BY version DESC LIMIT 1",
            (namespace, business_key),
        ).fetchone()
        existing_business = connection.execute(
            "SELECT export_sha256, execution_generation FROM metric_imports "
            "WHERE namespace=? AND business_key=? ORDER BY created_at DESC LIMIT 1",
            (namespace, business_key),
        ).fetchone()
        revision_proof, revision_error = _validate_revision(normalized, current_snapshot, current)
        conflict_hash = None
        if existing_business is not None and existing_business["export_sha256"] != export_sha256:
            conflict_hash = existing_business["export_sha256"]
        elif current_snapshot is not None and current_snapshot["export_sha256"] != export_sha256:
            conflict_hash = current_snapshot["export_sha256"]
        if conflict_hash is not None and revision_proof is None:
            # Keep the new evidence quarantined; never replace the current
            # authoritative snapshot without a verified revision chain.
            quarantine_ref = _ref("metric-quarantine",
                                  _digest({"business": business_key, "hash": export_sha256}), synthetic)
            report_ref = _ref("metric-quality",
                              _digest({"business": business_key, "hash": export_sha256, "report": "revision"}), synthetic)
            flags = ["METRIC_REVISION_CONFLICT", "REVISION_UNRESOLVED"]
            if revision_error:
                flags.append(revision_error)
            report = _build_quality_report(
                report_ref=report_ref,
                project_id=normalized["project_id"], account_id=normalized["account_id"],
                object_type=processed["object_type"], object_id=processed["object_id"],
                target_window=processed["target_window"], quality_flags=flags,
                issues=[_issue(flag, severity="ERROR", blocking=True) for flag in flags],
                evidence_refs=[export_ref], blocking=True, generated_at=current,
            )
            quarantine_payload = {
                "business_key": business_key,
                "export_sha256": export_sha256,
                "object": {key: processed.get(key) for key in ("object_type", "object_id", "target_window")},
                "metrics": processed["metrics"],
                "reason": "METRIC_REVISION_CONFLICT",
                "revision_error": revision_error,
            }
            result = _base_result(normalized, object_type=processed["object_type"], object_id=processed["object_id"],
                                  target_window=processed["target_window"], required=required, mode=mode)
            result.update({
                "task_status": "PENDING_VERIFICATION",
                "window_status": "PENDING_VERIFICATION",
                "window_match": processed["window_match"],
                "available_required_count": processed["available_required_count"],
                "metrics": processed["metrics"],
                "quality_flags": list(dict.fromkeys(flags)),
                "quality_report": report,
                "quality_report_ref": report_ref,
                "missing_required_metrics": processed["missing_required_metrics"],
                "completeness_reason": ["REVISION_UNRESOLVED"],
                "comparability": "NOT_COMPARABLE",
                "comparability_reasons": ["REVISION_UNRESOLVED"],
                "snapshot_refs": [],
                "window_summary_ref": None,
                "event_candidates": [],
                "idempotency_key": idempotency_key,
                "business_key": business_key,
                "export_sha256": export_sha256,
                "revision_version": current_snapshot["version"] if current_snapshot is not None else None,
                "quarantine_ref": quarantine_ref,
                "error_codes": ["METRIC_REVISION_CONFLICT"] + ([revision_error] if revision_error else []),
                "next_action": "PROVIDE_AUTHORITATIVE_REVISION_EVIDENCE",
            })
            result["window_result"] = _window_result(result)
            _store_result(
                connection, namespace=namespace, result=result, command=normalized,
                business_key=business_key, idempotency_key=idempotency_key,
                export_sha256=export_sha256, snapshot=None, snapshot_ref=None,
                supersedes_ref=None, replace_current=False,
                window_summary=None, window_summary_ref=None,
                quality_report=report, quality_report_ref=report_ref,
                quarantine_payload=quarantine_payload, quarantine_ref=quarantine_ref,
                events=[], now=current,
            )
            connection.commit()
            return result

        version = (current_snapshot["version"] + 1) if current_snapshot is not None and revision_proof else 1
        if revision_proof is not None and current_snapshot is None:
            conflict_ref = _ref("metric-quarantine",
                                _digest({"business": business_key, "hash": export_sha256, "revision": "no-base"}), synthetic)
            result = _base_result(normalized, object_type=processed["object_type"], object_id=processed["object_id"],
                                  target_window=processed["target_window"], required=required, mode=mode)
            result.update({
                "task_status": "PENDING_VERIFICATION",
                "window_status": "PENDING_VERIFICATION",
                "window_match": processed["window_match"],
                "available_required_count": processed["available_required_count"],
                "metrics": processed["metrics"],
                "missing_required_metrics": processed["missing_required_metrics"],
                "completeness_reason": ["REVISION_UNRESOLVED"],
                "comparability": "NOT_COMPARABLE",
                "comparability_reasons": ["REVISION_UNRESOLVED"],
                "error_codes": ["METRIC_REVISION_CONFLICT", "METRIC_REVISION_BASE_MISSING"],
                "quality_flags": ["METRIC_REVISION_CONFLICT", "REVISION_UNRESOLVED"],
                "quarantine_ref": conflict_ref,
                "idempotency_key": idempotency_key,
                "business_key": business_key,
                "export_sha256": export_sha256,
                "next_action": "VERIFY_REVISION_BASE",
            })
            result["window_result"] = _window_result(result)
            _store_result(
                connection, namespace=namespace, result=result, command=normalized,
                business_key=business_key, idempotency_key=idempotency_key,
                export_sha256=export_sha256, snapshot=None, snapshot_ref=None,
                supersedes_ref=None, replace_current=False, window_summary=None, window_summary_ref=None,
                quality_report=None, quality_report_ref=None,
                quarantine_payload={"reason": "METRIC_REVISION_BASE_MISSING", "export_sha256": export_sha256},
                quarantine_ref=conflict_ref, events=[], now=current,
            )
            connection.commit()
            return result

        seed = _digest({"business_key": business_key, "version": version, "hash": export_sha256})
        snapshot_ref = _ref("content-metric", seed, synthetic) if processed["object_type"] == CONTENT else _ref("account-metric", seed, synthetic)
        summary_ref = _ref("metric-window", seed, synthetic)
        quality_ref = _ref("metric-quality", _digest({"seed": seed, "type": "quality"}), synthetic)

        issues = list(processed["_issues"])
        flags = list(processed["quality_flags"])
        # Make completeness flags explicit for downstream readers.
        if processed["window_status"] in {"PARTIAL", "UNAVAILABLE"} and "REQUIRED_METRIC_MISSING" not in flags:
            flags.append("REQUIRED_METRIC_MISSING")
            issues.append(_issue("REQUIRED_METRIC_MISSING", severity="WARNING", blocking=True))
        if processed["comparability"] != "COMPARABLE" and not issues:
            issues.append(_issue("NOT_COMPARABLE", severity="WARNING", blocking=True))
        quality_report = _build_quality_report(
            report_ref=quality_ref,
            project_id=normalized["project_id"], account_id=normalized["account_id"],
            object_type=processed["object_type"], object_id=processed["object_id"],
            target_window=processed["target_window"], quality_flags=flags, issues=issues,
            evidence_refs=[export_ref] + ([receipt["receipt_ref"]] if receipt and receipt.get("receipt_ref") else []),
            blocking=processed["comparability"] != "COMPARABLE", generated_at=current,
        )

        has_available = processed["available_required_count"] > 0
        should_store_snapshot = has_available and processed["window_status"] in {"COMPLETE", "PARTIAL"} and processed["window_match"] in {"EXACT", "APPROXIMATE", "MISMATCH"}
        snapshot_payload: Optional[Dict[str, Any]] = None
        if should_store_snapshot:
            snapshot_payload = {
                "schema_version": SCHEMA_VERSION,
                "snapshot_ref": snapshot_ref,
                "version": version,
                "version_status": "CURRENT",
                "project_id": normalized["project_id"],
                "account_id": normalized["account_id"],
                "platform": normalized["platform"],
                "object_type": processed["object_type"],
                "object_id": processed["object_id"],
                "publish_job_id": obj.get("publish_job_id") if receipt else None,
                "platform_content_id": obj.get("platform_content_id") if receipt else None,
                "receipt_ref": obj.get("receipt_ref") if receipt else None,
                "content_ref": obj.get("content_ref") if receipt else None,
                "anchor_at": anchor_at.isoformat() if anchor_at else None,
                "anchor_source": "PLATFORM_PUBLIC_RECEIPT" if receipt else "PLATFORM_NATIVE_PERIOD",
                "target_window": processed["target_window"],
                "target_at": processed["_window"]["target_at"].isoformat() if processed["_window"]["target_at"] else None,
                "window_start": processed["_window"]["window_start"].isoformat() if processed["_window"]["window_start"] else None,
                "window_end": processed["_window"]["window_end"].isoformat() if processed["_window"]["window_end"] else None,
                "source_as_of": processed["_window"]["source_as_of"].isoformat() if processed["_window"]["source_as_of"] else None,
                "captured_at": captured_at.isoformat(),
                "ingested_at": current.isoformat(),
                "window_match": processed["window_match"],
                "window_status": processed["window_status"],
                "window_deviation_seconds": processed["_window"]["window_deviation_seconds"],
                "window_rule_version": processed["_window"]["window_rule_version"],
                "organic_paid_scope": processed["_traffic_scope"],
                "platform_timezone": observation.get("platform_timezone"),
                "source_type": AUTHORIZED_EXPORT,
                "source_id": export.get("source_id"),
                "export_sha256": export_sha256,
                "import_batch": normalized["import_batch"],
                "metrics": processed["metrics"],
                "task_id": normalized["task_id"],
                "execution_generation": normalized["execution_generation"],
                "supersedes_ref": revision_proof["supersedes_ref"] if revision_proof else None,
                "revision": revision_proof,
                "created_at": current.isoformat(),
                "mode": mode,
                "synthetic": synthetic,
            }
        summary_payload = {
            "schema_version": SCHEMA_VERSION,
            "summary_ref": summary_ref,
            "project_id": normalized["project_id"],
            "account_id": normalized["account_id"],
            "platform": normalized["platform"],
            "object_type": processed["object_type"],
            "object_id": processed["object_id"],
            "target_window": processed["target_window"],
            "window_match": processed["window_match"],
            "window_status": processed["window_status"],
            "required_count": len(required),
            "available_required_count": processed["available_required_count"],
            "missing_required_metrics": processed["missing_required_metrics"],
            "completeness_reason": processed["completeness_reason"],
            "comparability": processed["comparability"],
            "comparability_reasons": processed["comparability_reasons"],
            "comparison_group_ref": processed["comparison_group_ref"],
            "snapshot_refs": [snapshot_ref] if snapshot_payload else [],
            "quality_report_ref": quality_ref,
            "window_rule_version": processed["_window"]["window_rule_version"],
            "window_deviation_seconds": processed["_window"]["window_deviation_seconds"],
            "dictionary_version": processed["_dictionary_version"],
            "input_fingerprint": _digest({"export_sha256": export_sha256, "business_key": business_key, "version": version}),
            "is_current": True,
            "created_at": current.isoformat(),
            "mode": mode,
            "synthetic": synthetic,
        }

        events = _make_events(
            synthetic=synthetic, business_key=business_key, result=processed,
            snapshot_ref=snapshot_ref if snapshot_payload else None,
            source_as_of=processed["_window"]["source_as_of"].isoformat() if processed["_window"]["source_as_of"] else None,
            window_rule_version=processed["_window"]["window_rule_version"], revision=revision_proof,
        )
        # Pending verification and unavailable results do not create a
        # standard snapshot; they retain an isolated evidence/quarantine row.
        quarantine_payload = None
        quarantine_ref = None
        if snapshot_payload is None:
            quarantine_ref = _ref(
                "metric-quarantine",
                _digest({"business": business_key, "hash": export_sha256, "status": processed["window_status"]}),
                synthetic,
            )
            quarantine_payload = {
                "business_key": business_key,
                "export_sha256": export_sha256,
                "window_status": processed["window_status"],
                "window_match": processed["window_match"],
                "anchor_at": anchor_at.isoformat() if anchor_at else None,
                "anchor_error": anchor_error,
                "observation_metadata": {
                    key: observation.get(key) for key in (
                        "target_window", "source_statistic_type", "source_as_of", "window_start",
                        "window_end", "captured_at", "organic_paid_scope", "platform_timezone",
                    )
                },
                "metrics": processed["metrics"],
                "reason": processed["completeness_reason"] or processed["comparability_reasons"] or [processed["window_status"]],
            }

        result = _base_result(normalized, object_type=processed["object_type"], object_id=processed["object_id"],
                              target_window=processed["target_window"], required=required, mode=mode)
        result.update({
            "task_status": processed["task_status"],
            "window_status": processed["window_status"],
            "window_match": processed["window_match"],
            "available_required_count": processed["available_required_count"],
            "metrics": processed["metrics"],
            "quality_flags": list(dict.fromkeys(flags)),
            "quality_report": quality_report,
            "missing_required_metrics": processed["missing_required_metrics"],
            "completeness_reason": processed["completeness_reason"],
            "comparability": processed["comparability"],
            "comparability_reasons": processed["comparability_reasons"],
            "comparison_group_ref": processed["comparison_group_ref"],
            "snapshot_refs": [snapshot_ref] if snapshot_payload else [],
            "window_summary_ref": summary_ref,
            "quality_report_ref": quality_ref,
            "event_candidates": events,
            "next_action": processed["next_action"],
            "idempotency_key": idempotency_key,
            "business_key": business_key,
            "export_sha256": export_sha256,
            "revision_version": version,
            "quarantine_ref": quarantine_ref,
            "error_codes": [],
            "production_eligible": mode == PRODUCTION and processed["window_status"] == "COMPLETE" and processed["comparability"] == "COMPARABLE",
        })
        if revision_proof:
            result["revision"] = revision_proof
        if processed["window_status"] == "PENDING_VERIFICATION" and not result["error_codes"]:
            result["error_codes"] = ["METRIC_PENDING_VERIFICATION"]
        result["window_result"] = _window_result(result)

        _store_result(
            connection, namespace=namespace, result=result, command=normalized,
            business_key=business_key, idempotency_key=idempotency_key,
            export_sha256=export_sha256, snapshot=snapshot_payload, snapshot_ref=snapshot_ref if snapshot_payload else None,
            supersedes_ref=revision_proof["supersedes_ref"] if revision_proof else None,
            replace_current=bool(revision_proof and current_snapshot is not None),
            window_summary=summary_payload, window_summary_ref=summary_ref,
            quality_report=quality_report, quality_report_ref=quality_ref,
            quarantine_payload=quarantine_payload, quarantine_ref=quarantine_ref,
            events=events, now=current,
        )
        connection.commit()
        if root == LIVE_ROOT and mode == PRODUCTION and processed["object_type"] == CONTENT:
            result["b04_feedback"] = handoff_b04(business_key, version, result, snapshot_payload)
        return result
    except sqlite3.Error:
        if connection is not None:
            connection.rollback()
        return _blocked(command, "METRIC_STORAGE_ERROR", "指标状态写入失败，未提交事务", required=required,
                        mode=mode, object_type=processed.get("object_type"), object_id=processed.get("object_id"),
                        target_window=processed.get("target_window"))
    finally:
        if connection is not None:
            connection.close()
