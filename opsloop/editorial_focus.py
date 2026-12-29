"""The evidence-backed AI focus required for new production topics."""

CORE = {"model", "hardware", "compute", "infrastructure"}
TRACKS = CORE | {"application"}
FIELDS = ("subject", "increment", "reader_value")


def validate(focus):
    if not isinstance(focus, dict) or not isinstance(focus.get("track"), str) or focus["track"] not in TRACKS:
        raise ValueError("须确认 AI 主线类别，缺乏独立技术增量的线索留内部观察")
    result = {"track": focus["track"]}
    for field in FIELDS:
        value = focus.get(field)
        if not isinstance(value, str) or not 2 <= len(value.strip()) <= 400:
            raise ValueError("须填写具体 AI 对象、证据支持的增量及读者价值")
        result[field] = value.strip()
    if focus["track"] == "application" and focus.get("transfer_basis") not in (None, ""):
        transfer_basis = focus["transfer_basis"]
        if not isinstance(transfer_basis, str) or not 2 <= len(transfer_basis.strip()) <= 400:
            raise ValueError("应用题的跨场景依据须为 2–400 字的有效说明")
        result["transfer_basis"] = transfer_basis.strip()
    return result


def bind(focus, claim_ref, evidence):
    result = validate(focus)
    if not any(fact["claim_ref"] == claim_ref and fact["status"] == "verified" for fact in evidence):
        raise ValueError("AI 主线须绑定本版已核实的事实证据")
    if focus.get("plan_required") is True:
        result["plan_required"] = True
    return dict(result, claim_ref=claim_ref)


def rank(card):
    return int((card.get("editorial_focus") or {}).get("track") == "application")
