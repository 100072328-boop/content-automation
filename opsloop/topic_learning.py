"""Learn B04 account preferences from versioned, comparable publication outcomes."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import timedelta
import json
from math import isfinite
from statistics import median
import sqlite3

from . import publish_archive, selection, topic_editorial as editorial
from .editorial_cadence import ZONE
from .project_control import APP_SUPPORT

TOPIC_RUNTIME = APP_SUPPORT / "ContentTopicReview"

METRIC_DB = "data/metric-import/metrics.db"
OBSERVATION_DB = "data/metric-observation/observation.db"
METRICS = {
    "distribution": ("content_impression", "content_view"),
    "packaging": ("content_ctr", "click_through_rate", "cover_click_rate"),
    "retention": ("completion_rate", "read_completion_rate", "video_completion_rate", "average_dwell_time"),
    "response": ("like_rate", "save_rate", "comment_rate", "share_rate", "follow_rate", "negative_feedback_rate"),
}
POSITIVE = ("save_rate", "comment_rate", "share_rate", "follow_rate")
SCORING_METRICS = {*POSITIVE, "negative_feedback_rate"}


def data_rows(path, sql):
    try:
        if not path.is_file():
            return [], "missing"
        with closing(editorial.connect(path, readonly=True)) as db:
            return [json.loads(row[0]) for row in db.execute(sql)], "read"
    except (PermissionError, sqlite3.DatabaseError) as error:
        return [], "unavailable:" + type(error).__name__


def record_import(business_key, version, result, snapshot):
    """Mirror only the minimum verified content outcome after D02 commits."""
    payload = None
    if snapshot and result.get("production_eligible") is True:
        fields = ("snapshot_ref", "project_id", "account_id", "platform", "platform_content_id",
                  "receipt_ref", "anchor_at", "target_window", "window_rule_version",
                  "captured_at", "organic_paid_scope", "synthetic")
        payload = {key: snapshot[key] for key in fields}
        payload["window_match"] = snapshot.get("window_match")
        payload["metrics"] = [
            {key: row[key] for key in ("metric_key", "native_field_id", "definition_version",
                                      "availability_status", "metric_value")}
            for row in snapshot["metrics"]
            if row.get("availability_status") == "AVAILABLE"
            and all(key in row for key in ("metric_key", "native_field_id", "definition_version", "metric_value"))
        ]
    with closing(editorial.connect(TOPIC_RUNTIME / editorial.DATABASE)) as db, db:
        db.execute("""INSERT INTO publication_feedback VALUES (?,?,?)
                    ON CONFLICT(business_key) DO UPDATE SET version=excluded.version,payload=excluded.payload
                    WHERE excluded.version>=publication_feedback.version""",
                   (business_key, version, editorial.encoded(payload) if payload else None))


def archived_publications(worker):
    publications = {}
    for entry, variant, _ in publish_archive.archive_entries(worker):
        receipt = entry["receipt"]
        manifest = worker / publish_archive.ARCHIVE / entry["id"] / "成品" / entry["manifestFile"]
        data, manifest_hash = publish_archive.read_json(manifest)
        if manifest_hash != receipt["package_sha256"]:
            continue
        inputs = data["package_manifest"]["inputs"]
        key = tuple(receipt[k] for k in ("receipt_ref", "account_id", "platform", "platform_content_id"))
        publications[key] = {
            "flow": inputs.get("flow_ref"), "planning_work": inputs.get("planning_work"),
            "work": inputs.get("work_ref"), "angle_ref": inputs.get("angle_ref"),
            "published_at": receipt.get("published_at"), "package_sha256": manifest_hash,
            "format": "image_note" if receipt["platform"] == "xiaohongshu" and variant["format"] == "image_note"
            else variant["format"],
        }
    return publications


def metric_values(snapshot):
    metrics = {}
    for item in snapshot.get("metrics", []):
        value = item.get("metric_value")
        key = item.get("metric_key")
        definition = item.get("definition_version")
        if (item.get("availability_status") == "AVAILABLE" and type(value) in (int, float)
                and isfinite(value) and value >= 0 and key and definition):
            metrics[key] = (value, item.get("native_field_id"), definition)
    return metrics


def join(db, root, worker, current):
    snapshots, metrics_source = data_rows(root / METRIC_DB, """
        SELECT payload_json FROM metric_snapshots
        WHERE namespace='production' AND is_current=1 AND object_type='CONTENT'
          AND window_status='COMPLETE' AND window_match='EXACT'
    """)
    mirrored = [json.loads(row[0]) for row in db.execute(
        "SELECT payload FROM publication_feedback WHERE payload IS NOT NULL")]
    snapshots = list({item["snapshot_ref"]: item for item in [*mirrored, *snapshots]
                      if item.get("window_match") == "EXACT"}.values())
    publications = archived_publications(worker)
    restricted, restricted_source = data_rows(root / OBSERVATION_DB, """
        SELECT result_json FROM observation_evidence
        WHERE object_type='CONTENT' AND receipt_status='VERIFIED_PUBLIC'
    """)
    rows = []
    for snapshot in snapshots:
        key = tuple(snapshot.get(k) for k in ("receipt_ref", "account_id", "platform", "platform_content_id"))
        pub = publications.get(key)
        if (not pub or not pub["published_at"] or snapshot.get("organic_paid_scope") != "ORGANIC"
                or snapshot.get("synthetic") is not False or snapshot.get("project_id") != selection.PROJECT
                or snapshot.get("anchor_at") is None
                or selection.timestamp(snapshot["anchor_at"]) != selection.timestamp(pub["published_at"])
                or selection.timestamp(snapshot["captured_at"]) > current):
            continue
        profile = ":".join((snapshot["platform"], snapshot["account_id"], pub["format"]))
        rows.append({**pub, "profile": profile, "receipt": key[0], "snapshot": snapshot["snapshot_ref"],
                     "observed_at": snapshot["captured_at"],
                     "window": snapshot["target_window"], "rule": snapshot["window_rule_version"],
                     "metrics": metric_values(snapshot)})
    return rows, {"published": len(publications), "authorized_snapshots": len(snapshots),
                  "matched": len(rows), "restricted_content_observations": len(restricted) if restricted_source == "read" else None,
                  "authorized_source": metrics_source, "observation_source": restricted_source,
                  "mirrored_snapshots": len(mirrored)}


def decisions_for_publications(topic_root, rows):
    path = topic_root / "data/selection" / f"{selection.PROJECT}.sqlite"
    if not path.is_file() or not rows:
        return {}
    requested = {row["flow"] for row in rows}
    # Release packages bind a stable flow and angle. Decisions must have appeared
    # in a committed pool before publication and are never backfilled by title.
    angles = {row["angle_ref"]: row for row in rows}
    found = {}
    with closing(selection.connect(path, readonly=True)) as source:
        for stored_at, raw in source.execute("SELECT applied_at,state FROM snapshots ORDER BY pool_revision DESC"):
            state = json.loads(raw)
            for slot in state.get("active", []):
                for card in slot["angles"]:
                    pub = angles.get(card["angle_ref"])
                    value = card.get("editorial_decision")
                    if (pub and pub["flow"] in requested and value and pub["flow"] not in found
                            and selection.timestamp(stored_at) <= selection.timestamp(pub["published_at"])
                            and value["profile"] == pub["profile"]):
                        found[pub["flow"]] = {"kind": value["kind"], "score": value["score"],
                                              "strategy": value["strategy"]}
    return found


def comparable(rows, config):
    settings = config["learning"]
    cohorts = defaultdict(dict)
    channels = Counter()
    for row in rows:
        values = row["metrics"]
        for name, fields in METRICS.items():
            channels[name] += any(key in values for key in fields)
        exposure = values.get("content_impression")
        if not exposure or exposure[0] < config["minimum_exposure"]:
            continue
        for metric in SCORING_METRICS & set(values):
            value, field, definition = values[metric]
            key = (row["profile"], row["window"], row["rule"], metric, field, definition)
            cohorts[key][row["receipt"]] = (row, value)
    effects = defaultdict(list)
    for key, members in cohorts.items():
        if len(members) < settings["cohort_size"]:
            continue
        for row, value in members.values():
            others = [sample for ref, (_, sample) in members.items() if ref != row["receipt"]]
            # Ties receive zero; this stays bounded even when a cohort has a zero median.
            direction = -1 if key[3] == "negative_feedback_rate" else 1
            effect = direction * sum((value > other) - (value < other) for other in others) / len(others)
            effects[(row["receipt"], row["window"])].append((key[2:], effect))
    return {key: (median(value for _, value in values), tuple(sorted(
        (basis for basis, _ in values), key=repr))) for key, values in effects.items()}, dict(channels)


def current_strategy(db, config):
    row = db.execute("SELECT payload FROM strategy_versions WHERE state IN ('active','trial') "
                     "ORDER BY created_at DESC, rowid DESC LIMIT 1").fetchone()
    base = editorial.digest({k: v for k, v in config.items() if k not in {"mode", "scheduled"}})[:12]
    if row:
        value = json.loads(row[0])
        if value["base"] == base:
            return value
    return {"version": f'{config["version"]}-{base}', "base": base, "shifts": {}}


def review_strategy(db, active, samples, config, now):
    settings = config["learning"]
    trial = db.execute("SELECT state,created_at FROM strategy_versions WHERE version=?", (active["version"],)).fetchone()
    if trial and trial[0] == "trial":
        started = selection.timestamp(trial[1])
        deadline = started + timedelta(days=settings["validation_days"])
        cohorts = defaultdict(dict)
        for row, value in samples:
            comparison = row["comparison"]
            version = comparison["strategy"]
            if version == active["version"] and not started <= selection.timestamp(row["published_at"]) <= deadline:
                continue
            key = (row["profile"], row["window"], comparison["kind"], row["metric_basis"])
            cohorts[key, version][row["receipt"]] = (row, value)
        comparisons, matched = [], []
        for (key, version), after in cohorts.items():
            if version != active["version"]:
                continue
            before = cohorts.get((key, active["parent"]), {})
            if len(after) < settings["topic_size"] or len(before) < settings["topic_size"]:
                continue
            before_median = median(value for _, value in before.values())
            after_median = median(value for _, value in after.values())
            comparisons.extend(value - before_median for _, value in after.values())
            matched.append({"profile": key[0], "window": key[1], "kind": key[2], "metric_basis": key[3],
                            "before_median": before_median, "after_median": after_median,
                            "before": [{"work": row["work"], "snapshot": row["snapshot"]} for row, _ in before.values()],
                            "after": [{"work": row["work"], "snapshot": row["snapshot"]} for row, _ in after.values()]})
        change = median(comparisons) if comparisons else None
        enough = len(comparisons) >= settings["trial_cohort_size"]
        evaluation = {"version": active["version"], "parent": active["parent"],
                      "started_at": started.isoformat(), "deadline": deadline.isoformat(),
                      "matched_trial_posts": len(comparisons), "required_trial_posts": settings["trial_cohort_size"],
                      "median_change": change, "matched_groups": matched,
                      "decline_beyond_tolerance": change is not None and change <= -settings["rollback_delta"]}
        if not enough and now < deadline:
            return dict(evaluation, action="continue_trial", reason="matched_samples_pending")
        approved = enough and change >= 0
        db.execute("UPDATE strategy_versions SET state=? WHERE version=?",
                   ("active" if approved else "rolled_back", active["version"]))
        return dict(evaluation, action="confirmed" if approved else "rolled_back",
                    reason="nonnegative_change" if approved else
                    "negative_change" if enough else "insufficient_samples_at_deadline")

    groups = defaultdict(dict)
    for row, value in samples:
        groups[(row["profile"], row["comparison"]["kind"])][row["receipt"]] = value
    shifts = defaultdict(dict)
    for (profile, kind), values in groups.items():
        size = len(values)
        if size >= settings["topic_size"]:
            shift = median(values.values()) * size / (size + settings["shrinkage"])
            shifts[profile][kind] = round(shift * settings["maximum_grade_shift"], 3)
    shifts = {profile: {k: v for k, v in kinds.items() if v} for profile, kinds in shifts.items()}
    shifts = {profile: kinds for profile, kinds in shifts.items() if kinds}
    if not shifts or shifts == active["shifts"]:
        return {"action": "insufficient_evidence_or_no_change"}
    version = "b04-learn-" + editorial.digest([active["base"], shifts])[:16]
    value = {"version": version, "parent": active["version"], "base": active["base"], "shifts": shifts}
    inserted = db.execute("INSERT OR IGNORE INTO strategy_versions VALUES (?,?,?,?,?)",
                          (version, active["version"], "trial", now.isoformat(), editorial.encoded(value))).rowcount
    return {"action": "trial_started" if inserted else "previously_evaluated", "version": version, "shifts": shifts}


def run(db, root, worker, topic_root, config, now):
    local = now.astimezone(ZONE)
    periods = {"daily": local.date().isoformat(), "weekly": local.strftime("%G-W%V"), "monthly": local.strftime("%Y-%m")}
    due = [(period, cycle) for period, cycle in periods.items() if not db.execute(
        "SELECT 1 FROM learning_runs WHERE period=? AND cycle=?", (period, cycle)).fetchone()]
    if not due:
        return {}
    rows, availability = join(db, root, worker, now)
    effects, channels = comparable(rows, config)
    decisions = decisions_for_publications(topic_root, rows)
    records = {}
    for row in rows:
        if row["flow"] in decisions and (row["receipt"], row["window"]) in effects:
            # Prefer the longest authorized observation per published item.
            if row["receipt"] not in records or {"24h": 0, "72h": 1, "7d": 2}[row["window"]] > records[row["receipt"]][0]:
                records[row["receipt"]] = ({"24h": 0, "72h": 1, "7d": 2}[row["window"]],
                                            dict(row, comparison=decisions[row["flow"]]))
    samples = []
    for _, row in records.values():
        effect, basis = effects[(row["receipt"], row["window"])]
        samples.append((dict(row, metric_basis=basis), effect))
    outcomes = [{"flow": row["flow"], "planning": row["planning_work"], "production": row["work"],
                 "receipt": row["receipt"], "snapshot": row["snapshot"], "profile": row["profile"],
                 "window": row["window"], "observed_at": row["observed_at"],
                 "score": row["comparison"]["score"], "kind": row["comparison"]["kind"],
                 "effect": value, "attribution": "关联观察，标题封面正文制作与分发影响待识别"}
                for row, value in samples]
    result = {}
    active = current_strategy(db, config)
    trial_row = db.execute("SELECT state FROM strategy_versions WHERE version=?", (active["version"],)).fetchone()
    trial_review = None
    if config["mode"] == "active" and trial_row and trial_row[0] == "trial":
        trial_review = review_strategy(db, active, samples, config, now)
    for period, cycle in due:
        report = {"availability": availability, "metric_channels": channels, "linked_b04": len(decisions),
                  "comparable_b04": len(samples), "strategy": active["version"]}
        if period == "daily":
            if trial_review:
                report["trial_evaluation"] = trial_review
            report["outcomes"] = [entry for entry in outcomes if now - timedelta(days=1) <= selection.timestamp(entry["observed_at"])]
            report["score_outliers"] = [entry for entry in report["outcomes"] if (
                entry["score"] >= config["thresholds"]["priority"] and entry["effect"] < -0.5
                or entry["score"] < config["thresholds"]["priority"] and entry["effect"] > 0.5)]
        elif period == "weekly":
            groups = defaultdict(list)
            for entry in outcomes:
                if selection.timestamp(entry["observed_at"]) < now - timedelta(days=7):
                    continue
                groups[(entry["profile"], entry["window"], entry["kind"])].append(entry["effect"])
            report["topic_patterns"] = [{"profile": key[0], "window": key[1], "kind": key[2],
                                         "samples": len(values), "relative_response": median(values)}
                                        for key, values in sorted(groups.items())
                                        if len(values) >= config["learning"]["topic_size"]]
        else:
            report["evaluation"] = (trial_review or review_strategy(db, active, samples, config, now)
                                    if config["mode"] == "active" else {"action": "shadow"})
        db.execute("INSERT INTO learning_runs VALUES (?,?,?,?)", (period, cycle, now.isoformat(), editorial.encoded(report)))
        result[period] = report
    db.commit()
    return result
