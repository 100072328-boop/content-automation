"""List trusted-source leads for internal research from the collection ledger."""

from contextlib import closing
from datetime import timedelta
import hashlib
import json
import re
import sqlite3
from urllib.parse import urlsplit
from unicodedata import normalize

from .analyzer import BACKUP_WINDOW, LICENSE, MAIN_WINDOW
from .intelligence import clean_link, is_ai
from .project_control import read_json


def event_aliases(event):
    aliases = sorted(event["aliases"], key=len, reverse=True)
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(map(re.escape, aliases)) + r")(?![a-z0-9]|\.\d)", re.I)


def matching_event(known, title, path):
    best = None
    length = 0
    for key, (_, aliases) in known.items():
        for value in (title, path):
            match = max(aliases.finditer(value), key=lambda item: len(item.group()), default=None)
            if match and len(match.group()) > length:
                best, length = key, len(match.group())
    return best


def approved_sources(registry, policy, at):
    approved = {}
    for source in registry["sources"]:
        key = source["source_id"]
        profile = source.get("intelligence", {})
        role = profile.get("role")
        category = None
        if role == "primary" and key in policy["official"]:
            category = "official"
        elif role == "media" and key in policy["media"]:
            category = "media"
        elif (role in ("primary", "specialist") and key in policy["founders"]
              and profile.get("publisher_id") == policy["founders"][key]):
            category = "founder"
        elif (role == "specialist" and key in policy.get("specialists", {})
              and profile.get("publisher_id") == policy["specialists"][key]):
            category = "specialist"
        expires = source.get("authorization_expires_at")
        if (category and source.get("enabled") and source.get("license_status") == LICENSE
                and (not expires or at(expires))):
            approved[key] = (source, category)
    return approved


def scan(root, project, now, control, timestamp):
    policy = read_json(root / "config/b04-trusted-sources.json", None)
    if policy is None:
        return []
    if policy["project_id"] != project:
        raise ValueError("可信来源题池配置无效")
    if control["mode"] in ("resetting", "reset_failed"):
        return []
    registry = read_json(root / "config/collector-sources.json", None)
    if registry is None or registry["project"]["project_id"] != project:
        raise ValueError("采集来源配置与选题项目不匹配")
    sources = approved_sources(registry, policy, lambda value: timestamp(value) > now)
    if not sources:
        return []
    known = {key: (event, event_aliases(event)) for key, event in policy["events"].items()}
    cutoff = now - timedelta(days=7)
    reset = timestamp(control["lastResetAt"]) if control["lastResetAt"] else None
    arguments = (project, cutoff.isoformat(timespec="seconds"), now.isoformat(timespec="seconds"), *sources)
    marks = ",".join("?" for _ in sources)
    address = (root / "data/collector.db").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(address, uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        rows = list(db.execute(f"""SELECT id,source_id,title,summary,canonical_url,source_published_at,
            first_discovered_at,content_version,license_status
            FROM raw_signals WHERE project_id=? AND source_published_at BETWEEN ? AND ?
            AND source_id IN ({marks}) ORDER BY source_published_at,id""", arguments))

    groups, url_keys = {}, {}
    for row in rows:
        source, category = sources[row["source_id"]]
        published = timestamp(row["source_published_at"])
        discovered = timestamp(row["first_discovered_at"])
        link = urlsplit(row["canonical_url"])
        if (published > now or discovered > now or reset and discovered <= reset
                or row["license_status"] != LICENSE
                or link.scheme != "https" or link.username or link.password
                or link.hostname not in source.get("article_hosts", source["allowed_hosts"])):
            continue
        title = row["title"].strip()
        url = clean_link(row["canonical_url"])
        event_key = matching_event(known, title, link.path)
        if not title or (not event_key and not is_ai(row, source["intelligence"])):
            continue
        normal = re.sub(r"[\W_]+", "", normalize("NFKC", title).casefold())
        if not normal:
            continue
        key = event_key or url_keys.get(url) or hashlib.sha256(normal.encode()).hexdigest()[:20]
        url_keys[url] = key
        group = groups.setdefault(key, {})
        group.setdefault(url, (row, published, discovered, source, category))

    ranked = []
    for key, entries in groups.items():
        event = policy["events"].get(key)
        material = list(entries.values())
        origin_ids = set(event["origin"]) if event else set()
        origin = [item for item in material if item[0]["source_id"] in origin_ids]
        first = min(origin or material, key=lambda item: (item[1], item[0]["id"]))
        age = now - first[1]
        if age >= BACKUP_WINDOW:
            continue
        related = sorted(material, key=lambda item: (
            item != first, item[4] == "media", item[1], item[0]["id"]))
        publishers = {item[3]["intelligence"]["publisher_id"] for item in material}
        distinct = []
        seen_publishers = set()
        for item in related:
            publisher = item[3]["intelligence"]["publisher_id"]
            if publisher not in seen_publishers:
                seen_publishers.add(publisher)
                distinct.append(item)
        reference_ids = {item[0]["id"] for item in distinct}
        evidence = (distinct + [item for item in related if item[0]["id"] not in reference_ids])[:6]
        slot = make_slot(project, key, event, first, evidence, age >= MAIN_WINDOW, len(publishers))
        ranked.append(((event is None, age >= MAIN_WINDOW, -len(publishers),
                        -first[1].timestamp(), key), slot))
    return [slot for _, slot in sorted(ranked, key=lambda item: item[0])]


def make_slot(project, key, event, first, material, backup, publishers):
    row, published, discovered, source, _ = first
    cluster_ref = "trusted-" + key
    valid_until = (published + BACKUP_WINDOW).isoformat()
    audience = event["audience"] if event else "个人用户、专业用户和相关行业从业者"
    question = event["question"] if event else "这条消息涉及什么变化、哪些用户会受影响？"
    evidence = [{
        "claim_ref": f"trusted-signal-{item['id']}@{item['content_version']}",
        "claim": item["title"], "publisher": config["name"], "source_url": item["canonical_url"],
        "source_locator": "原始标题", "source_published_at": date.isoformat(), "source_id": item["source_id"],
        "source_category": category, "project_id": project, "status": "attributed",
        "use_scope": "internal_planning_only",
    } for item, date, _, config, category in material]
    card = {
        "cluster_ref": cluster_ref + "@1", "angle_ref": f"{cluster_ref}-angle@{row['content_version']}",
        "title": event["name"] if event else row["title"],
        "audience": audience, "business_question": question,
        "angle": (f"可信来源{'备选' if backup else '热点'}线索，供内部判断。"
                  f"以{source['name']}的原始记录为起点，明确披露范围与待实测问题。"),
        "formats": ["article", "image_note", "short_video"], "topic_type": "hot_event",
        "admission": "trusted_source", "freshness": "backup" if backup else "fresh",
        "publisher_count": publishers, "time_basis": published.isoformat(),
        "valid_until": valid_until, "evidence": evidence, "score": None,
        "precheck": {"status": "not_required_for_selection", "purpose": "internal_planning",
                     "final_release_review_required": True},
    }
    return {"cluster_id": cluster_ref, "entered_at": discovered.isoformat(), "angles": [card]}
