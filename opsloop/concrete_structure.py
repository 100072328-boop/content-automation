"""Validate per-image reviews of concrete objects before a graphic is released.

The program cannot see whether a vehicle is distorted.  It enforces that each
authoring and quality review records an inspection of the actual rendered PNG
and that failures cannot be averaged away by visual or copywriting scores.
"""

CHECKS = ("structure", "proportion", "perspective", "connections")
KINDS = {"vehicle", "human", "animal", "plant", "building", "equipment", "product", "other"}
STATES = {"pass", "fail", "unknown"}
MAX_TEXT = 500
MAX_OBJECTS = 8
PLACEHOLDERS = {"", "无", "没有", "不适用", "未检查", "待检查", "n/a", "na", "none", "-", "/"}


def _text(value, label, minimum=1, limit=MAX_TEXT):
    if (not isinstance(value, str)
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        raise ValueError(f"{label}须写明具体内容（{minimum}–{limit} 字，且不得含控制字符）")
    normalized = " ".join(value.split())
    if not minimum <= len(normalized) <= limit:
        raise ValueError(f"{label}须写明具体内容（{minimum}–{limit} 字，且不得含控制字符）")
    if normalized.casefold() in PLACEHOLDERS:
        raise ValueError(f"{label}不得使用占位内容")
    return normalized


def validate_structure_review(entries, image_hashes, *, label="具象主体结构审查"):
    """Validate shape, page/hash binding and return hard-gate findings.

    ``entries`` is the reviewed list for exactly the ordered hashes in this
    round.  Missing pages, repeated pages, mismatched hashes, omitted concrete
    objects, missing evidence/references and invalid check values raise.  A
    complete review may still contain ``fail`` or ``unknown`` states; those are
    returned as blocking findings so callers cannot average them into a pass.
    """
    if (not isinstance(image_hashes, list) or not 1 <= len(image_hashes) <= 18
            or any(not isinstance(value, str) or len(value) != 64
                   or any(ch not in "0123456789abcdef" for ch in value) for value in image_hashes)
            or len(set(image_hashes)) != len(image_hashes)):
        raise ValueError("结构审查须绑定本轮每张不重复实图的 SHA-256")
    if not isinstance(entries, list) or len(entries) != len(image_hashes):
        raise ValueError(f"{label}须逐张覆盖本轮全部 {len(image_hashes)} 张实图，不得漏页或重复")
    findings = []
    seen_pages = set()
    for position, (entry, expected_hash) in enumerate(zip(entries, image_hashes), 1):
        if not isinstance(entry, dict):
            raise ValueError(f"{label}第 {position} 页须为对象")
        page, digest, presence = entry.get("page"), entry.get("sha256"), entry.get("presence")
        if type(page) is not int or page != position or page in seen_pages:
            raise ValueError(f"{label}须按实图页序逐页填写，第 {position} 页编号无效")
        seen_pages.add(page)
        if digest != expected_hash:
            raise ValueError(f"{label}第 {position} 页必须填写该页实际 PNG 的 SHA-256")
        if presence not in ("present", "none"):
            raise ValueError(f"{label}第 {position} 页 presence 须为 present 或 none")
        _text(entry.get("evidence"), f"{label}第 {position} 页检查证据", 4)
        objects = entry.get("objects")
        if not isinstance(objects, list) or len(objects) > MAX_OBJECTS:
            raise ValueError(f"{label}第 {position} 页 objects 须为不超过 {MAX_OBJECTS} 项的对象列表")
        if presence == "none":
            if objects:
                raise ValueError(f"{label}第 {position} 页标为无具象主体时 objects 必须为空")
            _text(entry.get("no_object_reason"), f"{label}第 {position} 页无具象主体理由", 6)
            continue
        if not objects:
            raise ValueError(f"{label}第 {position} 页有具象主体，须列出每个物体及四项检查")
        names = set()
        for number, obj in enumerate(objects, 1):
            if not isinstance(obj, dict):
                raise ValueError(f"{label}第 {position} 页第 {number} 个物体须为对象")
            name = _text(obj.get("name"), f"{label}第 {position} 页第 {number} 个物体名称", 1, 80)
            if name.casefold() in names:
                raise ValueError(f"{label}第 {position} 页存在重复物体：{name}")
            names.add(name.casefold())
            kind = obj.get("kind")
            if kind not in KINDS:
                raise ValueError(f"{label}第 {position} 页物体 kind 无效")
            checks = obj.get("checks")
            if not isinstance(checks, dict) or set(checks) != set(CHECKS):
                raise ValueError(f"{label}第 {position} 页“{name}”须逐项填写结构、比例、透视、连接检查")
            for key in CHECKS:
                state = checks[key]
                if state not in STATES:
                    raise ValueError(f"{label}第 {position} 页“{name}”的 {key} 须为 pass、fail 或 unknown")
                if state in ("fail", "unknown"):
                    findings.append({"page": position, "sha256": expected_hash, "object": name,
                                     "check": key, "state": state})
            _text(obj.get("evidence"), f"{label}第 {position} 页“{name}”结构证据", 6)
            _text(obj.get("reference"), f"{label}第 {position} 页“{name}”可靠参考或原图核验依据", 4)
    return {"passed": not findings, "blocking": findings,
            "failed": any(row["state"] == "fail" for row in findings),
            "unknown": any(row["state"] == "unknown" for row in findings)}
