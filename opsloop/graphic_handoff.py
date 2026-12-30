"""Read completed Harness briefs and qualify them for internal graphic production."""

import argparse
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import sys

from . import editorial_cadence as cadence, planning_handoff as planning, publish_archive, selection
from .project_control import LIVE_ROOT, PUBLISH_RUNTIME, ProjectGate, read_json

PLAN_TAG = re.compile(r"^\[(FLOW-\d{8}-\d+) 策划直交\]【真实内部策划】")
GRAPHIC_TAG = re.compile(r"^\[(FLOW-\d{8}-\d+) (?:自动图文制作|首期图文制作)\]")
RETIREMENTS = "config/graphic-retirements.json"
SHARED_RETIREMENTS = PUBLISH_RUNTIME / "data/xhs-publish" / RETIREMENTS
PAUSE_FILE = "config/graphic-production-paused.json"
REWORK_REGISTER = "config/graphic-rework-register.json"
DAILY_LIMIT = cadence.GRAPHIC_DAILY
MAX_QUEUE = cadence.GRAPHIC_CONCURRENT
MAX_ATTEMPTS = 2


def retired(root, flow, work=None):
    path = SHARED_RETIREMENTS if root in (LIVE_ROOT, PUBLISH_RUNTIME) else root / RETIREMENTS
    try:
        rules = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if root == PUBLISH_RUNTIME:
            raise
        return None
    return rules.get(flow) or (work is not None and work in rules.get("discarded_works", []))


def active_flows(root, now):
    project = ProjectGate(root).state()
    if project["mode"] in ("resetting", "reset_failed"):
        return set()
    _, slots = planning.live_pool(root, now)
    return {planning.flow_for(card, project["lastResetAt"]) for slot in slots for card in slot["angles"]}


def call_rows(db, root, sender, recipient):
    return db.execute("""
        SELECT c.status, c.delivery_status, c.created_at, c.delivered_at, c.result_summary,
               CASE WHEN c.result_ref=child.result_ref AND c.result_summary=child.result_summary
                    THEN c.result_ref END AS result_ref,
               child.work_ref, child.status AS work_status, child.title
        FROM calls c
        JOIN works parent ON parent.work_id=c.parent_work_id AND parent.bot_id=c.caller_bot_id
        JOIN works child ON child.work_id=c.child_work_id AND child.bot_id=c.callee_bot_id
                        AND child.parent_work_id=parent.work_id
        WHERE parent.bot_id=? AND child.bot_id=?
          AND parent.workspace_dir=? AND child.workspace_dir=?
          AND parent.privacy_scoped=0 AND child.privacy_scoped=0
          AND c.visible_scope='direct' AND parent.visibility='direct' AND child.visibility='direct'
          AND child.title GLOB '[[]FLOW-*' AND child.work_ref IS NOT NULL
        ORDER BY c.created_at, c.call_id
    """, (sender, recipient, str(root), str(root)))


def next_attempt(rows, held_works, root, flow):
    finished_attempts = []
    for row in rows:
        work_ref = row["work_ref"]
        if work_ref in held_works:
            manifest = root / "交付" / f"{work_ref}-{flow}" / "成品清单.json"
            if manifest.is_file():
                return None
            if (row["status"] == row["work_status"]
                    and row["status"] in {"stopped", "done", "failed"}):
                continue
        finished_attempts.append(row)
    if len(finished_attempts) < MAX_ATTEMPTS and all(
        row["status"] == "failed" and row["work_status"] == "failed" for row in finished_attempts
    ):
        return len(rows) + 1
    return None


def approved_rework(root, card, row, records):
    flow, work = card["flow"], row["work_ref"]
    record = records.get((flow, work))
    if (not record or row["status"] != "done" or row["work_status"] != "done"
            or row["delivery_status"] != "delivered" or not retired(root, None, work)
            or record.get("angle_ref") != card["angle_ref"]):
        return None
    evidence = record.get("evidence", {})
    relative = Path("交付") / f"{work}-{flow}" / "成品清单.json"
    if evidence.get("manifest") != relative.as_posix():
        return None
    try:
        project = root.resolve()
        manifest = publish_archive.confined(project / "交付", project / relative)
        data, digest = publish_archive.read_json(manifest)
        if digest != evidence.get("manifest_sha256"):
            return None
        variant, files = publish_archive.manifest_files(data)
        previous_cards = [files[name][1] for name in variant["card_order"]]
    except (OSError, ValueError, TypeError, KeyError):
        return None
    findings = [item["detail"].strip() for item in record.get("findings", [])
                if item.get("state") == "fail" and isinstance(item.get("detail"), str)
                and item["detail"].strip()]
    if findings:
        return {"source_work": work, "manifest": relative.as_posix(), "manifest_sha256": digest,
                "round": 1, "previous_manifest_sha256": digest, "previous_card_sha256": previous_cards,
                "findings": findings}
    return None


def task_payload(card, brief, plan_ref, attempt):
    flow = card["flow"]
    return {
        "flow": flow, "planning_work": plan_ref, "title": card["title"], "angle_ref": card["angle_ref"],
        "format": "image_note" if "image_note" in card["formats"] else "article",
        "request_id": f"{flow}-C03-{attempt}" if attempt else None,
        "score": card["score"], "score_detail": card.get("score_detail", {}),
        "priority_score": card.get("priority_score"), "priority_detail": card.get("priority_detail"),
        "topic_type": card.get("topic_type"), "event_context": card.get("event_context"),
        "member_titles": card.get("member_titles", []),
        "news_value": card.get("news_value"),
        "editorial_focus": card.get("editorial_focus"),
        "reporting_publisher": card.get("reporting_publisher"),
        "handoff_until": card["handoff_until"], "brief": brief, "audience_scope": card["audience_scope"],
        "audience": card["audience"], "angle": card["angle"], "evidence": card["evidence"],
        "editorial_priority": card.get("editorial_priority", selection.launch_priority.STANDARD),
        **({"major_launch": card["major_launch"]} if "major_launch" in card else {}),
    }


def run(root, home, now, action, flow=None, work=None):
    project = ProjectGate(root).state()
    if project["mode"] != "running":
        return {"status": "paused"}
    graphic_state = read_json(root / PAUSE_FILE, {})
    if graphic_state.get("pausedAt"):
        return {"status": "paused", "scope": "graphic", "items": []}
    held_works = set(graphic_state.get("heldWorks", []))
    if flow and retired(root, flow, work):
        return {"status": "withdrawn"}
    revision, slots = planning.live_pool(root, now)
    qualified = {card["flow"]: card for card in planning.eligible_cards(slots, now, project["lastResetAt"])
                 if set(card["formats"]) & {"article", "image_note"}}
    if flow and flow not in qualified:
        return {"status": "not_eligible", "pool_revision": revision}
    rework_records = {(row["flow_ref"], row["work_ref"]): row
                      for row in read_json(root / REWORK_REGISTER, {}).get("records", [])
                      if row.get("status") == "REWORK_REQUIRED"
                      and row.get("publish_state") == "FROZEN_NOT_SUBMITTED"
                      and row.get("order_control", {}).get("new_order_status") == "NOT_CREATED"}
    ids = planning.harness_ids(home, root, include_graphic=True)
    plans, graphics = {}, defaultdict(list)
    reset = project["lastResetAt"]
    reset_ms = selection.timestamp(reset).timestamp() * 1000 if reset else 0
    with closing(sqlite3.connect((home / "coordination.sqlite").resolve().as_uri() + "?mode=ro",
                                uri=True, timeout=4)) as db:
        db.row_factory = sqlite3.Row
        for row in call_rows(db, root, ids["topics"], ids["planning"]):
            tag = PLAN_TAG.match(row["title"])
            if tag:
                plans[tag[1]] = row
        for row in call_rows(db, root, ids["control"], ids["article"]):
            tag = GRAPHIC_TAG.match(row["title"])
            if tag and row["created_at"] >= reset_ms:
                graphics[tag[1]].append(row)
    ready, excluded = [], []
    in_flight = sum(row["status"] == "open" for rows in graphics.values() for row in rows)
    for key, plan in plans.items():
        if flow and key != flow:
            continue
        card = qualified.get(key)
        if not card or retired(root, key):
            excluded.append({"flow": key, "planning_work": plan["work_ref"], "reason": "not_eligible"})
            continue
        delivered = plan["delivered_at"]
        valid_plan = delivered and (not reset or delivered / 1000 > selection.timestamp(reset).timestamp())
        brief = planning.brief_receipt(plan, card, home=home, root=root) if valid_plan else None
        if not brief:
            excluded.append({"flow": key, "planning_work": plan["work_ref"], "reason": "no_accepted_brief"})
            continue
        previous = graphics[key]
        issued = next((row for row in previous if row["work_ref"] == work), None)
        if action == "verify":
            if not issued or issued["status"] != "open" or issued is not previous[-1]:
                return {"status": "not_assigned", "pool_revision": revision}
            item = task_payload(card, brief, plan["work_ref"], None)
            if (len(previous) == MAX_ATTEMPTS and previous[-2]["status"] == "done"
                    and retired(root, None, previous[-2]["work_ref"])):
                rework = approved_rework(root, card, previous[-2], rework_records)
                if not rework:
                    return {"status": "rework_evidence_invalid", "pool_revision": revision}
                item["rework"] = rework
            return {"status": "ready", "pool_revision": revision,
                    "item": {**item, "assignment_created_at": issued["created_at"]}}
        attempt = next_attempt(previous, held_works, root, key)
        if attempt:
            ready.append(task_payload(card, brief, plan["work_ref"], attempt))
        elif len(previous) == 1:
            rework = approved_rework(root, card, previous[0], rework_records)
            if rework:
                ready.append({**task_payload(card, brief, plan["work_ref"], MAX_ATTEMPTS), "rework": rework})
    if action == "verify":
        return {"status": "no_accepted_brief", "pool_revision": revision}
    ready.sort(key=cadence.order)
    day_start = cadence.day_start_ms(now, reset)
    started = {key for key, group in graphics.items() if any(row["created_at"] >= day_start for row in group)}
    major_started = any(key in qualified and not selection.launch_priority.rank(qualified[key]) for key in started)
    selected = cadence.allot(ready, started, major_started, max(0, MAX_QUEUE - in_flight), DAILY_LIMIT)
    common = {"status": "ready" if selected else "waiting",
              "pool_revision": revision, "waiting": len(ready), "in_flight": in_flight,
              "started_today": len(started), "daily_limit": DAILY_LIMIT, "concurrent_limit": MAX_QUEUE}
    if action == "status":
        return dict(common, waiting_briefs=[
            {key: item[key] for key in ("flow", "title", "planning_work", "format", "request_id",
                                        "editorial_priority")}
            for item in ready], excluded=excluded,
            graphic_works=[{"flow": key, "work": row["work_ref"], "status": row["status"],
                            "delivery": row["delivery_status"]}
                           for key, group in graphics.items() for row in group
                           if not retired(root, key, row["work_ref"])])
    fields = ("flow", "title", "planning_work", "angle_ref", "format", "request_id", "handoff_until",
              "editorial_priority", "major_launch", "score", "rework")
    return dict(common, items=[{key: item[key] for key in fields if key in item} for item in selected])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("batch", "status", "verify"))
    parser.add_argument("--flow")
    parser.add_argument("--work")
    args = parser.parse_args(argv)
    if args.action == "verify" and (not args.flow or not re.fullmatch(r"W\d+", args.work or "")):
        parser.error("verify 需要 --flow 和 --work")
    try:
        result = run(planning.ROOT, planning.HARNESS_HOME, datetime.now(timezone.utc),
                     args.action, args.flow, args.work)
        print(selection.encode(result))
    except (OSError, KeyError, TypeError, ValueError, sqlite3.Error) as error:
        print(selection.encode({"status": "blocked", "reason": str(error)}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
