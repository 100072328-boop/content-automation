"""Submit first-party candidate reviews and maintain the formal B03-to-B04 handoff."""

import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import json
from os import fstat, fsync, getuid
from pathlib import Path
import re
import sqlite3
import stat
import sys
import tempfile
from urllib.parse import urlparse

from . import analyzer, candidate_review, editorial_focus, hot_topics, publication, selection, topic_editorial
from .project_control import LIVE_ROOT, TOPIC_RUNTIME, ProjectGate, write_json


CHANNEL = "b03-reviewed-technical-references"
REVIEW_POLICY = "b03-technical-precheck@1"
DOCUMENTATION = {
    "opentelemetry": ("opentelemetry.io", "/docs/",
                      "https://raw.githubusercontent.com/open-telemetry/opentelemetry.io/main/LICENSE"),
    "kubernetes": ("kubernetes.io", "/docs/",
                   "https://raw.githubusercontent.com/kubernetes/website/main/LICENSE"),
}
REVIEW_CHECKS = {
    "CN_CONTENT": "仅面向企业工程人员解释公开软件的技术机制和选型问题。",
    "CN_PRIVACY": "角度及证据仅涉及技术机制，没有个人信息、肖像或业务样本。",
    "CN_CONFIDENTIALITY": "证据来自官方公开文档，角度未引用企业私有配置或秘密。",
    "CN_RIGHTS": "使用 CC BY 4.0 一手文档，选题为中文独立转述，留原址、出处和许可。未复制图表或素材。",
    "CN_NEWS": "常青技术教育主题，限软件文档机制及工程判断。",
    "CN_COMMERCIAL": "角度讨论工程设计和权衡，无客户推介、报价、收益或效果承诺。",
    "CN_PLATFORM": "本条仅对选题阶段的通用技术角度给出预审。平台、账户和实际成品仍逐项核验。",
    "CN_AI_LABEL": "本条限定在选题阶段。生成内容的适用标识义务在成品审核时核验。",
}


def load_catalogue(path, now, *, allow_expired=False):
    with path.open(encoding="utf-8") as file:
        mode = fstat(file.fileno())
        if not stat.S_ISREG(mode.st_mode) or mode.st_uid != getuid() or mode.st_mode & 0o022:
            raise ValueError("技术文档目录必须由当前运行用户控制，且不可由组或其他用户写入")
        data = json.load(file)
    checked = selection.timestamp(data["reviewed_at"])
    expires = selection.timestamp(data["expires_at"])
    if (data["project_id"] != selection.PROJECT or data["policy_ref"] != REVIEW_POLICY
            or data["review_scope"] != "public_documentation_technical_editorial"
            or data["rules_version"] != publication.POLICY_VERSION
            or set(REVIEW_CHECKS) != set(publication.RULES)
            or not checked <= now or not checked < expires <= checked + timedelta(days=90)
            or (now >= expires and not allow_expired)):
        raise ValueError("技术文档复核记录缺失、范围不符或已过期")
    selection.evergreen_limit(data)
    ids = set()
    for topic in data["topics"]:
        key = topic["id"]
        if not re.fullmatch(r"[a-z0-9-]+", key) or key in ids:
            raise ValueError("主题 ID 重复或无效")
        ids.add(key)
        if type(topic["version"]) is not int or topic["version"] < 1:
            raise ValueError("主题需要有效版本")
        topic_reviewed = selection.timestamp(topic.get("reviewed_at", data["reviewed_at"]))
        if not checked <= topic_reviewed <= now:
            raise ValueError(f"主题复核时间无效：{key}")
        if "source_published_at" in topic:
            published = selection.timestamp(topic["source_published_at"])
            if not published <= topic_reviewed <= published + timedelta(hours=24):
                raise ValueError(f"新线索须在原始发布后 24 小时内通过正常入池复核：{key}")
        host, prefix, rights_url = DOCUMENTATION[topic["publisher"]]
        url = urlparse(topic["source_url"])
        if (url.scheme != "https" or url.netloc != host or not url.path.startswith(prefix)
                or topic["rights_url"] != rights_url or topic["licence"] != "CC-BY-4.0"
                or not re.fullmatch(r"[a-f0-9]{64}", topic["source_sha256"]) or not topic["source_locator"]):
            raise ValueError(f"来源或许可证据无效：{key}")
    return data


def snapshot(data, now, revision, reviewed=(), previous_angles=(), *, focus_policy=None):
    project = data["project_id"]
    expires = selection.timestamp(data["expires_at"])
    output = {"schema_version": "1.0", "project_id": project, "mode": "live",
              "policy_version": selection.POLICY, "source_system": CHANNEL,
              "revision": revision, "issued_at": now.isoformat(), "recheck_by": expires.isoformat(),
              "angles": [], "evidence": []}
    if "capacity" in data:
        output["capacity"] = data["capacity"]
    if "evergreen_limit" in data:
        output["evergreen_limit"] = data["evergreen_limit"]
    reference_topics = data["topics"] if now < expires and selection.evergreen_limit(data) > 0 else ()
    for topic in reference_topics:
        scope = topic.get("audience_scope")
        if selection.scope_rejection(scope):
            continue
        key, version = topic["id"], topic["version"]
        track = focus_policy["technical_references"].get(key) if focus_policy is not None else None
        if focus_policy is not None and track is None:
            continue
        reviewed_at = topic.get("reviewed_at", data["reviewed_at"])
        time_basis = topic.get("source_published_at", reviewed_at)
        theme, angle, claim = [f"{prefix}-{key}@{version}" for prefix in ("theme", "angle", "claim")]
        precheck = {"status": publication.PASSED, "project_id": project, "region": "CN",
                    "purpose": "external_publication", "angle_ref": angle, "claim_refs": [claim],
                    "policy_ref": REVIEW_POLICY, "rules_version": data["rules_version"],
                    "review_ref": f"review-{key}@{version}",
                    "scene_ref": "public-technical-editorial@1", "valid_until": expires.isoformat(),
                    "reviewed_at": reviewed_at, "review_scope": data["review_scope"],
                    "final_release_review_required": True, "checks": REVIEW_CHECKS}
        topic_angle = dict(
            {field: topic[field] for field in ("title", "audience", "business_question", "angle", "judgements")},
            project_id=project, cluster_ref=theme, angle_ref=angle, handoff_status="eligible",
            topic_type="evergreen", time_basis=time_basis, formats=["article"], audience_scope=scope,
            required_claim_refs=[claim], publication_precheck=precheck,
            domestic_observation={"state": None, "coverage": "missing", "reason": "NOT_MEASURED"})
        fact = dict(
            {field: topic[field] for field in ("claim", "publisher", "source_url", "source_snapshot_url", "source_locator",
                                               "source_sha256", "licence", "rights_url", "source_published_at")
             if field in topic},
            project_id=project, claim_ref=claim, status="verified", use_scope="external_reference_allowed",
            rights_ref=f"rights-{key}@{version}", source_ref=f"doc-{key}@{version}", valid_until=expires.isoformat())
        if track is not None:
            topic_angle["editorial_focus"] = editorial_focus.bind(
                {"track": track, "subject": topic["title"], "increment": topic["claim"],
                 "reader_value": topic["business_question"]}, claim, [fact])
        output["angles"].append(topic_angle)
        output["evidence"].append(fact)
    qualified, ineligible = [], []
    for record in reviewed:
        if focus_policy is not None and "editorial_focus" not in record["angle"]:
            entry = focus_policy["existing_reviews"].get(record["angle"]["angle_ref"])
            if not entry or not any(item["claim_ref"] == entry["claim_ref"]
                                    and item["source_sha256"] == entry["source_sha256"] for item in record["evidence"]):
                continue
            focus = editorial_focus.bind(entry, entry["claim_ref"], record["evidence"])
            record = dict(record, angle=dict(record["angle"], editorial_focus=focus))
        card, _ = selection.evaluate_angle(record["angle"], {fact["claim_ref"]: fact for fact in record["evidence"]}, project, now)
        (qualified if card is not None else ineligible).append(record)
    for record in hot_topics.merge_records(qualified, previous_angles) + ineligible:
        angle = record["angle"]
        if selection.scope_rejection(angle.get("audience_scope")):
            continue
        output["angles"].append(angle)
        output["evidence"].extend(record["evidence"])
    if now >= expires:
        day_end = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        output["recheck_by"] = max((selection.timestamp(fact["valid_until"])
                                   for fact in output["evidence"]), default=day_end).isoformat()
    selection.reconcile_state(output, {}, now)
    return output


@contextmanager
def export_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def refresh_locked(catalogue, target, now, reviewed=(), *, focus_policy=None):
    previous = json.loads(target.read_text(encoding="utf-8")) if target.exists() else None
    if previous and previous.get("source_system") != CHANNEL:
        raise ValueError("现有交接由其他 B03 入口维护，保留原文件")
    revision = previous["revision"] if previous else 0
    current = snapshot(catalogue, now, revision + 1, reviewed, (previous or {}).get("angles", []),
                       focus_policy=focus_policy)
    current = topic_editorial.attach_active(current, target.parents[2], now)
    if (previous and previous.get("capacity", 15) == current.get("capacity", 15)
            and previous.get("evergreen_limit") == current.get("evergreen_limit")
            and previous.get("editorial_mode") == current.get("editorial_mode")
            and all(previous.get(field) == current[field] for field in ("angles", "evidence", "recheck_by"))):
        return previous, False
    with tempfile.NamedTemporaryFile("w", dir=target.parent, encoding="utf-8", delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(current, file, ensure_ascii=False, indent=2)
            file.flush()
            fsync(file.fileno())
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    return current, True


def refresh(catalogue, target, now, reviewed=()):
    with export_lock(target):
        return refresh_locked(catalogue, target, now, reviewed)


def sync_locked(catalogue, target, database, now, reviewed=(), *, focus_policy=None):
    current, changed = refresh_locked(catalogue, target, now, reviewed, focus_policy=focus_policy)
    with closing(selection.connect(database)) as db:
        result = selection.reconcile(db, target, current["project_id"], "live", now)
    return current, changed, result


def sync(catalogue, target, database, now, reviewed=()):
    with export_lock(target):
        return sync_locked(catalogue, target, database, now, reviewed)


def apply_review(args, ledger, config, now, reset, *, require_focus=False):
    captures = {}
    if args.action == "review-submit":
        review = candidate_review.protected_json(args.review_file)
        key = candidate_review.identifier(review["angle_id"])
        versions = ledger.get(key, [])
        submission_digest = candidate_review.digest(review)
        if (versions and versions[-1].get("submission_digest") == submission_digest
                and (not require_focus or "editorial_focus" in versions[-1].get("angle", {}))):
            if reset and selection.timestamp(versions[-1]["reviewed_at"]) <= reset:
                raise ValueError("复核已被项目重置，请用新的版本及线索")
            return versions[-1], False, captures
        if review["version"] != (versions[-1]["version"] + 1 if versions else 1):
            raise ValueError("请提交该角度的下一个版本")
        _, inputs = candidate_review.lookup(args.state_dir, config, review["batch_id"],
                                            review["signal_id"], now, reset)
        record, captures = candidate_review.compile_record(
            review, args.review_file.resolve().parent, inputs, now, require_focus=require_focus)
        if versions and versions[-1]["cluster_id"] != record["cluster_id"]:
            raise ValueError("角度不可迁移到另一主题簇，请撤回后建立新角度")
        events = {signal["event_id"] for signal in inputs}
        auto_sources = ({candidate_review.source_identity(item["source_url"]) for item in record["evidence"]}
                        if key.startswith("auto-") else set())
        for existing in (entries[-1] for entries in ledger.values()):
            if (existing["status"] != "approved" or existing["cluster_id"] == record["cluster_id"]
                    or reset and selection.timestamp(existing["reviewed_at"]) <= reset):
                continue
            if events.intersection(signal["event_id"] for signal in existing["inputs"]):
                raise ValueError(f"同一线索已归属于主题簇 {existing['cluster_id']}")
            if auto_sources.intersection(candidate_review.source_identity(item["source_url"])
                                         for item in existing["evidence"]):
                raise ValueError(f"同一一手公告已归属于主题簇 {existing['cluster_id']}")
    else:
        key = candidate_review.identifier(args.angle_id)
        versions = ledger.get(key, [])
        if not versions:
            raise ValueError("角度不存在")
        reason = candidate_review.required_text(args.reason, "撤回原因")
        reviewer = candidate_review.required_text(args.reviewer, "撤回人", 120)
        expected = getattr(args, "expected_version", None)
        if expected is not None and (expected < 1 or versions[-1]["version"] != expected):
            if (versions[-1]["status"] == "withdrawn" and versions[-1]["version"] == expected + 1
                    and versions[-1]["reason"] == reason and versions[-1]["reviewer"] == reviewer):
                return versions[-1], False, captures
            raise ValueError("复核角度版本已变化，请重新核验当前版本")
        if versions[-1]["status"] == "withdrawn":
            return versions[-1], False, captures
        record = {"status": "withdrawn", "version": versions[-1]["version"] + 1,
                  "cluster_id": versions[-1]["cluster_id"], "angle_id": key,
                  "reviewed_at": now.isoformat(), "reason": reason, "reviewer": reviewer}
    ledger.setdefault(key, []).append(record)
    return record, True, captures


def retain_evidence(directory, captures):
    if captures:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    for digest, content in captures.items():
        target = directory / digest
        if target.exists() and target.read_bytes() == content:
            continue
        with tempfile.NamedTemporaryFile("wb", dir=directory, delete=False) as file:
            temporary = Path(file.name)
            try:
                file.write(content)
                file.flush()
                fsync(file.fileno())
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("status", "refresh", "sync", "maintain", "review-status"):
        commands.add_parser(action)
    draft = commands.add_parser("review-draft", help="从正式分析批次生成待填写的复核材料")
    draft.add_argument("--batch", required=True)
    draft.add_argument("--signal", type=int, required=True)
    submit = commands.add_parser("review-submit", help="提交有一手证据及许可的复核并立即重评")
    submit.add_argument("review_file", type=Path)
    revoke = commands.add_parser("review-revoke", help="撤回复核并立即重评")
    revoke.add_argument("angle_id")
    revoke.add_argument("--reason", required=True)
    revoke.add_argument("--reviewer", required=True)
    revoke.add_argument("--expected-version", type=int, help="仅撤回本次核验的复核版本，防止误撤新版")
    parser.add_argument("--state-dir", type=Path, default=analyzer.BASE)
    args = parser.parse_args(argv)
    base = selection.store_root(selection.ROOT)
    target = base / "data" / "b03-handoff" / f"{selection.PROJECT}.json"
    ledger_path = base / "data" / "b03-reviews" / "reviews.json"
    now = datetime.now(timezone.utc)
    record_saved = False
    try:
        pool = None
        record = None
        gate = ProjectGate(base)
        if args.action == "review-draft":
            state = gate.state()
            if state["mode"] != "running":
                raise ValueError("项目已暂停，暂不能生成复核草稿")
            reset_at = state["lastResetAt"]
            config = json.loads((args.state_dir / "config.json").read_text())
            cluster, inputs = candidate_review.lookup(args.state_dir, config, args.batch, args.signal, now,
                                                       selection.timestamp(reset_at) if reset_at else None)
            print(json.dumps(candidate_review.draft(args.batch, args.signal, cluster, inputs),
                             ensure_ascii=False, indent=2))
            return 0
        if args.action == "review-status":
            ledger = candidate_review.load_ledger(ledger_path)
            print(selection.encode({"project_id": selection.PROJECT, "reviews": [
                {key: item[key] for key in ("angle_id", "version", "status", "cluster_id", "reviewed_at")}
                for item in (versions[-1] for versions in ledger.values())]}))
            return 0
        if args.action == "maintain" and not ledger_path.exists():
            print(selection.encode({"status": "WAITING_FOR_REVIEW"}))
            return 0
        if args.action != "status":
            with gate.work() as allowed:
                if not allowed:
                    if args.action == "maintain":
                        return 0
                    raise ValueError("项目已暂停，暂不能生成正式交接")
                with export_lock(target):
                    now = datetime.now(timezone.utc)
                    reset_at = gate.state()["lastResetAt"]
                    cutoff = selection.timestamp(reset_at) if reset_at else None
                    data = load_catalogue(base / "config" / "b03-technical-references.json", now, allow_expired=True)
                    focus_policy = (candidate_review.protected_json(base / "config/ai-editorial-focus.json")
                                    if selection.ROOT in (LIVE_ROOT, TOPIC_RUNTIME) else None)
                    if cutoff:
                        data = dict(data, topics=[
                            topic for topic in data["topics"]
                            if selection.timestamp(topic.get("reviewed_at", data["reviewed_at"])) > cutoff
                        ])
                    ledger = candidate_review.load_ledger(ledger_path)
                    reviewed_action = args.action in ("review-submit", "review-revoke")
                    config = (json.loads((args.state_dir / "config.json").read_text())
                              if ledger or reviewed_action else {})
                    if reviewed_action:
                        record, changed_record, captures = apply_review(
                            args, ledger, config, now, cutoff, require_focus=focus_policy is not None)
                        if changed_record:
                            retain_evidence(ledger_path.parent / "evidence", captures)
                            write_json(ledger_path, ledger)
                        record_saved = True
                    reviewed = candidate_review.current_records(ledger, config, now, cutoff)
                    reviewed = candidate_review.add_existing_event_groups(
                        reviewed, base / "config" / "b04-existing-event-groups.json")
                    reviewed = candidate_review.add_existing_news_values(
                        reviewed, base / "config" / "b04-existing-news-values.json")
                    reviewed = candidate_review.add_existing_scopes(
                        reviewed, base / "config" / "b04-existing-topic-scopes.json")
                    if args.action != "refresh":
                        database = base / "data" / "selection" / f"{selection.PROJECT}.sqlite"
                        current, changed, pool = sync_locked(data, target, database, now, reviewed,
                                                             focus_policy=focus_policy)
                    else:
                        current, changed = refresh_locked(data, target, now, reviewed, focus_policy=focus_policy)
        else:
            current, _ = selection.read_snapshot(target, selection.PROJECT, "live", now, omit_stale_approvals=True)
            changed = False
        result = {"project_id": selection.PROJECT, "source_system": current.get("source_system"),
                  "revision": current["revision"], "eligible_angles": len(current["angles"]),
                  "recheck_by": current["recheck_by"], "changed": changed}
        if current.get("stale_approval_count"):
            result["stale_approval_count"] = current["stale_approval_count"]
        if pool is not None:
            result["pool"] = {key: pool[key] for key in
                              ("result", "pool_revision", "active_count", "capacity", "changes")}
        if record is not None:
            result["review"] = {key: record[key] for key in ("angle_id", "version", "status")}
            angle_ref = record.get("angle", {}).get("angle_ref")
            if angle_ref is not None:
                in_pool = any(card["angle_ref"] == angle_ref or angle_ref in card.get("member_angle_refs", [])
                              for slot in pool["active"] for card in slot["angles"])
                exported = any(angle["angle_ref"] == angle_ref or angle_ref in angle.get("member_angle_refs", []) for angle in current["angles"])
                angle = next((item for item in current["angles"] if item["angle_ref"] == angle_ref),
                             record["angle"])
                _, reason = selection.evaluate_angle(angle, {
                    item["claim_ref"]: item for item in record["evidence"]
                }, selection.PROJECT, now)
                result["review"].update(in_pool=in_pool, exported=exported,
                                        evaluation=reason if exported else "NOT_CURRENTLY_ELIGIBLE")
        print(selection.encode(result))
        return 0
    except (OSError, ValueError, TypeError, AttributeError, KeyError, sqlite3.Error) as exc:
        failure = {"status": "BLOCKED", "reason": str(exc)}
        if record_saved:
            failure.update(review_saved=True, retry_action="maintain")
        print(selection.encode(failure), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
