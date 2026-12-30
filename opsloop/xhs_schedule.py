"""Explicit work-order intake and the owner's Xiaohongshu account calendar."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import graphic_handoff
from .project_control import ProjectGate, write_json
from .publish_archive import aware_time, read_json
from .xhs_policy import ACCOUNT, Block, EVIDENCE_ERRORS, RUNTIME, WORK, fingerprint, setting

INTENTS = RUNTIME / "intents"
ATTEMPTS = RUNTIME / "attempts"
TICK = timedelta(minutes=1)
SLOT = timedelta(minutes=10)
HORIZON = timedelta(days=14)
CALENDAR_ERRORS = EVIDENCE_ERRORS + (ZoneInfoNotFoundError,)
FINAL_CONTENT_BLOCKS = {"AI_FOCUS_NOT_CURRENT", "CONTENT_RETIRED", "EVENT_SUPERSEDED",
                        "EVENT_ALREADY_SUBMITTED", "PACKAGE_CHANGED", "EDITORIAL_WINDOW_EXPIRED"}
DRAFT_RETRY_REASON = "SET_DECLARATION_UNCONFIRMED"
DRAFT_RETRY_DELAY = timedelta(minutes=1)



def submitted(attempt):
    if "consumed" in attempt:
        return "publish_submit" in attempt["consumed"]
    return bool(attempt.get("commit_at") or attempt.get("status") in {"ACCEPTED", "IN_REVIEW", "VERIFIED_PUBLIC"})

def draft_retry_at(attempt, plan):
    if (not plan or attempt.get("status") != "BLOCKED_BEFORE_SUBMIT"
            or attempt.get("consumed") != ["media_upload"] or attempt.get("reason") != DRAFT_RETRY_REASON
            or not attempt.get("editor_page") or attempt.get("submit_retries", 0)):
        return None
    due = aware_time(attempt.get("phase_at") or attempt["attempted_at"]) + DRAFT_RETRY_DELAY
    return due if due < aware_time(plan["expires_at"]) else None


def job_id(work):
    return f"xhs-{work}"


def work_ref(value):
    value = value.strip().removeprefix("#").upper()
    if not WORK.fullmatch(value):
        raise Block("WORK_REFERENCE_INVALID")
    return value


def read_optional(path):
    return read_json(path)[0] if path.exists() else None


def get_intent(root, work):
    return read_optional(root / INTENTS / f"{job_id(work)}.json")


def save_intent(root, intent):
    write_json(root / INTENTS / f"{intent['job_id']}.json", intent)
    return intent


def intents(root):
    return [read_json(path)[0] for path in sorted((root / INTENTS).glob("xhs-W*.json"))]


def interval(pair):
    start, end = map(time.fromisoformat, pair)
    if start.tzinfo or end.tzinfo or start >= end:
        raise ValueError("排期时段须在同一个本地自然日")
    return start, end


def account_for(root, account_id):
    try:
        calendar, _ = setting(root, "accounts.json")
        accounts = calendar["accounts"] if calendar else []
        if len({row["id"] for row in accounts}) != len(accounts):
            raise ValueError("账号重复")
        enabled = [row for row in accounts if row["enabled"] is True
                   and (account_id is None or row["id"] == account_id)]
        if not enabled:
            raise Block("ACCOUNT_NOT_CONFIGURED" if account_id is None else "ACCOUNT_UNAVAILABLE")
        if len(enabled) != 1:
            raise Block("ACCOUNT_SELECTION_REQUIRED")
        account = enabled[0]
        if not ACCOUNT.fullmatch(account["id"]) or not account["name"].strip():
            raise ValueError("账号配置无效")
        for key, maximum in (("daily_limit", 100), ("weekly_limit", 700), ("min_interval_minutes", 10080)):
            if type(account[key]) is not int or not 1 <= account[key] <= maximum:
                raise ValueError("配额配置无效")
        zone = ZoneInfo(account["timezone"])
        for windows in (account["windows"], account.get("blackouts", {})):
            for day, pairs in windows.items():
                if day not in set(map(str, range(1, 8))):
                    raise ValueError("星期须在 1 至 7")
                for pair in pairs:
                    interval(pair)
        return account, fingerprint(account), zone
    except Block:
        raise
    except CALENDAR_ERRORS as error:
        raise Block("ACCOUNT_CALENDAR_INVALID") from error


def in_window(account, local):
    day = str(local.isoweekday())
    clock = local.time()
    windows = account["windows"].get(day, [])
    blackouts = account.get("blackouts", {}).get(day, [])
    return (any(start <= clock < end for start, end in map(interval, windows))
            and not any(start <= clock < end for start, end in map(interval, blackouts)))


def reservations(root, intent, account, current, *, plans):
    slots = []
    attempted = set()
    managed = intents(root) if plans else []
    by_id = {item["job_id"]: item for item in managed}
    for path in (root / ATTEMPTS).glob("*.json"):
        if path.stem == intent["job_id"] or path.name.endswith(".baseline.json"):
            continue
        row, _ = read_json(path)
        work = row.get("work") or path.stem.removeprefix("xhs-")
        if (row.get("account_id") != account["id"]
                and (not account["browser_account"] or row.get("browser_account") != account["browser_account"])):
            continue
        status = row["status"]
        if status == "BLOCKED_BEFORE_SUBMIT" and "publish_submit" not in row.get("consumed", []):
            if row.get("consumed"):
                attempted.add(path.stem)
                scheduled = by_id.get(path.stem) or {}
                plan = scheduled.get("plan")
                if (scheduled.get("reset") == intent["reset"] and plan
                        and current < aware_time(plan["expires_at"]) and draft_retry_at(row, plan)
                        and not graphic_handoff.retired(root, None, work)):
                    slots.append((aware_time(plan["starts_at"]), "SCHEDULED"))
            continue
        attempted.add(path.stem)
        if status == "FAILED":
            continue
        slots.append((aware_time(row.get("commit_at") or row["attempted_at"]), status))
    if not plans:
        return slots
    for other in managed:
        if graphic_handoff.retired(root, None, other["work"]):
            continue
        plan = other["plan"]
        if (other["job_id"] == intent["job_id"] or other["reset"] != intent["reset"] or not plan
                or plan["account_id"] != account["id"] or other["job_id"] in attempted
                or other["status"] in {"PRE_RESET_TASK", "VERIFIED_PUBLIC"}
                or (other["status"] == "BLOCKED" and other.get("reason") in FINAL_CONTENT_BLOCKS)
                or aware_time(plan["expires_at"]) <= current):
            continue
        slots.append((aware_time(plan["starts_at"]), "SCHEDULED"))
    return slots


def occupied(root, intent, account, current, *, plans):
    return [stamp for stamp, _ in reservations(root, intent, account, current, plans=plans)]


def has_capacity(account, zone, at, timestamps):
    local = at.astimezone(zone)
    day, week = local.date(), local.isocalendar()[:2]
    spacing = timedelta(minutes=account["min_interval_minutes"])
    dates = [stamp.astimezone(zone) for stamp in timestamps]
    return (all(abs(at - stamp) >= spacing for stamp in timestamps)
            and sum(stamp.date() == day for stamp in dates) < account["daily_limit"]
            and sum(stamp.isocalendar()[:2] == week for stamp in dates) < account["weekly_limit"])


def within(account, zone, at, deadline):
    """Cap an attempt window at the account's next closure or the evidence deadline."""
    limit = min(at + SLOT, deadline)
    local = at.astimezone(zone)
    day = str(local.isoweekday())
    boundaries = [end for start, end in map(interval, account["windows"].get(day, []))
                  if start <= local.time() < end]
    boundaries.extend(start for start, _ in map(interval, account.get("blackouts", {}).get(day, []))
                      if start > local.time())
    return min([limit] + [datetime.combine(local.date(), boundary, zone) for boundary in boundaries])


def select_slot(root, intent, account, zone, current, deadline):
    desired = intent["requested_at"]
    if intent.get("immediate"):
        start = aware_time(desired)
        if start != current or current >= deadline:
            raise Block("IMMEDIATE_WINDOW_EXPIRED")
        if not has_capacity(account, zone, current, occupied(root, intent, account, current, plans=False)):
            raise Block("ACCOUNT_QUOTA_OR_INTERVAL")
        return current, min(current + SLOT, deadline)
    stamps = occupied(root, intent, account, current, plans=True)
    start = aware_time(desired) if desired else current.replace(second=0, microsecond=0) + TICK
    limit = min(current + HORIZON, deadline)
    if start < current:
        raise Block("REQUESTED_TIME_PASSED")
    if start >= limit:
        raise Block("NO_SLOT_BEFORE_EXPIRY")
    while start < limit:
        if in_window(account, start.astimezone(zone)) and has_capacity(account, zone, start, stamps):
            return start, within(account, zone, start, limit)
        if desired:
            raise Block("REQUESTED_SLOT_UNAVAILABLE")
        start += TICK
    raise Block("NO_ELIGIBLE_SLOT")


def plan_for(root, intent, evidence, account, digest, zone, current, deadline):
    existing = intent["plan"]
    if existing and (
        existing["account_id"], existing["calendar_sha256"], existing["package_sha256"],
        existing.get("requested_at"), existing.get("immediate", False),
    ) == (account["id"], digest, evidence["package_sha256"], intent["requested_at"], intent.get("immediate", False)) and (
        current < aware_time(existing["expires_at"]) <= deadline
    ):
        return existing
    start, end = select_slot(root, intent, account, zone, current, deadline)
    version = 1 if existing is None else existing["version"] + 1
    return {
        "ref": f'{intent["job_id"]}:plan:{version}', "version": version, "account_id": account["id"],
        "account_name": account["name"], "timezone": account["timezone"], "calendar_sha256": digest,
        "starts_at": start.astimezone(zone).isoformat(), "expires_at": end.astimezone(zone).isoformat(),
        "package_sha256": evidence["package_sha256"], "requested_at": intent["requested_at"],
        "immediate": intent.get("immediate", False),
    }


def evaluate(root, intent, evidence, current, rights_end):
    account, digest, zone = account_for(root, intent["requested_account"] or (intent["plan"] or {}).get("account_id"))
    plan = plan_for(root, intent, evidence, account, digest, zone, current, rights_end)
    return plan, account, digest


def check_due(root, intent, account, current, *, capacity_at=None):
    plan = intent["plan"]
    if not aware_time(plan["starts_at"]) <= current < aware_time(plan["expires_at"]):
        raise Block("OUTSIDE_SCHEDULE_WINDOW")
    zone = ZoneInfo(account["timezone"])
    if not plan.get("immediate") and not in_window(account, current.astimezone(zone)):
        raise Block("OUTSIDE_ACCOUNT_WINDOW")
    timestamps = occupied(root, intent, account, current, plans=False)
    if not has_capacity(account, zone, capacity_at or current, timestamps):
        raise Block("ACCOUNT_QUOTA_OR_INTERVAL")


def summary(root, intent):
    attempt = read_optional(root / ATTEMPTS / f'{intent["job_id"]}.json') or {}
    receipt = intent.get("evidence") or {}
    plan = intent.get("plan") or {}
    past = intent["reset"] != ProjectGate(root).state()["lastResetAt"]
    historical = past and bool(attempt)
    status = attempt.get("status") or intent["status"]
    reason = attempt.get("reason") or intent.get("reason")
    if past and not historical:
        status = reason = "PRE_RESET_TASK"
    retry_at = draft_retry_at(attempt, plan) if not past else None
    return {
        "work": intent["work"], "job_id": intent["job_id"], "title": receipt.get("title"),
        "account": plan.get("account_name"), "account_id": plan.get("account_id"),
        "starts_at": plan.get("starts_at"), "expires_at": plan.get("expires_at"),
        "plan_ref": plan.get("ref"), "quality_ref": receipt.get("quality_ref"),
        "policy_ref": intent.get("policy_ref"), "status": status, "reason": reason, "historical": historical,
        "daily_selection_score": (intent.get("daily_selection") or {}).get("score"),
        "daily_priority_score": (intent.get("daily_selection") or {}).get("priority_score"),
        "attempted_at": attempt.get("attempted_at"), "archived": attempt.get("archived", False),
        "phase": attempt.get("phase"), "phase_at": attempt.get("phase_at"),
        "submission_reason": attempt.get("submission_reason"), "reconcile_reason": attempt.get("reconcile_reason"),
        "submit_retries": attempt.get("submit_retries", 0) if attempt else None,
        "draft_retry_at": retry_at.isoformat() if retry_at else None,
        "verification": attempt.get("verification"), "last_checked_at": attempt.get("last_checked_at"),
        "replaces": (intent.get("daily_selection") or {}).get("replaces"),
        "scheduled_history": [{"starts_at": item.get("starts_at"), "expires_at": item.get("expires_at")}
                              for item in intent.get("plan_history", [])],
        "selection_reason": (intent.get("daily_selection") or {}).get("selection_reason"),
        "submitted": submitted(attempt),
    }


def dashboard_rows(root, limit=12):
    rows = sorted(intents(root), key=lambda intent: intent["requested_at_time"], reverse=True)
    return [summary(root, intent) for intent in rows[:limit]]
