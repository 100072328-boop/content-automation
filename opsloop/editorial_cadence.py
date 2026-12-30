"""Production capacity and editorial ordering for Xiaohongshu."""
from datetime import datetime, time, timezone, timedelta

from . import editorial_focus, hot_topics, launch_priority, topic_editorial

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
    if card.get("editorial_required") or "editorial_decision" in card:
        return topic_editorial.qualified(card.get("editorial_decision"))
    return (not launch_priority.rank(card) or card["score"] >= MIN_SCORE
            or card.get("topic_type") == "hot_event" and hot_topics.trending(
                card.get("priority_detail", {}).get("attention", {})))



def hot_priority(card):
    """Rank verified launches, other timely hotspots, and regular drafts."""
    if card.get("editorial_required"):
        value = card.get("editorial_decision") or {}
        if value.get("tier") == "priority":
            return 0
        heat = value.get("breakdown", {}).get("heat", {})
        if heat.get("quality") == "observed" and heat["basis"].get("lifecycle") == "rising":
            return 1
        return 2
    if card.get("topic_type") == "hot_event" and hot_topics.trending(card.get("priority_detail", {}).get("attention", {})):
        return 0
    if not launch_priority.rank(card) or (
        card.get("topic_type") == "hot_event" and launch_priority.news_rank(card) == 0
    ):
        return 1
    return 2


def order(card):
    if card.get("editorial_required"):
        value = card.get("editorial_decision") or {}
        return (hot_priority(card), hot_topics.attention_order({}), 0, -card["score"],
                -value.get("diversity_tiebreak", 0), 0, 0, card["handoff_until"], card["flow"])
    major = not launch_priority.rank(card)
    details = card.get("score_detail", {})
    if card.get("priority_score") is not None:
        return (hot_priority(card), hot_topics.attention_order(card.get("priority_detail", {}).get("attention", {})),
                editorial_focus.rank(card), -hot_topics.rank_score(card) if not major else 0,
                launch_priority.news_rank(card) if not major else 0,
                -details.get("business_value", {}).get("grade", 0) if not major else 0,
                -details.get("evidence_quality", {}).get("grade", 0) if not major else 0,
                card["handoff_until"], card["flow"])
    return (hot_priority(card), hot_topics.attention_order({}), editorial_focus.rank(card),
            launch_priority.news_rank(card) if not major else 0, -card["score"] if not major else 0,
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
            cap = daily if major or major_started or card.get("editorial_required") else daily - 1
            if len(started) >= cap:
                continue
            started.add(card["flow"])
        major_started = major_started or major
        selected.append(card)
    return selected
