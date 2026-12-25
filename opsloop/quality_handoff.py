"""List delivered work ready for an internal Harness quality review."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import re
import sqlite3
import sys

from . import content_expiry, editorial_cadence as cadence, graphic_handoff, hot_topics, planning_handoff, publish_archive
from .production_receipt import graphic_works
from .project_control import PROJECT, ProjectGate, read_json
from .quality_receipt import REVIEW_TITLE, ROLE_NAMES, SOURCE_TITLE, delivered, source_for, source_package, truncated_receipt
from .resilience import RECOVERABLE_FAULTS, Resilience

MAX_IN_FLIGHT = cadence.QUALITY_CONCURRENT


def candidates(db, matches, root, active_flows, reset, cards=None, *, now=None):
    now = now or datetime.now(timezone.utc)
    deadlines = content_expiry.flow_deadlines(root, ProjectGate(root).state()["lastResetAt"])
    cards = cards or {}
    reviews = {}
    in_flight = 0
    for row in graphic_works(db, matches, root, role="quality"):
        if tag := REVIEW_TITLE.match(row["title"]):
            if reset and row["created_at"] / 1000 <= reset.timestamp():
                continue
            reviews.setdefault(tag.groups(), []).append(row)
            if row["status"] == "open":
                flow, work = tag.groups()
                package = source_package(db, matches, root, row, flow, work, reset)
                in_flight += bool(package and not content_expiry.review_expired(flow, deadlines, package, now))

    ready = []
    can_read_error = any(column[1] == "error_json" for column in db.execute("PRAGMA table_info(works)"))
    held = set(read_json(root / graphic_handoff.PAUSE_FILE, {}).get("heldWorks", []))
    for media in ("article", "video"):
        latest = set()
        for row in graphic_works(db, matches, root, role=media):
            work = row["work_ref"]
            tag = SOURCE_TITLE.match(row["title"])
            if (not tag or not re.fullmatch(r"W\d+", work) or not delivered(row)
                    or work in held or graphic_handoff.retired(root, tag[1], work)):
                continue
            flow = tag[1]
            if flow not in active_flows or flow in latest:
                continue
            latest.add(flow)
            previous = [review for review in reviews.get((flow, work), [])
                        if review["created_at"] >= row["delivered_at"]]
            retry = (len(previous) == 1 and delivered(previous[0])
                     and truncated_receipt(previous[0]["result_summary"]))
            if (len(previous) == 1 and previous[0]["work_status"] == "failed"
                    and previous[0]["status"] in {"failed", "stopped"} and can_read_error):
                error = db.execute("SELECT error_json FROM works WHERE work_ref=?",
                                   (previous[0]["work_ref"],)).fetchone()
                retry = bool(error and Resilience._fault(
                    "failed", error[0], previous[0]["result_summary"]) in RECOVERABLE_FAULTS)
            if previous and not retry:
                continue
            package = source_for(root, row, flow, reset, media)
            if not package:
                continue
            if content_expiry.review_expired(flow, deadlines, package, now):
                continue
            digest = package["sha256"]
            priority = package["editorial_priority"]
            item = {"flow": flow, "source_work": work, "title": package["title"],
                    "manifest": package["manifest"], "package_sha256": digest,
                    "editorial_priority": priority,
                    "request_id": f"{flow}-C05-{work}-{digest}" + (f"-retry-{previous[0]['work_ref']}" if retry else ""),
                    "goal_title": f"[{flow} 内部质检] ReviewContentVariant｜{work}｜{package['title']}"}
            card = {"score": 0, **cards.get(flow, {}), "editorial_priority": priority}
            ready.append((cadence.hot_priority(card), -hot_topics.rank_score(card), row["delivered_at"], work, item))

    ready.sort(key=lambda entry: entry[:4])
    items = [entry[4] for entry in ready[:max(0, MAX_IN_FLIGHT - in_flight)]]
    return {"status": "ready" if items else "waiting", "project_id": PROJECT,
            "in_flight": in_flight, "waiting": len(ready), "items": items}


def batch(root, home, now):
    state = ProjectGate(root).state()
    if state["mode"] != "running":
        return {"status": "paused", "items": []}
    reset_at = state["lastResetAt"]
    reset = publish_archive.aware_time(reset_at) if reset_at else None
    matches = planning_handoff.harness_roles(home, root, ROLE_NAMES)
    if not {"control", "quality"} <= matches.keys() or not {"article", "video"} & matches.keys():
        raise ValueError("所需总控、质检或制作角色未匹配")
    _, pool = planning_handoff.live_pool(root, now)
    cards = {planning_handoff.flow_for(card, reset_at): card for slot in pool for card in slot["angles"]}
    active = set(cards)
    uri = (home / "coordination.sqlite").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=4)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        result = candidates(db, matches, root, active, reset, cards, now=now)
    if ProjectGate(root).state() != state:
        return {"status": "paused", "items": []}
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("batch",))
    parser.parse_args(argv)
    try:
        result = batch(planning_handoff.ROOT, planning_handoff.HARNESS_HOME, datetime.now(timezone.utc))
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        print(json.dumps({"status": "blocked", "reason": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
