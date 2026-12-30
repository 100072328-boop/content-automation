"""B04: reconcile a local topic pool from a versioned B03 handoff snapshot."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
import time


from . import editorial_focus, hot_topics, launch_priority, topic_editorial
from .project_control import LIVE_ROOT, TOPIC_RUNTIME, ProjectGate, managed_work

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "ai-b2b-pilot"
POLICY = "b04-pilot-v1"
WEIGHTS = (15, 25, 10, 15, 15, 15, 5)
DIMENSIONS = ("freshness", "business_value", "domestic_window", "evidence_quality",
              "differentiation", "production_feasibility", "performance")
DURATIONS = {"hot_event": timedelta(days=3), "industry_explainer": timedelta(days=14),
             "evergreen": timedelta(days=90)}
DOMESTIC = {"not_observed": 5, "early_observed": 3,
            "room_to_differentiate": 3, "saturated": 1, None: 3}
COOLDOWN = timedelta(hours=6)
HOT_WINDOW = timedelta(hours=24)
HOT_BACKUP_WINDOW = timedelta(hours=36)
HOT_EVENT_BACKUP = "HOT_EVENT_BACKUP_ONLY"
HOT_EVENT_EXPIRED = "HOT_EVENT_OVER_36_HOURS"
SCOPE_REQUIRED = "NATIONAL_RELEVANCE_UNVERIFIED"
SCOPE_REGIONAL = "REGIONAL_TOPIC"


def store_root(root):
    if Path(root) == LIVE_ROOT and (TOPIC_RUNTIME / "config/b04-auto-review.json").is_file():
        return TOPIC_RUNTIME
    return root


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def timestamp(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("时间必须包含时区")
    return parsed.astimezone(timezone.utc)


def versioned(ref):
    return isinstance(ref, str) and bool(re.fullmatch(r"[^\s@]+@[1-9][0-9]*", ref))


def capacity(value):
    if type(value) is not int or not 1 <= value <= 50:
        raise ValueError("容量须为 1–50 的整数")
    return value


def evergreen_limit(data):
    limit = capacity(data.get("capacity", 15))
    maximum = data.get("evergreen_limit", limit)
    if type(maximum) is not int or not 0 <= maximum <= limit:
        raise ValueError("常青席位上限须为 0 到题池容量之间的整数")
    return maximum


def read_snapshot(path, project, mode, now, *, omit_stale_approvals=False):
    with path.open("rb") as source:
        raw = source.read(5_000_001)
    if len(raw) > 5_000_000:
        raise ValueError("B03 快照超过 5 MB")
    data = json.loads(raw)
    if (data["schema_version"] != "1.0" or data["project_id"] != project
            or data["mode"] != mode or data["policy_version"] != POLICY):
        raise ValueError("B03 快照的模式、策略或项目不匹配")
    if type(data["revision"]) is not int or data["revision"] < 1:
        raise ValueError("B03 快照缺少有效修订号")
    if not timestamp(data["issued_at"]) <= now < timestamp(data["recheck_by"]):
        raise ValueError("B03 快照已过复核时限或尚未生效")
    evergreen_limit(data)
    if not isinstance(data["angles"], list) or not isinstance(data["evidence"], list):
        raise ValueError("角度和证据必须是列表")
    storage = store_root(ROOT)
    live_storage = store_root(LIVE_ROOT)
    if path == live_storage / "data" / "b03-handoff" / f"{PROJECT}.json":
        storage = live_storage
    if project == PROJECT and path == storage / "data" / "b03-handoff" / f"{PROJECT}.json":
        reset_at = ProjectGate(LIVE_ROOT if storage == live_storage else ROOT).state()["lastResetAt"]
        if reset_at and (timestamp(data["issued_at"]) <= timestamp(reset_at)
                         or any(timestamp(angle["publication_precheck"]["reviewed_at"]) <= timestamp(reset_at)
                                for angle in data["angles"])):
            raise ValueError("交接包含重置前的审核结果，请重新审核后再交接")
        from .candidate_review import stale_approvals
        stale = stale_approvals(data["angles"], storage / "data" / "b03-reviews" / "reviews.json",
                                now, timestamp(reset_at) if reset_at else None)
        if stale:
            if not omit_stale_approvals:
                raise ValueError("RSS 复核记录或采集版本已变化，请同步正式交接")
            data["angles"] = [angle for angle in data["angles"] if angle["angle_ref"] not in stale]
            data["stale_approval_count"] = len(stale)
        data["attention"] = hot_topics.attention_data(storage, project, data["angles"], data["evidence"], now)
    return data, hashlib.sha256(raw).hexdigest()


def scope_rejection(scope):
    """Check the editorial decision for this angle, independently of publication rights."""
    if not isinstance(scope, dict):
        return SCOPE_REQUIRED
    status = scope.get("status")
    if status == "regional":
        return SCOPE_REGIONAL
    basis = scope.get("basis")
    if (status not in ("national", "cross_region")
            or not isinstance(basis, str) or not 0 < len(basis.strip()) <= 1600):
        return SCOPE_REQUIRED
    return None


def hot_event_age(angle, facts, baseline, now):
    if angle["topic_type"] != "hot_event":
        return None
    published = [timestamp(fact["source_published_at"]) for fact in facts if fact.get("source_published_at")]
    return now - min(baseline, *published) if published else None


def evaluate_angle(angle, evidence, project, now, attention=None, *, evidence_only=False):
    if angle["project_id"] != project:
        return None, "PROJECT_FORBIDDEN"
    if angle["handoff_status"] != "eligible":
        return None, "HANDOFF_NOT_ELIGIBLE"
    precheck = angle["publication_precheck"]
    if (precheck["status"] != "precheck_passed" or precheck["project_id"] != project
            or precheck["region"] != "CN" or precheck["purpose"] != "external_publication"
            or precheck["angle_ref"] != angle["angle_ref"]
            or not all(versioned(precheck[key]) for key in ("review_ref", "policy_ref", "scene_ref"))):
        return None, "PRECHECK_INVALID"
    if not all(versioned(angle[key]) for key in ("cluster_ref", "angle_ref")):
        return None, "UNVERSIONED_TOPIC"
    if not all(isinstance(angle[key], str) and angle[key].strip()
               for key in ("title", "audience", "business_question", "angle")):
        return None, "INCOMPLETE_CARD"
    forms = angle["formats"]
    if (not isinstance(forms, list) or not forms
            or not set(forms) <= {"article", "image_note", "short_video"}):
        return None, "NO_FEASIBLE_FORMAT"

    claim_refs = angle["required_claim_refs"]
    if not isinstance(claim_refs, list) or not claim_refs or not all(map(versioned, claim_refs)):
        return None, "EVIDENCE_UNVERIFIED"
    if sorted(claim_refs) != sorted(precheck["claim_refs"]):
        return None, "PRECHECK_INVALID"
    facts = [evidence.get(ref) for ref in claim_refs]
    if any(fact is None or fact["project_id"] != project for fact in facts):
        return None, "EVIDENCE_REFERENCE_INVALID"
    if any(fact["use_scope"] != "external_reference_allowed"
           or not versioned(fact["rights_ref"]) for fact in facts):
        return None, "RIGHTS_INVALID"
    if (any(fact["status"] not in ("verified", "attributed") for fact in facts)
            or not any(fact["status"] == "verified" for fact in facts)):
        return None, "EVIDENCE_UNVERIFIED"
    if any(not versioned(fact["source_ref"]) or not all(isinstance(fact[key], str) and fact[key].strip()
           for key in ("source_locator", "claim")) for fact in facts):
        return None, "EVIDENCE_REFERENCE_INVALID"

    scope = angle.get("audience_scope")
    scope_reason = scope_rejection(scope)
    if scope_reason:
        return None, scope_reason

    baseline = timestamp(angle["time_basis"])
    context = angle.get("event_context")
    if hot_topics.valid_context(context):
        baseline = min(baseline, timestamp(context["anchor_at"]))
    if baseline > now:
        return None, "TIME_BASIS_UNVERIFIED"
    decision = angle.get("editorial_decision")
    applied = not evidence_only and topic_editorial.qualified(decision)
    age = hot_event_age(angle, facts, baseline, now)
    if not evidence_only and not applied and age is not None and age > HOT_BACKUP_WINDOW:
        return None, HOT_EVENT_EXPIRED
    deadlines = {"topic_window": baseline + DURATIONS[angle["topic_type"]],
                 "precheck": timestamp(precheck["valid_until"])}
    if evidence_only:
        deadlines.pop("topic_window")
    if applied:
        deadlines["topic_window"] = timestamp(decision["valid_until"])
    if angle.get("business_deadline"):
        deadlines["business_deadline"] = timestamp(angle["business_deadline"])
    for fact in facts:
        deadlines[fact["claim_ref"]] = timestamp(fact["valid_until"])
    valid_until = min(deadlines.values())
    if now >= valid_until:
        return None, "TOPIC_EXPIRED"
    remaining = (valid_until - now) / (valid_until - baseline)
    freshness = 5 if remaining >= 2 / 3 else 3 if remaining >= 1 / 3 else 1
    domestic = angle.get("domestic_observation") or {}
    domestic_state = domestic.get("state")
    if ((domestic_state in ("not_observed", "saturated") and domestic.get("coverage") != "sufficient")
            or domestic.get("coverage") not in ("sufficient", "partial")):
        domestic_state = None
    news_value = angle.get("news_value")
    if news_value is not None:
        if not launch_priority.valid_news_value(news_value):
            return None, "NEWS_VALUE_INVALID"
        if news_value["tier"] == "brand_only":
            return None, "BRAND_ONLY_NO_INDEPENDENT_AI_VALUE"
    ratings = angle["judgements"]
    checked = []
    for dimension in ("business_value", "evidence_quality", "differentiation", "production_feasibility"):
        judgment = ratings[dimension]
        grade, basis = judgment["grade"], judgment["basis"]
        if type(grade) is not int or grade not in (0, 1, 3, 5) or not isinstance(basis, str) or not basis.strip():
            return None, "INVALID_SCORE_BASIS"
        checked.append(grade)
    value, quality, difference, feasibility = checked
    grades = (freshness, value, DOMESTIC[domestic_state], quality, difference, feasibility, 3)
    basis = (baseline.isoformat(), ratings["business_value"]["basis"], domestic if domestic_state else "UNKNOWN",
             ratings["evidence_quality"]["basis"], ratings["differentiation"]["basis"],
             ratings["production_feasibility"]["basis"], "NO_COMPARABLE_FEEDBACK")
    score_detail = {name: {"grade": grade, "points": grade * weight // 5, "basis": reason}
                    for name, grade, weight, reason in zip(DIMENSIONS, grades, WEIGHTS, basis)}
    score = sum(item["points"] for item in score_detail.values())
    if quality < 3 or (not evidence_only and not applied
                       and (min(value, difference, feasibility) < 3 or score < 60)):
        return None, "BELOW_SCORE_THRESHOLD"
    card = {key: angle[key] for key in ("cluster_ref", "angle_ref", "title", "audience",
                                        "business_question", "angle", "formats", "topic_type")}
    card.update(audience_scope=scope, score=score, score_detail=score_detail, evidence=facts, precheck=precheck,
                domestic_state=domestic_state, valid_until=valid_until.isoformat(),
                deadline_basis={key: time.isoformat() for key, time in deadlines.items()})
    if news_value is not None:
        card["news_value"] = news_value
    focus = angle.get("editorial_focus")
    if focus is not None:
        if not isinstance(focus, dict):
            return None, "AI_FOCUS_NOT_VERIFIED"
        try:
            card["editorial_focus"] = editorial_focus.bind(focus, focus.get("claim_ref"), facts)
        except ValueError:
            return None, "AI_FOCUS_NOT_VERIFIED"
    for field in ("event_context", "member_angle_refs", "member_titles", "reporting_publisher"):
        if field in angle:
            card[field] = angle[field]
    if angle.get("editorial_required") and not evidence_only:
        if not applied:
            return None, "EDITORIAL_DECISION_REQUIRED"
        card["editorial_required"] = True
    if applied:
        if not set(decision["evidence"]) <= set(claim_refs):
            return None, "EDITORIAL_EVIDENCE_MISMATCH"
        title = decision["title"]
        if (publisher := angle.get("reporting_publisher")) and publisher not in title:
            title = f"据{publisher}报道，{title}"
        direction = "\n".join((decision["angle"], "关注动机 " + decision["motivation"],
                               "信息增量 " + decision["insight"], "利益关联 " + decision["stakes"],
                               "讨论问题 " + decision["discussion"], "差异 " + decision["differentiation"],
                               "表达边界 " + decision["boundary"]))
        if decision["unverified"]:
            direction += "\n尚未证实 " + "；".join(decision["unverified"])
        card.update(editorial_decision=decision, score=decision["score"],
                    title=title, audience=decision["audience"],
                    business_question=decision["question"], angle=direction,
                    account=decision["account"], platform=decision["platform"],
                    formats=[decision["format"]])
        if decision["lifecycle"] == "ongoing_need":
            card["topic_type"] = "evergreen"
        return card, "QUALIFIED"
    if attention is not None:
        card["priority_score"], card["priority_detail"] = hot_topics.priority(card, attention, now)
    if age is not None and age > HOT_WINDOW:
        card["freshness"] = "backup"
        return card, HOT_EVENT_BACKUP
    launch = angle.get("major_launch")
    if (not editorial_focus.rank(card) and angle["topic_type"] == "hot_event" and launch_priority.news_rank(card) < 2
            and now - baseline <= launch_priority.WINDOW
            and isinstance(launch, dict) and launch_priority.release_statement(launch.get("locator"))
            and any(fact["claim_ref"] == launch.get("claim_ref") and fact["status"] == "verified"
                    and fact.get("source_published_at")
                    and now - launch_priority.WINDOW <= timestamp(fact["source_published_at"]) <= now
                    for fact in facts)):
        card.update(editorial_priority=launch_priority.MAJOR, major_launch=launch)
    return card, "QUALIFIED"


def angle_rank(card):
    if card.get("editorial_required"):
        value = card.get("editorial_decision") or {}
        tier = {"priority": 0, "produce": 1}.get(value.get("tier"), 2)
        return ((False,) if tier < 2 else (True,), tier, 0, -card["score"], 0, 0, card["angle_ref"])
    if "priority_score" in card:
        return (hot_topics.attention_order(card.get("priority_detail", {}).get("attention", {})),
                editorial_focus.rank(card), launch_priority.rank(card), -card["priority_score"], launch_priority.news_rank(card),
                -card["score_detail"]["business_value"]["grade"], card["angle_ref"])
    return (hot_topics.attention_order({}), editorial_focus.rank(card), launch_priority.rank(card),
            launch_priority.news_rank(card), -card["score"],
            -card["score_detail"]["business_value"]["grade"], card["angle_ref"])


def topic_rank(item):
    card = item["angles"][0]
    return (*angle_rank(card)[:-1], not bool(item.get("entered_at")),
            -timestamp(card["valid_until"]).timestamp(), item["cluster_id"])


def is_evergreen(slot):
    return slot["angles"][0]["topic_type"] == "evergreen"


def reconcile_state(data, previous, now):
    evidence = {fact["claim_ref"]: fact for fact in data["evidence"]}
    if len(evidence) != len(data["evidence"]):
        raise ValueError("B03 快照重复提供相同陈述版本")
    project = data["project_id"]
    limit = capacity(data.get("capacity", 15))
    evergreen_cap = evergreen_limit(data)
    groups = defaultdict(list)
    backups = defaultdict(list)
    rejections = defaultdict(set)
    diagnostics = Counter()
    seen_angles = set()
    for angle in data["angles"]:
        angle_ref = angle.get("angle_ref")
        if angle_ref in seen_angles:
            raise ValueError("B03 快照重复提供相同角度版本")
        seen_angles.add(angle_ref)
        card, reason = evaluate_angle(angle, evidence, project, now,
                                      data.get("attention", {}).get(angle_ref))
        diagnostics[reason] += 1
        if reason == HOT_EVENT_BACKUP:
            key = card["cluster_ref"].rsplit("@", 1)[0]
            backups[key].append(card)
            rejections[key].add(reason)
        elif card:
            groups[card["cluster_ref"].rsplit("@", 1)[0]].append(card)
        elif reason in (SCOPE_REGIONAL, SCOPE_REQUIRED, HOT_EVENT_EXPIRED, "BRAND_ONLY_NO_INDEPENDENT_AI_VALUE"):
            rejections[angle["cluster_ref"].rsplit("@", 1)[0]].add(reason)

    former = {item["cluster_id"]: item for item in previous.get("active", [])}
    cooldowns = {key: value for key, value in previous.get("cooldowns", {}).items()
                 if timestamp(value) > now}
    candidates = {key: {"cluster_id": key, "angles": sorted(cards, key=angle_rank)}
                  for key, cards in groups.items()}
    for key in former.keys() & candidates.keys():
        candidates[key]["entered_at"] = former[key]["entered_at"]
    retained = sorted((item for item in candidates.values() if item.get("entered_at")), key=topic_rank)
    current = {}
    evergreen_count = 0
    removals = {key: min(rejections[key], default="NO_CURRENT_QUALIFIED_ANGLE")
                for key in former.keys() - candidates.keys()}
    for item in retained:
        key = item["cluster_id"]
        if len(current) >= limit:
            removals[key] = "CAPACITY_REDUCED"
        elif is_evergreen(item) and evergreen_count >= evergreen_cap:
            removals[key] = "EVERGREEN_LIMIT"
        else:
            current[key] = item
            evergreen_count += is_evergreen(item)
    entries = {}
    waiting = sorted((item for key, item in candidates.items() if key not in former), key=topic_rank)
    for item in waiting:
        key = item["cluster_id"]
        evergreen = is_evergreen(item)
        at_evergreen_cap = evergreen and evergreen_count >= evergreen_cap
        if len(current) < limit:
            if at_evergreen_cap:
                continue
            entries[key] = "VACANCY_FILLED"
        elif (not at_evergreen_cap and not launch_priority.rank(item["angles"][0])
              and any(launch_priority.rank(old["angles"][0]) for old in current.values())):
            weakest = max((old for old in current.values() if launch_priority.rank(old["angles"][0])),
                          key=topic_rank)
            removed = weakest["cluster_id"]
            evergreen_count -= is_evergreen(weakest)
            del current[removed]
            removals[removed] = entries[key] = "MAJOR_LAUNCH_PRIORITY"
            cooldowns[removed] = (now + COOLDOWN).isoformat()
        elif key not in cooldowns:
            replaceable = [old for old in current.values()
                           if launch_priority.rank(old["angles"][0]) >= launch_priority.rank(item["angles"][0])
                           and editorial_focus.rank(old["angles"][0]) >= editorial_focus.rank(item["angles"][0])
                           and now - timestamp(old["entered_at"]) >= COOLDOWN
                           and (not at_evergreen_cap or is_evergreen(old))]
            if not replaceable:
                continue
            weakest = max(replaceable, key=topic_rank)
            incoming_card, existing_card = item["angles"][0], weakest["angles"][0]
            if incoming_card.get("editorial_required") and topic_rank(item) >= topic_rank(weakest):
                continue
            focus_first = editorial_focus.rank(incoming_card) < editorial_focus.rank(existing_card)
            incoming_rank = launch_priority.news_rank(incoming_card)
            existing_rank = launch_priority.news_rank(existing_card)
            if incoming_card.get("editorial_required"):
                reason = "EDITORIAL_SCORE_REPLACEMENT"
            elif focus_first:
                reason = "AI_CORE_TOPIC_PRIORITY"
            elif "priority_score" in incoming_card and "priority_score" in existing_card:
                incoming_hot = hot_topics.trending(incoming_card.get("priority_detail", {}).get("attention", {}))
                existing_hot = hot_topics.trending(existing_card.get("priority_detail", {}).get("attention", {}))
                if existing_hot and not incoming_hot:
                    continue
                if incoming_hot == existing_hot and hot_topics.rank_score(incoming_card) - hot_topics.rank_score(existing_card) < 8:
                    continue
                reason = "NEWS_PRIORITY_REPLACEMENT" if incoming_rank < existing_rank else "SCORE_REPLACEMENT"
            else:
                if incoming_rank > existing_rank:
                    continue
                if incoming_rank == existing_rank and incoming_card["score"] - existing_card["score"] < 8:
                    continue
                reason = "NEWS_PRIORITY_REPLACEMENT" if incoming_rank < existing_rank else "SCORE_REPLACEMENT"
            removed = weakest["cluster_id"]
            evergreen_count -= is_evergreen(weakest)
            del current[removed]
            removals[removed] = reason
            cooldowns[removed] = (now + COOLDOWN).isoformat()
            entries[key] = removals[removed]
        else:
            continue
        item["entered_at"] = now.isoformat()
        current[key] = item
        evergreen_count += evergreen

    changes = [{"cluster_id": key, "action": "REMOVED", "reason": removals[key],
                "previous_score": former[key]["angles"][0]["score"]}
               for key in sorted(former.keys() - current.keys())]
    changes.extend({"cluster_id": key, "action": "ADMITTED", "reason": entries[key],
                    "score": current[key]["angles"][0]["score"]}
                   for key in sorted(current.keys() - former.keys()))
    changes.extend({"cluster_id": key, "action": "UPDATED", "reason": "ANGLE_OR_SCORE_CHANGED",
                    "previous_score": former[key]["angles"][0]["score"],
                    "score": current[key]["angles"][0]["score"]}
                   for key in sorted(current.keys() & former.keys()) if current[key] != former[key])
    standby = [{"cluster_id": key, "angles": item["angles"]}
               for key, item in candidates.items() if key not in current]
    result = {"capacity": limit, "active": sorted(current.values(), key=topic_rank),
              "waiting": sorted(standby, key=topic_rank),
              "backups": sorted(({"cluster_id": key, "angles": sorted(cards, key=angle_rank)}
                                 for key, cards in backups.items()), key=topic_rank),
              "diagnostics": dict(diagnostics), "cooldowns": cooldowns, "changes": changes}
    if "evergreen_limit" in data:
        result["evergreen_limit"] = evergreen_cap
    return result


def connect(path, readonly=False):
    if readonly:
        return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=8)
    path.parent.mkdir(exist_ok=True, parents=True)
    db = sqlite3.connect(path, timeout=8)
    db.execute("""CREATE TABLE IF NOT EXISTS snapshots (
        pool_revision INTEGER PRIMARY KEY, source_revision INTEGER NOT NULL, fingerprint TEXT NOT NULL,
        applied_at TEXT NOT NULL, state TEXT NOT NULL)""")
    return db


def latest(db):
    row = db.execute("SELECT * FROM snapshots ORDER BY pool_revision DESC LIMIT 1").fetchone()
    return (*row[:4], json.loads(row[4])) if row else (0, 0, "", None, {})


def current_slots(state, data, now):
    """Refresh scores and eligibility for existing seats without admitting new topics."""
    occupied = {slot["cluster_id"]: slot for slot in state.get("active", [])}
    backed = {slot["cluster_id"] for slot in state.get("backups", [])}
    evidence = {fact["claim_ref"]: fact for fact in data["evidence"]}
    eligible = defaultdict(list)
    backups = defaultdict(list)
    for angle in data["angles"]:
        cluster = angle["cluster_ref"].rsplit("@", 1)[0]
        if cluster in occupied or cluster in backed:
            card, reason = evaluate_angle(angle, evidence, data["project_id"], now,
                                          data.get("attention", {}).get(angle["angle_ref"]))
            if reason == HOT_EVENT_BACKUP:
                backups[cluster].append(card)
            elif card and cluster in occupied:
                eligible[cluster].append(card)
    active = (dict(occupied[key], angles=sorted(cards, key=angle_rank))
              for key, cards in eligible.items())
    return dict(state, active=sorted(active, key=topic_rank),
                backups=sorted(({"cluster_id": key, "angles": sorted(cards, key=angle_rank)}
                                for key, cards in backups.items()), key=topic_rank))


def reconcile(db, source, project, mode, now, preview=False):
    with db:
        if not preview:
            db.execute("BEGIN IMMEDIATE")
        incoming, fingerprint = read_snapshot(source, project, mode, now)
        revision, source_rev, former_hash, former_time, previous = latest(db)
        if incoming["revision"] < source_rev or (incoming["revision"] == source_rev and fingerprint != former_hash):
            raise ValueError("B03 快照版本已过时，或同版本内容改变")
        if former_time is not None and now < timestamp(former_time):
            raise ValueError("评估时间早于已提交题池")
        state = reconcile_state(incoming, previous, now)
        state.update(project_id=project, mode=mode, policy_version=POLICY)
        state_changed = any(state[key] != previous.get(key) for key in state if key != "changes")
        changed = fingerprint != former_hash or state_changed
        if not preview and changed:
            if read_snapshot(source, project, mode, now)[1] != fingerprint:
                raise ValueError("B03 快照在提交前变更，请按新版本重评")
            revision += 1
            db.execute("INSERT INTO snapshots VALUES(?,?,?,?,?)",
                       (revision, incoming["revision"], fingerprint, now.isoformat(), encode(state)))
        return project_result(state, revision, now, "PREVIEW" if preview else "COMMITTED" if changed else "NO_CHANGE")


def project_result(state, revision, now, result, unknown=False):
    items = []
    for slot in state.get("active", []):
        angles = [angle for angle in slot["angles"] if timestamp(angle["valid_until"]) > now]
        if angles and not unknown:
            items.append(dict(slot, angles=angles))
    items.sort(key=topic_rank)
    if "evergreen_limit" in state:
        timely = [slot for slot in items if not is_evergreen(slot)]
        evergreen = [slot for slot in items if is_evergreen(slot)]
        items = timely + evergreen[:state["evergreen_limit"]]
    target = state.get("capacity", 15)
    return {"project_id": state["project_id"], "mode": state["mode"], "pool_revision": revision,
            "capacity": target, "active_count": len(items), "gap": None if unknown else target - len(items),
            "readiness": "UNKNOWN" if unknown else "READY" if len(items) == target else "NOT_READY",
            "as_of": now.isoformat(), "result": result, "active": items,
            "backups": [] if unknown else state.get("backups", []),
            "diagnostics": state.get("diagnostics", {}), "changes": state.get("changes", [])}


def trusted_view(project, now):
    from . import trusted_topics

    return trusted_topics.scan(ROOT, project, now, ProjectGate(ROOT).state(), timestamp)


def committed_status(db, source, project, now, empty):
    """Read the matching handoff and commit while a new snapshot is being exported."""
    for attempt in range(3):
        revision, source_revision, expected_hash, _, state = latest(db)
        if revision and not expected_hash:
            return project_result(state or empty, revision, now, "RESET_EMPTY")
        try:
            incoming, actual_hash = read_snapshot(source, project, "live", now, omit_stale_approvals=True)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            break
        if actual_hash == expected_hash:
            state = current_slots(state, incoming, now)
            result = project_result(state or empty, revision, now, "CURRENT")
            if incoming.get("stale_approval_count"):
                result["stale_approval_count"] = incoming["stale_approval_count"]
            return result
        # The writer replaces the source file just before committing the SQLite row.
        if incoming["revision"] <= source_revision or attempt == 2:
            break
        time.sleep(0.075)
    return project_result(state or empty, revision, now, "HANDOFF_RECHECK_REQUIRED", unknown=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "preview", "reconcile", "history", "hotspots"))
    parser.add_argument("--project", default=PROJECT)
    parser.add_argument("--limit", type=int, help="最多显示的在池选题，0 仅显示汇总")
    parser.add_argument("--query", help="按标题或来源检索可信热点")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", args.project):
        parser.error("项目 ID 只能使用小写字母、数字和连字符")
    if args.limit is not None and not 0 <= args.limit <= 50:
        parser.error("显示数量须为 0–50 的整数")
    if args.query is not None and (args.action != "hotspots" or not 1 <= len(args.query.strip()) <= 120):
        parser.error("--query 须与 hotspots 连用，长度为 1–120 个字符")
    storage = store_root(ROOT) if args.project == PROJECT else ROOT
    source = storage / "data" / "b03-handoff" / (args.project + ".json")
    database = storage / "data" / "selection" / (args.project + ".sqlite")
    now = datetime.now(timezone.utc)
    empty = {"project_id": args.project, "mode": "live", "capacity": 15}
    try:
        if args.action == "hotspots":
            if args.project != PROJECT:
                raise ValueError("该项目没有可信来源热点配置")
            topics = trusted_view(args.project, now)
            if args.query:
                query = args.query.strip().casefold()
                topics = [slot for slot in topics if query in encode(slot).casefold()]
            result = {"project_id": args.project, "as_of": now.isoformat(), "count": len(topics),
                      "topics": topics[:args.limit if args.limit is not None else 15]}
        elif args.action == "preview" and not database.exists():
            with closing(sqlite3.connect(":memory:")) as db:
                db.execute("CREATE TABLE snapshots (pool_revision, source_revision, fingerprint, applied_at, state)")
                result = reconcile(db, source, args.project, "live", now, preview=True)
        elif args.action == "reconcile":
            gate = ProjectGate(ROOT) if args.project == PROJECT else None
            with managed_work(gate) as allowed:
                if not allowed:
                    raise ValueError("项目已暂停，暂不能更新正式题池")
                read_snapshot(source, args.project, "live", now)
                with closing(connect(database)) as db:
                    result = reconcile(db, source, args.project, "live", now)
        elif not database.exists() and args.action == "history":
            result = {"project_id": args.project, "history": []}
        elif not database.exists():
            result = project_result(empty, 0, now, "NO_POOL_COMMITTED")
            try:
                incoming, _ = read_snapshot(source, args.project, "live", now)
                reconcile_state(incoming, {}, now)
            except FileNotFoundError:
                result["source_status"] = "B03_VERSIONED_HANDOFF_MISSING"
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                result["source_status"] = "B03_VERSIONED_HANDOFF_INVALID"
            else:
                result["source_status"] = "READY_TO_RECONCILE"
        else:
            with closing(connect(database, readonly=True)) as db:
                if args.action == "preview":
                    result = reconcile(db, source, args.project, "live", now, preview=True)
                elif args.action == "history":
                    rows = db.execute("SELECT * FROM snapshots ORDER BY pool_revision DESC LIMIT 30")
                    result = {"project_id": args.project, "history": [
                        {"pool_revision": rev, "source_revision": input_rev, "applied_at": applied,
                         "changes": json.loads(state)["changes"]} for rev, input_rev, _, applied, state in rows]}
                else:
                    result = committed_status(db, source, args.project, now, empty)
        if args.limit is not None and "active" in result:
            result["active"] = result["active"][:args.limit]
            result["backups"] = result["backups"][:args.limit]
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error) as exc:
        print(encode({"status": "BLOCKED", "project_id": args.project, "reason": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
