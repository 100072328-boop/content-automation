"""Read-only operating measures derived from publication and execution evidence."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, time, timedelta
from math import isfinite
from statistics import median
import re
import sqlite3
from zoneinfo import ZoneInfo

from opsloop import xhs_schedule
from opsloop.publish_archive import aware_time

ZONE = ZoneInfo("Asia/Shanghai")
PERIODS = {"today": (0, 1), "yesterday": (1, 1), "7d": (0, 7), "30d": (0, 30)}
VERIFY = {"SUBMITTING", "ACCEPTED", "IN_REVIEW", "UNKNOWN"}
BLOCKED = {"BLOCKED", "BLOCKED_BEFORE_SUBMIT", "FAILED"}
HUMAN = {"ACCOUNT_LOGIN_REQUIRED", "PLATFORM_VERIFICATION_REQUIRED", "BROWSER_CONTROL_REQUIRED",
         "ACCOUNT_MISMATCH", "ACCOUNT_IDENTITY_UNVERIFIED", "BASELINE_MISSING"}


def timestamp(value):
    try:
        return aware_time(value) if value else None
    except (ValueError, TypeError):
        return None


def within(value, start, end):
    at = timestamp(value)
    return at is not None and start <= at < end


def windows(current, period):
    offset, days = PERIODS[period]
    local = current.astimezone(ZONE)
    midnight = datetime.combine(local.date(), time.min, ZONE)
    start = midnight - timedelta(days=offset + days - 1)
    end = midnight if offset else local
    return (start, end), (start - timedelta(days=days), end - timedelta(days=days))


def period_publications(archive, weekly, jobs, start, end):
    by_job = {job["job_id"]: job for job in jobs}
    dated, missing = [], []
    for item in archive:
        if within(item.get("publishedAt"), start, end):
            dated.append(item)
        if item.get("publishedAt"):
            continue
        job = by_job.get(item.get("work"), {})
        attempted = timestamp(job.get("attempted_at"))
        verified = timestamp(item.get("verifiedAt"))
        if (not attempted or attempted < end) and (not verified or verified >= start):
            missing.append(item)
    weekly_count = 0
    for issue in (weekly or {}).get("issues", []):
        if issue.get("preview") or issue.get("record_status") != "MANUALLY_PUBLISHED":
            continue
        if within(issue.get("published_at"), start, end):
            weekly_count += len(issue.get("published_articles") or [])
        elif not issue.get("published_at"):
            verified = timestamp(issue.get("published_verified_at") or issue.get("verified_at"))
            if not verified or verified >= start:
                missing.append({"id": issue.get("issue_id")})
    return dated, missing, weekly_count


def period_results(snapshot, start, end, closed):
    stages = {row["id"]: row for row in snapshot["stages"]}
    jobs = stages["publish"].get("publicationHistory")
    archive = snapshot.get("publishedArchive")
    publish_ready = any(row["id"] == "publish" and row["state"] == "ok" for row in snapshot["sources"])
    if jobs is None or archive is None or not publish_ready:
        return {"start": start.isoformat(), "end": end.isoformat(), "source": "unavailable"}

    # Count one plan per original obligation. Its explicitly linked replacement may satisfy it.
    by_id = {job["job_id"]: job for job in jobs}
    belongs = {}
    for job in jobs:
        node = job
        seen = {job["job_id"]}
        predecessor = node.get("replaces")
        while predecessor in by_id and predecessor not in seen:
            seen.add(predecessor)
            node = by_id[predecessor]
            predecessor = node.get("replaces")
        belongs[job["job_id"]] = node["job_id"]
    planned = {belongs[job["job_id"]] for job in jobs if job["status"] != "PRE_RESET_TASK" and (
        within(job.get("starts_at"), start, end) or any(
            within(plan.get("starts_at"), start, end) for plan in job.get("scheduled_history", [])))}
    dated, missing, wechat = period_publications(archive, snapshot.get("wechatWeekly"), jobs, start, end)
    fulfilled = {belongs.get(row.get("work")) for row in dated} & planned
    already_archived = {row.get("work") for row in archive}
    unchecked = [job for job in jobs if job["status"] in VERIFY and job.get("submitted")
                 and job["job_id"] not in already_archived and (
                     not timestamp(job.get("attempted_at")) or timestamp(job.get("attempted_at")) < end)]
    uncertain = ({belongs.get(job["job_id"]) for job in unchecked}
                 | {belongs.get(row.get("work")) for row in missing}) & planned
    future = {belongs.get(job["job_id"]) for job in jobs if job["status"] == "SCHEDULED"
              and timestamp(job.get("expires_at")) and timestamp(job.get("expires_at")) > end} & planned
    known = len(dated) + wechat
    return {"start": start.isoformat(), "end": end.isoformat(), "source": "publication_ledger",
            "published": known if not missing and not unchecked else None, "knownPublished": known,
            "undated": len(missing), "unverified": len(unchecked),
            "plans": len(planned), "fulfilled": len(fulfilled), "pendingPlans": len(uncertain - fulfilled),
            "completion": round(100 * len(fulfilled) / len(planned), 1)
            if planned and not (uncertain - fulfilled) and (closed or not (future - fulfilled)) else None}


def backend_recovery(job, current):
    status = job["status"]
    reason = job.get("reason")
    verification = job.get("verification") or {}
    retry = timestamp(job.get("draft_retry_at"))
    expires = timestamp(job.get("expires_at"))
    if status == "VERIFIED_PUBLIC":
        return "resolved" if job.get("archived") else "archiving"
    if status in VERIFY:
        if status == "SUBMITTING" and job.get("submitted") is False:
            return None
        if reason in HUMAN or verification.get("state") in {"manual", "exhausted"}:
            return "manual_verify"
        return "reconciling"
    if status not in BLOCKED:
        return None
    if reason in xhs_schedule.FINAL_CONTENT_BLOCKS:
        return "recheck_content"
    if retry and expires and current < expires:
        return "retry_draft"
    if reason in HUMAN:
        return "needs_operator"
    if status == "FAILED":
        return "platform_rejected"
    return "await_replacement"


def publication_attention(jobs, now):
    rows = []
    for job in jobs:
        decision = backend_recovery(job, now)
        if decision and decision not in {"resolved", "archiving"}:
            replaced = next((other for other in jobs if other.get("replaces") == job["job_id"] and (
                other["status"] in {"SCHEDULED", "VERIFIED_PUBLIC"} | VERIFY)), None)
            rows.append({"job": job["job_id"], "title": job.get("title"), "reason": job.get("reason"),
                         "decision": decision, "next": (job.get("verification") or {}).get("next_at")
                         or (job.get("draft_retry_at") if decision == "retry_draft" else None),
                         "coverage": "historical" if job.get("historical") or not within(
                             job.get("attempted_at") or job.get("starts_at"),
                             windows(now, "today")[0][0], now + timedelta(microseconds=1)) else "today",
                         "replacedBy": replaced["job_id"] if replaced else None})
    return rows


def planning_demand(home, root, topic_role, planning_role, now, reset):
    """Estimate consumption from distinct delivered flows across completed operating days."""
    midnight = datetime.combine(now.astimezone(ZONE).date(), time.min, ZONE)
    start = midnight - timedelta(days=7)
    reset_at = timestamp(reset)
    if reset_at and reset_at > start:
        start = datetime.combine(reset_at.astimezone(ZONE).date() + timedelta(days=1), time.min, ZONE)
    days = (midnight - start).days
    if days < 3 or not topic_role or not planning_role:
        return None
    location = home / "coordination.sqlite"
    with closing(sqlite3.connect(location.as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
        records = db.execute("""SELECT child.title, c.delivered_at FROM calls c
            JOIN works parent ON parent.work_id=c.parent_work_id AND parent.bot_id=c.caller_bot_id
            JOIN works child ON child.work_id=c.child_work_id AND child.bot_id=c.callee_bot_id
              AND child.parent_work_id=parent.work_id
            WHERE parent.workspace_dir=? AND child.workspace_dir=? AND c.caller_bot_id=? AND c.callee_bot_id=?
              AND c.status='done' AND c.delivery_status='delivered' AND c.visible_scope='direct'
              AND parent.privacy_scoped=0 AND child.privacy_scoped=0
              AND c.delivered_at>=? AND c.delivered_at<? ORDER BY c.delivered_at""",
            (str(root), str(root), topic_role[0], planning_role[0],
             int(start.timestamp()*1000), int(midnight.timestamp()*1000))).fetchall()
    flows, per_day = set(), Counter()
    for title, at in records:
        match = re.match(r"^\[(FLOW-\d{8}-[a-f0-9]{12,40})\]", title or "")
        if match and match[1] not in flows and "【真实内部策划】" in title:
            flows.add(match[1])
            per_day[datetime.fromtimestamp(at / 1000, ZONE).date()] += 1
    if len(per_day) < 3:
        return None
    return {"days": days, "consumed": len(flows), "daily": median(
        per_day[start.date() + timedelta(days=offset)] for offset in range(days))}


def project_usage(home, root, roles, current, period):
    (start, end), (prior_start, prior_end) = windows(current, period)
    paths = [home / "coordination.sqlite", home / "usage.sqlite"]
    if not all(path.is_file() for path in paths):
        return {"available": False, "rows": []}
    bot_roles = {entry[0]: role for role, entry in roles.items()}
    with closing(sqlite3.connect(paths[0].as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
        db.execute("ATTACH DATABASE ? AS usage", (paths[1].as_uri() + "?mode=ro",))
        records = db.execute("""WITH project_sessions AS (
            SELECT DISTINCT session_id AS session, bot_id FROM works
              WHERE workspace_dir=? AND session_id IS NOT NULL),
            proven_sessions AS (
              SELECT p.session, p.bot_id FROM project_sessions p WHERE NOT EXISTS (
                 SELECT 1 FROM works w WHERE w.session_id=p.session
                   AND (w.workspace_dir IS NOT ? OR w.bot_id IS NOT p.bot_id)))
            SELECT p.bot_id, u.model, u.kind,
                   CASE WHEN u.time>=? AND u.time<? THEN 'current' ELSE 'prior' END,
                   SUM(u.calls), SUM(u.input), SUM(u.output), SUM(u.cache_read), SUM(u.cache_write),
                   SUM(CASE WHEN u.input IS NULL OR u.output IS NULL THEN 1 ELSE 0 END)
            FROM usage.calls u JOIN proven_sessions p USING(session)
            WHERE (u.time>=? AND u.time<?) OR (u.time>=? AND u.time<?)
            GROUP BY 1,2,3,4""",
            (str(root), str(root), int(start.timestamp()*1000), int(end.timestamp()*1000),
             int(start.timestamp()*1000), int(end.timestamp()*1000),
             int(prior_start.timestamp()*1000), int(prior_end.timestamp()*1000))).fetchall()
    rows = [{"id": f"{bot}:{model}:{kind}:{window}", "role": bot_roles[bot], "model": model, "kind": kind, "window": window, "calls": calls,
             "input": input_count, "output": output, "cacheRead": cache_read, "cacheWrite": cache_write,
             "partial": bool(partial)}
            for bot, model, kind, window, calls, input_count, output, cache_read, cache_write, partial in records
            if bot in bot_roles]
    return {"available": True, "rows": rows, "start": start.isoformat(), "end": end.isoformat(),
            "priorStart": prior_start.isoformat(), "priorEnd": prior_end.isoformat()}


MEASURE_KEYS = {"content_impression", "content_view", "play_count", "interaction_rate", "save_rate",
                "share_rate", "net_follower_growth", "content_ctr", "valid_consultations", "qualified_leads",
                "account_impression", "account_total_impression", "account_total_view",
                "account_net_followers_change", "content_read", "content_play", "like_rate", "comment_rate"}


def comparable_account_metrics(items, start, end, prior, *, closed=False):
    """Compare exact authorized snapshots at the same elapsed time within each period."""
    cohorts = defaultdict(lambda: defaultdict(list))
    for item in items:
        if item.get("object_type", "").upper() != "ACCOUNT":
            continue
        left, right = timestamp(item.get("window_start")), timestamp(item.get("window_end"))
        if left == start and right and start < right <= end and (not closed or right == end):
            period, elapsed = "current", right - start
        elif left == prior[0] and right and left < right <= prior[1]:
            period, elapsed = "prior", right - left
        else:
            continue
        signature = tuple(item.get(key) for key in ("platform", "account_id", "platform_timezone",
                                                   "organic_paid_scope", "window_rule_version"))
        if not all(signature):
            continue
        for metric in item.get("metrics", []):
            key, value = metric.get("metric_key"), metric.get("metric_value")
            definition, native = metric.get("definition_version"), metric.get("native_field_id")
            if (key in MEASURE_KEYS and definition and native and metric.get("availability_status") == "AVAILABLE"
                    and type(value) in {int, float} and isfinite(value)):
                basis = signature + (key, definition, native, metric.get("unit"), item.get("source_id"),
                                     item.get("target_window"))
                cohorts[basis][period, elapsed].append((value, item["snapshot_ref"]))
    rows = []
    for key, snapshots in cohorts.items():
        elapsed = max((elapsed for period, elapsed in snapshots if period == "current"), default=None)
        if elapsed is None:
            continue
        values = snapshots["current", elapsed]
        if len(values) != 1:
            continue
        previous = snapshots.get(("prior", elapsed), [])
        value, ref = values[0]
        rows.append({"id": f"{ref}:{key[5]}:{key[7]}", "platform": key[0],
                     "account": key[1], "scope": key[3], "metric": key[5],
                     "unit": key[8], "value": value, "ref": ref, "end": (start + elapsed).isoformat(),
                     "prior": previous[0][0] if len(previous) == 1 else None})
    return rows


def decision_evidence(snapshot, now, jobs, learning, demand):
    stages = {row["id"]: row for row in snapshot["stages"]}
    publish = stages["publish"].get("dailySelection") or {}
    checked = timestamp(publish.get("checked_at"))
    fresh = checked is not None and timedelta(0) <= now - checked <= timedelta(minutes=15)
    dispatchable = (snapshot.get("topics") or {}).get("dispatchable")
    candidates = publish.get("eligible_count") if fresh else None
    if candidates is None and fresh and publish.get("status") == "no_qualified_draft":
        candidates = 0
    fallback = timestamp(publish.get("fallback_at"))
    risk = None
    if (candidates is not None and fallback is not None and publish.get("automatic_intake") is True
            and publish.get("verified_public") is not None and publish.get("reserved") is not None):
        risk = (candidates == 0 and publish["verified_public"] == 0 and publish["reserved"] == 0
                and now >= fallback)
    active_today = [row for row in jobs if row["coverage"] == "today" and not row["replacedBy"]]
    blocked = [row for row in active_today if row["decision"] not in {"reconciling", "manual_verify"}]
    prior = [row for row in jobs if row["coverage"] == "historical"
             and row["decision"] in {"reconciling", "manual_verify"}]
    manual = [row for row in jobs if not row["replacedBy"] and row["decision"] in {"needs_operator", "manual_verify"}
              and (row["coverage"] == "today" or row["decision"] == "manual_verify")]
    repeated = Counter((row["reason"], row["decision"]) for row in active_today if row.get("reason"))
    failures = [{"reason": reason, "decision": action, "count": count}
                for (reason, action), count in repeated.items() if count >= 2]
    review = learning.get("reviews") or []
    topic_days = 0 if dispatchable == 0 else (
        round(dispatchable / demand["daily"], 1) if dispatchable is not None and demand and demand["daily"] else None)
    planning = stages["planning"].get("planningPreviews")
    articles = stages["article"].get("graphicPreviews")
    reworks = sum(row.get("qualityStatus") == "退回返工" for row in articles) if articles is not None else None
    bottleneck = ("quality" if reworks and candidates == 0 else "topics" if dispatchable == 0 else
                  "publish" if blocked else "production" if risk and planning else None)
    return {"checkedAt": publish.get("checked_at") if fresh else None, "dispatchable": dispatchable,
            "topicDays": topic_days, "topicDemand": demand, "eligibleToday": candidates,
            "eligibleDays": (1 if candidates and fresh and publish.get("reserved") == 0
                             and publish.get("verified_public") == 0 else 0 if risk else None),
            "fallbackAt": publish.get("fallback_at"), "risk": risk, "bottleneck": bottleneck, "reworks": reworks,
            "recoveries": [row for row in (stages["monitor"].get("monitor") or {}).get("receipts", [])
                           if row.get("code") in {"recovered", "resolved"}][:3],
            "todayIssues": blocked, "historicalVerify": prior, "manual": manual, "repeated": failures,
            "recentLearning": review[0] if review else None}
