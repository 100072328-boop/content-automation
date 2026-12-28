"""Apply version-bound source audit withdrawals from completed B03 work."""
from contextlib import closing
from datetime import timedelta
import json
import re
import sqlite3

from . import auto_topic_review, analyzer, candidate_review, planning_handoff, selection


TITLE = re.compile(r"^\[(FLOW-\d{8}-\d{16}) 原发证据核验\]")
PREFIX = "原发复核回执 "


def withdrawal_requests(receipt, card, ledger):
    """Only revoke exact, currently approved constituent review versions."""
    if receipt.get("flow") != card["flow"] or receipt.get("angle_ref") != card["angle_ref"]:
        return []
    members = set(card.get("member_angle_refs", [card["angle_ref"]]))
    requests = []
    for item in receipt.get("withdraw", []):
        key, version = item["angle_id"], item["version"]
        if not isinstance(key, str):
            continue
        if key not in ledger:
            # Some receipts use the displayed member ID without its version suffix.
            key = key.removeprefix("rss-angle-")
        history = ledger.get(key, [])
        if (type(version) is not int or not history or history[-1]["status"] != "approved"
                or history[-1]["version"] != version
                or history[-1]["angle"]["angle_ref"] not in members):
            continue
        reason = candidate_review.required_text(item["reason"], "原发复核撤回依据", 500)
        source = candidate_review.https(item["source_url"])
        requests.append((key, version, f"{reason} 原文 {source}"))
    return requests


def sync(root, home, now, reset):
    roles = planning_handoff.harness_roles(home, root, {
        "跨行业内容总控bot": "control", "跨行业内容分析bot": "analysis"})
    if set(roles) != {"control", "analysis"}:
        raise ValueError("原发复核角色未匹配")
    start = now - timedelta(hours=36)
    if reset:
        start = max(start, selection.timestamp(reset))
    uri = (home / "coordination.sqlite").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=4)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""SELECT w.work_ref,w.title,c.result_summary
            FROM works w JOIN calls c ON c.child_work_id=w.work_id AND c.callee_bot_id=w.bot_id
            JOIN works parent ON parent.work_id=c.parent_work_id AND parent.bot_id=c.caller_bot_id
            WHERE w.bot_id=? AND c.caller_bot_id=? AND w.workspace_dir=? AND parent.workspace_dir=?
              AND w.status='done' AND c.status='done' AND c.delivery_status='delivered'
              AND w.visibility='direct' AND c.visible_scope='direct' AND w.privacy_scoped=0
              AND parent.visibility='direct'
              AND parent.privacy_scoped=0 AND w.parent_work_id=parent.work_id
              AND w.created_at>? AND w.title LIKE '% 原发证据核验]%'
              AND c.result_summary LIKE ? ORDER BY w.created_at""",
            (roles['analysis'][0], roles['control'][0], str(root), str(root),
             int(start.timestamp()*1000), PREFIX+'%')).fetchall()
    if not rows:
        return 0
    ledger = candidate_review.load_ledger(selection.store_root(root) / "data/b03-reviews/reviews.json")
    _, slots = planning_handoff.live_pool(root, now)
    cards = {planning_handoff.flow_for(card, reset): card
             for slot in slots for card in slot["angles"]}
    applied = 0
    processed = set()
    for row in rows:
        match = TITLE.match(row["title"] or "")
        if not match or match[1] not in cards:
            continue
        try:
            receipt = json.loads(row["result_summary"].splitlines()[0].removeprefix(PREFIX))
            requests = withdrawal_requests(receipt, dict(cards[match[1]], flow=match[1]), ledger)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        for key, version, reason in requests:
            if (key, version) in processed:
                continue
            auto_topic_review.editorial_command(analyzer.BASE, "review-revoke", key,
                "--expected-version", str(version), "--reviewer", f"B03 原发核验 {row['work_ref']}", "--reason", reason)
            processed.add((key, version))
            applied += 1
    return applied
