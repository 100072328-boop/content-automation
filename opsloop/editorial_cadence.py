"""Capacity and ranking for one selected Xiaohongshu post per local day."""
from datetime import datetime, time, timezone, timedelta

from . import editorial_focus, hot_topics, launch_priority

ZONE = timezone(timedelta(hours=8))
MIN_SCORE = 70
PLANNING_DAILY = 40
GRAPHIC_DAILY = 20
GRAPHIC_CONCURRENT = 3
QUALITY_CONCURRENT = 2


def day_start_ms(now, reset=None):
    start = datetime.combine(now.astimezone(ZONE).date(), time.min, ZONE)
    if reset:
        start = max(start, datetime.fromisoformat(reset.replace("Z", "+00:00")))
    return start.timestamp() * 1000


def qualified(card):
    return not launch_priority.rank(card) or card["score"] >= MIN_SCORE


def order(card):
    major = not launch_priority.rank(card)
    details = card.get("score_detail", {})
    if card.get("priority_score") is not None:
        return (editorial_focus.rank(card), not major, -hot_topics.rank_score(card) if not major else 0,
                launch_priority.news_rank(card) if not major else 0,
                -details.get("business_value", {}).get("grade", 0) if not major else 0,
                -details.get("evidence_quality", {}).get("grade", 0) if not major else 0,
                card["handoff_until"], card["flow"])
    return (editorial_focus.rank(card), not major, launch_priority.news_rank(card) if not major else 0, -card["score"] if not major else 0,
            -details.get("business_value", {}).get("grade", 0) if not major else 0,
            -details.get("evidence_quality", {}).get("grade", 0) if not major else 0,
            card["handoff_until"], card["flow"])


def allot(items, started, major_started, room, daily):
    """Select distinct new flows, reserving one daily place for a verified major launch.

    Retrying an already started flow can use a concurrent place without spending
    another daily topic slot. The caller supplies items in editorial order.
    """
    selected = []
    started = set(started)
    for card in items:
        if len(selected) >= room:
            break
        if not qualified(card):
            continue
        major = not launch_priority.rank(card)
        if card["flow"] not in started:
            cap = daily if major or major_started else daily - 1
            if len(started) >= cap:
                continue
            started.add(card["flow"])
        major_started = major_started or major
        selected.append(card)
    return selected
