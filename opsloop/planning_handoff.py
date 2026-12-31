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

from . import editorial_cadence as cadence, hot_topics, selection
from .project_control import LIVE_ROOT, PUBLISH_RUNTIME, ProjectGate

ROOT = selection.ROOT
PROJECT = selection.PROJECT
HARNESS_HOME = Path.home() / ".dsh/bot"
BEIJING = timezone(timedelta(hours=8))
MAX_ATTEMPTS = 2
BATCH_SIZE = 5
RESULT_SUMMARY_LIMIT = 2000
RESULT_FILE_LIMIT = 128 * 1024
BRIEF_PREFIX = "策划回执 "
RETRY_PREFIX = "策划程序重试 "
LEGACY_VALIDATION_ERROR = "专业评分缺少逐维分值或具体依据"
RESULT_FILE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.txt")
FINISHED_STATUSES = {"done", "failed", "stopped"}
ROLE_NAMES = {
    "跨行业内容总控bot": "control",
    "跨行业内容选题bot": "topics",
    "跨行业内容策划bot": "planning",
}
FLOW_PATTERN = re.compile(r"^\[(FLOW-\d{8}-\d{16}) (?:自动选题交接|策划直交)\]")


def live_pool_state(root, now):
    """Return the verified current pool, or None when its source cannot be matched."""
    storage = selection.store_root(root)
    path = storage / "data/selection" / f"{PROJECT}.sqlite"
    source = storage / "data/b03-handoff" / f"{PROJECT}.json"
    if not path.is_file() or not source.is_file():
        return 0, None
    with closing(selection.connect(path, readonly=True)) as db:
        revision, _, fingerprint, _, state = selection.latest(db)
    incoming, current = selection.read_snapshot(source, PROJECT, "live", now, omit_stale_approvals=True)
    if not fingerprint or current != fingerprint:
        return revision, None
    return revision, selection.current_slots(state, incoming, now)


def live_pool(root, now):
    revision, state = live_pool_state(root, now)
    return revision, (state or {}).get("active", [])


def handoff_window(card):
    evidence = card["evidence"]
    published = [selection.timestamp(fact["source_published_at"]) for fact in evidence
                 if fact.get("source_published_at")]
    baseline = selection.timestamp(card["score_detail"]["freshness"]["basis"])
    if len(published) != len(evidence) or not published:
        raise ValueError("无法核实全部原发时间")
    deadline = selection.timestamp(card["valid_until"])
    if "editorial_decision" not in card:
        deadline = min(deadline, min(baseline, *published) + timedelta(hours=24))
    return published, baseline, deadline


def eligible_cards(slots, now, reset_at):
    for slot in slots:
        for card in sorted(slot["angles"], key=selection.angle_rank):
            try:
                published, baseline, deadline = handoff_window(card)
                reviewed = selection.timestamp(card["precheck"]["reviewed_at"])
                if reset_at and reviewed <= selection.timestamp(reset_at):
                    continue
                if card.get("editorial_required") and not cadence.qualified(card):
                    continue
                start = baseline if "editorial_decision" in card else now - timedelta(hours=24)
                if not all(value <= now and ("editorial_decision" in card or value >= start)
                           for value in [baseline, *published]):
                    continue
            except (KeyError, ValueError, TypeError):
                continue
            if deadline <= now:
                continue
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


def full_handoff_result(home, result_ref, summary):
    """Read a complete Harness result only when it extends the exact stored summary."""
    if not result_ref or not RESULT_FILE.fullmatch(result_ref):
        return None
    path = home / "handoff-results" / result_ref
    try:
        if path.is_symlink() or not path.is_file():
            return None
        with path.open(encoding="utf-8", newline="") as result:
            full = result.read(RESULT_FILE_LIMIT + 1)
    except (OSError, UnicodeError):
        return None
    if not len(summary) < len(full) <= RESULT_FILE_LIMIT or not full.startswith(summary):
        return None
    return full


def full_brief_line(home, result_ref, summary):
    full = full_handoff_result(home, result_ref, summary)
    if full is None:
        return None
    lines = full.rstrip().splitlines()
    if lines[-1].startswith(BRIEF_PREFIX) and sum(line.startswith(BRIEF_PREFIX) for line in lines) == 1:
        return lines[-1]
    return None


def planning_record(root, flow):
    if not isinstance(flow, str) or not re.fullmatch(r"FLOW-\d{8}-\d{16}", flow):
        raise ValueError("策划回执流程编号无效")
    return root / "data/editorial-copy/plans" / f"{flow}.json"


def plan_fingerprint(card):
    identity = {key: card.get(key) for key in (
        "flow", "angle_ref", "title", "audience", "business_question", "angle", "formats", "source_published_at",
        "handoff_until", "editorial_focus", "reporting_publisher", "event_context")}
    identity.update({key: card[key] for key in ("account", "platform") if card.get(key)})
    if decision := card.get("editorial_decision"):
        identity["editorial_brief"] = {key: decision[key] for key in (
            "motivation", "insight", "stakes", "discussion", "differentiation", "unverified", "boundary", "needs_test")}
    keys = ("claim_ref", "claim", "status", "use_scope", "source_url", "source_locator", "source_sha256",
            "source_published_at", "publisher", "verification_basis")
    identity["evidence"] = [{key: fact.get(key) for key in keys} for fact in card["evidence"]]
    return sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def plan_receipt(path, record, topic):
    decision = {"pass": "接单", "defer": "暂缓", "reject": "退回"}[record["decision"]]
    receipt = {"schema": 2, "decision": decision, "title": topic["title"], "flow": topic["flow"],
               "brief_sha256": sha256(path.read_bytes()).hexdigest()}
    if focus := topic.get("editorial_focus"):
        receipt["focus_claim_ref"] = focus["claim_ref"]
    if decision != "接单":
        receipt["reason"] = record["reason"][:220]
    return receipt


def load_plan_record(root, receipt, *, flow, card=None):
    if receipt.get("schema") != 2 or receipt.get("flow") != flow:
        return None
    try:
        path = planning_record(root, flow)
        if path.is_symlink():
            return None
        with path.open("rb") as handle:
            raw = handle.read(RESULT_FILE_LIMIT + 1)
        if len(raw) > RESULT_FILE_LIMIT or sha256(raw).hexdigest() != receipt.get("brief_sha256"):
            return None
        record = json.loads(raw)
        if record["schema"] != 2 or {"pass": "接单", "defer": "暂缓", "reject": "退回"}.get(
                record["decision"]) != receipt["decision"]:
            return None
        if record["decision"] == "pass":
            reviews = record.get("reviews") or []
            if not reviews or reviews[-1].get("facts") != "pass" or reviews[-1].get("verdict") != "pass":
                return None
        if card is not None and record["input"] != plan_fingerprint(card):
            return None
        return record
    except (OSError, KeyError, TypeError, ValueError):
        return None


def brief_receipt(row, card, *, home=None, root=ROOT):
    if (row["status"], row["work_status"], row["delivery_status"]) != ("done", "done", "delivered"):
        return None
    summary = row["result_summary"] or ""
    lines = summary.strip().splitlines()
    if not lines:
        return None
    line = lines[0]
    if home is not None and len(summary) == RESULT_SUMMARY_LIMIT:
        line = full_brief_line(home, row["result_ref"], summary) or line
    focus = card.get("editorial_focus") or {}
    focus_required = focus.get("plan_required") is True
    line_limit = 1000
    if line.startswith(BRIEF_PREFIX):
        try:
            receipt = json.loads(line.removeprefix(BRIEF_PREFIX))
            if receipt["decision"] != "接单" or receipt["title"] != card["title"]:
                return None
            if focus_required and receipt.get("focus_claim_ref") != focus["claim_ref"]:
                return None
            if receipt.get("schema") == 2:
                record = load_plan_record(root, receipt, flow=card["flow"], card=card)
                brief = record["brief"] if record else None
                line_limit = 4500
            else:
                brief = receipt["brief"]
        except (KeyError, ValueError, TypeError):
            return None
    elif (not focus_required and lines[0] == "接单"
          and any(f'《{card["title"]}》' in line and card["angle_ref"] in line for line in lines)):
        brief = [line.removeprefix("- ") for line in lines
                 if re.match(r"^- (?:内部小简报)?第 [1-5] 行：", line)]
    else:
        return None
    if (not isinstance(brief, list) or not 3 <= len(brief) <= 5
            or any(not isinstance(line, str) or not 0 < len(line.strip()) <= line_limit for line in brief)):
        return None
    return brief


def history(home, root, day_start):
    ids = harness_ids(home, root)
    uri = (home / "coordination.sqlite").resolve().as_uri() + "?mode=ro"
    flows = {}
    with closing(sqlite3.connect(uri, uri=True, timeout=4)) as db:
        db.row_factory = sqlite3.Row
        for row in db.execute("""
            SELECT w.title, w.status AS work_status, w.bot_id, w.created_at,
                   c.status, c.delivery_status, c.delivered_at, c.result_summary,
                   CASE WHEN c.result_ref=w.result_ref AND c.result_summary=w.result_summary
                        THEN c.result_ref END AS result_ref,
                   (c.visible_scope='direct' AND w.visibility='direct' AND parent.visibility='direct'
                    AND parent.workspace_dir=w.workspace_dir AND parent.privacy_scoped=0
                    AND w.parent_work_id=parent.work_id) AS formal_receipt
            FROM works w JOIN calls c ON c.child_work_id=w.work_id AND c.callee_bot_id=w.bot_id
            LEFT JOIN works parent ON parent.work_id=c.parent_work_id AND parent.bot_id=c.caller_bot_id
            WHERE w.workspace_dir=? AND COALESCE(w.privacy_scoped,0)=0
              AND ((c.caller_bot_id=? AND w.bot_id=?) OR (c.caller_bot_id=? AND w.bot_id=?))
              AND (w.title LIKE '%自动选题交接]%' OR w.title LIKE '%策划直交]%')
            ORDER BY w.created_at
        """, (str(root), ids["control"], ids["topics"], ids["topics"], ids["planning"])):
            match = FLOW_PATTERN.match(row["title"] or "")
            if match:
                flow = flows.setdefault(match[1], {"topics": [], "planning": [], "started_today": False,
                                                  "planning_receipts": [], "topic_created": [], "unfinished": False})
                role = "topics" if row["bot_id"] == ids["topics"] else "planning"
                flow[role].append(row["work_status"])
                if role == "topics":
                    flow["topic_created"].append(row["created_at"])
                flow["started_today"] |= row["created_at"] >= day_start
                flow["unfinished"] |= (row["work_status"] not in FINISHED_STATUSES
                                       or row["status"] not in FINISHED_STATUSES)
                if (role == "planning" and row["formal_receipt"]
                        and row["title"].startswith(f"[{match[1]} 策划直交]【真实内部策划】")):
                    flow["planning_receipts"].append(dict(row))
    return flows


def historical_cards(root, flows, reset_at):
    """Recover the original topic version even after it leaves the current pool."""
    remaining = set(flows)
    found = {}
    path = selection.store_root(root) / "data/selection" / f"{PROJECT}.sqlite"
    if not remaining or not path.is_file():
        return found
    with closing(selection.connect(path, readonly=True)) as db:
        for raw, in db.execute("SELECT state FROM snapshots ORDER BY pool_revision DESC"):
            state = json.loads(raw)
            for category in ("active", "backups"):
                for slot in state.get(category, []):
                    for card in slot["angles"]:
                        try:
                            flow = flow_for(card, reset_at)
                            _, _, deadline = handoff_window(card)
                        except (KeyError, ValueError, TypeError):
                            continue
                        if flow in remaining:
                            found[flow] = {**card, "handoff_until": deadline.isoformat()}
                            remaining.remove(flow)
            if not remaining:
                break
    return found


def event_already_submitted(cards, worker, *, ignore_job_id=None):
    """A submitted event keeps its editorial place even if its consolidated version changes."""
    from . import xhs_schedule as schedule
    refs, events = set(), set()
    for intent in schedule.intents(worker):
        if intent["job_id"] == ignore_job_id:
            continue
        attempt = schedule.read_optional(worker / schedule.ATTEMPTS / f'{intent["job_id"]}.json')
        if not attempt or (attempt["status"] == "BLOCKED_BEFORE_SUBMIT" and not attempt.get("consumed")):
            continue
        daily = intent.get("daily_selection") or {}
        if daily.get("event_id"):
            events.add(daily["event_id"])
        refs.update(daily.get("member_angle_refs", []))
        delivery = intent.get("delivery") or {}
        try:
            manifest_path = (worker / delivery["manifest"]).resolve(strict=True)
            if not manifest_path.is_relative_to(worker.resolve()):
                continue
            raw = manifest_path.read_bytes()
            if sha256(raw).hexdigest() == delivery["package_sha256"]:
                refs.add(json.loads(raw)["package_manifest"]["inputs"]["angle_ref"])
        except (OSError, KeyError, ValueError, TypeError):
            continue
    blocked = set()
    for card in cards:
        context = card.get("event_context")
        if not hot_topics.valid_context(context):
            continue
        if (hot_topics.identity(context) in events or card["angle_ref"] in refs
                or refs.intersection(card.get("member_angle_refs", []))):
            blocked.add(card["flow"])
    return blocked


def publication_event_status(root, angle_ref, now, job_id=None):
    """Check event versions against the verified handoff and already submitted jobs."""
    workspace = LIVE_ROOT if root == PUBLISH_RUNTIME else root
    path = selection.store_root(workspace) / "data/b03-handoff" / f"{PROJECT}.json"
    if not path.is_file():
        return None
    incoming, _ = selection.read_snapshot(path, PROJECT, "live", now, omit_stale_approvals=True)
    for angle in incoming["angles"]:
        refs = angle.get("member_angle_refs", [])
        if angle_ref == angle["angle_ref"]:
            if not hot_topics.valid_context(angle.get("event_context")):
                return None
            worker = PUBLISH_RUNTIME if workspace == LIVE_ROOT else root
            candidate = dict(angle, flow=angle_ref)
            if event_already_submitted([candidate], worker, ignore_job_id=job_id):
                return "EVENT_ALREADY_SUBMITTED"
            return None
        if angle_ref in refs or (
                angle_ref.startswith("event-angle-") and refs
                and angle_ref.split("@", 1)[0] == angle["angle_ref"].split("@", 1)[0]):
            return "EVENT_SUPERSEDED"
    return None


def daily_allocation(root, cards, prior, now, reset_at, *, home):
    attempted = {flow for flow, chain in prior.items() if chain["started_today"]}
    known = {card["flow"]: card for card in cards if card["flow"] in attempted}
    known.update(historical_cards(root, attempted - known.keys(), reset_at))
    released = set()
    for flow in attempted:
        chain, card = prior[flow], known.get(flow)
        if not card or chain["unfinished"]:
            continue  # Missing evidence or in-flight work is not a free slot.
        deadline = selection.timestamp(card["handoff_until"])
        if now < deadline:
            continue  # Still eligible for the existing retry path.
        if any(row["delivered_at"] and row["delivered_at"] <= deadline.timestamp() * 1000
               and brief_receipt(row, card, home=home, root=root) for row in chain["planning_receipts"]):
            continue  # A real, timely planning brief consumed today's place.
        released.add(flow)
    occupied = attempted - released
    major_started = any(flow in known and not selection.launch_priority.rank(known[flow]) for flow in occupied)
    return occupied, major_started, {"started_today": len(occupied), "attempted_today": len(attempted),
                                    "released_today": len(released), "released_flows": sorted(released),
                                    "daily_limit": cadence.PLANNING_DAILY}


def retryable_planning(chain, flow):
    """One replacement only after a delivered technical failure, never a business rejection."""
    if len(chain.get("planning", [])) != 1 or chain["planning"][0] != "done":
        return False
    rows = chain.get("planning_receipts", [])
    if len(rows) != 1:
        return False
    row = rows[0]
    if (row["status"], row["work_status"], row["delivery_status"]) != ("done", "done", "delivered"):
        return False
    summary = (row["result_summary"] or "").strip()
    if not summary or summary.startswith(BRIEF_PREFIX):
        return False
    line = summary.splitlines()[0]
    if line.startswith(RETRY_PREFIX):
        try:
            receipt = json.loads(line.removeprefix(RETRY_PREFIX))
            return receipt.get("flow") == flow and isinstance(receipt.get("reason"), str) and bool(receipt["reason"].strip())
        except (ValueError, TypeError, AttributeError):
            return False
    # The original live C02 contract reported validation failures in plain text.
    return LEGACY_VALIDATION_ERROR in summary and "未生成简报" in summary


def ready_cards(cards, prior):
    selected = set()

    for card in sorted(cards, key=cadence.order):
        flow = card["flow"]
        chain = prior.get(flow, {"topics": [], "planning": []})
        if flow in selected:
            continue
        if chain["planning"]:
            if not retryable_planning(chain, flow):
                continue
            failure_at = chain["planning_receipts"][0]["delivered_at"]
            if not failure_at or any(at >= failure_at for at in chain.get("topic_created", [])):
                continue  # The single replacement has already been requested.
        elif len(chain["topics"]) >= MAX_ATTEMPTS:
            continue
        if chain.get("unfinished") or any(status not in FINISHED_STATUSES for status in chain["topics"]):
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
    cards = sorted(eligible_cards(slots, now, project["lastResetAt"]), key=cadence.order)
    prior = history(home, root, cadence.day_start_ms(now, project["lastResetAt"]))
    if root == LIVE_ROOT:
        blocked = event_already_submitted(cards, PUBLISH_RUNTIME)
        cards = [card for card in cards if card["flow"] not in blocked]
    if requested is None:
        active = [card["flow"] for card in cards
                  if any(status not in FINISHED_STATUSES
                         for role in ("topics", "planning")
                         for status in prior.get(card["flow"], {}).get(role, []))]
        started, major_started, usage = daily_allocation(root, cards, prior, now, project["lastResetAt"], home=home)
        ready = list(ready_cards(cards, prior))
        if active:
            ready = [(card, attempt) for card, attempt in ready
                     if card.get("editorial_required") or not selection.launch_priority.rank(card)]
        allotment = cadence.allot((card for card, _ in ready), started, major_started,
                                   max(0, BATCH_SIZE - len(active)), cadence.PLANNING_DAILY)
        attempts = {card["flow"]: attempt for card, attempt in ready}
        if not allotment:
            return {"status": "handoff_in_progress" if active else "no_eligible_topic",
                    "pool_revision": revision, **usage}
        items = [ready_payload(card, attempts[card["flow"]], revision, prior) for card in allotment]
        if batch:
            return {"status": "ready", "project_id": PROJECT, "pool_revision": revision,
                    "batch_size": BATCH_SIZE, **usage,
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
                                                      "claim", "status", "use_scope", "publisher", "source_published_at",
                                                      "source_sha256", "verification_basis") if key in fact}
                           for fact in card["evidence"]]
    payload["precheck"] = card["precheck"]["review_ref"]
    production_basis = card.get("score_detail", {}).get("production_feasibility", {}).get("basis")
    if production_basis:
        payload["production_basis"] = production_basis
    payload["editorial_priority"] = card.get("editorial_priority", selection.launch_priority.STANDARD)
    if "news_value" in card:
        payload["news_value"] = card["news_value"]
    if "major_launch" in card:
        payload["major_launch"] = card["major_launch"]
    for field in ("audience_scope", "account", "platform", "event_context", "member_angle_refs", "member_titles", "priority_score", "priority_detail",
                  "editorial_focus", "reporting_publisher", "editorial_decision"):
        if field in card:
            payload[field] = card[field]
    chain = prior.get(card["flow"], {})
    retry = retryable_planning(chain, card["flow"])
    planning_request = f'{card["flow"]}-C02' + ("-2" if retry else "")
    return {"status": "ready", "project_id": PROJECT, "pool_revision": revision, "attempt": attempt,
            "request_id": f'{card["flow"]}-B04-{max(1, attempt)}', "planning_request_id": planning_request,
            "planning_retry": retry, "already_delivered": bool(chain.get("planning")) and not retry, "topic": payload}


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
