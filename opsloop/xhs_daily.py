"""Select a quality-cleared Xiaohongshu hotspot or the daily fallback."""
from contextlib import closing
from datetime import datetime, time, timedelta
import sqlite3

from . import editorial_cadence as cadence, planning_handoff as planning
from . import content_expiry, hot_topics, quality_receipt as quality, topic_editorial
from . import xhs_policy as policy, xhs_schedule as schedule
from .production_receipt import graphic_works
from .project_control import ProjectGate
from .publish_archive import aware_time

FALLBACK_TIME = time(11, 30)


def shortlist(root, worker, now, home=planning.HARNESS_HOME):
    state = ProjectGate(root).state()
    if state["mode"] != "running":
        return {"status": "paused", "candidates": []}
    account, _, zone = schedule.account_for(worker, None)
    date = now.astimezone(zone).date()
    midnight = datetime.combine(date + timedelta(days=1), time.min, zone)
    decision_time = datetime.combine(date, FALLBACK_TIME, zone)
    reset = state["lastResetAt"]
    probe = {"job_id": "daily-preview", "reset": reset, "requested_at": None}
    today = [status for stamp, status in schedule.reservations(worker, probe, account, now, plans=True)
             if stamp.astimezone(zone).date() == date]
    verified = today.count("VERIFIED_PUBLIC")
    editorial_policy = topic_editorial.policy(planning.selection.store_root(root))
    minimum_score = (editorial_policy["thresholds"]["produce"]
                     if editorial_policy and editorial_policy["mode"] == "active" else cadence.MIN_SCORE)
    result = {"date": date.isoformat(), "account": account["name"], "daily_limit": account["daily_limit"],
              "fallback_at": decision_time.isoformat(), "verified_public": verified,
              "reserved": len(today) - verified, "remaining": max(0, account["daily_limit"] - len(today)),
              "minimum_score": minimum_score, "candidates": [], "excluded": []}
    if result["remaining"] == 0:
        return dict(result, status="day_reserved_or_used")
    existing = [intent for intent in schedule.intents(worker) if intent["reset"] == reset and (
        not intent.get("editorial_expires_at") or aware_time(intent["editorial_expires_at"]) > now
        or (worker / schedule.ATTEMPTS / f'{intent["job_id"]}.json').is_file()
    )]
    revision, pool = planning.live_pool_state(root, now)
    result["pool_revision"] = revision
    if pool is None:
        return dict(result, status="topic_pool_unverified", recommended=None)
    live = {card["flow"]: card for card in planning.eligible_cards(pool["active"], now, reset)}
    cards = dict(live)
    for category in ("active", "backups"):
        for slot in pool[category]:
            for angle in slot["angles"]:
                flow = planning.flow_for(angle, reset)
                deadline = content_expiry.card_deadline(angle)
                if deadline is not None:
                    cards.setdefault(flow, {**angle, "flow": flow, "handoff_until": deadline.isoformat()})

    # Confirm the artifact directory is visible before interpreting an empty shortlist.
    list((root / "交付").iterdir())
    roles = planning.harness_roles(home, root, quality.ROLE_NAMES)
    uri = (home / "coordination.sqlite").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=4)) as db:
        db.row_factory = sqlite3.Row
        recent = {}
        prior = {}
        for row in graphic_works(db, roles, root):
            tag = quality.SOURCE_TITLE.match(row["title"])
            if not tag:
                continue
            flow, work = tag[1], row["work_ref"]
            prior[work] = flow
            if quality.delivered(row) and not quality.graphic_handoff.retired(root, flow, work):
                if flow in cards or not content_expiry.expired(content_expiry.work_deadline(row["delivered_at"]), now):
                    recent.setdefault(flow, work)
    managed = {prior.get(intent["work"]) for intent in existing}
    submitted = planning.event_already_submitted(cards.values(), worker)
    for flow, work in recent.items():
        card = cards.get(flow)
        hot = flow in live and cadence.hot_priority(card) < 2
        try:
            if flow in managed:
                raise policy.Block("DRAFT_ALREADY_MANAGED")
            if flow in submitted:
                raise policy.Block("EVENT_ALREADY_MANAGED")
            if card is None:
                raise policy.Block("TOPIC_NOT_CURRENT")
            if not cadence.qualified(card):
                raise policy.Block("BELOW_PRODUCTION_THRESHOLD")
            if not hot and today:
                raise policy.Block("DAILY_FALLBACK_ALREADY_RESERVED_OR_USED")
            evidence = policy.source_evidence(root, work, reset, home=home)
            _, rights_end = policy.content(evidence, now)
            deadline = min(rights_end, midnight)
            if hot:
                deadline = min(deadline, aware_time(card["handoff_until"]))
            elif source_end := content_expiry.card_deadline(card):
                deadline = min(deadline, source_end)
            not_before = now if hot else max(now, decision_time)
            start, end = schedule.select_slot(worker, probe, account, zone, not_before, deadline)
        except policy.Block as error:
            if len(result["excluded"]) < 15:
                result["excluded"].append({"work": work, "flow": flow, "reason": str(error)})
            continue
        context = card.get("event_context")
        event_id = hot_topics.identity(context) if hot_topics.valid_context(context) else None
        result["candidates"].append({"work": work, "flow": flow, "title": evidence["title"],
                                     "quality_ref": evidence["quality_ref"], "score": card["score"],
                                     "priority_score": card.get("priority_score"), "priority_detail": card.get("priority_detail"),
                                     "event_id": event_id, "member_angle_refs": card.get("member_angle_refs", []),
                                     "editorial_priority": evidence["editorial_priority"],
                                     "selection_reason": "hotspot" if hot else "fallback",
                                     "decision_not_before": not_before.isoformat(),
                                     "starts_at": start.astimezone(zone).isoformat(),
                                     "expires_at": end.astimezone(zone).isoformat(),
                                     "editorial_expires_at": deadline.isoformat(),
                                     "package_sha256": evidence["package_sha256"]})
    result["candidates"].sort(key=lambda item: (
        item["selection_reason"] != "hotspot", cadence.order(cards[item["flow"]])
    ))
    if ProjectGate(root).state() != state:
        return {"status": "paused", "candidates": []}
    result["eligible_count"] = len(result["candidates"])
    result["candidates"] = result["candidates"][:3]
    if result["candidates"]:
        return dict(result, status="ready", recommended=result["candidates"][0])
    status = "fallback_satisfied" if verified else "fallback_pending" if today else "no_qualified_draft"
    return dict(result, status=status, recommended=None)
