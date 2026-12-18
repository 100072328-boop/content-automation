"""Read-only selection-to-planning bridge for the Harness project bots."""
import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import sys

from . import editorial_cadence as cadence, selection
from .project_control import ProjectGate

ROOT = selection.ROOT
PROJECT = selection.PROJECT
HARNESS_HOME = Path.home() / ".dsh/bot"
BEIJING = timezone(timedelta(hours=8))
MAX_ATTEMPTS = 2
BATCH_SIZE = cadence.PLANNING_DAILY
FINISHED_STATUSES = {"done", "failed", "stopped"}
ROLE_NAMES = {
    "跨行业内容总控bot": "control",
    "跨行业内容选题bot": "topics",
    "跨行业内容策划bot": "planning",
}
FLOW_PATTERN = re.compile(r"^\[(FLOW-\d{8}-\d{16}) (?:自动选题交接|策划直交)\]")


def live_pool(root, now):
    storage = selection.store_root(root)
    path = storage / "data/selection" / f"{PROJECT}.sqlite"
    source = storage / "data/b03-handoff" / f"{PROJECT}.json"
    if not path.is_file() or not source.is_file():
        return 0, []
    with closing(selection.connect(path, readonly=True)) as db:
        revision, _, fingerprint, _, state = selection.latest(db)
    incoming, current = selection.read_snapshot(source, PROJECT, "live", now, omit_stale_approvals=True)
    if not fingerprint or current != fingerprint:
        return revision, []
    return revision, selection.current_slots(state, incoming, now).get("active", [])


def eligible_cards(slots, now, reset_at):
    for slot in slots:
        for card in sorted(slot["angles"], key=selection.angle_rank):
            try:
                evidence = card["evidence"]
                published = [selection.timestamp(fact["source_published_at"]) for fact in evidence
                             if fact.get("source_published_at")]
                baseline = selection.timestamp(card["score_detail"]["freshness"]["basis"])
                reviewed = selection.timestamp(card["precheck"]["reviewed_at"])
                if reset_at and reviewed <= selection.timestamp(reset_at):
                    continue
                if len(published) != len(evidence) or not published or not all(
                        now - timedelta(hours=24) <= value <= now for value in [baseline, *published]):
                    continue
                deadline = selection.timestamp(card["valid_until"])
            except (KeyError, ValueError, TypeError):
                continue
            if deadline <= now:
                continue
            deadline = min(deadline, min(baseline, *published) + timedelta(hours=24))
            yield {**card, "flow": flow_for(card, reset_at),
                   "handoff_until": deadline.isoformat(),
                   "source_published_at": min(published).isoformat()}
            break


def flow_for(card, reset_at):
    baseline = selection.timestamp(card["score_detail"]["freshness"]["basis"])
    identity = f'{PROJECT}:{card["angle_ref"]}:{reset_at or ""}'
    unique = int.from_bytes(sha256(identity.encode()).digest()[:8], "big") % 10**16
    date = baseline.astimezone(BEIJING).strftime("%Y%m%d")
    return f"FLOW-{date}-{unique:016d}"


def harness_ids(home, root, *, include_graphic=False):
    names = {**ROLE_NAMES, "跨行业内容图文bot": "article"} if include_graphic else ROLE_NAMES
    matches = harness_roles(home, root, names)
    if matches.keys() != set(names.values()):
        raise ValueError("所需项目 Bot 未匹配")
    return {role: item[0] for role, item in matches.items()}


def harness_roles(home, root, names):
    data = json.loads((home / "state.json").read_text(encoding="utf-8"))
    matches = {}
    for bot in data["bots"].values():
        if not bot.get("workDir") or bot.get("hidden") or bot.get("private"):
            continue
        role = names.get(re.sub(r"\s+", "", bot.get("name", "").casefold()))
        if role and Path(bot["workDir"]).expanduser().resolve() == root:
            if role in matches:
                raise ValueError("项目存在同名 Bot，请先核对角色")
            matches[role] = (bot["id"], bot["name"], bot.get("createdAt", 0))
    return matches


def history(home, root, day_start):
    ids = harness_ids(home, root)
    uri = (home / "coordination.sqlite").resolve().as_uri() + "?mode=ro"
    flows = {}
    with closing(sqlite3.connect(uri, uri=True, timeout=4)) as db:
        for title, status, destination, created_at in db.execute("""
            SELECT w.title, w.status, w.bot_id, w.created_at FROM works w
            JOIN calls c ON c.child_work_id=w.work_id AND c.callee_bot_id=w.bot_id
            WHERE w.workspace_dir=? AND COALESCE(w.privacy_scoped,0)=0
              AND ((c.caller_bot_id=? AND w.bot_id=?) OR (c.caller_bot_id=? AND w.bot_id=?))
              AND (w.title LIKE '%自动选题交接]%' OR w.title LIKE '%策划直交]%')
            ORDER BY w.created_at
        """, (str(root), ids["control"], ids["topics"], ids["topics"], ids["planning"])):
            match = FLOW_PATTERN.match(title or "")
            if match:
                flow = flows.setdefault(match[1], {"topics": [], "planning": [], "started_today": False})
                flow["topics" if destination == ids["topics"] else "planning"].append(status)
                flow["started_today"] |= created_at >= day_start
    return flows


def ready_cards(cards, prior):
    selected = set()

    for card in sorted(cards, key=cadence.order):
        flow = card["flow"]
        chain = prior.get(flow, {"topics": [], "planning": []})
        if flow in selected:
            continue
        if chain["planning"] or len(chain["topics"]) >= MAX_ATTEMPTS:
            continue
        if any(status not in FINISHED_STATUSES for status in chain["topics"]):
            continue
        selected.add(flow)
        yield card, len(chain["topics"]) + 1


def select_next(cards, prior):
    return next(ready_cards(cards, prior), (None, None))


def run(root, home, now, requested=None, *, batch=False):
    project = ProjectGate(root).state()
    if project["mode"] != "running":
        return {"status": "paused"}
    revision, slots = live_pool(root, now)
    cards = sorted(eligible_cards(slots, now, project["lastResetAt"]), key=selection.launch_priority.rank)
    prior = history(home, root, cadence.day_start_ms(now, project["lastResetAt"]))
    if requested is None:
        active = [card["flow"] for card in cards
                  if any(status not in FINISHED_STATUSES
                         for role in ("topics", "planning")
                         for status in prior.get(card["flow"], {}).get(role, []))]
        started = {flow for flow, chain in prior.items() if chain["started_today"]}
        major_started = any(card["flow"] in started and not selection.launch_priority.rank(card)
                            for card in cards)
        ready = list(ready_cards(cards, prior))
        if active:
            ready = [(card, attempt) for card, attempt in ready if not selection.launch_priority.rank(card)]
        allotment = cadence.allot((card for card, _ in ready), started, major_started,
                                   max(0, BATCH_SIZE - len(active)), BATCH_SIZE)
        attempts = {card["flow"]: attempt for card, attempt in ready}
        if not allotment:
            return {"status": "handoff_in_progress" if active else "no_eligible_topic",
                    "pool_revision": revision, "started_today": len(started), "daily_limit": BATCH_SIZE}
        items = [ready_payload(card, attempts[card["flow"]], revision, prior) for card in allotment]
        if batch:
            return {"status": "ready", "project_id": PROJECT, "pool_revision": revision,
                    "batch_size": BATCH_SIZE, "started_today": len(started), "daily_limit": BATCH_SIZE,
                    "items": items}
        return items[0]
    else:
        card = next((item for item in cards if item["flow"] == requested), None)
        attempt = len(prior.get(requested, {}).get("topics", []))
    if card is None:
        return {"status": "no_eligible_topic", "pool_revision": revision}
    return ready_payload(card, attempt, revision, prior)


def ready_payload(card, attempt, revision, prior):
    fields = ("flow", "title", "angle_ref", "audience", "business_question", "angle", "formats", "score",
              "source_published_at", "handoff_until")
    payload = {key: card[key] for key in fields}
    payload["evidence"] = [{key: fact[key] for key in ("claim_ref", "source_url", "source_locator",
                                                      "claim", "status", "use_scope") if key in fact}
                           for fact in card["evidence"]]
    payload["precheck"] = card["precheck"]["review_ref"]
    payload["editorial_priority"] = card.get("editorial_priority", selection.launch_priority.STANDARD)
    if "major_launch" in card:
        payload["major_launch"] = card["major_launch"]
    return {"status": "ready", "project_id": PROJECT, "pool_revision": revision, "attempt": attempt,
            "already_delivered": bool(prior.get(card["flow"], {}).get("planning")), "topic": payload}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("next", "batch", "verify"))
    parser.add_argument("--flow")
    args = parser.parse_args(argv)
    if (args.action == "verify") != bool(args.flow):
        parser.error("verify 需要提供 --flow")
    try:
        print(selection.encode(run(ROOT, HARNESS_HOME, datetime.now(timezone.utc), args.flow,
                                   batch=args.action == "batch")))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        print(selection.encode({"status": "blocked", "reason": str(error)}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
