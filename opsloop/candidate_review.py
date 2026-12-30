"""B03 review records for promoting analyzed RSS leads to the formal handoff."""

from contextlib import closing
from datetime import timedelta
import hashlib
import json
from os import fstat, getuid
from pathlib import Path
import re
import sqlite3
import stat
from urllib.parse import urlsplit, urlunsplit

from . import analyzer, hot_topics, publication, selection
from .intelligence import clean_link


FIELDS = ("id", "version", "event_id", "content_hash", "source_id", "canonical_url",
          "source_published_at", "license_status", "source_config_version")
JUDGEMENTS = ("business_value", "evidence_quality", "differentiation", "production_feasibility")
POLICY = "b03-first-party-review@1"
SCENE = "cn-b2b-fact-paraphrase@1"


def digest(value):
    return hashlib.sha256(selection.encode(value).encode()).hexdigest()


def source_identity(url):
    parsed = urlsplit(clean_link(url))
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), parsed.query, ""))


def protected_json(path):
    with path.open(encoding="utf-8") as source:
        info = fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != getuid() or info.st_mode & 0o022:
            raise ValueError("复核文件须由运行用户持有，且只允许该用户写入")
        return json.load(source)


def load_ledger(path):
    try:
        return protected_json(path)
    except FileNotFoundError:
        return {}


def signal_ref(signal):
    return {key: signal[key] for key in FIELDS}


def lookup(state_dir, config, batch_id, signal_id, now, reset=None):
    database = state_dir / "analysis.sqlite"
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT finished_at, report FROM batches WHERE batch_id = ?", (batch_id,)).fetchone()
    if row is None or (reset and selection.timestamp(row[0]) <= reset):
        raise ValueError("分析批次不存在或已被项目重置")
    report = json.loads(row[1])
    if report["project_id"] != selection.PROJECT:
        raise ValueError("分析批次与试运行项目不符")
    cluster = next((item for item in analyzer.review_clusters(report["topic_clusters"])
                    if signal_id in item["members"]), None)
    if cluster is None:
        raise ValueError("线索未出现在指定分析批次")
    saved = [signal_ref(item) for item in report["input_refs"] if item["id"] in cluster["members"]]
    if {item["id"] for item in saved} != set(cluster["members"]):
        raise ValueError("分析批次缺少成员对应的采集版本")
    current = analyzer.load_inputs(config, {item["id"] for item in saved})
    if not is_current(saved, current):
        raise ValueError("采集线索版本或来源资格已变化，请用新分析记录")
    if any(analyzer.freshness(analyzer.publication_time(item), now) != "fresh" for item in saved):
        raise ValueError("候选须在各线索原始发布后 24 小时内提交复核")
    verdict = publication.current_cluster(selection.PROJECT, cluster, current,
                                          publication.load_reviews(config.get("publication_reviews")))
    if verdict is None or verdict["publication_precheck"]["status"] == publication.PROHIBITED:
        raise ValueError("现有分析记录不可用于本次复核")
    return cluster, saved


def is_current(saved, signals):
    current = {item["id"]: signal_ref(item) for item in signals}
    return all(current.get(item["id"]) == item for item in saved)


def draft(batch_id, signal_id, cluster, inputs):
    return {
        "project_id": selection.PROJECT, "batch_id": batch_id, "signal_id": signal_id,
        "lead_refs": inputs, "cluster_id": "", "angle_id": "", "version": 1,
        "title": cluster["topic"], "audience": "", "business_question": "", "angle": cluster["angle"],
        "topic_type": "hot_event", "formats": ["article"], "event_at": "", "reviewer": "",
        "audience_scope": {"status": "unverified", "basis": ""},
        "valid_until": "",
        "judgements": {key: {"grade": None, "basis": ""} for key in JUDGEMENTS},
        "evidence": [{
            "id": "", "claim": "", "status": "", "verification_basis": "",
            "publisher": "", "source_url": "", "source_title": "", "source_locator": "",
            "source_capture": "", "source_published_at": "", "valid_until": "",
            "rights": {"kind": "", "scope": "fact_paraphrase", "basis": "", "conditions": "",
                       "url": "", "locator": "", "capture": "", "valid_until": ""},
        }],
        "policy_version": publication.POLICY_VERSION,
        "checks": {rule: {"outcome": "", "basis_ref": "", "evidence_ref": []} for rule in publication.RULES},
    }


def required_text(value, field, maximum=1600):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f"{field} 缺失或无效")
    return value.strip()


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", value):
        raise ValueError("业务 ID 须为 1–80 位小写字母、数字或连字符")
    return value


def https(value):
    parsed = urlsplit(required_text(value, "来源 URL"))
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("证据及引用依据须为可归因的 HTTPS 地址")
    return value


def capture(root, relative, locator, captures):
    if Path(relative).is_absolute():
        raise ValueError("取证文件须位于复核材料目录内")
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError("取证文件超出复核材料目录")
    with path.open("rb") as source:
        if not stat.S_ISREG(fstat(source.fileno()).st_mode):
            raise ValueError("取证文件须为普通文件")
        raw = source.read(5_000_001)
    if len(raw) > 5_000_000 or " ".join(locator.split()) not in " ".join(raw.decode("utf-8").split()):
        raise ValueError("证据定位未匹配取证文件，或文件超过 5 MB")
    key = hashlib.sha256(raw).hexdigest()
    captures[key] = raw
    return key


def compile_record(review, root, inputs, now, *, require_focus=False):
    """Convert an explicit review into the existing versioned B04 contract."""
    if (review["project_id"] != selection.PROJECT or review["lead_refs"] != inputs
            or review["policy_version"] != publication.POLICY_VERSION):
        raise ValueError("复核材料和当前项目、线索版本或预审规则不一致")
    cluster = identifier(review["cluster_id"])
    key = identifier(review["angle_id"])
    version = review["version"]
    if type(version) is not int or version < 1:
        raise ValueError("角度版本须为正整数")
    reviewer = required_text(review["reviewer"], "复核人", 120)
    scope = review.get("audience_scope")
    scope_reason = selection.scope_rejection(scope)
    if scope_reason == selection.SCOPE_REGIONAL:
        raise ValueError("地方专属选题不可进入正式题池")
    if scope_reason:
        raise ValueError("须说明题目的全国关注价值或跨地区适用性，并用证据支持")
    topic_type = review["topic_type"]
    if topic_type not in ("hot_event", "industry_explainer"):
        raise ValueError("RSS 正式候选须选择热点或行业解读")
    event_at = selection.timestamp(review["event_at"])
    deadline = selection.timestamp(review["valid_until"])
    if not event_at <= now < deadline <= event_at + selection.DURATIONS[topic_type]:
        raise ValueError("事件时间或角度有效期超出可复核窗口")
    angle_ref = f"rss-angle-{key}@{version}"
    cards, claim_refs, captures = [], {}, {}
    facts = review["evidence"]
    if not isinstance(facts, list) or not facts:
        raise ValueError("复核须提供关键事实")
    for item in facts:
        fact_id = identifier(item["id"])
        if fact_id in claim_refs:
            raise ValueError("复核包中有重复事实")
        status = item["status"]
        if status not in ("verified", "attributed"):
            raise ValueError("每条事实须标明已核实或仅可归因")
        source_locator = required_text(item["source_locator"], "一手证据定位", 350)
        rights = item["rights"]
        rights_locator = required_text(rights["locator"], "引用依据定位", 350)
        if rights["scope"] != "fact_paraphrase" or rights["kind"] not in (
            "open_license", "explicit_permission", "documented_editorial_basis"
        ):
            raise ValueError("须记录可用于事实转述的明确许可或引用依据")
        published_at = selection.timestamp(item["source_published_at"])
        if published_at > now:
            raise ValueError("一手证据发布时间在未来")
        valid_until = min(deadline, selection.timestamp(item["valid_until"]),
                          selection.timestamp(rights["valid_until"]))
        if valid_until <= now:
            raise ValueError("事实或许可已过期")
        stem = f"rss-{key}:{fact_id}@{version}"
        claim_refs[fact_id] = f"claim-{stem}"
        cards.append({
            "project_id": selection.PROJECT, "claim_ref": claim_refs[fact_id],
            "claim": required_text(item["claim"], "核验陈述"), "status": status,
            "verification_basis": required_text(item["verification_basis"], "核验结论依据"),
            "publisher": required_text(item["publisher"], "一手来源发布者"),
            "source_title": required_text(item["source_title"], "一手来源标题"),
            "source_url": https(item["source_url"]), "source_locator": source_locator,
            "source_sha256": capture(root, item["source_capture"], source_locator, captures),
            "source_published_at": published_at.isoformat(), "source_ref": f"source-{stem}",
            "use_scope": "external_reference_allowed", "rights_ref": f"rights-{stem}",
            "rights_kind": rights["kind"], "rights_scope": rights["scope"],
            "rights_basis": required_text(rights["basis"], "引用依据"),
            "rights_conditions": required_text(rights["conditions"], "归因及使用限制"),
            "rights_url": https(rights["url"]), "rights_locator": rights_locator,
            "rights_sha256": capture(root, rights["capture"], rights_locator, captures),
            "valid_until": valid_until.isoformat(),
        })
    if not any(item["status"] == "verified" for item in cards):
        raise ValueError("至少一条关键事实须由一手证据核实")
    # Reuse the existing adjudication states. Bind the review to the final facts and angle.
    supplied_checks = review["checks"]
    if set(supplied_checks) != set(publication.RULES):
        raise ValueError("发出前须逐项复核当前适用规则")
    checks = {}
    for rule, item in supplied_checks.items():
        refs = item["evidence_ref"]
        if not isinstance(refs, list) or not refs or not all(ref in claim_refs for ref in refs):
            raise ValueError(f"{rule} 需引用本次核对的证据")
        checks[rule] = {"outcome": item["outcome"],
                         "basis_ref": required_text(item["basis_ref"], f"{rule} 复核理由"),
                         "evidence_ref": ", ".join(claim_refs[ref] for ref in refs)}
    angle = {field: required_text(review[field], field) for field in
             ("title", "audience", "business_question", "angle")}
    record = {"record_id": f"review-rss-{key}@{version}", "checks": checks}
    reviewed_cluster = {"angle": angle, "facts": cards, "screening_findings": []}
    review_key = publication.review_digest(selection.PROJECT, reviewed_cluster, inputs, publication.SCENE)
    verdict = publication.precheck(selection.PROJECT, reviewed_cluster, inputs, {review_key: record})
    if verdict["status"] != publication.PASSED:
        raise ValueError(f"选题预审尚未通过：{verdict['status']} {verdict['rules_requiring_review']}")
    angle.update(
        project_id=selection.PROJECT, cluster_ref=f"theme-{cluster}@{version}", angle_ref=angle_ref,
        handoff_status="eligible", topic_type=topic_type, time_basis=event_at.isoformat(),
        audience_scope={"status": scope["status"], "basis": scope["basis"].strip()},
        required_claim_refs=list(claim_refs.values()), formats=review["formats"],
        judgements=review["judgements"],
        publication_precheck={
            "status": publication.PASSED, "project_id": selection.PROJECT, "region": "CN",
            "purpose": "external_publication", "review_ref": record["record_id"], "policy_ref": POLICY,
            "rules_version": publication.POLICY_VERSION, "scene_ref": SCENE, "angle_ref": angle_ref,
            "claim_refs": list(claim_refs.values()),
            "valid_until": min(item["valid_until"] for item in cards),
            "reviewed_at": now.isoformat(), "reviewer": reviewer, "review_key": review_key,
            "analysis_batch_id": review["batch_id"], "lead_refs": inputs,
            "checks": checks, "final_release_review_required": True,
        })
    if (reviewer == "B04 自动选题复核" and review.get("source_review_version") == "editorial-source@1"
            and topic_type == "industry_explainer"):
        angle["source_review_version"] = review["source_review_version"]
    reporting = review.get("reporting_publisher")
    if reporting is not None:
        if not any(fact["publisher"] == reporting and fact["status"] == "verified" for fact in cards):
            raise ValueError("报道型选题须绑定可定位的报道发布方")
        angle["reporting_publisher"] = reporting
    context = review.get("event_context")
    if context is not None:
        if not hot_topics.valid_context(context) or selection.timestamp(context["anchor_at"]) > event_at:
            raise ValueError("聚合事件缺少有效原发锚点或主体")
        angle["event_context"] = context
    news_value = review.get("news_value")
    if news_value is not None:
        if not selection.launch_priority.valid_news_value(news_value):
            raise ValueError("须填写有效的选题新闻价值等级及依据")
        angle["news_value"] = news_value
    if require_focus or "editorial_focus" in review:
        from . import editorial_focus
        focus = review.get("editorial_focus")
        fact_id = focus.get("fact_id") if isinstance(focus, dict) else None
        angle["editorial_focus"] = editorial_focus.bind(
            focus, claim_refs.get(fact_id) if isinstance(fact_id, str) else None, cards)
        if require_focus:
            angle["editorial_focus"]["plan_required"] = True
    launch = review.get("major_launch")
    if launch:
        fact_id = launch["fact_id"]
        locator = required_text(launch["locator"], "正式发布的原文位置", 350)
        fact = next((item for item in facts if item["id"] == fact_id), None)
        if (topic_type != "hot_event" or fact is None or fact["status"] != "verified"
                or not selection.launch_priority.release_statement(locator)):
            raise ValueError("最高优先级须绑定已核实的正式发布原文")
        capture(root, fact["source_capture"], locator, captures)
        angle["major_launch"] = {"claim_ref": claim_refs[fact_id], "locator": locator}
    if set(review["judgements"]) != set(JUDGEMENTS):
        raise ValueError("评分须提供四项可解释依据")
    _, reason = selection.evaluate_angle(angle, {item["claim_ref"]: item for item in cards}, selection.PROJECT, now)
    if reason not in ("QUALIFIED", "BELOW_SCORE_THRESHOLD", "BRAND_ONLY_NO_INDEPENDENT_AI_VALUE"):
        raise ValueError(f"选题交接字段不完整：{reason}")
    return {"status": "approved", "version": version, "submission_digest": digest(review),
            "cluster_id": cluster, "angle_id": key, "angle": angle, "evidence": cards,
            "batch_id": review["batch_id"], "inputs": inputs, "reviewed_at": now.isoformat()}, captures


def current_records(ledger, config, now, reset=None):
    latest = [versions[-1] for versions in ledger.values()]
    approved = [item for item in latest if item["status"] == "approved"
                and (reset is None or selection.timestamp(item["reviewed_at"]) > reset)
                and item["angle"]["publication_precheck"]["rules_version"] == publication.POLICY_VERSION
                and all(selection.timestamp(fact["valid_until"]) > now for fact in item["evidence"])]
    if not approved:
        return []
    ids = {signal["id"] for record in approved for signal in record["inputs"]}
    current = analyzer.load_inputs(config, ids)
    return sorted((item for item in approved if is_current(item["inputs"], current)),
                  key=lambda item: item["angle_id"])


def add_existing_scopes(records, path):
    """Join the supplemental review to its original, unchanged angle and evidence."""
    if all("audience_scope" in item["angle"] for item in records):
        return records
    try:
        reviews = protected_json(path)
    except FileNotFoundError:
        return records
    result = []
    for record in records:
        angle = record["angle"]
        reviewed = reviews.get(angle["angle_ref"])
        if ("audience_scope" not in angle and reviewed
                and reviewed["record_digest"] == digest({"angle": angle, "evidence": record["evidence"]})):
            record = dict(record, angle=dict(angle, audience_scope=reviewed["audience_scope"]))
        result.append(record)
    return result


def add_existing_news_values(records, path):
    """Apply version-bound editorial judgements to records reviewed before this ranking policy."""
    try:
        values = protected_json(path)
    except FileNotFoundError:
        return records
    result = []
    for record in records:
        angle = record["angle"]
        value = values.get(angle["angle_ref"])
        if ("news_value" not in angle and value
                and value["record_digest"] == digest({"angle": angle, "evidence": record["evidence"]})
                and selection.launch_priority.valid_news_value(value["news_value"])):
            record = dict(record, angle=dict(angle, news_value=value["news_value"]))
        result.append(record)
    return result


def add_existing_event_groups(records, path):
    """Apply documented migration of individually reviewed, pre-upgrade event members."""
    try:
        values = protected_json(path)
    except FileNotFoundError:
        return records
    result = []
    for record in records:
        angle = record["angle"]
        item = values.get(angle["angle_ref"])
        if ("event_context" not in angle and item
                and item["record_digest"] == digest({"angle": angle, "evidence": record["evidence"]})
                and hot_topics.valid_context(item["event_context"])):
            record = dict(record, angle=dict(angle, event_context=item["event_context"]))
        result.append(record)
    return result


def stale_approvals(angles, ledger_path, now, reset):
    required = {}
    for angle in angles:
        if selection.timestamp(angle["publication_precheck"]["valid_until"]) <= now:
            continue
        refs = angle.get("member_angle_refs") or ([angle["angle_ref"]] if angle["angle_ref"].startswith("rss-angle-") else [])
        if refs:
            required[angle["angle_ref"]] = set(refs)
    if not required:
        return set()
    ledger = load_ledger(ledger_path)
    config = json.loads((analyzer.BASE / "config.json").read_text())
    active = {item["angle"]["angle_ref"] for item in current_records(ledger, config, now, reset)}
    return {ref for ref, components in required.items() if not components <= active}
