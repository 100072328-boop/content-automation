"""The evidence-backed AI focus required for new production topics."""

CORE = {"model", "hardware", "compute", "infrastructure"}
TRACKS = CORE | {"application"}
FIELDS = ("subject", "increment", "reader_value")


def validate(focus):
    if not isinstance(focus, dict) or not isinstance(focus.get("track"), str) or focus["track"] not in TRACKS:
        raise ValueError("须确认 AI 主线类别，缺乏独立技术增量的线索留内部观察")
    result = {"track": focus["track"]}
    fields = FIELDS + (("transfer_basis",) if focus["track"] == "application" else ())
    for field in fields:
        value = focus.get(field)
        if not isinstance(value, str) or not 2 <= len(value.strip()) <= 400:
            raise ValueError("须填写具体 AI 对象、证据支持的增量及读者价值；应用题另须提供可迁移依据")
        result[field] = value.strip()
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
