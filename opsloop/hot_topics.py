"""Aggregate independently reviewed evidence and rank editorial attention."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
import json
import re
import sqlite3
from unicodedata import normalize
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import launch_priority


def canonical(url):
    value = urlsplit(url)
    query = urlencode(sorted((key, entry) for key, entry in parse_qsl(value.query, keep_blank_values=True)
                             if not key.casefold().startswith('utm_') and key.casefold() not in ('fbclid', 'gclid')))
    return urlunsplit((value.scheme, value.netloc.casefold(), value.path.rstrip('/'), query, ''))


def normalized(text):
    return re.sub(r'[\s‐‑‒–—−_-]+', ' ', normalize('NFKC', text).casefold()).strip()


def identity(context):
    key = canonical(context['anchor_url']) + '\n' + normalized(context['entity'])
    return sha256(key.encode()).hexdigest()[:24]


def valid_context(context):
    if not isinstance(context, dict):
        return False
    try:
        url = urlsplit(context['anchor_url'])
        event_at = datetime.fromisoformat(context['anchor_at'])
        return (url.scheme == 'https' and bool(url.hostname) and event_at.tzinfo is not None
                and all(isinstance(context[key], str) and 0 < len(context[key].strip()) <= limit
                        for key, limit in (('entity', 100), ('headline', 180), ('basis', 1600))))
    except (KeyError, ValueError, TypeError):
        return False


def merge_records(records, previous_angles=()):
    """Combine only explicitly related, individually approved records; retain each proof."""
    groups = defaultdict(list)
    separate = []
    for record in records:
        context = record['angle'].get('event_context')
        if (record["angle"]["topic_type"] == "hot_event" or record["angle"].get("source_review_version")) and valid_context(context):
            groups[identity(context)].append(record)
        else:
            separate.append(record)
    previous = {identity(angle["event_context"]): angle["event_context"]["anchor_at"]
                for angle in previous_angles if valid_context(angle.get("event_context"))}
    for key, members in sorted(groups.items()):
        separate.append(combine(key, members, previous.get(key)))
    return separate


def combine(key, members, prior_anchor=None):
    members = sorted(members, key=lambda item: item['angle']['angle_ref'])
    anchor = next((item for item in members if any(canonical(fact['source_url']) ==
                  canonical(item['angle']['event_context']['anchor_url']) for fact in item['evidence'])), members[0])
    angles = [item['angle'] for item in members]
    refs = [angle['angle_ref'] for angle in angles]
    proofs = [angle['publication_precheck'] for angle in angles]
    facts = list({fact["claim_ref"]: fact for item in members for fact in item["evidence"]}.values())
    claim_refs = [fact['claim_ref'] for fact in facts]
    basis = min([angle['time_basis'] for angle in angles] +
                [angle['event_context']['anchor_at'] for angle in angles] + ([prior_anchor] if prior_anchor else []))
    version = int(sha256(json.dumps([refs, basis]).encode()).hexdigest()[:12], 16) + 1
    ref = f'event-angle-{key}@{version}'
    deadline = min([proof['valid_until'] for proof in proofs] + [fact['valid_until'] for fact in facts])
    context = dict(anchor['angle']['event_context'], anchor_at=basis)
    angle = dict(anchor['angle'])
    angle.update(cluster_ref=f'event-theme-{key}@1', angle_ref=ref, event_context=context,
                 title=context['headline'], time_basis=basis,
                 audience='；'.join(dict.fromkeys(item['audience'] for item in angles)),
                 business_question=f'{context["entity"]} 的核心变化、代表性应用及实际开放和验证边界是什么？',
                 angle='围绕同一事件整合已复核材料，突出核心对象和新增能力，选择代表性案例并说明用途、行业价值与已知限制；'
                       '各案例逐条使用对应证据，保留发布者归因、原始时间与证据边界。' +
                       '\n' + '\n'.join(f'• {item["title"]}：{item["angle"]}' for item in angles),
                 required_claim_refs=claim_refs,
                 member_angle_refs=refs,
                 member_titles=[item['title'] for item in angles],
                 formats=list(dict.fromkeys(form for item in angles for form in item['formats'])))
    angle['news_value'] = min(angles, key=launch_priority.news_rank).get('news_value',
                            {'tier': 'industry', 'basis': '已复核的同一事件多项公开材料'})
    # Eligibility comes from the already-reviewed constituents. Retain their bindings and
    # each rule's complete explanation rather than substituting a new unsupported claim.
    checks = {}
    for rule in proofs[0].get('checks', {}):
        values = [proof['checks'][rule] for proof in proofs]
        checks[rule] = {'outcome': 'clear' if any(value['outcome'] == 'clear' for value in values) else 'not_applicable',
                        'basis_ref': '\n'.join(dict.fromkeys(value['basis_ref'] for value in values)),
                        'evidence_ref': ', '.join(dict.fromkeys(value['evidence_ref'] for value in values))}
    inputs = {item['id']: item for proof in proofs for item in proof.get('lead_refs', [])}
    angle['publication_precheck'] = dict(proofs[0], angle_ref=ref, review_ref=f'event-review-{key}@{version}',
                                         claim_refs=claim_refs, valid_until=deadline, checks=checks,
                                         reviewed_at=max(proof['reviewed_at'] for proof in proofs),
                                         lead_refs=list(inputs.values()),
                                         member_reviews=[proof['review_ref'] for proof in proofs])
    angle['publication_precheck'].pop('review_key', None)
    angle['publication_precheck'].pop('analysis_batch_id', None)
    ratings = {}
    for dimension in angle['judgements']:
        # A consolidated angle retains the strongest demonstrated audience value and
        # weakest material feasibility/evidence in the included cases.
        choice = min if dimension in ('production_feasibility', 'evidence_quality') else max
        values = [item['judgements'][dimension] for item in angles]
        ratings[dimension] = {'grade': choice(value['grade'] for value in values),
                              'basis': '；'.join(dict.fromkeys(value['basis'] for value in values))}
    if len(members) > 1:
        ratings["differentiation"]["basis"] = (
            f'已独立复核的 {len(members)} 份同一事件材料汇总，比较不同代表性应用的证据、能力和开放边界。')
    angle['judgements'] = ratings
    launch = next((item['major_launch'] for item in angles if item.get('major_launch')), None)
    if launch:
        angle['major_launch'] = launch
    else:
        angle.pop('major_launch', None)
    return dict(anchor, angle=angle, evidence=facts)


def aliases_for(angle, evidence):
    context = angle.get('event_context')
    if valid_context(context):
        return [context['entity']]
    # Historical records lacking explicit identity retain precise model names or full headlines.
    facts = [evidence.get(ref, {}) for ref in angle.get('required_claim_refs', [])]
    texts = [angle['title']] + [fact.get('source_title', '') for fact in facts]
    model = re.compile(
        r"\b(?:GPT[- ‑–]?(?:[\d.]+(?:\s+Cyber)?|Ada)|Claude\s+(?:Opus\s+|Sonnet\s+)?[\d.]+"
        r"|Gemini\s+[\d.]+|DeepSeek[- ]?[VR][\d.]+|Qwen[- ]?[\d.]+"
        r"|(?:GLM|Grok|Hy|DeepSeek|Llama|ERNIE|Mistral)[- ]?\d+(?:\.\d+)*(?:\s+(?:Flash|Max|Pro|Turbo))?)\b",
        re.I,
    )
    names = list(dict.fromkeys(match.group() for text in texts for match in model.finditer(text)))
    return names if len(names) == 1 else texts


def alias_regex(alias):
    needle = normalized(alias)
    if len(needle) < 3:
        return None
    pattern = re.escape(needle)
    if needle[0].isascii() and needle[0].isalnum():
        pattern = r'(?<![a-z0-9])' + pattern
    if needle[-1].isascii() and needle[-1].isalnum():
        pattern += r'(?![a-z0-9]|\.[0-9])'
    return re.compile(pattern)


def contains(text, alias):
    pattern = alias_regex(alias)
    return bool(pattern and pattern.search(normalized(text)))


def attention_data(storage, project, angles, facts, now):
    """Read authorized, already-collected records; no external request or guessed metrics."""
    unknown = {'state': 'unknown', 'points': 15, 'basis': '未取得足够可归因的独立传播观察',
               'coverage': 'unknown', 'observed_at': None, 'publisher_count': 0, 'recent_publisher_count': 0, 'previous_publisher_count': 0,
               'discussion_count': 0, 'discussion_items': [], 'items': []}
    results = {angle['angle_ref']: dict(unknown) for angle in angles}
    try:
        config = json.loads((storage / 'config/collector-sources.json').read_text())
        profiles = {source['source_id']: dict(source['intelligence'], platform=source.get('platform_id')) for source in config['sources']
                    if source.get('enabled') and source.get('intelligence')}
        path = (storage / 'data/collector.db').resolve(strict=True)
        start = (now - timedelta(hours=24)).isoformat(timespec='seconds')
        end = now.isoformat(timespec='seconds')
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
            db.row_factory = sqlite3.Row
            rows = list(db.execute('''SELECT id, source_id, title, summary, link, published_at, first_discovered_at
                  FROM collector_news WHERE project_id=? AND published_at BETWEEN ? AND ?
                  AND first_discovered_at<=? ORDER BY published_at DESC,id DESC''', (project, start, end, end)))
            health = list(db.execute("SELECT source_id,last_success_at FROM source_health WHERE project_id=? AND last_success_at BETWEEN ? AND ?", (project, start, end)))
        rows = [(row, normalized(row["title"] or "")) for row in rows]
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        return results
    fact_index = {fact['claim_ref']: fact for fact in facts}
    recent = now - timedelta(hours=6)
    previous = now - timedelta(hours=12)
    platforms = {"x", "xiaohongshu", "weibo", "zhihu", "douyin", "bilibili", "youtube", "linkedin", "bluesky", "toutiao"}
    for angle in angles:
        if angle["topic_type"] != "hot_event" and not angle.get("source_review_version"):
            continue
        patterns = [value for alias in aliases_for(angle, fact_index) if (value := alias_regex(alias))]
        event_at = datetime.fromisoformat(angle.get("event_context", {}).get("anchor_at", angle["time_basis"]))
        origin_urls = {canonical(fact_index[ref]['source_url']) for ref in angle['required_claim_refs']
                       if ref in fact_index}
        origin_hosts = {urlsplit(url).hostname for url in origin_urls}
        seen_links, seen_titles, publishers, recent_publishers, previous_publishers = set(), set(), set(), set(), set()
        items, discussion_items = [], []
        for row, normalized_title in rows:
            profile = profiles.get(row['source_id'], {})
            social = profile.get('platform') in platforms and profile.get('role') in ('lead', 'specialist', 'media')
            independent = profile.get('role') in ('media', 'specialist')
            if not social and not independent:
                continue
            link = canonical(row['link'])
            if link in origin_urls or (not social and urlsplit(link).hostname in origin_hosts):
                continue
            title = row['title'] or ''
            if datetime.fromisoformat(row["published_at"]) < event_at:
                continue
            if not any(pattern.search(normalized_title) for pattern in patterns):
                continue
            headline = re.sub(r'[^\w]+', '', normalized(title))
            if link in seen_links or headline in seen_titles:
                continue
            seen_links.add(link)
            seen_titles.add(headline)
            publisher = profile['publisher_id']
            item = {'id': row['id'], 'source_id': row['source_id'], 'publisher': publisher,
                    'region': profile['region'], 'platform': profile.get('platform'), 'title': title, 'url': row['link'],
                    'published_at': row['published_at'], 'observed_at': row['first_discovered_at']}
            if social:
                discussion_items.append(item)
            if not independent:
                continue
            published = datetime.fromisoformat(row['published_at'])
            if published >= recent:
                recent_publishers.add(publisher)
            elif published >= previous:
                previous_publishers.add(publisher)
            if publisher not in publishers:
                items.append(item)
            publishers.add(publisher)
        coverage = defaultdict(set)
        checked_at = []
        for row in health:
            profile = profiles.get(row["source_id"], {})
            checked = datetime.fromisoformat(row["last_success_at"])
            if profile.get("role") in ("media", "specialist") and checked >= max(event_at, recent):
                coverage[profile["region"]].add(profile["publisher_id"])
                checked_at.append(row["last_success_at"])
        sufficient = all(len(coverage[region]) >= 3 for region in ("domestic", "international"))
        coverage_state = "sufficient" if sufficient else "partial" if checked_at else "unknown"
        coverage_info = {"coverage": coverage_state,
                         "coverage_publishers": {region: len(coverage[region]) for region in ("domestic", "international")},
                         "observed_at": max(checked_at + [item["observed_at"] for item in items + discussion_items], default=None)}
        results[angle["angle_ref"]].update(coverage_info)
        if not publishers and not discussion_items and sufficient:
            results[angle["angle_ref"]].update(state="not_observed", points=8,
                                               basis="国内外各至少三家独立媒体或专业来源在事件发布后近6小时成功采集，未观察到主体相关报道；仅代表已采集范围")
        if publishers or discussion_items:
            count = len(publishers)
            growth = max(0, len(recent_publishers) - len(previous_publishers))
            discussion_publishers = {item["publisher"] for item in discussion_items}
            points = min(30, 15 + max(0, count - 1) * 4 + min(3, growth) + min(3, len(discussion_publishers)))
            results[angle['angle_ref']] = {'state': 'observed', 'points': points, 'publisher_count': count,
                                          'recent_publisher_count': len(recent_publishers),
                                          'previous_publisher_count': len(previous_publishers),
                                          'discussion_count': len(discussion_publishers),
                                          'recent_discussion_count': len({item['publisher'] for item in discussion_items
                                                                         if datetime.fromisoformat(item['published_at']) >= recent}),
                                          'discussion_items': discussion_items[:20],
                                          'items': items[:20],
                                          'basis': '24 小时内去重媒体及专业作者观察，近 6 小时增量；同发布方仅计一次，非全网流量或独立事实验证',
                                          **coverage_info}
    return results


def trending(attention):
    recent = attention.get("recent_publisher_count", 0)
    previous = attention.get("previous_publisher_count", 0)
    return attention.get("state") == "observed" and (
        recent >= 2 and recent > previous or attention.get("recent_discussion_count", 0) >= 2
    )


def attention_order(attention):
    return (not trending(attention), -attention.get("recent_discussion_count", 0),
            -max(0, attention.get("recent_publisher_count", 0) - attention.get("previous_publisher_count", 0)),
            -attention.get("recent_publisher_count", 0), -attention.get("publisher_count", 0))


def priority(card, attention, now=None):
    tier = launch_priority.news_rank(card)
    importance = (30, 18, 6, 3)[tier]
    scores = card['score_detail']
    freshness = scores["freshness"]
    time_points = freshness["points"]
    if now is not None and card["topic_type"] == "hot_event":
        hours = (now - datetime.fromisoformat(freshness["basis"])).total_seconds() / 3600
        time_points = 15 if hours <= 8 else 9 if hours <= 16 else 3 if hours <= 24 else 0
    detail = {'importance': {'points': importance, 'basis': card.get('news_value', {}).get('basis', '现行新闻等级')},
              'attention': attention,
              'audience': {'points': scores['business_value']['grade'] * 4, 'basis': scores['business_value']['basis']},
              'timeliness': {'points': time_points, 'basis': freshness['basis']},
              'differentiation': {'points': scores['differentiation']['grade'], 'basis': scores['differentiation']['basis']}}
    return sum(value['points'] for value in detail.values()), detail


def rank_score(card):
    return card['priority_score'] if card.get('priority_score') is not None else card['score']
