"""Recommend the strongest publication-ready Xiaohongshu draft for today."""
from contextlib import closing
from datetime import datetime, time, timedelta
import sqlite3

from . import editorial_cadence as cadence, planning_handoff as planning
from . import hot_topics, quality_receipt as quality, xhs_policy as policy, xhs_schedule as schedule
from .production_receipt import graphic_works
from .project_control import ProjectGate
from .publish_archive import aware_time


def shortlist(root, worker, now, home=planning.HARNESS_HOME):
    state = ProjectGate(root).state()
    if state["mode"] != "running":
        return {"status": "paused", "candidates": []}
    account, _, zone = schedule.account_for(worker, None)
    date = now.astimezone(zone).date()
    midnight = datetime.combine(date + timedelta(days=1), time.min, zone)
    decision_time = datetime.combine(date, time(11), zone)
    reset = state["lastResetAt"]
    result = {"date": date.isoformat(), "account": account["name"], "daily_limit": account["daily_limit"],
              "minimum_score": cadence.MIN_SCORE, "candidates": [], "excluded": []}
    existing = [intent for intent in schedule.intents(worker) if intent["reset"] == reset]
    probe = {"job_id": "daily-preview", "reset": reset, "requested_at": None}
    occupied = schedule.occupied(worker, probe, account, now, plans=True)
    # A previously submitted attempt consumes the day's budget even when its public result is unknown.
    if sum(at.astimezone(zone).date() == date for at in occupied) >= account["daily_limit"]:
        return dict(result, status="day_reserved_or_used")
    revision, slots = planning.live_pool(root, now)
    cards = {card["flow"]: card for card in planning.eligible_cards(slots, now, reset)
             if cadence.qualified(card)}
    result["pool_revision"] = revision
    # Confirm the live artifact directory is visible to this process before interpreting an empty shortlist.
    list((root / "交付").iterdir())
    roles = planning.harness_roles(home, root, quality.ROLE_NAMES)
    uri = (home / "coordination.sqlite").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=4)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        prior, latest = {}, {}
        for row in graphic_works(db, roles, root):
            tag = quality.SOURCE_TITLE.match(row["title"])
            if not tag:
                continue
            prior[row["work_ref"]] = tag[1]
            if quality.delivered(row) and not quality.graphic_handoff.retired(root, tag[1], row["work_ref"]):
                latest.setdefault(tag[1], row["work_ref"])
        managed = {prior.get(intent["work"]) for intent in existing}
        reviews = quality.receipts(db, roles, root, limit=1000)
    submitted = planning.event_already_submitted(cards.values(), worker)
    # A current review and the exact reviewed asset bytes are rechecked independently by the publisher.
    seen = set()
    for receipt in reviews:
        flow, work = receipt["flow"], receipt["sourceWork"]
        if flow not in cards or flow in managed or flow in seen or latest.get(flow) != work:
            continue
        if receipt.get("code") != "QUALITY_CLEAR":
            continue
        card = cards[flow]
        context = card.get("event_context")
        event_id = hot_topics.identity(context) if hot_topics.valid_context(context) else None
        if flow in submitted:
            result["excluded"].append({"work": work, "reason": "EVENT_ALREADY_MANAGED"})
            continue
        try:
            evidence = policy.source_evidence(root, work, reset, home=home)
            _, rights_end = policy.content(evidence, now)
            deadline = min(aware_time(card["handoff_until"]), rights_end, midnight)
            not_before = now
            if card.get("editorial_priority") != "major_launch" and now < decision_time:
                try:
                    start, end = schedule.select_slot(worker, probe, account, zone, decision_time, deadline)
                    not_before = decision_time
                except policy.Block:
                    start, end = schedule.select_slot(worker, probe, account, zone, now, deadline)
            else:
                start, end = schedule.select_slot(worker, probe, account, zone, now, deadline)
        except policy.Block as error:
            result["excluded"].append({"work": work, "reason": str(error)})
            continue
        seen.add(flow)
        result["candidates"].append({"work": work, "flow": flow, "title": evidence["title"],
                                     "quality_ref": evidence["quality_ref"], "score": card["score"],
                                     "priority_score": card.get("priority_score"), "priority_detail": card.get("priority_detail"),
                                     "event_id": event_id, "member_angle_refs": card.get("member_angle_refs", []),
                                     "editorial_priority": evidence["editorial_priority"],
                                     "decision_not_before": not_before.isoformat(),
                                     "starts_at": start.astimezone(zone).isoformat(),
                                     "expires_at": end.astimezone(zone).isoformat(),
                                     "editorial_expires_at": deadline.isoformat(),
                                     "package_sha256": evidence["package_sha256"]})
    result["candidates"].sort(key=lambda item: cadence.order(cards[item["flow"]]))
    if ProjectGate(root).state() != state:
        return {"status": "paused", "candidates": []}
    result["candidates"] = result["candidates"][:3]
    return dict(result, status="ready" if result["candidates"] else "no_qualified_draft",
                recommended=result["candidates"][0] if result["candidates"] else None)
