"""Scope and enforce the B03 publication precheck."""
import hashlib
import json
from os import fstat, getuid
import stat
from pathlib import Path

POLICY_VERSION = "CN-2026-12-10.1"
SCENE = {"jurisdiction": "CN", "use": "public_b2b_editorial", "platform": None, "account": None}
RULES = {
    "CN_CONTENT": "内容禁止及限制。区分拟表达的内容、引用语境、披露范围与明确适用的禁止规则。",
    "CN_PRIVACY": "个人信息、肖像及隐私。检查识别性、公开范围、授权或其他适用依据及脱敏可行性。",
    "CN_CONFIDENTIALITY": "国家秘密、商业秘密及保密义务。核对材料性质、公开依据与允许披露范围。",
    "CN_RIGHTS": "著作权和使用授权。分别核查文字、译文、图像、截图、视频及适用的引用条件。",
    "CN_NEWS": "互联网新闻信息服务。核对业务类型、服务主体、账号及适用的许可条件。",
    "CN_COMMERCIAL": "广告与行业限制。识别商业推广，核对行业资质、关键数字、承诺及必要审查。",
    "CN_PLATFORM": "平台和账号约束。核对场景相关的规则版本、主体资质、渠道和可见范围。",
    "CN_AI_LABEL": "AI 生成合成标识。记录可能适用的披露和标识义务，由成品审核核对实际载体。",
}

PASSED = "precheck_passed"
REVIEW = "review_required"
PROHIBITED = "prohibited"


def review_digest(project, cluster, signals, scene):
    assessment_input = {
        "project_id": project,
        "policy_version": POLICY_VERSION,
        "scene": scene,
        "angle": cluster["angle"],
        "facts": cluster["facts"],
        "inputs": [{key: signal.get(key) for key in (
            "event_id", "id", "version", "content_hash", "license_status", "source_config_version"
        )} for signal in sorted(signals, key=lambda item: item["id"])],
    }
    serialized = json.dumps(assessment_input, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode()).hexdigest()


def load_reviews(path):
    """Read operator-controlled adjudications. Model responses never supply this input."""
    if path is None:
        return {}
    try:
        with Path(path).open() as file:
            info = fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != getuid() or info.st_mode & 0o022:
                raise ValueError("预审复核文件须由当前运行用户控制，且仅该用户可写")
            reviews = json.load(file)
    except FileNotFoundError:
        return {}
    if not isinstance(reviews, dict):
        raise ValueError("预审复核文件须按 review_key 索引")
    return reviews


def adjudicated_findings(review):
    if not isinstance(review, dict):
        return {}
    record_id = review.get("record_id")
    if not isinstance(record_id, str) or not record_id.strip():
        return {}
    checks = review.get("checks")
    if not isinstance(checks, dict):
        return {}
    return {
        rule: {"outcome": check["outcome"], "basis_ref": check["basis_ref"], "evidence_ref": check["evidence_ref"]}
        for rule, check in checks.items()
        if rule in RULES and isinstance(check, dict)
        and check.get("outcome") in ("clear", "not_applicable", "restricted", "prohibited")
        and all(isinstance(check.get(key), str) and check[key].strip() for key in ("basis_ref", "evidence_ref"))
    }


def precheck(project, cluster, signals, reviews, *, scene=SCENE):
    key = review_digest(project, cluster, signals, scene)
    review = reviews.get(key)
    checks = adjudicated_findings(review)
    findings = cluster["screening_findings"]
    missing = sorted(set(RULES) - checks.keys())
    required = {rule for rule, check in checks.items() if check["outcome"] == "restricted"}
    prohibited = sorted(rule for rule, check in checks.items() if check["outcome"] == "prohibited")
    reasons = []
    if prohibited:
        status = PROHIBITED
        reasons = ["CN_PUBLICATION_CONFIRMED_PROHIBITION"]
    elif missing or required:
        status = REVIEW
        if missing:
            reasons.append("CN_PUBLICATION_REVIEW_INCOMPLETE")
        if required:
            reasons.append("CN_PUBLICATION_RESTRICTION_UNRESOLVED")
    else:
        status = PASSED
    return {
        "status": status,
        "policy_version": POLICY_VERSION,
        "review_key": key,
        "scene": dict(scene),
        "reason_codes": reasons,
        "rules_requiring_review": sorted(set(missing) | required),
        "prohibited_rules": prohibited,
        "screening_findings": findings,
        "review_ref": review["record_id"] if checks else None,
        "adjudicated_checks": checks,
    }


def apply_gate(project, cluster, signals, reviews):
    verdict = precheck(project, cluster, signals, reviews)
    facts = cluster["facts"]
    if verdict["status"] == PROHIBITED:
        status, reason = "blocked", "CN_PUBLICATION_CONFIRMED_PROHIBITION"
    elif any(fact["use_scope"] != "external_reference_allowed" for fact in facts):
        status, reason = "blocked", "INTERNAL_ONLY_RSS_METADATA"
    elif any(fact["status"] in ("disputed", "retracted") for fact in facts):
        status, reason = "blocked", "KEY_FACT_INVALID"
    elif verdict["status"] != PASSED:
        status, reason = "watch_only", "CN_PUBLICATION_REVIEW_REQUIRED"
    elif not all(fact["status"] in ("verified", "attributed") for fact in facts) or not any(
        fact["status"] == "verified" for fact in facts
    ):
        status, reason = "watch_only", "KEY_FACT_UNVERIFIED"
    else:
        status, reason = "eligible", None
    return dict(cluster, publication_precheck=verdict, handoff_status=status, reason=reason)


def current_cluster(project, cluster, signals, reviews):
    saved = cluster.get("publication_precheck")
    if not saved or saved.get("policy_version") != POLICY_VERSION:
        return None
    return apply_gate(project, cluster, signals, reviews)


def handoff_projection(report, reviews):
    """Only this projection is intended for B04. The analysis report is internal."""
    inputs = {signal["id"]: signal for signal in report["input_refs"]}
    angles = []
    for item in report["topic_clusters"]:
        cluster = current_cluster(report["project_id"], item, [inputs[key] for key in item["members"]], reviews)
        if cluster is None or cluster["handoff_status"] != "eligible":
            continue
        verdict = cluster["publication_precheck"]
        angles.append({
            "angle_id": verdict["review_key"],
            "angle": cluster["angle"],
            "input_refs": [{key: inputs[source][key] for key in ("id", "version", "event_id")}
                           for source in cluster["members"]],
            "publication_precheck": {key: verdict[key] for key in ("status", "policy_version", "scene", "review_ref")},
        })
    return {"project_id": report["project_id"], "batch_id": report["run_id"], "angles": angles}
