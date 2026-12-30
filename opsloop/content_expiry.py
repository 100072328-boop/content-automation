"""Original-source freshness and the maximum wait for a quality review."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import json

from . import planning_handoff, selection
from .project_control import PUBLISH_RUNTIME, TOPIC_RUNTIME

WINDOW = timedelta(hours=36)


def published_deadline(evidence, basis=None):
    published = [selection.timestamp(fact["source_published_at"])
                 for fact in evidence if fact.get("source_published_at")]
    if not published:
        return None
    if basis:
        published.append(selection.timestamp(basis))
    return min(published) + WINDOW


def card_deadline(card):
    if "editorial_decision" in card:
        return selection.timestamp(card["valid_until"])
    return published_deadline(card.get("evidence", []), card.get("score_detail", {}).get("freshness", {}).get("basis"))


def flow_deadlines(root, reset_at):
    storage = TOPIC_RUNTIME if root == PUBLISH_RUNTIME else selection.store_root(root)
    path = storage / "data/selection" / f"{selection.PROJECT}.sqlite"
    deadlines = {}
    if not path.is_file():
        return deadlines
    # A topic can leave the live pool before its 36-hour window ends. Historical
    # committed snapshots retain the original timestamps and version identity.
    with closing(selection.connect(path, readonly=True)) as db:
        for raw, in db.execute("SELECT state FROM snapshots ORDER BY pool_revision"):
            state = json.loads(raw)
            for category in ("active", "backups"):
                for slot in state.get(category, []):
                    for card in slot["angles"]:
                        try:
                            flow = planning_handoff.flow_for(card, reset_at)
                            deadline = card_deadline(card)
                        except (KeyError, ValueError, TypeError, AttributeError):
                            continue
                        if deadline is not None:
                            deadlines[flow] = min(deadline, deadlines.get(flow, deadline))
    return deadlines


def source_deadline(flow, deadlines, package=None):
    dates = [deadlines.get(flow)]
    if package:
        dates.append(package.get("sourceDeadline"))
    return min((value for value in dates if value is not None), default=None)


def work_deadline(at):
    return datetime.fromtimestamp(at / 1000, timezone.utc) + WINDOW if at else None


def expired(deadline, now):
    return deadline is not None and now > deadline


def review_expired(flow, deadlines, package, now):
    return (expired(source_deadline(flow, deadlines, package), now)
            or expired(work_deadline(package["deliveredAt"]), now))
