"""Internal AI news discovery and evidence from the collector's normal ledger."""
import hashlib
import json
import re
from datetime import datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from unicodedata import normalize

from .collector import CollectionError, gpt_version_query, parse_published
from .relevance import is_ai

ROLES = ("primary", "media", "specialist", "lead")
REGIONS = ("domestic", "international")
TOPICS = {
    "models": r"模型|研究|开源|基准|推理|多模态|预训练|论文|models?|research|benchmark|reasoning|open[ -](source|weights?)|inference|multimodal|training",
    "infrastructure": r"算力|芯片|机器人|数据中心|基础设施|半导体|电力|集群|chips?|GPU|TPU|data cent(?:er|re)|semiconductor|infrastructure|robot|compute",
    "tools": r"工具|应用|智能体|生成|编程|部署|实践|助手|上线|agents?|apps?|tools?|assistants?|workflows?|deploy|generat|coding|rolls? out",
    "business": r"融资|财报|并购|订阅|营收|商业化|初创|价格|投资|funding|startup|revenue|acqui[rs]|valuation|investment|pricing|subscription",
    "policy_safety": r"监管|治理|政策|合规|隐私|版权|安全|许可|幻觉|深度伪造|regulat|polic(?:y|ies)|privacy|copyright|safety|security|governance|deepfake|risk",
    "user_feedback": r"实测|测评|上手|体验|吐槽|评价|用户|争议|口碑|hands.on|review|first impressions|user[s’']*|social media|backlash|tested|tried",
}
SECTORS = {
    "manufacturing": r"制造|工厂|工业|质检|供应链|装配|产线|manufactur|factory|industrial|assembly|supply chain",
    "healthcare": r"医疗|医院|医药|临床|诊断|健康|healthcare|health care|clinical|medic|hospital|doctors?|diagnos",
    "finance": r"金融|投研|银行|保险|交易|证券|支付|financ|bank(?:ing|s)?\b|insurance|trading|fintech|payments?",
    "education": r"教育|教师|教学|课堂|学生|辅导|大学|课程|education|teachers?|classroom|students?|schools?|universit|tutor",
    "retail": r"零售|电商|购物|门店|商家|retail|e.commerce|shopping|merchants?|storefront",
    "media": r"媒体|新闻|创作|游戏|视频|影视|广告|音乐|动画|播客|media|journalis|creators?|gaming|video|animation|music|podcast|advertis|3D model",
}
AUDIENCES = {
    "consumer": r"消费者|个人|普通用户|手机|相机|购物|社交|游戏|生活|苹果智能|consumer|personal|smartphones?|iPhone|iOS|Apple\s*(?:Intelligence|智能)|Siri|shopping|gaming|social media",
    "professional": r"开发者|创作者|教师|医生|工程师|从业者|研究员|设计师|developers?|coding|creators?|teachers?|doctors?|artists?|researchers?|professionals?|engineers?",
    "enterprise": r"企业|公司|组织|商家|团队|工厂|企业级|enterprise|organizations?|companies|teams?|factory|businesses",
}
GROUPS = {"topics": TOPICS, "sectors": SECTORS, "audiences": AUDIENCES}
PATTERNS = {group: {key: re.compile(pattern, re.I) for key, pattern in values.items()}
            for group, values in GROUPS.items()}
EVIDENCE = ("primary", "independent_reporting", "hands_on_candidates",
            "application_candidates", "adoption_candidates", "domestic_discussion")
MODEL_NAME = re.compile(
    r"(?<![A-Za-z0-9])(GPT|Claude|Gemini|DeepSeek[ -]?(?:V|R)?|Qwen)"
    r"[ ‑–._-]*[0-9]+(?:[.．][0-9]+)*(?![0-9]|[.．][0-9])", re.I)
MODEL_PUBLISHERS = {
    "openai": "gpt", "anthropic": "claude", "google": "gemini", "deepseek": "deepseek", "qwen": "qwen",
}
RELEASE_TITLE = re.compile(
    r"^(?:(?:officially|today)\s+)?(?:introducing|announcing|launching|releasing|meet)\b|"
    r"(?:发布|推出|开源|上线)|\b(?:launches|introduces|announces|releases)\b", re.I)
TITLE_APPLICATION = re.compile(r"实测|上手|应用|案例|落地|用于|使用|部署|创作|hands.on|how .* us|adopt|deploy|case stud|using|creat|test|simulat|modeling", re.I)
TEST = re.compile(r"实测|测评|测试|跑分|上手|试玩|hands.on|tested|trying|benchmarks?|I tried|a beast at", re.I)
ADOPTION = re.compile(r"落地|投入使用|部署|上线应用|正式采用|adopt(?:s|ed|ion)|deploy(?:s|ed|ment)|in production|goes live", re.I)
ANNOUNCEMENT = re.compile(r"introducing|announc|release|launch|发布|上线|推出", re.I)
TRACKING = {"at_campaign", "at_medium", "fbclid", "gclid", "mc_cid", "mc_eid"}


def validate_profile(source):
    profile = source.get("intelligence")
    if profile is None:
        return
    if (not isinstance(profile, dict) or not isinstance(profile.get("publisher_id"), str)
            or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", profile["publisher_id"])
            or profile.get("role") not in ROLES or profile.get("region") not in REGIONS
            or type(profile.get("dedicated_ai", False)) is not bool
            or type(profile.get("ai_only_ingestion", False)) is not bool
            or profile.keys() - {"publisher_id", "role", "region", "dedicated_ai", "ai_only_ingestion"}):
        raise CollectionError("AI 来源需配置发布方身份、来源类型及地域")


def validate_watches(config):
    watches = config.get("ai_watch", {})
    sources = {source["source_id"]: source for source in config["sources"]}
    if not isinstance(watches, dict):
        raise CollectionError("ai_watch 必须按事件 ID 配置")
    for key, watch in watches.items():
        if (not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", key)
                or not isinstance(watch, dict) or not isinstance(watch.get("name"), str)
                or not watch["name"].strip() or not isinstance(watch.get("aliases"), list)
                or not 1 <= len(watch["aliases"]) <= 12
                or any(not isinstance(alias, str) or not 2 <= len(alias.strip()) <= 120 for alias in watch["aliases"])
                or not isinstance(watch.get("origin"), list) or not watch["origin"]
                or any(not isinstance(item, str) or not item for item in watch["origin"])
                or not isinstance(watch.get("refresh_sources"), list) or len(watch["refresh_sources"]) > 6
                or any(not isinstance(sid, str) or not sources.get(sid, {}).get("intelligence")
                       for sid in watch["refresh_sources"])):
            raise CollectionError("热点配置需提供别名、首发机构及合规来源 ID")


def clean_link(link):
    url = urlsplit(link)
    query = [(key, value) for key, value in parse_qsl(url.query, keep_blank_values=True)
             if not key.lower().startswith("utm_") and key.lower() not in TRACKING]
    return urlunsplit((url.scheme, url.netloc, url.path.rstrip("/") or "/", urlencode(sorted(query)), ""))


def rows_for(collector, now, hours):
    floor = (now - timedelta(hours=hours)).isoformat(timespec="seconds")
    upper = now.isoformat(timespec="seconds")
    return collector.conn.execute("""
        SELECT id,source_id,source,title,summary,body,link,published_at,published_date,
               first_discovered_at,language,license_status,content_version
        FROM collector_news
        WHERE project_id=? AND ((published_at>=? AND published_at<=?)
          OR (published_at IS NULL AND first_discovered_at>=? AND first_discovered_at<=?))
        ORDER BY COALESCE(published_at,published_date,first_discovered_at) DESC,id DESC
    """, (collector.project["project_id"], floor, upper, floor, upper))


def profiles(collector):
    return {source["source_id"]: source["intelligence"] for source in collector.config["sources"]
            if source.get("intelligence")}


def classify(row, profile, now):
    text = row["title"] + " " + row["summary"]
    published = parse_published(row["published_at"])
    age = now - datetime.fromisoformat(published) if published else None
    freshness = ("unknown" if age is None else "current" if age <= timedelta(hours=24)
                 else "reserve" if age <= timedelta(hours=36) else "historical")
    item = {key: row[key] for key in row.keys() if key != "body"}
    item.update({key: profile[key] for key in ("publisher_id", "role", "region")})
    item.update({group: [key for key, pattern in patterns.items() if pattern.search(text)]
                 for group, patterns in PATTERNS.items()})
    item["freshness"] = freshness
    return item


def brief(collector, now, hours, limit, filters):
    source_profiles = profiles(collector)
    counts = {group: dict.fromkeys(values, 0) for group, values in GROUPS.items()}
    counts["roles"] = dict.fromkeys(ROLES, 0)
    counts["regions"] = dict.fromkeys(REGIONS, 0)
    rows = []
    seen = set()
    for row in rows_for(collector, now, hours):
        profile = source_profiles.get(row["source_id"])
        if (not profile or not row["published_at"] or not is_ai(row, profile)
                or profile["role"] == "lead" and filters.get("role") != "lead"):
            continue
        item = classify(row, profile, now)
        for group, value in filters.items():
            if value is not None and value not in (item[group] if isinstance(item[group], list) else [item[group]]):
                break
        else:
            link = clean_link(item["link"])
            if link in seen:
                continue
            seen.add(link)
            for group in GROUPS:
                for key in item[group]:
                    counts[group][key] += 1
            counts["roles"][item["role"]] += 1
            counts["regions"][item["region"]] += 1
            if len(rows) < limit:
                rows.append(item)
    return {"mode": "internal", "as_of": now.isoformat(), "hours": hours,
            "total": len(seen), "counts": counts, "items": rows}


def coverage_snapshot(collector, as_of):
    now = datetime.fromisoformat(as_of)
    source_profiles = profiles(collector)
    seen, headlines, publishers = set(), set(), set()
    audiences = dict.fromkeys(AUDIENCES, 0)
    sectors = dict.fromkeys(SECTORS, 0)
    for row in rows_for(collector, now, 24):
        profile = source_profiles.get(row["source_id"])
        if (not profile or profile["role"] == "lead" or not row["published_at"]
                or row["first_discovered_at"] > as_of or not is_ai(row, profile)):
            continue
        link = clean_link(row["link"])
        headline = "".join(re.findall(r"[^\W_]+", normalize("NFKC", row["title"]).casefold()))
        if link in seen or headline and headline in headlines:
            continue
        seen.add(link)
        if headline:
            headlines.add(headline)
        if profile["role"] in ("media", "specialist"):
            publishers.add(profile["publisher_id"])
        item = classify(row, profile, now)
        for key in item["audiences"]:
            audiences[key] += 1
        for key in item["sectors"]:
            sectors[key] += 1
    return {"as_of": as_of, "fresh": len(seen), "independent_publishers": len(publishers),
            "audiences": audiences, "sectors": sectors}


def alias_pattern(alias):
    return gpt_version_query(alias) or re.compile(
        r"(?<![a-zA-Z0-9])" + re.escape(alias).replace(r"\-", r"[- ‐‑‒–—−]") + r"(?![a-zA-Z0-9])"
        if alias.isascii() else re.escape(alias), re.I)


def reviewed_watches(collector, now):
    """Derive targeted checks from current verified frontier event identities."""
    from . import hot_topics, project_control
    if (collector.project["project_id"] != project_control.PROJECT
            or collector.db_path != project_control.LIVE_DB):
        return []
    path = project_control.APP_SUPPORT / "ContentTopicReview/data/b03-handoff" / f"{project_control.PROJECT}.json"
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return []
    state = project_control.ProjectGate(project_control.LIVE_ROOT).state()
    if (data.get("project_id") != project_control.PROJECT or state["mode"] != "running"
            or state.get("lastResetAt") and data["issued_at"] <= state["lastResetAt"]):
        return []
    facts = {fact["claim_ref"]: fact for fact in data.get("evidence", [])}
    observations = hot_topics.attention_data(path.parents[2], project_control.PROJECT,
                                             data.get("angles", []), list(facts.values()), now)
    source_profiles = profiles(collector)
    watched = {}
    for angle in data.get("angles", []):
        precheck = angle.get("publication_precheck", {})
        if precheck.get("status") != "precheck_passed" or datetime.fromisoformat(precheck["valid_until"]) <= now:
            continue
        context = angle.get("event_context")
        if not hot_topics.valid_context(context) or (
            not hot_topics.trending(observations.get(angle["angle_ref"], {}))
            and angle.get("news_value", {}).get("tier") != "frontier"
        ):
            continue
        if not datetime.fromisoformat(context["anchor_at"]) <= now < datetime.fromisoformat(context["anchor_at"]) + timedelta(hours=24):
            continue
        urls = [facts[ref]["source_url"] for ref in angle["required_claim_refs"] if ref in facts]
        origin_hosts = {urlsplit(url).hostname for url in urls}
        eligible = [source for source in collector.config["sources"] if source.get("enabled")
                    and source.get("poll_enabled", True) and source.get("format") in ("rss", "atom", "rsshub_x")
                    and source_profiles.get(source["source_id"], {}).get("role") in ("media", "specialist")
                    and urlsplit(source.get("url", "")).hostname not in origin_hosts]
        def rank(source):
            profile = source_profiles[source["source_id"]]
            return (profile["role"] != "media", not profile.get("dedicated_ai"), -source.get("poll_priority", 0), source["source_id"])
        domestic = sorted((source for source in eligible if source_profiles[source["source_id"]]["region"] == "domestic"), key=rank)
        international = sorted((source for source in eligible if source_profiles[source["source_id"]]["region"] == "international"), key=rank)
        selected = domestic[:3] + international[:3]
        originals = [profile["publisher_id"] for sid, profile in source_profiles.items()
                     if profile["role"] == "primary" and any(urlsplit(source.get("url", "")).hostname in origin_hosts
                     for source in collector.config["sources"] if source["source_id"] == sid)]
        watched["reviewed-" + hot_topics.identity(context)] = {"name": context["entity"], "aliases": [context["entity"]],
                    "origin": list(dict.fromkeys(originals)), "refresh_sources": [source["source_id"] for source in selected]}
    return list(watched.items())


def resolve_watch(collector, query, now=None):
    watches = list(collector.config.get("ai_watch", {}).items())
    if now is not None:
        watches += reviewed_watches(collector, now)
    for key, watch in watches:
        if query.casefold() in (key, watch["name"].casefold()) or any(
                alias_pattern(alias).fullmatch(query) for alias in watch["aliases"]):
            return key, watch
    return None, {"name": query, "aliases": [query], "origin": [], "refresh_sources": []}


def discovered_watches(collector, now, hours):
    """Surface model releases from attributed primary headlines in the current corpus."""
    source_profiles = profiles(collector)
    watches = list(collector.config.get("ai_watch", {}).items())
    configured = [alias_pattern(alias) for _, watch in watches for alias in watch["aliases"]]
    discovered = {}
    for row in rows_for(collector, now, hours):
        profile = source_profiles.get(row["source_id"], {})
        if profile.get("role") != "primary" or not row["published_at"] or not RELEASE_TITLE.search(row["title"]):
            continue
        match = MODEL_NAME.search(row["title"])
        expected_family = MODEL_PUBLISHERS.get(profile["publisher_id"])
        if (not match or not expected_family or not match[1].casefold().startswith(expected_family)
                or any(alias.search(match[0]) for alias in configured)):
            continue
        name = match[0].replace("．", ".").strip()
        slug = re.sub(r"[ ‑–_-]", "", name.casefold()).replace(".", "-")
        key = "auto-" + slug
        discovered.setdefault(key, {
            "name": name, "aliases": [name], "origin": [profile["publisher_id"]], "refresh_sources": [],
        })
        if len(discovered) >= 8:
            break
    return watches + list(discovered.items())


def event(collector, now, query, hours, limit, resolved=None):
    key, watch = resolved or resolve_watch(collector, query, now)
    aliases = [alias_pattern(alias) for alias in watch["aliases"]]
    source_profiles = profiles(collector)
    groups = {label: [] for label in EVIDENCE}
    context = []
    hits = []
    for row in rows_for(collector, now, hours):
        fields = ("title", "summary", "body")
        field = next((field for field in fields if any(
            alias.search(row[field] or "") for alias in aliases)), None)
        if not field:
            continue
        profile = source_profiles.get(row["source_id"], {
            "publisher_id": urlsplit(row["link"]).hostname or row["source_id"],
            "role": "lead", "region": "unknown"})
        item = classify(row, profile, now)
        item["match_field"] = field
        hits.append(item)

    ranked = sorted(hits, key=lambda item: (
        ("title", "summary", "body").index(item["match_field"]),
        item["role"] == "lead",
        item["freshness"] == "unknown",
    ))
    seen = set()
    for item in ranked:
        link = clean_link(item["link"])
        if link in seen:
            continue
        seen.add(link)
        title_match = item["match_field"] == "title"
        role, publisher = item["role"], item["publisher_id"]
        original = publisher in watch["origin"]
        independent = role in ("media", "specialist") and not original
        title, summary = item["title"], item["summary"]
        labels = []
        if role == "primary" and original and title_match and ANNOUNCEMENT.search(title):
            labels.append("primary")
        if independent and title_match:
            labels.append("independent_reporting")
            if TEST.search(title):
                labels.append("hands_on_candidates")
        if title_match and (independent or original and role == "primary") and (item["sectors"] or item["audiences"]):
            if TITLE_APPLICATION.search(title):
                labels.append("application_candidates")
            if ADOPTION.search(title):
                labels.append("adoption_candidates")
        # A domestic roundup can be substantive without naming the event in its headline.
        if (item["region"] == "domestic" and independent and (title_match or (
                item["match_field"] == "summary" and ANNOUNCEMENT.search(summary)
                and any(ANNOUNCEMENT.search(clause) and any(alias.search(clause) for alias in aliases)
                        for clause in re.split(r"[。！；\n]|\.(?:\s|$)", summary))))):
            labels.append("domestic_discussion")
        item["evidence_categories"] = labels
        for label in labels:
            groups[label].append(item)
        if not labels:
            context.append(item)
    return {
        "mode": "internal", "event_id": key, "event": watch["name"], "aliases": watch["aliases"],
        "as_of": now.isoformat(), "hours": hours, "records_matched": len(hits),
        "unique_links": len(seen), "publisher_count": len({item["publisher_id"] for item in ranked}),
        "groups": {label: {"publisher_count": len({item["publisher_id"] for item in items}),
                           "item_count": len(items), "items": publisher_sample(items, limit)}
                   for label, items in groups.items()},
        "gaps": [label for label, items in groups.items() if not items],
        "context_items": publisher_sample(context, limit),
        "note": "实测和应用为候选线索。媒体或作者可能引用同一首发；原发许可和证据需要分别核对。",
    }


def publisher_sample(items, limit):
    first, repeat, seen = [], [], set()
    for item in items:
        publisher = item["publisher_id"]
        (repeat if publisher in seen else first).append(item)
        seen.add(publisher)
    return (first + repeat)[:limit]


def request_refresh(collector, query, now, evidence=None):
    from .scheduler import Scheduler

    key, watch = resolve_watch(collector, query, now)
    if not key:
        raise CollectionError("定向检查需要配置中的热点 ID 或别名")
    scheduler = Scheduler(collector)
    if collector.project.get("status") != "active":
        return [{"status": "project_inactive"}]
    evidence = evidence if evidence is not None else event(collector, now, query, 168, 1)
    gaps = set(evidence["gaps"])
    if key.startswith("reviewed-"):
        gaps.add("independent_reporting")
    if not gaps:
        return [{"status": "evidence_complete"}]

    def candidates(sid):
        profile = scheduler.sources[sid]["intelligence"]
        role = profile["role"]
        if profile["publisher_id"] in watch["origin"] and role == "primary":
            return {"primary", "application_candidates", "adoption_candidates"}
        if role in ("media", "specialist") and profile["publisher_id"] not in watch["origin"]:
            labels = {"independent_reporting", "hands_on_candidates", "application_candidates", "adoption_candidates"}
            if profile["region"] == "domestic":
                labels.add("domestic_discussion")
            return labels
        return set()

    configured = [(sid, candidates(sid)) for sid in watch["refresh_sources"]]
    configured = [(sid, labels & gaps) for sid, labels in configured if labels & gaps]
    if not configured:
        return [{"status": "no_configured_source_for_gaps", "gaps": sorted(gaps)}]
    at = now.isoformat(timespec="seconds")
    budget = scheduler.request_budgets(at)
    budget += [lane for lane in scheduler.lane_budgets(at) if lane["scope"] == "hotspot"]
    remaining = min(scope["limit"] - scope["used"] for scope in budget)
    if remaining <= 0:
        return [{"status": "budget_exhausted", "next_capacity_at": max(
            scope["next_capacity_at"] for scope in budget if scope["next_capacity_at"])}]
    result = []
    enqueued = 0
    window = int(now.timestamp()) // 7200
    remaining_gaps = gaps.copy()
    while configured:
        if enqueued >= min(3, remaining):
            break
        sid, labels = max(configured, key=lambda pair: len(pair[1] & remaining_gaps))
        configured.remove((sid, labels))
        source = scheduler.sources[sid]
        row = scheduler.db.execute("""SELECT last_checked_at FROM source_health
            WHERE project_id=? AND source_id=?""", (scheduler.project, sid)).fetchone()
        if row and row[0] and row[0] >= (now - timedelta(hours=2)).isoformat(timespec="seconds"):
            result.append({"source_id": sid, "status": "checked_recently"})
            continue
        digest = hashlib.sha256(f"{key}:{window}".encode()).hexdigest()[:24]
        task = scheduler.enqueue(source["source_id"], "watch_event", "watch:" + digest,
                                 note="AI 热点定向检查 " + key)
        result.append(task)
        if task["status"] in ("queued", "merged", "duplicate"):
            enqueued += 1
            remaining_gaps.difference_update(labels)
    return result
