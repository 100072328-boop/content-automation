"""B04 opportunity, decision and strategy contracts, independent of dispatch."""
from collections import defaultdict
from datetime import timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from unicodedata import normalize

CONFIG = Path("config/b04-editorial.json")
RUBRIC = Path("config/b04-editorial-rubric.json")
DATABASE = Path("data/b04-editorial/editorial.sqlite")
DIMENSIONS = ("motivation", "heat", "stakes", "insight", "discussion", "scarcity", "account_fit", "feasibility")
INFERRED = set(DIMENSIONS) - {"heat"}
KINDS = {"event", "discussion", "impact", "counterintuitive", "hands_on", "trend"}
WINDOWS = {"breaking", "event", "derivative", "hands_on", "trend", "ongoing_need"}
PATHS = {"event", "hotspot", "demand", "peer", "association"}
TEXT_FIELDS = ("title", "angle", "audience", "question", "motivation", "insight", "stakes", "discussion",
               "differentiation", "boundary", "information_gain")
FORMATS = {"image_note", "article", "short_video"}


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(encoded(value).encode()).hexdigest()


def policy(root):
    path = root / CONFIG
    if not path.is_file():
        return None
    data = json.loads(path.read_text())
    weights = data["weights"]
    thresholds = data["thresholds"]
    profiles = data["profiles"]
    if (data["mode"] not in {"off", "shadow", "active"} or set(weights) != set(DIMENSIONS)
            or any(type(v) is not int or v <= 0 for v in weights.values()) or sum(weights.values()) != 100
            or not 0 < thresholds["observe"] < thresholds["produce"] < thresholds["priority"] <= 100
            or set(data["mix"]) != KINDS or sum(data["mix"].values()) != 100
            or set(data["hours"]) != WINDOWS or any(type(v) is not int or v <= 0 for v in data["hours"].values())
            or not 0 < data["long_term_share"] <= 0.15 or not 0 <= data["exploration_share"] < 0.5
            or not 3 <= data["minimum_angles"] <= 8 or not 0 < data["unknown_grade"] < 4
            or len({profile_key(p) for p in profiles}) != len(profiles)
            or not set(data["active_profiles"]) <= {profile_key(p) for p in profiles}
            or not 24 <= data["verified_fact_hours"] <= 14 * 24
            or any(p["format"] not in FORMATS for p in profiles)):
        raise ValueError("B04 策略配置无效")
    return data


def profile_key(profile):
    return ":".join(profile[k] for k in ("platform", "id", "format"))


def connect(path, *, readonly=False):
    if readonly:
        return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=4)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    path.chmod(0o600)
    conn.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS opportunities (
            id TEXT PRIMARY KEY, discovered_at TEXT NOT NULL, updated_at TEXT NOT NULL, payload TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS editorial_runs (
            cache_key TEXT PRIMARY KEY, opportunity TEXT NOT NULL, stage TEXT NOT NULL,
            status TEXT NOT NULL, observed_at TEXT NOT NULL, payload TEXT NOT NULL, usage TEXT
        );
        CREATE TABLE IF NOT EXISTS angle_decisions (
            id TEXT PRIMARY KEY, opportunity TEXT NOT NULL, parent_ref TEXT NOT NULL, profile TEXT NOT NULL,
            strategy TEXT NOT NULL, observed_at TEXT NOT NULL, payload TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS editorial_parent ON angle_decisions(parent_ref, observed_at);
        CREATE TABLE IF NOT EXISTS learning_runs (
            period TEXT NOT NULL, cycle TEXT NOT NULL, observed_at TEXT NOT NULL, report TEXT NOT NULL,
            PRIMARY KEY(period, cycle)
        );
        CREATE TABLE IF NOT EXISTS strategy_versions (
            version TEXT PRIMARY KEY, parent TEXT, state TEXT NOT NULL, created_at TEXT NOT NULL, payload TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS publication_feedback (
            business_key TEXT PRIMARY KEY, version INTEGER NOT NULL, payload TEXT
        );
        CREATE TABLE IF NOT EXISTS worker_cycles (
            id INTEGER PRIMARY KEY, checked_at TEXT NOT NULL, result TEXT NOT NULL
        );
    """)
    return conn


def text(value, key):
    if not isinstance(value, str) or not 4 <= len(value.strip()) <= 420:
        raise ValueError(f"B04 字段不完整：{key}")
    return value.strip()


def text_items(values, field):
    if not isinstance(values, list) or len(values) > 8:
        raise ValueError(f"B04 列表字段无效：{field}")
    return [text(value, field) for value in values]


def distinct_text(value):
    return re.sub(r"[^\w]", "", normalize("NFKC", value).casefold())


def parse_angles(result, facts, profiles, minimum):
    """Validate references and require distinct focus and reader value for each direction."""
    if result.get("decision") == "hold":
        return [], text(result.get("reason"), "reason")
    raw = result.get("angles")
    if result.get("decision") != "assess" or not isinstance(raw, list) or not minimum <= len(raw) <= 8:
        raise ValueError("B04 深审须返回至少三个角度或明确留候选原因")
    refs = {f["claim_ref"] for f in facts}
    titles, questions, gains = set(), set(), set()
    angles = []
    for item in raw:
        parsed = {key: text(item.get(key), key) for key in TEXT_FIELDS}
        for field, seen in (("title", titles), ("question", questions), ("information_gain", gains)):
            value = distinct_text(parsed[field])
            if not value or value in seen:
                raise ValueError("B04 重复角度")
            seen.add(value)
        if item["kind"] not in KINDS or item["lifecycle"] not in WINDOWS or item["path"] not in PATHS:
            raise ValueError("B04 角度类型、周期或发现路径无效")
        if not isinstance(item["evidence"], list) or not item["evidence"] or not set(item["evidence"]) <= refs:
            raise ValueError("B04 角度的已有证据必须绑定已复核事实")
        if item["profile"] not in profiles or type(item["needs_test"]) is not bool:
            raise ValueError("B04 账号或实测状态无效")
        if item["kind"] == "hands_on" and not item["needs_test"]:
            raise ValueError("实测题必须登记实测")
        if (not isinstance(item["ratings"], dict)
                or set(item["ratings"]) - {"heat"} != INFERRED):
            raise ValueError("B04 传播评分维度不齐")
        for key in sorted(INFERRED):
            rating = item["ratings"][key]
            grade = rating.get("grade")
            basis = text(rating.get("basis"), key)
            supporting = rating.get("refs")
            if (type(grade) is not int or not 0 <= grade <= 5 or not isinstance(supporting, list)
                    or not supporting or not set(supporting) <= set(item["evidence"])):
                raise ValueError("B04 打分须用 0–5 档并绑定已有事实")
            parsed.setdefault("ratings", {})[key] = {"grade": grade, "basis": basis, "refs": supporting}
        for field in ("kind", "lifecycle", "path", "evidence", "profile", "needs_test"):
            parsed[field] = item[field]
        for field in ("missing", "unverified"):
            parsed[field] = text_items(item.get(field), field)
        if item["kind"] == "hands_on" and not parsed["missing"]:
            raise ValueError("实测题须列出待测材料或条件")
        angles.append(parsed)
    return angles, None


def heat_signal(attention, unknown):
    discussions = attention.get("discussion_items", [])
    subjects = {row["publisher"] for row in discussions}
    publishers = attention.get("publisher_count", 0)
    recent = attention.get("recent_publisher_count", 0)
    previous = attention.get("previous_publisher_count", 0)
    cross_platform = len({row["platform"] for row in discussions if row.get("platform")})
    if len(subjects) >= 2:
        grade = 4 if cross_platform >= 2 and recent > previous else 3
    elif publishers:
        grade = 3 if recent >= 2 and recent > previous else 2
    elif subjects:
        grade = 2
    else:
        grade = None
    return {
        "grade": unknown if grade is None else grade,
        "quality": "unknown" if grade is None else "observed",
        "audience_scope": {"industry": "limited_observation" if publishers else "unknown",
                           "public": "limited_observation" if subjects else "unknown", "target": "unknown"},
        "basis": {"coverage": attention.get("coverage", "unknown"), "industry_publishers": publishers,
                  "industry_recent": recent, "industry_previous": previous, "public_subjects": len(subjects),
                  "public_platforms": cross_platform, "observed_at": attention.get("observed_at"),
                  "search": "unknown", "engagement_quality": "unknown", "saturation": "unknown",
                  "lifecycle": "rising" if recent >= 2 and recent > previous else "unknown"},
        "refs": sorted({row["url"] for row in attention.get("items", []) + attention.get("discussion_items", [])}),
    }


def strategy_shift(strategy, profile, kind):
    return strategy.get("shifts", {}).get(profile, {}).get(kind, 0.0)


def decision(angle, event, attention, config, strategy, now):
    from .selection import timestamp
    ratings = {key: dict(value, quality="inferred") for key, value in angle["ratings"].items()}
    ratings["heat"] = heat_signal(attention, config["unknown_grade"])
    # A model can infer an opportunity from the facts. Observed audience behavior
    # and supply gaps require their own evidence.
    for key in ("motivation", "discussion", "scarcity", "account_fit"):
        ratings[key]["proposed_grade"] = ratings[key]["grade"]
        ratings[key]["grade"] = min(ratings[key]["grade"], 4)
    if angle["needs_test"] or angle["missing"]:
        ratings["feasibility"]["grade"] = min(ratings["feasibility"]["grade"], 3)
    shift = strategy_shift(strategy, angle["profile"], angle["kind"])
    if shift:
        fit = ratings["account_fit"]
        fit.update(grade=max(0, min(5, fit["grade"] + shift)), learning_adjustment=shift,
                   learning_version=strategy["version"])
    for key, rating in ratings.items():
        rating["weight"] = config["weights"][key]
        rating["points"] = rating["grade"] * rating["weight"] / 5
    score = round(sum(rating["points"] for rating in ratings.values()), 2)
    thresholds = config["thresholds"]
    tier = next((tier for tier in ("priority", "produce", "observe") if score >= thresholds[tier]), "hold")
    nominal = timestamp(event["occurred_at"]) + timedelta(hours=config["hours"][angle["lifecycle"]])
    evidence_limit = timestamp(event["evidence_until"])
    valid = min(nominal, evidence_limit)
    blockers = []
    if valid <= now:
        blockers.append("expired")
    if angle["needs_test"]:
        blockers.append("hands_on_required")
    if angle["missing"]:
        blockers.append("additional_evidence_required")
    if angle["path"] not in event["paths"]:
        blockers.append("discovery_signal_unverified")
    return {**angle, "event_id": event["id"], "strategy": strategy["version"], "score": score,
            "breakdown": ratings, "confidence": "low" if ratings["heat"]["quality"] == "unknown" else "medium",
            "tier": tier, "blockers": blockers, "threshold": thresholds["produce"],
            "occurred_at": event["occurred_at"], "first_disclosed_at": event["first_disclosed_at"],
            "latest_fact_at": event["latest_fact_at"], "discovered_at": event["discovered_at"],
            "valid_until": valid.isoformat(), "nominal_until": nominal.isoformat()}


def qualified(value):
    return (isinstance(value, dict) and value.get("tier") in {"produce", "priority"}
            and value.get("score", -1) >= value.get("threshold", 101) and value.get("blockers") == [])


def group_changes(prior, current, mix, exploration_share):
    """Use a small tie-breaker for coverage and exploration; never change the gate."""
    size = sum(prior.values())
    kind = current["kind"]
    desired = mix[kind] / 100
    observed = prior.get(kind, 0) / size if size else desired
    gap = max(-1, min(1, (desired - observed) * 4))
    exploration = current["confidence"] == "low" and prior.get(kind, 0) < size * exploration_share
    return gap + int(exploration) * exploration_share


def decisions_by_parent(db, strategy, active_refs):
    results = defaultdict(list)
    for ref in active_refs:
        rows = db.execute(
            "SELECT payload FROM angle_decisions WHERE parent_ref=? AND strategy=? ORDER BY observed_at DESC,id",
            (ref, strategy)).fetchall()
        if not rows:
            continue
        generation = json.loads(rows[0][0])["generation"]
        results[ref] = [item for row, in rows if (item := json.loads(row))["generation"] == generation]
    return results


def attach_active(snapshot, storage, now):
    """Apply only complete, independently reviewed decisions to the versioned snapshot."""
    from contextlib import closing
    from . import topic_learning
    from .selection import timestamp

    config = policy(storage)
    if config is None or config["mode"] != "active":
        return snapshot
    configured = {profile_key(profile): profile for profile in config["profiles"]
                  if profile_key(profile) in config["active_profiles"]}
    ranked = {}
    path = storage / DATABASE
    if path.is_file():
        with closing(connect(path, readonly=True)) as db:
            strategy = topic_learning.current_strategy(db, config)
            refs = {angle["angle_ref"] for angle in snapshot["angles"]}
            ranked = decisions_by_parent(db, strategy["version"], refs)
    active = []
    prior = defaultdict(int)
    for angle in snapshot["angles"]:
        permitted = set(angle["required_claim_refs"])
        proof = angle["publication_precheck"]
        values = [value for value in ranked.get(angle["angle_ref"], [])
                  if qualified(value) and value.get("independent_review", {}).get("decision") == "pass"
                  and value["profile"] in configured and set(value["evidence"]) <= permitted
                  and value.get("original_precheck") == proof["review_ref"]
                  and timestamp(value["valid_until"]) > now]
        annotated = dict(angle, editorial_required=True)
        if values:
            for value in values:
                value["diversity_tiebreak"] = group_changes(prior, value, config["mix"], config["exploration_share"])
            best = max(values, key=lambda value: (value["score"], value["diversity_tiebreak"], value["title"]))
            profile = configured[best["profile"]]
            best.update(account=profile["id"], platform=profile["platform"], format=profile["format"])
            annotated["editorial_decision"] = best
            prior[best["kind"]] += 1
        active.append(annotated)
    return dict(snapshot, angles=active, editorial_mode="active",
                evergreen_limit=max(1, int(snapshot.get("capacity", 15) * config["long_term_share"])))
