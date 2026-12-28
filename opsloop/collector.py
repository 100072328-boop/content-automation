"""Authorized media collection with durable runs and source versions."""
import argparse
import hashlib
import hmac
import html
import http.client
import json
import os
import stat
import re
import sqlite3
import ssl
import time
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlparse, urlsplit, urlunsplit
from xml.etree import ElementTree
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import components, project_control
from .rsshub_source import is_local_rsshub_x


class CollectionError(ValueError):
    pass


DELIVERY_LINKS = {
    "xiaohongshu": ("www.xiaohongshu.com", r"/(?:explore|discovery/item)/([0-9a-f]{24})/?"),
    "wechat-channels": ("weixin.qq.com", r"/sph/([A-Za-z0-9_-]{4,120})/?"),
    "toutiao": ("www.toutiao.com", r"/(article/[0-9]+|video/[0-9]+|w/[0-9]+)/?"),
}

CATALOGUE_LINKS = {
    **DELIVERY_LINKS,
    "wechat-official": ("mp.weixin.qq.com", r"/s/([A-Za-z0-9_-]{4,120})/?"),
    "weibo": ("weibo.com", r"/[0-9]+/([A-Za-z0-9]+)/?"),
}

XINHUA_PUBLISHERS = {
    "xiaohongshu": ("新华社", "新华社小红书"),
    "wechat-channels": ("新华社",),
    "wechat-official": ("新华社", "新华社研究院"),
    "weibo": ("新华社",),
}
XINHUA_INDEX_URL = "https://sc.news.cn/topic/gssc/scyw.htm"
XINHUA_EDITION = re.compile(r"https://sc\.news\.cn/topic/gssc/gssc([1-9][0-9]{0,6})\.htm")

PUBLISHER_REFERENCE_LINKS = {
    "x": {"x.com": r"/[A-Za-z0-9_]{1,15}/status/[0-9]+", "twitter.com": r"/[A-Za-z0-9_]{1,15}/status/[0-9]+"},
    "linkedin": {"www.linkedin.com": r"/(?:posts/[A-Za-z0-9_%.-]+|feed/update/urn:li:(?:activity|share|ugcPost):[0-9]+|pulse/[a-z0-9-]+)"},
    "bilibili": {"www.bilibili.com": r"/video/(?:BV[A-Za-z0-9]+|av[0-9]+)"},
    "zhihu": {"zhuanlan.zhihu.com": r"/p/[0-9]+", "www.zhihu.com": r"/question/[0-9]+/answer/[0-9]+"},
    "douyin": {"www.douyin.com": r"/video/[0-9]+", "v.douyin.com": r"/[A-Za-z0-9_-]{4,24}"},
    "weibo": {"weibo.com": r"/(?:detail/[0-9]+|[0-9]+/[A-Za-z0-9]+)",
              "m.weibo.cn": r"/(?:detail|status)/[A-Za-z0-9]+"},
    "kuaishou": {"www.kuaishou.com": r"/short-video/[A-Za-z0-9_-]+"},
    "toutiao": {"www.toutiao.com": r"/(?:article|video|w)/[0-9]+"},
}

MARKDOWN_INDEX_LAYOUTS = {"recorded_videos": "bilibili", "dated_news": "x", "publication_list": "zhihu"}
AI_ERA_INDEX_URL = "https://www.greenpulse-talent.com/read-ai-era"
AI_ERA_AUTHOR = "Alyssa Christensen"
ITHOME_ARCHIVE = "https://www.ithome.com/list/"
ITHOME_TZ = ZoneInfo("Asia/Shanghai")
ITHOME_RSS = "ithome-tech-rss"
BROWSER_PROFILES = {
    "douyin": ("www.douyin.com", r"/user/MS4w[A-Za-z0-9_-]{10,160}", "www.douyin.com", r"/video/[0-9]+"),
    "bilibili": ("space.bilibili.com", r"/[1-9][0-9]{0,19}/upload/video", "www.bilibili.com", r"/video/BV[A-Za-z0-9]+"),
}


BROWSER_ARTICLES = {
    "wechat-channels": ("weixin.qq.com", r"/sph/[A-Za-z0-9_-]{4,120}"),
    "wechat-official": ("mp.weixin.qq.com", r"/s/[A-Za-z0-9_-]{4,120}"),
    "zhihu": ("zhuanlan.zhihu.com", r"/p/[0-9]+"),
    "linkedin": ("www.linkedin.com", r"/pulse/[a-z0-9-]+"),
    "weibo": ("weibo.com", r"/[0-9]+/[A-Za-z0-9]+"),
    "x": ("x.com", r"/[A-Za-z0-9_]{1,15}/status/[0-9]+"),
}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_text(value):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value or "")).strip())


GPT_VERSION_PREFIX = r"(?<![A-Za-z0-9])gpt[\s_\u2010-\u2015\u2212-]*"
GPT_VERSION_END = r"(?![0-9]|[.．][0-9])"
GPT_VERSION = re.compile(GPT_VERSION_PREFIX + r"([0-9]+(?:[.．][0-9]+)+)" + GPT_VERSION_END, re.I)


def gpt_version_query(query):
    version = GPT_VERSION.search(query)
    if version is None:
        return None
    digits = r"[.．]".join(re.split(r"[.．]", version[1]))
    return re.compile(re.escape(query[:version.start()]) + GPT_VERSION_PREFIX + digits
                      + GPT_VERSION_END + re.escape(query[version.end():]), re.I)


def local_name(tag):
    return tag.rsplit("}", 1)[-1].lower()


def item_link(element):
    for child in element:
        if local_name(child.tag) == "link" and child.attrib.get("rel", "alternate") == "alternate":
            return (child.attrib.get("href") or child.text or "").strip()
    return ""


def parse_published(value):
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    if parsed.tzinfo is None:
        return None
    try:
        return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")
    except (ValueError, OverflowError):
        return None


def parse_source_published(value, epoch):
    if epoch and re.fullmatch(r"[0-9]{1,16}", value):
        try:
            scale = 1000 if epoch == "milliseconds" else 1
            return datetime.fromtimestamp(int(value) / scale, timezone.utc).isoformat(timespec="seconds")
        except (ValueError, OSError, OverflowError):
            return None
    return parse_published(value)


def mapped_value(item, path):
    for key in path.split("."):
        if isinstance(item, dict):
            item = item.get(key)
        elif isinstance(item, list) and key.isascii() and key.isdigit() and len(key) <= 4:
            index = int(key)
            item = item[index] if index < len(item) else None
        else:
            return None
    return item


def xml_value(element, path):
    for segment in path.split("."):
        if segment.startswith("@"):
            return element.get(segment[1:])
        if segment == "link":
            value = item_link(element)
            return value or None
        namespace, sep, name = segment.partition(":")
        if not sep:
            name = namespace
        element = next((child for child in element if local_name(child.tag) == name.lower()
                        and (child.tag.startswith("{http://search.yahoo.com/mrss/}") == (sep == ":" and namespace == "media"))), None)
        if element is None:
            return None
    return " ".join(element.itertext())


def mapped_text(get, paths, normalize=normalize_text):
    for path in paths:
        value = get(path)
        if isinstance(value, (str, int)) and not isinstance(value, bool):
            value = normalize(str(value))
            if value:
                return value
    return ""


def normalized_url(value, source, hosts):
    try:
        url = urlsplit(urljoin(source["url"], value)) if value else None
        if (not url or url.scheme != "https" or url.hostname not in hosts or url.username or url.password
                or url.port not in (None, 443) or not url.path.startswith("/")
                or any(char.isspace() or ord(char) < 32 for char in value)):
            return None
        return urlunsplit(("https", url.hostname, url.path, url.query, ""))
    except ValueError:
        return None


def media_entry(get, source, defaults):
    mapping = {**defaults, **source.get("field_map", {})}
    def field(name):
        return mapped_text(get, mapping.get(name, []))

    title = field("title")
    address = mapped_text(get, mapping.get("url", []), str.strip)
    if address and source.get("article_url_prefix"):
        parts = address.split("/")
        if any(part in ("", ".", "..") for part in parts):
            return None
        address = source["article_url_prefix"] + "/".join(quote(part, safe="") for part in parts)
    # Some official feeds retain historical HTTP links although the same host serves HTTPS.
    if address and source.get("upgrade_http_article_links"):
        try:
            parsed = urlsplit(address)
            if parsed.scheme == "http" and parsed.hostname in source["article_hosts"] and parsed.port is None:
                address = parsed._replace(scheme="https").geturl()
        except ValueError:
            return None
    url = normalized_url(address, source, source.get("article_hosts", source["allowed_hosts"]))
    if not title or not url:
        return None
    summary = field("summary")[:4000]
    body = field("body")[:100000] if source.get("capture_body") else ""
    if source.get("capture_body") and source.get("body_extractor") == "trafilatura":
        original = mapped_text(get, mapping.get("body", []), str.strip)
        if original:
            extracted = component_result("html", original.encode("utf-8"))
            body = normalize_text(extracted.get("text") or body)[:100000]
    attribution = field("source")[:600]
    date = field("published_at")
    if source.get("published_timezone") and re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}[ T]\d{1,2}:\d{1,2}:\d{1,2}", date):
        parts = [int(part) for part in re.findall(r"\d+", date)]
        try:
            date = datetime(*parts, tzinfo=ZoneInfo(source["published_timezone"])).isoformat()
        except ValueError:
            date = ""
    assets = []
    seen = set()
    for path in mapping.get("media_urls", []):
        value = get(path)
        for item in value if isinstance(value, list) else [value]:
            address = normalized_url(item.strip(), source, source.get("asset_hosts", [])) if isinstance(item, str) else None
            if address and address not in seen:
                assets.append(address)
                seen.add(address)
            if len(assets) == 20:
                break
        if len(assets) == 20:
            break
    return {
        "source_object_id": (field("id") or url)[:2048],
        "canonical_url": url,
        "title": title[:600],
        "summary": summary,
        "body": body or None,
        "publisher": attribution or None,
        "media_urls": assets,
        "language": field("language")[:24] or ("zh" if re.search(r"[\u4e00-\u9fff]", title + summary) else "en"),
        "source_published_at": parse_source_published(date, source.get("published_epoch")),
    }


def validate_entries(items, entries):
    valid = [entry for entry in entries if entry is not None]
    if items and not valid:
        raise CollectionError("响应包含记录，但没有标题及允许范围内的 HTTPS 原文链接")
    return valid


def parse_feed(payload, source):
    parsed = component_result("feed", payload)
    if not parsed.get("version"):
        raise CollectionError("响应不是 RSS/Atom Feed")
    if parsed.get("invalid_xml"):
        raise CollectionError("RSS/Atom XML 不完整或无法解析")
    try:
        root = ElementTree.fromstring(payload)
        raw_items = [element for element in root.iter() if local_name(element.tag) in ("item", "entry")]
    except (ElementTree.ParseError, LookupError, ValueError):
        root = None
        raw_items = []
    channel = source.get("youtube_channel_id")
    if channel:
        tag = "{http://www.youtube.com/xml/schemas/2015}channelId"
        if (root is None or root.findtext(tag) not in (channel, channel[2:])
                or any(item.findtext(tag) != channel for item in raw_items)):
            raise CollectionError("YouTube 订阅返回的频道身份与配置不符")
    handle = source.get("rsshub_x_handle")
    if handle:
        profile = root.findtext("./channel/link") if root is not None else None
        if not profile or profile.lower() != f"https://x.com/{handle.lower()}":
            raise CollectionError("RSSHub 返回的 X 账号身份与配置不符")
    items = parsed["entries"]
    defaults = {
        "title": ["title"], "url": ["link"], "id": ["guid", "id"],
        "summary": ["description", "summary"], "body": ["encoded", "content"],
        "published_at": ["pubdate", "published"],
    }
    if "platform_id" not in source:
        # Preserve historical RSS mappings for sources configured before media connectors.
        defaults["summary"].append("content")
    entries = []
    for index, item in enumerate(items):
        raw = raw_items[index] if len(raw_items) == len(items) else None
        entries.append(media_entry(lambda path: feed_value(item, raw, path), source, defaults))
    valid = validate_entries(items, entries)
    if handle:
        for entry in valid:
            url = urlsplit(entry["canonical_url"])
            match = re.fullmatch(r"/([A-Za-z0-9_]{1,15})/status/([0-9]+)", url.path)
            if not match or match[1].lower() != handle.lower() or not entry["source_published_at"]:
                raise CollectionError("RSSHub 原帖作者、原帖链接或发布时间无法核实")
            entry["canonical_url"] = f"https://x.com/{handle.lower()}/status/{match[2]}"
            entry["source_object_id"] = match[2]
    return valid


def component_result(action, payload):
    try:
        return components.execute(action, payload)
    except components.ComponentError as error:
        raise CollectionError(str(error)) from None


def feed_value(item, raw, path):
    # Original XML preserves custom field paths, IDs, date precision and old source mappings.
    if raw is not None:
        value = xml_value(raw, path)
        if value is not None:
            return value
        if path in ("description", "summary", "content", "encoded", "published", "pubdate", "updated"):
            return None
    aliases = {"guid": "id", "pubdate": "published", "description": "summary", "creator": "author"}
    if path == "link":
        return next((link.get("href") for link in item.get("links", [])
                     if link.get("rel", "alternate") == "alternate"), item.get("link"))
    if path in ("encoded", "content"):
        return next((value.get("value") for value in item.get("content", []) if value.get("value")), None)
    if path.startswith("media:"):
        key, _, attribute = path[6:].partition(".@")
        return next((value.get(attribute) for value in item.get("media_" + key, [])
                     if isinstance(value, dict) and value.get(attribute)), None)
    return item.get(aliases.get(path, path))


def parse_official_article_timestamp(payload, day, now):
    values = component_result("news-date", payload)
    dates = {parse_published(value) for value in values if isinstance(value, str)}
    dates.discard(None)
    if len(dates) != 1:
        return None
    published = dates.pop()
    # A publisher's local date can differ from its normalized UTC date by one day.
    if (published > now or abs((date.fromisoformat(published[:10]) - date.fromisoformat(day)).days) > 1):
        return None
    return published


def parse_official_news_index(payload, source):
    rows = component_result("news-index:" + source["index_layout"], payload)
    entries = {}
    for row in rows:
        value = row["date"]
        published = parse_published(value)
        day = None
        if not published:
            for pattern in ("%Y-%m-%d", "%b %d, %Y", "%B %d, %Y", "%Y/%m/%d"):
                try:
                    day = datetime.strptime(value, pattern).date().isoformat()
                    break
                except ValueError:
                    continue
            if not day:
                continue
        data = {"title": row["title"], "url": row["link"],
                "source": source["name"], "summary": row["summary"],
                "published_at": published or ""}
        entry = media_entry(data.get, source, {key: [key] for key in data})
        if not entry:
            continue
        if day:
            entry["published_date"] = day
        entry["evidence_url"] = source["url"]
        entries.setdefault(entry["canonical_url"], entry)
    if not entries:
        raise CollectionError("官方新闻目录没有可核验的日期及同站原文链接")
    return sorted(entries.values(), key=lambda item: item["source_published_at"] or item["published_date"],
                  reverse=True)


def parse_html_article(payload, source):
    extracted = component_result("html", payload)
    if not extracted.get("title") or not extracted.get("text"):
        raise CollectionError("新闻页面缺少可识别题名或正文")
    data = {"id": source["url"], "url": source["url"], "title": extracted["title"],
            "source": extracted.get("author") or source.get("publisher", source["name"]),
            "summary": extracted.get("description") or "", "body": extracted["text"],
            "published_at": extracted.get("date") or ""}
    entry = media_entry(data.get, source, {key: [key] for key in data})
    if entry is None:
        raise CollectionError("新闻页面地址不在来源范围内")
    value = extracted.get("date")
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            entry["published_date"] = date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    entry["evidence_url"] = source["url"]
    return [entry]


def parse_edgar_submissions(payload):
    if not isinstance(payload, dict):
        raise CollectionError("SEC 申报响应缺少公司记录")
    cik = str(payload.get("cik", ""))
    recent = mapped_value(payload, "filings.recent")
    required = ("accessionNumber", "primaryDocument", "form", "acceptanceDateTime")
    if not re.fullmatch(r"[0-9]{1,10}", cik) or not isinstance(recent, dict):
        raise CollectionError("SEC 申报响应缺少 CIK 或近期申报")
    columns = [recent.get(key) for key in required]
    if not all(isinstance(column, list) for column in columns) or len({len(column) for column in columns}) != 1:
        raise CollectionError("SEC 近期申报字段的行数不一致")
    items = []
    descriptions = recent.get("primaryDocDescription")
    for index, (accession, document, form, accepted) in enumerate(zip(*columns)):
        if (not isinstance(accession, str) or not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession)
                or not isinstance(document, str) or not all(
                    re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]*", segment) for segment in document.split("/"))
                or not isinstance(form, str) or not form):
            raise CollectionError("SEC 申报编号、文档名或表单类型无效")
        identifier = accession.replace("-", "")
        description = descriptions[index] if isinstance(descriptions, list) and index < len(descriptions) else None
        items.append({"accession": accession, "title": form + " " + accession,
                      "publisher": payload.get("name"), "accepted": accepted, "description": description,
                      "url": f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{identifier}/{document}"})
    return items


def parse_x_search(payload):
    items = mapped_value(payload, "data")
    count = mapped_value(payload, "meta.result_count")
    if items is None and type(count) is int and count == 0 and not payload.get("errors"):
        return []
    return items


def parse_hn_search(payload):
    hits = mapped_value(payload, "hits")
    if not isinstance(hits, list) or len(hits) > 50:
        raise CollectionError("Hacker News 查询须返回有界讨论列表")
    items = []
    for hit in hits:
        if not isinstance(hit, dict):
            raise CollectionError("Hacker News 讨论记录无效")
        identifier = hit.get("objectID")
        if not isinstance(identifier, str) or not re.fullmatch(r"[0-9]{1,20}", identifier):
            raise CollectionError("Hacker News 讨论标识无效")
        if (not isinstance(hit.get("title"), str) or not hit["title"].strip()
                or not isinstance(hit.get("created_at"), str)
                or not parse_source_published(hit["created_at"], None)):
            continue
        items.append({
            "id": identifier,
            "title": hit["title"],
            "url": "https://news.ycombinator.com/item?id=" + identifier,
            "published_at": hit["created_at"],
            "source": hit.get("author"),
            "summary": hit.get("story_text") or hit.get("url") or "",
        })
    return items


def parse_douyin_videos(payload, items_path):
    code = mapped_value(payload, "data.error_code")
    if type(code) is not int:
        raise CollectionError("抖音响应缺少有效业务状态")
    if code == 0:
        items = mapped_value(payload, items_path)
        return [] if items is None and mapped_value(payload, "data.has_more") is False else items
    if code in (10008, 2100007, 2190002, 2190003, 2190004, 2190008, 2190015,
                28001008, 28001012, 28001015, 28001018):
        raise CredentialError("抖音凭证无效、过期或缺少作品读取权限")
    if code in (2190001, 2190020, 28001052, 28003017, 28003018):
        raise ProviderRateLimitError()
    if code in (2100004, 28001005, 28001006):
        raise TemporarySourceError("抖音服务暂时异常")
    raise CollectionError(f"抖音接口返回业务错误 {code}")


def parse_kuaishou_videos(payload, items_path):
    code = mapped_value(payload, "result")
    if type(code) is not int:
        raise CollectionError("快手响应缺少有效业务状态")
    if code == 1:
        items = mapped_value(payload, items_path)
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise CollectionError("快手响应缺少作品列表")
        return [item for item in items if item.get("pending") is False]
    if code in (100200101, 100200102, 100200106, 100200107, 100200108, 100200109, 100200110, 100200111):
        raise CredentialError("快手凭证或作品读取授权无效")
    if code == 10000302:
        raise ProviderRateLimitError()
    if code in (10000500, 100200500):
        raise TemporarySourceError("快手服务暂时异常")
    raise CollectionError(f"快手接口返回业务错误 {code}")


def parse_linkedin_posts(payload):
    items = mapped_value(payload, "elements")
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise CollectionError("LinkedIn 响应缺少机构帖文列表")
    posts = []
    for item in items:
        if (item.get("lifecycleState") != "PUBLISHED" or item.get("visibility") != "PUBLIC"
                or mapped_value(item, "distribution.feedDistribution") != "MAIN_FEED"):
            continue
        urn = item.get("id")
        if not isinstance(urn, str) or not re.fullmatch(r"urn:li:(?:share|ugcPost):[0-9]+", urn):
            raise CollectionError("LinkedIn 帖文标识格式无效")
        posts.append(dict(item, permalink=f"https://www.linkedin.com/feed/update/{urn}/"))
    return posts


def parse_wechat_publications(payload):
    if not isinstance(payload, dict):
        raise CollectionError("公众号发布列表响应格式无效")
    code = payload.get("errcode", 0)
    if code in (40001, 40014, 40164, 41001, 42001, 48001, 48002):
        raise CredentialError("公众号凭证无效、IP 无授权或缺少发布列表读取权限")
    if code in (45009, 45011):
        raise ProviderRateLimitError()
    if code == -1:
        raise TemporarySourceError("公众号 API 暂时不可用")
    if type(code) is not int or code != 0:
        raise CollectionError("公众号发布列表返回业务错误")
    groups = payload.get("item")
    if groups is None and payload.get("item_count") == 0:
        return []
    if not isinstance(groups, list):
        raise CollectionError("公众号响应缺少已发布文章列表")
    articles = []
    for group in groups:
        items = mapped_value(group, "content.news_item")
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise CollectionError("公众号发布记录缺少文章详情")
        articles.extend(item for item in items if item.get("is_deleted") not in (True, 1))
    return articles


def parse_bilibili_archives(payload):
    code = mapped_value(payload, "code")
    if code in (4001, 4002, 127000, 127001, 127002, 127003, 127004, 127005, 127006,
                127007, 127008, 127011, 127304, 127305, 127308):
        raise CredentialError("B 站签名、应用或创作者读取授权无效")
    if code in (127009, 127306):
        raise ProviderRateLimitError()
    if code in (4010, 4011, 123002):
        raise TemporarySourceError("B 站稿件读取服务暂时不可用")
    if type(code) is not int or code != 0:
        raise CollectionError("B 站稿件接口返回业务错误")
    items = mapped_value(payload, "data.list")
    if items is None and mapped_value(payload, "data.page.total") == 0:
        return []
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise CollectionError("B 站响应缺少稿件列表")
    archives = []
    for item in items:
        state = mapped_value(item, "addit_info.state")
        copyright = item.get("copyright")
        if type(state) is int and type(copyright) is int and state == 0 and copyright == 1:
            archives.append(item)
    return archives


def check_weibo_error(payload):
    if not isinstance(payload, dict):
        raise CollectionError("微博时间线响应格式无效")
    code = payload.get("error_code")
    if code in (10005, 10006, 10014, 21301, 21314, 21315, 21316, 21317, 21327, 21335):
        raise CredentialError("微博令牌、应用或当前账号时间线读取权限无效")
    if code in (10022, 10023, 10024):
        raise ProviderRateLimitError()
    if code in (10001, 10002, 10009):
        raise TemporarySourceError("微博时间线服务暂时不可用")
    if "error_code" in payload or "error" in payload:
        raise CollectionError("微博时间线返回业务错误")


def parse_weibo_timeline(payload, source):
    check_weibo_error(payload)
    uid = dict(parse_qsl(urlsplit(source["url"]).query)).get("uid")
    items = payload.get("statuses")
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise CollectionError("微博响应缺少时间线列表")
    posts = []
    for item in items:
        if "retweeted_status" in item:
            continue
        user = mapped_value(item, "user.idstr") or mapped_value(item, "user.id")
        if str(user) != uid:
            raise CollectionError("微博时间线返回了配置账号范围外的帖子")
        identifier = str(item.get("idstr") or item.get("id", ""))
        if not re.fullmatch(r"[0-9]{1,25}", identifier):
            raise CollectionError("微博帖子标识格式无效")
        posts.append(dict(item, post_id=identifier, permalink=f"https://weibo.com/detail/{identifier}"))
    return posts


def parse_zhihu_search(payload):
    code = mapped_value(payload, "Code")
    if code == 20001:
        raise CredentialError("知乎 Access Secret 无效或缺少搜索权限")
    if code in (30001, 30002):
        raise ProviderRateLimitError()
    if code == 90001:
        raise TemporarySourceError("知乎搜索服务暂时不可用")
    if type(code) is not int or code != 0:
        raise CollectionError("知乎搜索接口返回业务错误")
    items = mapped_value(payload, "Data.Items")
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise CollectionError("知乎搜索响应缺少结果列表")
    for item in items:
        kind = item.get("ContentType")
        identifier = item.get("ContentID")
        if isinstance(kind, str) and isinstance(identifier, str) and kind and identifier:
            item["qualified_id"] = f"{kind}:{identifier}"
    return items


def parse_authorized_delivery(payload, source, event_id):
    if (not isinstance(payload, dict) or type(payload.get("schema_version")) is not int
            or payload["schema_version"] != 1 or payload.get("platform_id") != source["platform_id"]
            or payload.get("supplier") != source.get("delivery_supplier")
            or not isinstance(event_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", event_id)
            or payload.get("delivery_id") != event_id):
        raise CollectionError("交付批次的平台、供给方、版本或事件 ID 不匹配")
    items = payload.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= 100:
        raise CollectionError("交付批次须包含 1–100 条记录")
    host, pattern = DELIVERY_LINKS[source["platform_id"]]
    for item in items:
        if (not isinstance(item, dict) or any(not isinstance(item.get(key), str) or not item[key].strip()
                                             for key in ("title", "source", "url"))):
            raise CollectionError("交付记录须包含标题、发布者及原文链接")
        value = item["url"].strip()
        url = normalized_url(value, source, [host]) if value.startswith("https://") else None
        if not url:
            raise CollectionError("交付记录缺少允许范围内的平台 HTTPS 原文链接")
        match = re.fullmatch(pattern, urlsplit(url).path)
        if not match:
            raise CollectionError("交付记录的原文链接不是支持的平台作品链接")
        identifier = match.group(1)
        path = urlsplit(url).path.rstrip("/")
        item["id"] = identifier
        item["url"] = f"https://{host}{path}"
        published = item.get("published_at")
        if published is not None and (not isinstance(published, str) or not parse_published(published)):
            raise CollectionError("交付记录的源发布时间须含时区或留空")
    return items


class XinhuaCatalogueParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = None
        self.field = None
        self.depth = 0
        self.chunks = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and self.field == "title" and self.row is not None:
            self.row.setdefault("url", attrs.get("href"))
        if tag != "div":
            return
        if self.field:
            self.depth += 1
            return
        classes = set((attrs.get("class") or "").split())
        if "scpd_fxum" not in classes:
            return
        if "title" in classes:
            self.row = {}
        if self.row is None:
            return
        self.field = next((name for name in ("title", "from", "time") if name in classes), None)
        if self.field:
            self.depth, self.chunks = 1, []

    def handle_data(self, data):
        if self.field:
            self.chunks.append(data)

    def handle_endtag(self, tag):
        if tag != "div" or self.field is None:
            return
        self.depth -= 1
        if self.depth:
            return
        self.row[self.field] = " ".join("".join(self.chunks).split())
        if self.field == "time":
            self.rows.append(self.row)
            self.row = None
        self.field = None


def catalogue_rows(payload):
    parser = XinhuaCatalogueParser()
    try:
        parser.feed(payload.decode("utf-8-sig"))
        parser.close()
    except (UnicodeError, ValueError) as exc:
        raise CollectionError("发布机构目录无法解析") from exc
    if not parser.rows:
        raise CollectionError("发布机构目录未找到带日期和发布者的记录")
    return parser.rows


def catalogue_entries(rows, source, evidence_url, publishers=None):
    host, path_pattern = CATALOGUE_LINKS[source["platform_id"]]
    publishers = publishers or (source["catalogue_publisher"],)
    entries = []
    for row in rows:
        if row.get("from") not in publishers:
            continue
        raw_url = row.get("url")
        if not isinstance(raw_url, str) or not raw_url.startswith("https://"):
            continue
        url = normalized_url(raw_url, source, [host])
        if not url:
            continue
        path = urlsplit(url).path.rstrip("/")
        match = re.fullmatch(path_pattern, path)
        if not match:
            continue
        try:
            published_date = date.fromisoformat(row.get("time", "")).isoformat()
        except ValueError:
            continue
        item = {"id": match.group(1), "title": row["title"], "source": row["from"],
                "url": f"https://{host}{path}"}
        entry = media_entry(item.get, source, {"id":["id"], "url":["url"], "title":["title"], "source":["source"]})
        if entry:
            entry.update(published_date=published_date, evidence_url=evidence_url)
            entries.append(entry)
    return entries


class PublisherLinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = set()
        self.hidden = None

    def handle_starttag(self, tag, attrs):
        if self.hidden is not None:
            return
        if tag in ("script", "style"):
            self.hidden = tag
        elif tag == "a":
            href = dict(attrs).get("href")
            if isinstance(href, str):
                self.links.add(href)

    def handle_endtag(self, tag):
        if self.hidden == tag:
            self.hidden = None

    def handle_data(self, data):
        if self.hidden is None:
            self.links.update(link.rstrip(".,;:") for link in
                              re.findall(r"https://[^\s<>()\[\]{}\"'，。；、]+", data))


def catalogue_editions(payload, source):
    parser = PublisherLinkParser()
    try:
        parser.feed(payload.decode("utf-8-sig"))
        parser.close()
    except (UnicodeError, ValueError) as exc:
        raise CollectionError("新华社目录索引无法解析") from exc
    editions = []
    for link in parser.links:
        url = normalized_url(link, source, source["allowed_hosts"])
        match = XINHUA_EDITION.fullmatch(url or "")
        if match:
            editions.append((int(match[1]), url))
    if not editions:
        raise CollectionError("新华社目录索引未找到已发布期次")
    return [url for _, url in sorted(set(editions), reverse=True)[:source["catalogue_limit"]]]


class GitHubIssueParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.structured_data = []
        self.in_json_ld = False

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.in_json_ld = dict(attrs).get("type") == "application/ld+json"

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_json_ld = False

    def handle_data(self, data):
        if self.in_json_ld:
            self.structured_data.append(data)


def github_issue_body(document, source):
    parser = GitHubIssueParser()
    parser.feed(document)
    parser.close()
    author = f'https://github.com/{source["github_issue_author"]}'
    for content in parser.structured_data:
        try:
            issue = json.loads(content)
        except (ValueError, RecursionError):
            continue
        if (isinstance(issue, dict) and issue.get("@type") == "DiscussionForumPosting"
                and issue.get("url") == source["url"] and isinstance(issue.get("author"), dict)
                and issue["author"].get("url") == author and isinstance(issue.get("articleBody"), str)):
            return issue["articleBody"]
    raise CollectionError("未能核验 GitHub 议题正文和发布者")


def publisher_reference_url(value, source):
    if not isinstance(value, str) or not value.startswith("https://"):
        return None
    normalized = normalized_url(value, source, source["article_hosts"])
    if not normalized:
        return None
    url = urlsplit(normalized)
    path = url.path.rstrip("/")
    pattern = PUBLISHER_REFERENCE_LINKS[source["platform_id"]].get(url.hostname)
    if not pattern or not re.fullmatch(pattern, path):
        return None
    return f"https://{url.hostname}{path}"


def markdown_section(document, heading):
    in_section = False
    fence = None
    document = re.sub(r"<!--.*?(?:-->|\Z)", "", document, flags=re.S)
    for line in document.splitlines():
        stripped = line.strip()
        marker = re.match(r"^(`{3,}|~{3,})", stripped)
        if marker:
            if fence is None:
                fence = marker[0]
            elif marker[0].startswith(fence) and not stripped[len(marker[0]):]:
                fence = None
            continue
        if fence is not None:
            continue
        if stripped == heading:
            in_section = True
        elif in_section:
            if re.match(r"^#{1,2}\s|^<details(?:\s|>)", stripped):
                break
            yield stripped


def markdown_index_rows(document, index):
    section = markdown_section(document, index["heading"])
    if index["layout"] == "recorded_videos":
        for line in section:
            cols = line.strip("|").split("|")
            if line.startswith("|") and len(cols) == 5 and re.fullmatch(r"\d{1,2}/\d{1,2}/\d{2}", cols[0].strip()):
                yield cols[1].strip(), cols[-1], cols[0].strip(), "%m/%d/%y"
    elif index["layout"] == "dated_news":
        for line in section:
            match = re.match(r"^(?:[•*-])\s*\*\*([A-Za-z]{3} \d{1,2}, \d{4}):\s*([^*]+)\*\*", line)
            if match:
                yield match[2], line, match[1], "%b %d, %Y"
    else:
        title = None
        published = re.compile(r"^[-*]\s+发布状态\s*[：:]\s*已发布(?:到)?[^\n]*(?:知乎|zhihu)", re.I)
        for line in section:
            if re.match(r"^\d+\.\s+", line):
                row = re.match(r"^\d+\.\s+\[([^\]]+)\]\(\./", line)
                title = row[1] if row else None
            elif title and published.match(line):
                yield title, line, None, None


def parse_publisher_markdown(document, source):
    index = source["markdown_index"]
    entries = {}
    for title, text, day, date_format in markdown_index_rows(document, index):
        if day:
            try:
                day = datetime.strptime(day, date_format).date().isoformat()
            except ValueError:
                continue
        parser = PublisherLinkParser()
        parser.feed(re.sub(r"<(https://[^\s>]+)>", r"\1", text))
        parser.close()
        title = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", title.replace("<br />", " "))
        for raw_url in sorted(parser.links):
            url = publisher_reference_url(raw_url, source)
            if not url or url in entries:
                continue
            if index["layout"] == "dated_news" and urlsplit(url).path.split("/")[1].casefold() != index["account"].casefold():
                continue
            item = {"title": title, "source": index["publisher"], "url": url}
            entry = media_entry(item.get, source, {"url":["url"], "title":["title"], "source":["source"]})
            if entry:
                entry.update(published_date=day, evidence_url=source["url"])
                entries[url] = entry
    if not entries:
        raise CollectionError("发布方公开索引未找到符合指定栏目和平台的作品")
    rows = list(entries.values())
    if index["layout"] == "publication_list":
        rows.reverse()
    else:
        rows.sort(key=lambda row: row["published_date"], reverse=True)
    return rows[:index["limit"]]


class AIEraHeaderParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.edition = None
        self.header = None
        self.field = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "article":
            self.edition = attrs.get("data-edition") if "gp-nr-entry" in classes else None
        elif tag == "header" and self.edition and "gp-nr-entry-header" in classes:
            self.header = {"edition": self.edition, "h2": "", "span": ""}
        elif self.header is not None:
            if self.field is None and ((tag == "h2" and "gp-nr-entry-title" in classes) or tag == "span"):
                self.field = tag
            elif tag == "time":
                self.header["date"] = attrs.get("datetime")
            elif tag == "a" and "gp-nr-original" in classes:
                self.header["url"] = attrs.get("href")

    def handle_endtag(self, tag):
        if tag == self.field:
            self.field = None
        if tag == "header" and self.header is not None:
            self.rows.append(self.header)
        if tag in ("header", "article"):
            self.header = None
            self.field = None
        if tag == "article":
            self.edition = None

    def handle_data(self, data):
        if self.field is not None:
            self.header[self.field] += data


def parse_ai_era_index(document, source):
    parser = AIEraHeaderParser()
    parser.feed(document)
    parser.close()
    entries = {}
    for row in parser.rows:
        url = publisher_reference_url(row.get("url"), source)
        if (not url or not urlsplit(url).path.startswith("/pulse/") or url in entries
                or publisher_reference_url(row["edition"], source) != url
                or normalize_text(row["span"]) != f"By {AI_ERA_AUTHOR}"):
            continue
        day = row.get("date") or ""
        try:
            if date.fromisoformat(day).isoformat() != day:
                continue
        except ValueError:
            continue
        item = {"title": row["h2"], "source": AI_ERA_AUTHOR, "url": url}
        entry = media_entry(item.get, source, {"url": ["url"], "title": ["title"], "source": ["source"]})
        if entry:
            entry.update(published_date=day, evidence_url=source["url"])
            entries[url] = entry
    if not entries:
        raise CollectionError("AI Era 目录未找到署名、题名、日期及原文地址可核验的期刊")
    return sorted(entries.values(), key=lambda row: row["published_date"], reverse=True)[:source["ai_era_limit"]]


def parse_publisher_links(payload, source):
    parser = PublisherLinkParser()
    try:
        document = payload.decode("utf-8-sig")
    except UnicodeError as exc:
        raise CollectionError("发布方公开文档无法解析") from exc
    if "github_issue_author" in source:
        document = github_issue_body(document, source)
    try:
        if "markdown_index" in source:
            return parse_publisher_markdown(document, source)
        if "ai_era_limit" in source:
            return parse_ai_era_index(document, source)
        parser.feed(document)
        parser.close()
    except CollectionError:
        raise
    except ValueError as exc:
        raise CollectionError("发布方公开文档无法解析") from exc
    observed = {publisher_reference_url(link, source) for link in parser.links}
    entries = []
    for approved in source["reference_items"]:
        original = publisher_reference_url(approved["url"], source)
        if original not in observed:
            continue
        item = dict(approved, url=original)
        entry = media_entry(item.get, source, {"url":["url"], "title":["title"], "source":["source"]})
        if entry:
            entry["evidence_url"] = source["url"]
            entries.append(entry)
    if not entries:
        raise CollectionError("发布方公开文档中未找到配置的已核验作品链接")
    return entries


class ITHomeDailyList(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_list = False
        self.row = None
        self.in_title = False
        self.rows = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "ul" and "datel" in classes:
            self.in_list = True
        elif self.in_list and tag == "li":
            self.row = {"title": []}
        elif self.row is not None and tag == "a":
            if "c" in classes:
                self.row["published_at"] = attrs.get("data-ot")
            elif "t" in classes:
                self.row["url"] = attrs.get("href")
                self.in_title = True

    def handle_endtag(self, tag):
        if tag == "a":
            self.in_title = False
        elif tag == "li" and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        elif tag == "ul":
            self.in_list = False

    def handle_data(self, data):
        if self.in_title and self.row is not None:
            self.row["title"].append(data)


def parse_ithome_archive(payload, source):
    parser = ITHomeDailyList()
    try:
        parser.feed(payload.decode("utf-8-sig"))
        parser.close()
    except UnicodeError as exc:
        raise CollectionError("IT之家新闻归档编码无效") from exc
    day = source["url"].removeprefix(ITHOME_ARCHIVE).removesuffix(".html")
    entries = []
    for row in parser.rows:
        published = row.get("published_at") or ""
        timestamp = re.fullmatch(r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(?:\.\d+)?\+08:00", published)
        if not timestamp or timestamp[1] != day:
            continue
        url = normalized_url(row.get("url"), source, source["allowed_hosts"])
        if not url or not re.fullmatch(r"/[0-9]/[0-9]{3}/[0-9]{3}\.htm", urlsplit(url).path):
            continue
        fields = {"title": "".join(row["title"]), "url": url.split("?")[0],
                  "published_at": f"{day}T{timestamp[2]}+08:00"}
        entry = media_entry(fields.get, source, {name: [name] for name in fields})
        if entry and entry["source_published_at"]:
            entry["evidence_url"] = source["url"]
            entries.append(entry)
    if not entries:
        raise TemporarySourceError("IT之家新闻归档暂时没有可验证的本日原文链接和时间")
    return entries


def parse_snapshot(payload, source, event_id=None):
    if source.get("format") == "ithome_archive":
        return parse_ithome_archive(payload, source)
    if source.get("format") == "html_article":
        return parse_html_article(payload, source)
    if source.get("format") == "official_news_index":
        return parse_official_news_index(payload, source)
    if source.get("format") == "xhs_search":
        return parse_xhs_search(payload, source)
    if source.get("format") == "browser_article":
        return parse_browser_article(payload, source)
    if source.get("format") == "browser_profile":
        return parse_browser_profile(payload, source)
    if source.get("format") == "browser_headlines":
        return parse_browser_headlines(payload, source)
    if source.get("format", "rss") == "rss":
        return parse_feed(payload, source)
    if source["format"] == "publisher_catalogue":
        return catalogue_entries(catalogue_rows(payload), source, source["url"])
    if source["format"] == "publisher_links":
        return parse_publisher_links(payload, source)
    try:
        parsed = json.loads(payload)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise CollectionError("JSON API 响应无法解析") from exc
    shape = source.get("json_shape")
    if shape == "github_releases":
        return parse_github_releases(parsed, source)
    if shape == "authorized_delivery":
        items = parse_authorized_delivery(parsed, source, event_id)
    elif shape == "edgar_submissions":
        items = parse_edgar_submissions(parsed)
    elif shape == "x_recent_search":
        items = parse_x_search(parsed)
    elif shape == "hn_search":
        items = parse_hn_search(parsed)
    elif shape == "douyin_videos":
        items = parse_douyin_videos(parsed, source["items_path"])
    elif shape == "kuaishou_videos":
        items = parse_kuaishou_videos(parsed, source["items_path"])
    elif shape == "linkedin_org_posts":
        items = parse_linkedin_posts(parsed)
    elif shape == "wechat_publications":
        items = parse_wechat_publications(parsed)
    elif shape == "bilibili_archives":
        items = parse_bilibili_archives(parsed)
    elif shape == "weibo_timeline":
        items = parse_weibo_timeline(parsed, source)
    elif shape == "zhihu_search":
        items = parse_zhihu_search(parsed)
    else:
        items = mapped_value(parsed, source["items_path"]) if source["items_path"] else parsed
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise CollectionError("JSON API 的 items_path 未返回记录数组")
    return validate_entries(items, [media_entry(lambda path: mapped_value(item, path), source, {})
                                    for item in items])


def parse_github_releases(items, source):
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise CollectionError("GitHub Releases API 未返回发布记录数组")
    repo = urlsplit(source["url"]).path.removeprefix("/repos/").removesuffix("/releases")
    entries = []
    for item in items:
        tag = item.get("tag_name")
        body = item.get("body")
        if (item.get("draft") is not False or not isinstance(tag, str)
                or not re.fullmatch(r"[\w.-]+", tag, re.ASCII) or tag in (".", "..")
                or not isinstance(body, str) or len(normalize_text(body)) < 120):
            continue
        url = f"https://github.com/{repo}/releases/tag/{tag}"
        if item.get("html_url") != url:
            raise CollectionError("GitHub 发布记录与配置的仓库或版本不一致")
        entry = media_entry(item.get, source, {})
        if entry and entry["source_published_at"]:
            # Preserve identity for releases first seen through the Atom feed.
            entry["source_object_id"] = f"tag:github.com,2008:Repository/{source['github_repository_id']}/{tag}"
            entries.append(entry)
    return entries


def parse_xhs_search(payload, source):
    try:
        parsed = json.loads(payload)
    except (ValueError, UnicodeError, RecursionError):
        raise CollectionError("小红书搜索结果无法解析") from None
    if (not isinstance(parsed, dict) or type(parsed.get("schema_version")) is not int
            or parsed["schema_version"] != 1 or parsed.get("page_url") != source["url"]
            or not isinstance(parsed.get("items"), list) or len(parsed["items"]) > source["search_limit"]):
        raise CollectionError("小红书搜索结果缺少指定页面和有界列表")
    entries = {}
    for item in parsed["items"]:
        if (not isinstance(item, dict) or set(item) != {"id", "title", "source"}
                or any(not isinstance(item[key], str) or not item[key].strip() for key in item)
                or not re.fullmatch(r"[0-9a-f]{24}", item["id"])
                or len(item["title"]) > 600 or len(item["source"]) > 600):
            raise CollectionError("小红书搜索结果的笔记标识、题名或作者无效")
        data = dict(item, url="https://www.xiaohongshu.com/explore/" + item["id"])
        entry = media_entry(data.get, source, {key: [key] for key in data})
        entry["evidence_url"] = source["url"]
        entries.setdefault(item["id"], entry)
    return list(entries.values())


def parse_browser_article(payload, source):
    try:
        parsed = json.loads(payload)
    except (ValueError, UnicodeError, RecursionError):
        raise CollectionError("公开作品正文结果无法解析") from None
    if (not isinstance(parsed, dict) or type(parsed.get("schema_version")) is not int
            or parsed["schema_version"] != 1 or parsed.get("page_url") != source["url"]
            or parsed.get("platform_id") != source["platform_id"]
            or not isinstance(parsed.get("items"), list) or len(parsed["items"]) != 1):
        raise CollectionError("公开作品正文缺少指定页面的唯一记录")
    item = parsed["items"][0]
    fields = {"title", "url", "source", "summary", "body"}
    if (not isinstance(item, dict) or set(item) != fields | {"published_at", "published_date"}
            or item["url"] != source["url"]
            or any(not isinstance(item[key], str) for key in fields)
            or any(not item[key].strip() for key in ("title", "source"))
            or (not item["body"].strip() and (source["platform_id"] != "wechat-channels" or not item["summary"].strip()))
            or len(item["title"]) > 600 or len(item["source"]) > 600
            or len(item["summary"]) > 4000 or len(item["body"]) > 100000):
        raise CollectionError("公开作品正文的字段、链接或长度无效")
    published = item["published_at"]
    if published is not None:
        try:
            if not isinstance(published, str) or datetime.fromisoformat(published).tzinfo is None:
                raise ValueError()
        except ValueError:
            raise CollectionError("公开作品发布时间须含有效时区") from None
    entry = media_entry(item.get, source, {key: [key] for key in fields | {"published_at"}})
    if not entry:
        raise CollectionError("公开作品正文缺少有效题名或链接")
    day = item["published_date"]
    if day is not None:
        try:
            if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
                raise ValueError()
        except ValueError:
            raise CollectionError("公开作品发布日期无效") from None
        entry["published_date"] = day
    entry["evidence_url"] = source["url"]
    return [entry]


def parse_browser_profile(payload, source):
    try:
        parsed = json.loads(payload)
    except (ValueError, UnicodeError, RecursionError):
        raise CollectionError("公开账号作品结果无法解析") from None
    if (not isinstance(parsed, dict) or type(parsed.get("schema_version")) is not int
            or parsed["schema_version"] != 1 or parsed.get("page_url") != source["url"]
            or parsed.get("platform_id") != source["platform_id"]
            or not isinstance(parsed.get("items"), list)
            or not 1 <= len(parsed["items"]) <= source["browser_limit"]):
        raise CollectionError("公开账号作品缺少指定页面的有效列表")
    entries = {}
    fields = {"title", "url", "source", "summary"}
    bilibili = source["platform_id"] == "bilibili"
    expected = fields | {"published_date"} if bilibili else fields
    for item in parsed["items"]:
        if (not isinstance(item, dict) or set(item) != expected
                or any(not isinstance(item[key], str) for key in fields)
                or any(not item[key].strip() for key in ("title", "url", "source"))
                or (not bilibili and not item["summary"].strip())
                or len(item["title"]) > 600 or len(item["source"]) > 600 or len(item["summary"]) > 4000):
            raise CollectionError("公开账号作品字段缺失或超出上限")
        url = publisher_reference_url(item["url"], source)
        if not url or not re.fullmatch(BROWSER_PROFILES[source["platform_id"]][3], urlsplit(url).path):
            raise CollectionError("公开账号作品链接超出平台允许范围")
        entry = media_entry(dict(item, url=url).get, source, {key: [key] for key in fields})
        if not entry:
            raise CollectionError("公开账号作品缺少有效题名")
        if bilibili and item["published_date"] is not None:
            day = item["published_date"]
            try:
                if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
                    raise ValueError()
            except ValueError:
                raise CollectionError("公开账号作品日期无效") from None
            entry["published_date"] = day
        entry["evidence_url"] = source["url"]
        entries.setdefault(url, entry)
    return list(entries.values())


def parse_browser_headlines(payload, source):
    try:
        parsed = json.loads(payload)
    except (ValueError, UnicodeError, RecursionError):
        raise CollectionError("公开要闻结果无法解析") from None
    if (not isinstance(parsed, dict) or type(parsed.get("schema_version")) is not int
            or parsed["schema_version"] != 1 or parsed.get("page_url") != source["url"]
            or not isinstance(parsed.get("items"), list) or not 1 <= len(parsed["items"]) <= 5):
        raise CollectionError("公开要闻缺少指定页面的有效作品列表")
    entries = {}
    for item in parsed["items"]:
        if (not isinstance(item, dict) or set(item) != {"title", "url"}
                or not isinstance(item["title"], str) or not isinstance(item["url"], str)):
            raise CollectionError("公开要闻只接受页面提供的题名和作品链接")
        url = publisher_reference_url(item["url"], source)
        if not url or not re.fullmatch(r"/article/[0-9]+", urlsplit(url).path):
            raise CollectionError("公开要闻出现允许范围外的作品链接")
        entry = media_entry(dict(item, url=url).get, source, {"title": ["title"], "url": ["url"]})
        if not entry:
            raise CollectionError("公开要闻缺少有效题名")
        entry["evidence_url"] = source["url"]
        entries.setdefault(url, entry)
    return list(entries.values())


class CredentialError(CollectionError):
    pass


class TemporarySourceError(OSError):
    pass


class ProviderRateLimitError(OSError):
    code = 429


def read_private_credential(name, credential_root):
    try:
        path = credential_root / name
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise CredentialError("凭证文件必须为当前用户所有的私有普通文件")
            raw = handle.read(4097)
    except OSError:
        raise CredentialError("无法读取配置的私有凭证文件") from None
    if len(raw) > 4096:
        raise CredentialError("凭证文件超出字节上限")
    try:
        return raw.decode("ascii").strip()
    except UnicodeError:
        raise CredentialError("凭证文件格式无效") from None


def bilibili_signed_headers(secret):
    try:
        values = json.loads(secret)
    except (ValueError, RecursionError):
        raise CredentialError("B 站凭证文件须为 JSON 对象") from None
    fields = {"client_id", "app_secret", "access_token"}
    if (not isinstance(values, dict) or set(values) != fields
            or any(not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,2048}", value)
                   for value in values.values())):
        raise CredentialError("B 站凭证须包含应用 ID、应用密钥和创作者令牌")
    headers = {
        "x-bili-accesskeyid": values["client_id"],
        "x-bili-content-md5": hashlib.md5(b"").hexdigest(),
        "x-bili-signature-method": "HMAC-SHA256",
        "x-bili-signature-nonce": uuid.uuid4().hex,
        "x-bili-signature-version": "2.0",
        "x-bili-timestamp": str(int(time.time())),
    }
    message = "\n".join(f"{key}:{headers[key]}" for key in sorted(headers))
    return dict(headers, Authorization=hmac.new(values["app_secret"].encode("ascii"),
                                                message.encode("ascii"), "sha256").hexdigest(),
                **{"Access-Token": values["access_token"], "Content-Type": "application/json"})


def credential_request(source, credential_root):
    credential = source.get("credential")
    if not credential:
        return source["url"], {}
    secret = read_private_credential(credential["file"], credential_root)
    if credential["type"] == "bilibili_signed":
        return source["url"], bilibili_signed_headers(secret)
    if not re.fullmatch(r"[!-~]{1,4096}", secret):
        raise CredentialError("凭证为空或格式无效")
    if credential["type"] == "bearer":
        return source["url"], {"Authorization": "Bearer " + secret}
    if credential["type"] == "douyin_access_token":
        return source["url"], {"access-token": secret}
    url = urlsplit(source["url"])
    query = "&".join(filter(None, (url.query, urlencode({credential["parameter"]: secret}))))
    return urlunsplit(url._replace(query=query)), {}


def validate_source(source, has_scheduler):
    fmt = source.get("format", "rss")
    mapping = source.get("field_map", {})
    fields = {"id", "url", "title", "source", "published_at", "summary", "body", "language", "media_urls"}
    if type(mapping) is not dict or mapping.keys() - fields:
        raise CollectionError("field_map 包含未知字段")
    for paths in mapping.values():
        if not isinstance(paths, list) or any(not valid_path(path, fmt) for path in paths):
            raise CollectionError("field_map 必须将字段映射到路径列表")
    if fmt not in ("rss", "json", "html_article", "ithome_archive", "publisher_catalogue", "publisher_links", "xinhua_index", "browser_headlines", "browser_profile", "browser_article", "xhs_search", "official_news_index"):
        raise CollectionError("format 不在已支持的订阅、接口、公开目录或单页类型中")
    if fmt == "official_news_index":
        layout_id = source.get("index_layout")
        layout = components.NEWS_INDEX_LAYOUTS.get(layout_id) if isinstance(layout_id, str) else None
        host = urlsplit(source["url"]).hostname
        if (not has_scheduler or not layout or source["url"] != layout["url"]
                or source["allowed_hosts"] != [host] or source.get("article_hosts") != [host]
                or source.get("platform_id") != "official-news"
                or source.get("capture_body") or source.get("credential") or mapping
                or source.get("trusted_local_push") or source.get("asset_hosts")
                or source.get("refresh_interval_seconds", 0) < 21600):
            raise CollectionError("官方新闻目录须绑定已核验的公开入口、原文主机和有界低频检查")
    if "youtube_channel_id" in source:
        channel = source["youtube_channel_id"]
        if (fmt != "rss" or source.get("platform_id") != "youtube"
                or not isinstance(channel, str) or not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel)
                or source["url"] != "https://www.youtube.com/feeds/videos.xml?channel_id=" + channel
                or source["allowed_hosts"] != ["www.youtube.com"]):
            raise CollectionError("YouTube 来源须绑定官方频道订阅地址及频道 ID")
    if "max_feed_bytes" in source and (fmt != "rss" or type(source["max_feed_bytes"]) is not int
            or not 1 <= source["max_feed_bytes"] <= components.MAX_FEED_INPUT_BYTES):
        raise CollectionError("来源独立读取上限仅适用于 RSS，且不得超出解析器上限")
    if "upgrade_http_article_links" in source and (
            fmt != "rss" or type(source["upgrade_http_article_links"]) is not bool
            or not isinstance(source.get("article_hosts"), list) or not source["article_hosts"]
            or any(not isinstance(host, str) or host not in source["allowed_hosts"]
                   for host in source["article_hosts"])):
        raise CollectionError("HTTP 原文链接升级仅适用于订阅来源明确绑定的同一 HTTPS 主机")
    if "body_extractor" in source and (source["body_extractor"] != "trafilatura"
            or fmt != "rss" or source.get("capture_body") is not True):
        raise CollectionError("body_extractor 仅支持 RSS 正文使用 trafilatura")
    if fmt == "html_article" and (not has_scheduler or type(source.get("capture_body")) is not bool
            or source.get("poll_enabled") is not False or mapping or source.get("asset_hosts")
            or source.get("credential") is not None or source.get("trusted_local_push")):
        raise CollectionError("新闻原文须为按需单页任务并明确正文用途")
    if fmt == "ithome_archive" and (not has_scheduler or source["url"] != ITHOME_ARCHIVE
            or source["allowed_hosts"] != ["www.ithome.com"] or type(source.get("archive_day_offset")) is not int
            or source["archive_day_offset"] not in (0, -1) or mapping or source.get("article_hosts")
            or source.get("credential") is not None or source.get("capture_body") or source.get("asset_hosts")
            or source.get("trusted_local_push")):
        raise CollectionError("IT之家归档仅支持当天或前一天的公开新闻索引")
    if fmt == "xhs_search":
        keyword = source.get("search_keyword")
        if (not has_scheduler or source.get("platform_id") != "xiaohongshu"
                or not isinstance(keyword, str) or not 1 <= len(keyword.strip()) <= 100
                or any(ord(char) < 32 for char in keyword)
                or source["url"] != "https://www.xiaohongshu.com/search_result?" + urlencode({"keyword": keyword})
                or source["allowed_hosts"] != ["www.xiaohongshu.com"]
                or source.get("article_hosts") != ["www.xiaohongshu.com"]
                or source.get("search_sort") not in ("最新", "综合")
                or type(source.get("search_limit")) is not int or not 1 <= source["search_limit"] <= 10
                or source.get("capture_body") or source.get("asset_hosts") or mapping
                or source.get("credential") is not None or source.get("trusted_local_push")
                or source.get("request_scope") != "xhs-bridge-public-collector"):
            raise CollectionError("小红书搜索须绑定关键词、已登录浏览器连接和有界条数")
    if fmt == "browser_article":
        platform = source.get("platform_id")
        article = BROWSER_ARTICLES.get(platform) if isinstance(platform, str) else None
        if (not has_scheduler or not article
                or not re.fullmatch("https://" + re.escape(article[0]) + article[1], source["url"])
                or source["allowed_hosts"] != ([article[0], "channels.weixin.qq.com"]
                    if platform == "wechat-channels" else [article[0]])
                or source.get("article_hosts") != [article[0]]
                or source.get("capture_body") is not True or source.get("asset_hosts") or mapping
                or source.get("credential") is not None or source.get("trusted_local_push")
                or source.get("request_scope") != "ego-browser-public-collector"):
            raise CollectionError("公开正文读取须绑定已核验的平台作品地址、正文用途和浏览器共享额度")
    if fmt == "browser_profile":
        platform = source.get("platform_id")
        profile = BROWSER_PROFILES.get(platform) if isinstance(platform, str) else None
        if (not has_scheduler or not profile
                or not re.fullmatch("https://" + re.escape(profile[0]) + profile[1], source["url"])
                or source["allowed_hosts"] != [profile[0]]
                or source.get("article_hosts") != [profile[2]]
                or source.get("capture_body") or source.get("asset_hosts") or mapping
                or source.get("credential") is not None or source.get("trusted_local_push")
                or type(source.get("browser_limit")) is not int or not 1 <= source["browser_limit"] <= 20
                or source.get("request_scope") != "ego-browser-public-collector"):
            raise CollectionError("公开账号读取须绑定已验证的平台账号、浏览器共享额度及有界作品数")
    if fmt == "browser_headlines":
        if (not has_scheduler or source.get("platform_id") != "toutiao"
                or source["url"] != "https://www.toutiao.com/"
                or source["allowed_hosts"] != ["www.toutiao.com"]
                or source.get("article_hosts") != ["www.toutiao.com"]
                or source.get("capture_body") or source.get("asset_hosts") or mapping
                or source.get("credential") is not None or source.get("trusted_local_push")
                or source.get("refresh_interval_seconds", 0) < 86400
                or type(source.get("max_requests_per_day")) is not int
                or not 1 <= source["max_requests_per_day"] <= 2):
            raise CollectionError("公开要闻读取须绑定头条首页、每日检查及有限页面读取额度")
    if fmt == "xinhua_index":
        routes = source.get("catalogue_targets")
        limit = source.get("catalogue_limit")
        if (not has_scheduler or source["url"] != XINHUA_INDEX_URL or source["allowed_hosts"] != ["sc.news.cn"]
                or source.get("credential") is not None or source.get("trusted_local_push") or source.get("capture_body")
                or "platform_id" in source or source.get("asset_hosts") or mapping
                or type(limit) is not int or not 1 <= limit <= 5
                or not isinstance(routes, list) or not routes or any(not isinstance(route, str) for route in routes)
                or len(routes) != len(set(routes))):
            raise CollectionError("新华社索引须绑定公开目录入口、期次数量及归档来源")
    if fmt == "publisher_links":
        validate_publisher_links(source, has_scheduler, mapping)
    if fmt == "publisher_catalogue":
        platform = source.get("platform_id")
        if (not has_scheduler or not isinstance(platform, str) or platform not in XINHUA_PUBLISHERS
                or source.get("catalogue_publisher") not in XINHUA_PUBLISHERS[platform]
                or not re.fullmatch(r"https://sc\.news\.cn/topic/gssc/gssc[0-9]+\.htm", source["url"])
                or source.get("article_hosts") != [CATALOGUE_LINKS[platform][0]]
                or source.get("credential") is not None or source.get("capture_body")
                or source.get("asset_hosts") or mapping):
            raise CollectionError("发布机构目录须使用已核验的新华社作品目录与原文域名，仅接收索引元数据")
    if fmt == "json":
        if not has_scheduler:
            raise CollectionError("JSON API 来源必须启用持久化调度")
        path = source.get("items_path")
        if (path != "" and not valid_path(path, fmt)) or not (mapping.get("title") and mapping.get("url")):
            raise CollectionError("JSON API 必须配置 items_path、标题和原文链接")
    address = source["url"].split("?", 1)[0]
    shapes = {
        "github_releases": r"https://api\.github\.com/repos/[\w.-]+/[\w.-]+/releases",
        "edgar_submissions": r"https://data\.sec\.gov/submissions/CIK[0-9]{10}\.json",
        "x_recent_search": r"https://api\.x\.com/2/tweets/search/recent",
        "hn_search": r"https://hn\.algolia\.com/api/v1/search_by_date",
        "douyin_videos": r"https://open\.douyin\.com/video/list/",
        "kuaishou_videos": r"https://open\.kuaishou\.com/openapi/photo/list",
        "linkedin_org_posts": r"https://api\.linkedin\.com/rest/posts",
        "wechat_publications": r"https://api\.weixin\.qq\.com/cgi-bin/freepublish/batchget",
        "bilibili_archives": r"https://member\.bilibili\.com/arcopen/fn/archive/viewlist",
        "weibo_timeline": r"https://api\.weibo\.com/2/statuses/user_timeline\.json",
        "zhihu_search": r"https://developer\.zhihu\.com/api/v1/content/zhihu_search",
    }
    shape = source.get("json_shape")
    if shape == "authorized_delivery":
        validate_delivery_source(source, fmt)
    elif "json_shape" in source and (fmt != "json" or not isinstance(shape, str)
                                     or shape not in shapes or not re.fullmatch(shapes[shape], address)):
        raise CollectionError("json_shape 必须与对应的官方 JSON 端点匹配")
    if shape == "github_releases" and (
            source["url"] != address + "?per_page=10" or source["allowed_hosts"] != ["api.github.com"]
            or source.get("article_hosts") != ["github.com"] or source.get("platform_id") != "github"
            or source.get("items_path") != "" or source.get("capture_body") is not True
            or source.get("credential") or source.get("trusted_local_push")
            or type(source.get("github_repository_id")) is not int or source["github_repository_id"] <= 0
            or mapping != {"title": ["name", "tag_name"], "url": ["html_url"], "summary": ["body"],
                           "body": ["body"], "published_at": ["published_at"]}):
        raise CollectionError("GitHub 发布源须绑定公开仓库、发布正文及官方 published_at 字段")
    version = source.get("linkedin_version")
    if (shape == "linkedin_org_posts" or "linkedin_version" in source) and (
            shape != "linkedin_org_posts" or not isinstance(version, str)
            or not re.fullmatch(r"[0-9]{4}(0[1-9]|1[0-2])", version)):
        raise CollectionError("linkedin_version 必须为 LinkedIn Posts API 的 YYYYMM 版本")
    if "published_epoch" in source and (fmt != "json" or source["published_epoch"] not in ("seconds", "milliseconds")):
        raise CollectionError("published_epoch 必须为 seconds 或 milliseconds")
    if "article_url_prefix" in source:
        prefix = source["article_url_prefix"]
        hosts = source.get("article_hosts", source["allowed_hosts"])
        if (fmt != "json" or not isinstance(prefix, str)
                or normalized_url(prefix, source, hosts) != prefix or not prefix.endswith("/")
                or not prefix.startswith("https://") or "?" in prefix):
            raise CollectionError("article_url_prefix 必须是允许范围内且以斜杠结尾的 HTTPS 地址")
    if "user_agent" in source and (not isinstance(source["user_agent"], str)
                                   or not re.fullmatch(r"[ -~]{8,250}", source["user_agent"])):
        raise CollectionError("user_agent 必须是单行可打印 ASCII 字符")
    if "platform_id" in source and not isinstance(source["platform_id"], str):
        raise CollectionError("platform_id 必须为字符串")
    if "capture_body" in source and type(source["capture_body"]) is not bool:
        raise CollectionError("capture_body 必须为布尔值")
    if "published_timezone" in source:
        try:
            ZoneInfo(source["published_timezone"])
        except (ValueError, TypeError, ZoneInfoNotFoundError) as exc:
            raise CollectionError("published_timezone 必须是有效的 IANA 时区") from exc
    if "poll_priority" in source and (type(source["poll_priority"]) is not int
                                      or not 0 <= source["poll_priority"] <= 100):
        raise CollectionError("poll_priority 必须为 0–100 的整数")
    for key in ("refresh_interval_seconds", "max_items_per_run", "max_requests_per_day", "max_silence_seconds"):
        if key in source and (type(source[key]) is not int or source[key] < 1):
            raise CollectionError(key + " 必须为正整数")
    for key in ("allowed_hosts", "article_hosts", "asset_hosts"):
        if key in source and (not isinstance(source[key], list) or any(
                not isinstance(host, str) or not re.fullmatch(r"[a-z0-9.-]+", host) for host in source[key])):
            raise CollectionError(key + " 必须是小写主机名列表")
    url = urlsplit(source["url"])
    local_rsshub = is_local_rsshub_x(source)
    if "rsshub_x_handle" in source and (not local_rsshub or not has_scheduler
            or source.get("capture_body") or source.get("trusted_local_push")
            or source.get("refresh_interval_seconds", 0) < 21600):
        raise CollectionError("RSSHub X 来源须绑定指定本地端口、账号原帖及有界调度")
    if not local_rsshub and (url.scheme != "https" or url.hostname not in source["allowed_hosts"]
            or url.username or url.password or url.fragment or url.port not in (None, 443)):
        raise CollectionError("来源地址必须使用允许范围内的 HTTPS 主机")
    sensitive = {"api-key", "apikey", "access-token", "token", "client-secret", "secret", "password"}
    parameters = parse_qsl(url.query, keep_blank_values=True)
    if any(key.lower().replace("_", "-") in sensitive for key, value in parameters):
        raise CollectionError("来源 URL 不得内嵌访问凭证")
    if shape == "hn_search":
        query = dict(parameters)
        if (len(parameters) != 3 or set(query) != {"query", "tags", "hitsPerPage"}
                or not 1 <= len(query["query"].strip()) <= 100 or query["tags"] != "story"
                or not re.fullmatch(r"(?:[1-9]|[1-4][0-9]|50)", query["hitsPerPage"])
                or source.get("article_hosts") != ["news.ycombinator.com"]):
            raise CollectionError("Hacker News 须限定关键词、有界条数及官方讨论地址")
    if source.get("enabled") and shape in ("douyin_videos", "kuaishou_videos", "linkedin_org_posts"):
        query = dict(parameters)
        if shape == "douyin_videos" and not query.get("open_id"):
            raise CollectionError("抖音来源启用前须设置获授权账号的 open_id")
        if shape == "kuaishou_videos" and not query.get("app_id"):
            raise CollectionError("快手来源启用前须配置应用的 app_id")
        if shape == "linkedin_org_posts" and (
                query.get("q") != "author" or query.get("viewContext", "READER") != "READER"
                or not re.fullmatch(r"urn:li:organization:[0-9]+", query.get("author", ""))):
            raise CollectionError("LinkedIn 来源须以 READER 视图读取获授权机构的帖子")
    if shape == "bilibili_archives":
        query = dict(parameters)
        if (set(query) != {"pn", "ps", "status"} or len(parameters) != 3 or query["status"] != "pubed"
                or query["pn"] != "1" or not re.fullmatch(r"(?:[1-9]|[1-4][0-9]|50)", query["ps"])):
            raise CollectionError("B 站来源须限定为首页已发布稿件，每页 1–50 条")
    if shape == "weibo_timeline":
        query = dict(parameters)
        if (query.keys() - {"uid", "count", "feature"} or len(query) != len(parameters)
                or query.get("feature") != "1" or query.get("count") not in ("1", "2", "3", "4", "5")
                or (source.get("enabled") and not re.fullmatch(r"[0-9]{1,25}", query.get("uid", "")))):
            raise CollectionError("微博来源须限定为授权 UID 的原创时间线，每轮最多 5 条")
    if shape == "zhihu_search":
        query = dict(parameters)
        if (query.keys() - {"Query", "Count", "SortBy"} or len(query) != len(parameters)
                or not query.get("Query", "").strip() or not re.fullmatch(r"(?:[1-9]|10)", query.get("Count", "10"))):
            raise CollectionError("知乎来源须设置搜索词，每轮最多 10 条")
    credential = source.get("credential")
    required_mode = {"x_recent_search": "bearer", "douyin_videos": "douyin_access_token",
                     "linkedin_org_posts": "bearer", "kuaishou_videos": "query",
                     "wechat_publications": "query", "bilibili_archives": "bilibili_signed",
                     "weibo_timeline": "query", "zhihu_search": "bearer"}.get(shape)
    if required_mode and (type(credential) is not dict or credential.get("type") != required_mode):
        raise CollectionError("来源缺少对应的私有读取凭证引用")
    if credential is None:
        return
    if not has_scheduler or type(credential) is not dict:
        raise CollectionError("凭证配置要求启用持久化调度")
    name = credential.get("file")
    mode = credential.get("type")
    param = credential.get("parameter")
    if (mode not in ("bearer", "query", "douyin_access_token", "bilibili_signed") or not isinstance(name, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", name)
            or credential.keys() - {"type", "file", "parameter"}):
        raise CollectionError("凭证必须引用 credentials 目录中的文件")
    if mode == "douyin_access_token" and shape != "douyin_videos":
        raise CollectionError("抖音访问令牌只允许用于官方授权账号视频列表")
    if mode == "bilibili_signed" and shape != "bilibili_archives":
        raise CollectionError("B 站签名只允许用于官方已发布稿件列表")
    if shape in ("kuaishou_videos", "wechat_publications", "weibo_timeline") and param != "access_token":
        raise CollectionError("平台读取凭证的查询参数须为 access_token")
    if mode == "query" and (not isinstance(param, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", param)
                            or param in dict(parse_qsl(url.query, keep_blank_values=True))):
        raise CollectionError("查询凭证参数无效，密钥不能内嵌在来源 URL")


def validate_delivery_source(source, fmt):
    platform = source.get("platform_id")
    supplier = source.get("delivery_supplier")
    if (fmt != "json" or not isinstance(platform, str) or platform not in DELIVERY_LINKS
            or source.get("poll_enabled") is not False or source.get("trusted_local_push") is not True
            or source.get("credential") is not None or "article_url_prefix" in source
            or source.get("items_path") != "items"):
        raise CollectionError("授权交付来源须启用本地文件入口并关闭轮询")
    host, _ = DELIVERY_LINKS[platform]
    if source["url"] != f"https://{host}/" or source.get("article_hosts") != [host]:
        raise CollectionError("授权交付来源须绑定对应平台的原文域名")
    license_status = source.get("license_status")
    if source.get("enabled") and (
            not isinstance(supplier, str) or not supplier.strip() or len(supplier) > 120
            or not isinstance(license_status, str) or license_status.startswith("pending")):
        raise CollectionError("授权交付来源启用前须记录供给方及已确认的用途许可")


def validate_publisher_links(source, has_scheduler, mapping):
    platform = source.get("platform_id")
    hosts = source.get("article_hosts")
    items = source.get("reference_items")
    if (not has_scheduler or not isinstance(platform, str) or platform not in PUBLISHER_REFERENCE_LINKS
            or not isinstance(hosts, list) or not hosts
            or any(not isinstance(host, str) or host not in PUBLISHER_REFERENCE_LINKS[platform] for host in hosts)
            or source.get("credential") is not None or source.get("capture_body") or source.get("asset_hosts")
            or "article_url_prefix" in source or mapping):
        raise CollectionError("公开文档须配置有限的已核验作品链接，仅采集索引元数据")
    if "ai_era_limit" in source:
        limit = source["ai_era_limit"]
        if (platform != "linkedin" or source["url"] != AI_ERA_INDEX_URL
                or source["allowed_hosts"] != ["www.greenpulse-talent.com"]
                or source.get("trusted_local_push") or type(limit) is not int or not 1 <= limit <= 5
                or any(key in source for key in ("reference_items", "markdown_index", "github_issue_author"))):
            raise CollectionError("AI Era 索引须绑定发布方公开目录及数量限制")
        return
    if "markdown_index" in source:
        index = source["markdown_index"]
        if (not isinstance(index, dict) or not isinstance(index.get("layout"), str)
                or MARKDOWN_INDEX_LAYOUTS.get(index["layout"]) != platform
                or not isinstance(index.get("heading"), str) or not re.fullmatch(r"## [^\r\n]{1,120}", index["heading"])
                or not isinstance(index.get("publisher"), str) or not normalize_text(index["publisher"])
                or type(index.get("limit")) is not int or not 1 <= index["limit"] <= 20
                or "reference_items" in source or "github_issue_author" in source
                or source["allowed_hosts"] != ["raw.githubusercontent.com"]
                or not re.fullmatch(r"https://raw\.githubusercontent\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/README\.md", source["url"])):
            raise CollectionError("自动索引须配置已核验的发布方 README 栏目、发布者和数量限制")
        if index["layout"] == "dated_news" and (not isinstance(index.get("account"), str)
                or not re.fullmatch(r"[A-Za-z0-9_]{1,15}", index["account"])):
            raise CollectionError("X 新闻索引须绑定发布方账号")
        return
    if not isinstance(items, list) or not 1 <= len(items) <= 20:
        raise CollectionError("公开文档须配置有限的已核验作品链接")
    github_issue = re.fullmatch(r"https://github\.com/[A-Za-z0-9-]+/[A-Za-z0-9_.-]+/issues/[1-9][0-9]*", source["url"])
    if github_issue or "github_issue_author" in source:
        author = source.get("github_issue_author")
        if (not github_issue or source["allowed_hosts"] != ["github.com"] or not isinstance(author, str)
                or not re.fullmatch(r"[A-Za-z0-9-]{1,39}", author)):
            raise CollectionError("GitHub 议题来源须绑定公开议题地址及预先核验的原帖发布者账号")
    for item in items:
        if (not isinstance(item, dict) or set(item) != {"url", "title", "source"}
                or any(not isinstance(item[field], str) or not normalize_text(item[field])
                       for field in ("title", "source"))
                or publisher_reference_url(item["url"], source) != item["url"]):
            raise CollectionError("作品引用须提供已核验索引题名、发布者及允许范围内的规范链接")


def valid_path(path, fmt):
    if not isinstance(path, str):
        return False
    if fmt == "json":
        return bool(re.fullmatch(r"[\w-]+(?:\.[\w-]+)*", path))
    return bool(re.fullmatch(r"(?:media:)?[\w-]+(?:\.(?:media:)?[\w-]+)*(?:\.@[\w-]+)?", path))


def trusted_ssl_context():
    """Prefer the bundled certifi CA store so source TLS does not depend on the host trust store."""
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


class AllowedHostRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_hosts):
        super().__init__()
        self.allowed_hosts = set(allowed_hosts)

    def redirect_request(self, request, response, code, message, headers, new_url):
        parsed = urlparse(new_url)
        if parsed.scheme != "https" or parsed.hostname not in self.allowed_hosts:
            raise CollectionError("来源重定向离开已配置 HTTPS 主机范围")
        return super().redirect_request(request, response, code, message, headers, new_url)


def fetch_feed(source, settings):
    allowed_hosts = source.get("allowed_hosts")
    url = source.get("url", "")
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in allowed_hosts:
        raise CollectionError("来源 URL 必须使用已配置 HTTPS 主机")

    opener = urllib.request.build_opener(
        AllowedHostRedirect(allowed_hosts),
        urllib.request.HTTPSHandler(context=trusted_ssl_context()),
    )
    request = urllib.request.Request(url, headers={
        "User-Agent": "CrossIndustryContentCollector/0.1 (RSS metadata; contact: local operator)",
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml",
    })
    with opener.open(request, timeout=settings["timeout_seconds"]) as response:
        if response.geturl() != url and urlparse(response.geturl()).hostname not in allowed_hosts:
            raise CollectionError("最终来源主机超出允许范围")
        limit = source.get("max_feed_bytes", settings["max_feed_bytes"])
        payload = response.read(limit + 1)
    if len(payload) > limit:
        raise CollectionError("Feed 超过单来源字节上限")
    return payload


class Collector:
    def __init__(self, config_path, db_path):
        self.config_path = Path(config_path)
        self.config = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.project = self.config["project"]
        self.settings = self.config["settings"]
        self._validate_config()
        self.db_path = Path(db_path).resolve()
        self.gate = project_control.for_collector(self.project["project_id"], self.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), timeout=10)
        self.conn.row_factory = sqlite3.Row
        try:
            self._init_db()
        except Exception:
            self.conn.close()
            raise

    def close(self):
        self.conn.close()

    def _validate_config(self):
        if not self.project.get("project_id"):
            raise CollectionError("必须配置 project_id")
        if not 1 <= int(self.settings["max_items_per_source"]) <= 100:
            raise CollectionError("max_items_per_source 必须在 1–100 范围内")
        if not 1 <= int(self.settings["max_feed_bytes"]) <= 2_000_000:
            raise CollectionError("max_feed_bytes 必须在 1–2000000 范围内")
        for name in ("max_attempts", "max_requests_per_day", "minimum_request_interval_seconds",
                     "refresh_interval_seconds", "lookback_days", "retention_days", "timeout_seconds"):
            value = self.settings.get(name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise CollectionError(name + " 必须为正整数")
        if self.settings["max_attempts"] > 3:
            raise CollectionError("单轮最多重试至 3 次请求")
        source_ids = set()
        for source in self.config["sources"]:
            if source["source_id"] in source_ids:
                raise CollectionError("source_id 重复")
            source_ids.add(source["source_id"])
            required = ("source_id", "name", "url", "allowed_hosts", "access_basis", "license_status", "config_version")
            if any(not source.get(key) for key in required):
                raise CollectionError("来源缺少身份、授权依据、许可状态或配置版本")
            validate_source(source, "scheduler" in self.config)
        from .intelligence import validate_profile, validate_watches
        for source in self.config["sources"]:
            validate_profile(source)
        validate_watches(self.config)
        sources = {source["source_id"]: source for source in self.config["sources"]}
        managed = set()
        for source in sources.values():
            if source.get("format") == "ithome_archive":
                parent = sources.get(ITHOME_RSS, {})
                if (parent.get("url") != "https://www.ithome.com/rss/"
                        or parent.get("format", "rss") != "rss"
                        or source["license_status"] != parent.get("license_status")
                        or source.get("request_scope", "www.ithome.com")
                        != parent.get("request_scope", "www.ithome.com")):
                    raise CollectionError("IT之家归档须与公开订阅共享来源许可和限流范围")
            if source.get("format") != "xinhua_index":
                continue
            routes = [sources.get(target, {}) for target in source["catalogue_targets"]]
            if (any(route.get("format") != "publisher_catalogue" or route.get("poll_enabled") is not False for route in routes)
                    or len(routes) != len({route.get("platform_id") for route in routes})
                    or managed.intersection(source["catalogue_targets"])):
                raise CollectionError("新华社索引须指向各平台的目录归档来源，期次由索引统一调度")
            managed.update(source["catalogue_targets"])

    def _init_db(self):
        self.conn.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS signal_id_watermark (
          singleton INTEGER PRIMARY KEY CHECK(singleton=1), last_id INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS raw_signals (
          id INTEGER PRIMARY KEY,
          project_id TEXT NOT NULL,
          source_id TEXT NOT NULL,
          source_object_id TEXT NOT NULL,
          canonical_url TEXT NOT NULL,
          title TEXT NOT NULL,
          summary TEXT NOT NULL,
          language TEXT NOT NULL,
          source_published_at TEXT,
          first_discovered_at TEXT NOT NULL,
          last_collected_at TEXT NOT NULL,
          content_hash TEXT NOT NULL,
          content_version INTEGER NOT NULL,
          source_config_version TEXT NOT NULL,
          access_basis TEXT NOT NULL,
          license_status TEXT NOT NULL,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          UNIQUE(project_id, source_id, source_object_id));
        CREATE TABLE IF NOT EXISTS raw_signal_versions (
          id INTEGER PRIMARY KEY,
          raw_signal_id INTEGER NOT NULL REFERENCES raw_signals(id),
          content_version INTEGER NOT NULL,
          title TEXT NOT NULL,
          summary TEXT NOT NULL,
          canonical_url TEXT NOT NULL,
          content_hash TEXT NOT NULL,
          observed_at TEXT NOT NULL,
          UNIQUE(raw_signal_id, content_version));
        CREATE TABLE IF NOT EXISTS source_runs (
          id INTEGER PRIMARY KEY,
          project_id TEXT NOT NULL,
          source_id TEXT NOT NULL,
          started_at TEXT NOT NULL,
          finished_at TEXT NOT NULL,
          window_start TEXT,
          window_end TEXT NOT NULL,
          items_read INTEGER NOT NULL DEFAULT 0,
          inserted INTEGER NOT NULL DEFAULT 0,
          updated INTEGER NOT NULL DEFAULT 0,
          duplicates INTEGER NOT NULL DEFAULT 0,
          filtered INTEGER NOT NULL DEFAULT 0,
          status TEXT NOT NULL,
          error_code TEXT,
          error_detail TEXT,
          source_config_version TEXT NOT NULL,
          feed_bytes INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS source_health (
          project_id TEXT NOT NULL,
          source_id TEXT NOT NULL,
          last_checked_at TEXT,
          last_success_at TEXT,
          status TEXT NOT NULL,
          consecutive_failures INTEGER NOT NULL DEFAULT 0,
          latest_run_id INTEGER,
          error_code TEXT,
          error_detail TEXT,
          PRIMARY KEY(project_id, source_id));
        CREATE TABLE IF NOT EXISTS source_requests (
          id INTEGER PRIMARY KEY, project_id TEXT NOT NULL, source_id TEXT NOT NULL,
          requested_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS collection_quota_reset (
          project_id TEXT PRIMARY KEY, last_request_id INTEGER NOT NULL);
        CREATE VIEW IF NOT EXISTS quota_source_requests AS
          SELECT r.* FROM source_requests r
          WHERE r.id > COALESCE((SELECT last_request_id FROM collection_quota_reset
                                WHERE project_id=r.project_id),0);
        CREATE TABLE IF NOT EXISTS source_state (
          project_id TEXT NOT NULL, source_id TEXT NOT NULL, next_allowed_at TEXT,
          cursor_published_at TEXT, lease_token TEXT, lease_until TEXT,
          PRIMARY KEY(project_id,source_id));
        CREATE TABLE IF NOT EXISTS collection_events (
          event_id TEXT PRIMARY KEY, schema_version TEXT NOT NULL, event_type TEXT NOT NULL,
          project_id TEXT NOT NULL, source_id TEXT NOT NULL, raw_signal_id INTEGER,
          content_version INTEGER, occurred_at TEXT NOT NULL, config_version TEXT NOT NULL,
          payload TEXT NOT NULL);
        """)
        # Lock schema inspection and ALTER together for scheduler, watchdog, and CLI.
        self.conn.execute("BEGIN IMMEDIATE")
        with self.conn:
            for table in ("raw_signals", "raw_signal_versions"):
                columns = {row["name"] for row in self.conn.execute(f"PRAGMA table_info({table})")}
                for name, ddl in (
                    ("platform_id", "TEXT"), ("feed_name", "TEXT"), ("publisher", "TEXT"),
                    ("body", "TEXT"), ("media_urls", "TEXT NOT NULL DEFAULT '[]'"),
                    ("published_date", "TEXT"), ("evidence_url", "TEXT"),
                ):
                    if name not in columns:
                        self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
            self.conn.execute("""CREATE INDEX IF NOT EXISTS raw_signals_source_link
                ON raw_signals(project_id, source_id, canonical_url)""")
            view_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(collector_news)")}
            if view_columns and "evidence_url" not in view_columns:
                self.conn.execute("DROP VIEW collector_news")
            self.conn.execute("""CREATE VIEW IF NOT EXISTS collector_news AS
                SELECT id, project_id, source_id, source_object_id, platform_id, feed_name,
                       COALESCE(publisher,feed_name,source_id) AS source,
                       title, source_published_at AS published_at, canonical_url AS link, summary,
                       body, CASE WHEN body IS NOT NULL THEN 'body_available'
                                  WHEN summary <> '' THEN 'summary_only' ELSE 'unavailable' END AS body_status,
                       media_urls, language, first_discovered_at, last_collected_at, content_version,
                       source_config_version, access_basis, license_status, published_date, evidence_url
                FROM raw_signals""")

    @staticmethod
    def _hash(entry):
        fields = {key: entry[key] for key in ("canonical_url", "title", "summary", "source_published_at")}
        fields.update({key: entry[key] for key in ("body", "media_urls", "publisher", "published_date", "evidence_url")
                       if entry.get(key)})
        payload = json.dumps(fields, ensure_ascii=False, sort_keys=True).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def _existing_entry(self, source, entry):
        return self.conn.execute("""SELECT * FROM raw_signals WHERE project_id=? AND source_id=?
            AND (source_object_id=? OR canonical_url=?)
            ORDER BY (source_object_id=?) DESC,id LIMIT 1""", (
                self.project["project_id"], source["source_id"], entry["source_object_id"],
                entry["canonical_url"], entry["source_object_id"])).fetchone()

    def news(self, query=None, source_id=None, before_id=None, limit=30, platform_id=None):
        if not 1 <= limit <= 100 or (before_id is not None and before_id < 1):
            raise CollectionError("limit 必须在 1–100 内，before-id 必须为正整数")
        where = ["project_id=?"]
        values = [self.project["project_id"]]
        if source_id:
            where.append("source_id=?")
            values.append(source_id)
        if platform_id:
            where.append("platform_id=?")
            values.append(platform_id)
        if before_id is not None:
            anchor = self.conn.execute("""SELECT COALESCE(published_at,'') FROM collector_news
              WHERE project_id=? AND id=?""", (self.project["project_id"], before_id)).fetchone()
            if anchor is None:
                raise CollectionError("分页游标在当前项目中不存在")
            where.append("(COALESCE(published_at,''),id)<(?,?)")
            values.extend((anchor[0], before_id))
        if query:
            model_query = gpt_version_query(query.strip())
            if model_query is not None:
                self.conn.create_function("matches_model_query", 1,
                                          lambda value: bool(value and model_query.search(value)))
                where.append("(matches_model_query(title) OR matches_model_query(summary) OR matches_model_query(body))")
            else:
                where.append("(instr(lower(title),lower(?))>0 OR instr(lower(summary),lower(?))>0 "
                             "OR instr(lower(body),lower(?))>0)")
                values.extend((query, query, query))
        rows = [dict(row) for row in self.conn.execute("SELECT * FROM collector_news WHERE "
                 + " AND ".join(where) + " ORDER BY published_at DESC,id DESC LIMIT ?", (*values, limit + 1))]
        for row in rows:
            row["media_urls"] = json.loads(row["media_urls"])
        next_id = rows[limit - 1]["id"] if len(rows) > limit else None
        return {"items": rows[:limit], "next_before_id": next_id}

    def _store_run(self, source, started_at, finished_at, counts, status, error=None, feed_bytes=0):
        cursor = self.conn.execute("""INSERT INTO source_runs
              (project_id,source_id,started_at,finished_at,window_start,window_end,items_read,
               inserted,updated,duplicates,filtered,status,error_code,error_detail,source_config_version,feed_bytes)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                self.project["project_id"], source["source_id"], started_at, finished_at,
                (datetime.fromisoformat(started_at) - timedelta(days=self.settings["lookback_days"])).isoformat(timespec="seconds"),
                started_at, counts["items_read"], counts["inserted"], counts["updated"],
                counts["duplicates"], counts["filtered"], status,
                error.get("code") if error else None, error.get("detail") if error else None,
                source["config_version"], feed_bytes))
        run_id = cursor.lastrowid
        old = self.conn.execute("SELECT consecutive_failures FROM source_health WHERE project_id=? AND source_id=?",
                (self.project["project_id"], source["source_id"])).fetchone()
        failures = 0 if status == "success" else (old[0] + 1 if old else 1)
        self.conn.execute("""INSERT INTO source_health
              (project_id,source_id,last_checked_at,last_success_at,status,consecutive_failures,latest_run_id,error_code,error_detail)
              VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(project_id,source_id) DO UPDATE SET
              last_checked_at=excluded.last_checked_at,
              last_success_at=COALESCE(excluded.last_success_at,source_health.last_success_at),
              status=excluded.status,consecutive_failures=excluded.consecutive_failures,
              latest_run_id=excluded.latest_run_id,error_code=excluded.error_code,error_detail=excluded.error_detail""", (
                self.project["project_id"], source["source_id"], finished_at,
                finished_at if status == "success" else None, status, failures, run_id,
                error.get("code") if error else None, error.get("detail") if error else None))
        return run_id

    def _store_entries(self, source, entries, observed_at=None):
        counts = {"items_read": len(entries), "inserted": 0, "updated": 0, "duplicates": 0, "filtered": 0}
        seen_ids, seen_urls = set(), set()
        now = observed_at or utc_now()
        cutoff = datetime.now(timezone.utc) - timedelta(hours=36) if self.gate else None
        for entry in entries:
            published = entry["source_published_at"]
            if cutoff and published and datetime.fromisoformat(published) < cutoff:
                counts["filtered"] += 1
                continue
            key = entry["source_object_id"]
            link = entry["canonical_url"]
            if key in seen_ids or link in seen_urls:
                counts["duplicates"] += 1
                continue
            seen_ids.add(key)
            seen_urls.add(link)
            extras = (source.get("platform_id", source["source_id"]), source["name"],
                      entry.get("publisher"), entry.get("body"), json.dumps(entry.get("media_urls", [])),
                      entry.get("published_date"), entry.get("evidence_url"))
            content_hash = self._hash(entry)
            existing = self._existing_entry(source, entry)
            title, summary = entry["title"], entry["summary"]
            attributes = (link, title, summary, entry["language"], entry["source_published_at"],
                          now, content_hash, source["config_version"], source["access_basis"],
                          source["license_status"], *extras, now)
            changed_policy = existing is not None and (
                existing["license_status"] != source["license_status"] or existing["access_basis"] != source["access_basis"])
            changed = existing is None or existing["content_hash"] != content_hash or changed_policy
            if existing is None:
                cursor = self.conn.execute("""INSERT INTO raw_signals
                  (id,canonical_url,title,summary,language,source_published_at,last_collected_at,content_hash,
                   source_config_version,access_basis,license_status,platform_id,feed_name,publisher,body,media_urls,
                   published_date,evidence_url,updated_at,project_id,source_id,source_object_id,first_discovered_at,
                   content_version,created_at)
                  VALUES(MAX(COALESCE((SELECT MAX(id) FROM raw_signals),0),
                             COALESCE((SELECT last_id FROM signal_id_watermark WHERE singleton=1),0))+1,
                         ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                    *attributes, self.project["project_id"], source["source_id"], key, now, 1, now))
                signal_id = cursor.lastrowid
                version = 1
                counts["inserted"] += 1
            elif changed:
                signal_id = existing["id"]
                version = existing["content_version"] + 1
                self.conn.execute("""UPDATE raw_signals SET canonical_url=?,title=?,summary=?,language=?,
                  source_published_at=?,last_collected_at=?,content_hash=?,source_config_version=?,access_basis=?,
                  license_status=?,platform_id=?,feed_name=?,publisher=?,body=?,media_urls=?,published_date=?,
                  evidence_url=?,updated_at=?,
                  content_version=? WHERE id=?""", (*attributes, version, signal_id))
                counts["updated"] += 1
            else:
                self.conn.execute("UPDATE raw_signals SET last_collected_at=?,platform_id=?,feed_name=? WHERE id=?",
                                  (now, extras[0], extras[1], existing["id"]))
                counts["duplicates"] += 1
            if changed:
                self.conn.execute("""INSERT INTO raw_signal_versions
                  (raw_signal_id,content_version,title,summary,canonical_url,content_hash,observed_at,
                   platform_id,feed_name,publisher,body,media_urls,published_date,evidence_url)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (signal_id, version, title, summary, link, content_hash, now, *extras))
                object_id = signal_id
                object_version = version
                event_key = "%s:%s:%s:%s" % (self.project["project_id"], source["source_id"], object_id, object_version)
                self.conn.execute("""INSERT OR IGNORE INTO collection_events
                  (event_id,schema_version,event_type,project_id,source_id,raw_signal_id,content_version,
                   occurred_at,config_version,payload) VALUES(?,?,?,?,?,?,?,?,?,?)""", (
                    hashlib.sha256(event_key.encode()).hexdigest(), "1.0",
                    "RawSignalCreated" if existing is None else "RawSignalUpdated",
                    self.project["project_id"], source["source_id"], object_id, object_version, now,
                    source["config_version"], json.dumps({"object_type": "RawSignal", "output_reference": object_id,
                        "content_version": object_version, "license_status": source["license_status"]})))
        return counts

    def _reserve_request(self, source):
        project_id, source_id = self.project["project_id"], source["source_id"]
        now = utc_now()
        day_start = now[:10] + "T00:00:00+00:00"
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            state = self.conn.execute("SELECT next_allowed_at FROM source_state WHERE project_id=? AND source_id=?",
                                      (project_id, source_id)).fetchone()
            if state and state[0] and state[0] > now:
                raise CollectionError("来源等待恢复时间 " + state[0])
            requests = self.conn.execute("SELECT COUNT(*) FROM quota_source_requests WHERE project_id=? AND source_id=? AND requested_at>=?",
                                         (project_id, source_id, day_start)).fetchone()[0]
            if requests >= self.settings["max_requests_per_day"]:
                raise CollectionError("来源当天请求额度已用完")
            last = self.conn.execute("SELECT MAX(requested_at) FROM source_requests WHERE project_id=? AND source_id=?",
                                     (project_id, source_id)).fetchone()[0]
            if last:
                elapsed = (datetime.fromisoformat(now) - datetime.fromisoformat(last)).total_seconds()
                if elapsed < self.settings["minimum_request_interval_seconds"]:
                    raise CollectionError("尚未达到来源最小请求间隔")
            self.conn.execute("INSERT INTO source_requests(project_id,source_id,requested_at) VALUES(?,?,?)",
                              (project_id, source_id, now))
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def _lease(self, source):
        project_id, source_id = self.project["project_id"], source["source_id"]
        token = uuid.uuid4().hex
        now = utc_now()
        until = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(timespec="seconds")
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            state = self.conn.execute("SELECT lease_until FROM source_state WHERE project_id=? AND source_id=?",
                                      (project_id, source_id)).fetchone()
            if state and state[0] and state[0] > now:
                self.conn.rollback()
                return None
            self.conn.execute("""INSERT INTO source_state(project_id,source_id,lease_token,lease_until) VALUES(?,?,?,?)
              ON CONFLICT(project_id,source_id) DO UPDATE SET lease_token=excluded.lease_token,lease_until=excluded.lease_until""",
              (project_id, source_id, token, until))
            self.conn.commit()
            return token
        except Exception:
            self.conn.rollback()
            raise

    def _run_leased_source(self, source):
        with project_control.managed_work(self.gate) as allowed:
            if not allowed:
                return {"source_id": source["source_id"], "status": "paused"}
            return self._collect_leased_source(source)

    def _collect_leased_source(self, source):
        token = self._lease(source)
        if not token:
            return {"source_id": source["source_id"], "status": "busy"}
        try:
            return self._run_source(source, token)
        finally:
            with self.conn:
                self.conn.execute("""UPDATE source_state SET lease_token=NULL,lease_until=NULL
                  WHERE project_id=? AND source_id=? AND lease_token=?""",
                  (self.project["project_id"], source["source_id"], token))

    def _run_source(self, source, token):
        started = utc_now()
        if not source.get("enabled", False):
            return {"source_id": source["source_id"], "status": "disabled"}
        payload = b""
        counts = {"items_read": 0, "inserted": 0, "updated": 0, "duplicates": 0, "filtered": 0}
        attempts = int(self.settings.get("max_attempts", 3))
        delays = self.settings.get("retry_delays_seconds", [1, 3])
        error = None
        for attempt in range(attempts):
            try:
                self._reserve_request(source)
                payload = fetch_feed(source, self.settings)
                entries = parse_feed(payload, source)
                max_items = min(int(source.get("max_items_per_run", self.settings["max_items_per_source"])),
                                int(self.settings["max_items_per_source"]))
                cutoff = (datetime.fromisoformat(started) - timedelta(days=self.settings["lookback_days"])).isoformat(timespec="seconds")
                recent = [entry for entry in entries if not entry["source_published_at"] or entry["source_published_at"] >= cutoff]
                recent.sort(key=lambda item: item["source_published_at"] or "", reverse=True)
                changed, unchanged = [], []
                for entry in recent:
                    old = self.conn.execute("""SELECT content_hash FROM raw_signals
                      WHERE project_id=? AND source_id=? AND source_object_id=?""",
                      (self.project["project_id"], source["source_id"], entry["source_object_id"])).fetchone()
                    (unchanged if old and old[0] == self._hash(entry) else changed).append(entry)
                selected = (changed + unchanged)[:max_items]
                cursor = max((entry["source_published_at"] for entry in selected if entry["source_published_at"]), default=None)
                with self.conn:
                    self.conn.execute("BEGIN IMMEDIATE")
                    lease = self.conn.execute("SELECT lease_token,lease_until FROM source_state WHERE project_id=? AND source_id=?",
                        (self.project["project_id"], source["source_id"])).fetchone()
                    if not lease or lease[0] != token or lease[1] <= utc_now():
                        raise CollectionError("执行租约已失效，丢弃过期结果")
                    counts = self._store_entries(source, selected)
                    counts["filtered"] = len(entries) - len(recent)
                    run_id = self._store_run(source, started, utc_now(), counts, "success", feed_bytes=len(payload))
                    self.conn.execute("""UPDATE source_state SET cursor_published_at=MAX(COALESCE(cursor_published_at,''),COALESCE(?,''))
                      WHERE project_id=? AND source_id=?""", (cursor, self.project["project_id"], source["source_id"]))
                return {"source_id": source["source_id"], "status": "success", "run_id": run_id,
                        **counts, "feed_bytes": len(payload), "attempts": attempt + 1,
                        "feed_items": len(entries), "pending_changed": max(0, len(changed) - max_items)}
            except (OSError, urllib.error.URLError, http.client.HTTPException, TimeoutError, CollectionError) as exc:
                error = {"code": "source_fetch_or_parse_failed", "detail": str(exc)[:1000]}
                if isinstance(exc, urllib.error.HTTPError) and exc.code in (401, 403, 429):
                    error["code"] = "authorization_blocked" if exc.code in (401, 403) else "source_rate_limited"
                    retry_after = str(exc.headers.get("Retry-After", "3600"))
                    if retry_after.isdigit():
                        until = (datetime.now(timezone.utc) + timedelta(seconds=max(1, int(retry_after)))).isoformat(timespec="seconds")
                    else:
                        until = parse_published(retry_after) or (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(timespec="seconds")
                    with self.conn:
                        self.conn.execute("UPDATE source_state SET next_allowed_at=? WHERE project_id=? AND source_id=?",
                                          (until, self.project["project_id"], source["source_id"]))
                    break
                if isinstance(exc, CollectionError):
                    error["code"] = "source_validation_or_limit"
                    break
                if attempt + 1 < attempts:
                    delay = delays[min(attempt, len(delays) - 1)] if delays else 0
                    time.sleep(max(self.settings["minimum_request_interval_seconds"], min(float(delay), 10)))
        with self.conn:
            run_id = self._store_run(source, started, utc_now(), counts, "failed", error, feed_bytes=len(payload))
        return {"source_id": source["source_id"], "status": "failed", "run_id": run_id,
                **counts, "feed_bytes": len(payload), "attempts": attempt + 1, "error": error}

    def run(self, source_ids=None):
        if "scheduler" in self.config:
            from .scheduler import Scheduler
            scheduler = Scheduler(self)
            selected = source_ids or [source["source_id"] for source in self.config["sources"] if source.get("enabled")]
            key = "manual:" + uuid.uuid4().hex
            return {"tasks": [scheduler.enqueue(source_id, "manual", key, note="本地手动检查")
                              for source_id in selected]}
        if self.project.get("status") != "active":
            raise CollectionError("项目未启用，采集任务已停止")
        started = utc_now()
        selected = set(source_ids or [])
        unknown = selected - {source["source_id"] for source in self.config["sources"]}
        if unknown:
            raise CollectionError("未知来源 ID: " + ", ".join(sorted(unknown)))
        results = []
        for source in self.config["sources"]:
            if selected and source["source_id"] not in selected:
                continue
            results.append(self._run_leased_source(source))
        return {"project_id": self.project["project_id"], "started_at": started,
                "source_results": results, "database": str(self.db_path)}

    def status(self):
        project_id = self.project["project_id"]
        signals = self.conn.execute("SELECT COUNT(*) FROM raw_signals WHERE project_id=?", (project_id,)).fetchone()[0]
        runs = [dict(row) for row in self.conn.execute("SELECT * FROM source_runs WHERE project_id=? ORDER BY id DESC LIMIT 20", (project_id,))]
        health = [dict(row) for row in self.conn.execute("SELECT * FROM source_health WHERE project_id=? ORDER BY source_id", (project_id,))]
        sample = [dict(row) for row in self.conn.execute("""SELECT id,source_id,title,canonical_url,source_published_at,
          first_discovered_at,content_version,license_status FROM raw_signals WHERE project_id=? ORDER BY source_published_at DESC LIMIT 10""", (project_id,))]
        return {"project_id": project_id, "raw_signal_count": signals, "source_health": health, "recent_runs": runs,
                "sample_signals": sample, "domestic_coverage": self.project.get("domestic_coverage", "not_configured")}


def main(argv=None):
    parser = argparse.ArgumentParser(description="授权媒体资讯采集器")
    parser.add_argument("--config", default="config/collector-sources.json")
    parser.add_argument("--db", default="data/collector.db")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("run")
    sub.add_parser("status")
    sub.add_parser("components")
    news = sub.add_parser("news")
    news.add_argument("--query")
    news.add_argument("--source-id")
    news.add_argument("--platform-id")
    news.add_argument("--before-id", type=int)
    news.add_argument("--limit", type=int, default=30)
    from . import intelligence
    brief = sub.add_parser("brief", help="按产业链、行业、受众和来源筛选内部 AI 资讯")
    brief.add_argument("--hours", type=int, default=24)
    brief.add_argument("--limit", type=int, default=15)
    brief.add_argument("--topic", choices=intelligence.TOPICS)
    brief.add_argument("--sector", choices=intelligence.SECTORS)
    brief.add_argument("--audience", choices=intelligence.AUDIENCES)
    brief.add_argument("--role", choices=intelligence.ROLES)
    brief.add_argument("--region", choices=intelligence.REGIONS)
    hotspots = sub.add_parser("hotspots", help="核对同一热点的来源及证据缺口")
    hotspots.add_argument("--query")
    hotspots.add_argument("--hours", type=int, default=168)
    hotspots.add_argument("--limit", type=int, default=3)
    hotspots.add_argument("--refresh", action="store_true")
    run = sub.add_parser("source")
    run.add_argument("source_id")
    sub.add_parser("tick")
    sub.add_parser("watch")
    sub.add_parser("serve")
    notify = sub.add_parser("notify")
    notify.add_argument("source_id")
    notify.add_argument("--event-id", required=True)
    notify.add_argument("--file")
    request = sub.add_parser("request")
    request.add_argument("source_id")
    request.add_argument("--request-id", required=True)
    request.add_argument("--reason", required=True)
    request.add_argument("--mode", choices=("live", "backfill", "baseline"), default="live")
    request.add_argument("--start")
    request.add_argument("--end")
    retry = sub.add_parser("retry")
    retry.add_argument("job_id")
    retry.add_argument("--request-id", required=True)
    retry.add_argument("--reason", required=True)
    args = parser.parse_args(argv)
    if args.action == "components":
        try:
            result = components.execute("status")
        except components.ComponentError as error:
            parser.exit(2, str(error) + "\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ready"] else 2
    if args.action == "serve":
        from .scheduler import serve
        return serve(args.config, args.db)
    collector = Collector(args.config, args.db)
    try:
        if args.action == "news":
            print(json.dumps(collector.news(args.query, args.source_id, args.before_id, args.limit, args.platform_id),
                             ensure_ascii=False, indent=2))
            return 0
        if args.action in ("brief", "hotspots"):
            now = datetime.fromisoformat(utc_now())
            if not 1 <= args.hours <= collector.settings["lookback_days"] * 24 or not 1 <= args.limit <= 100:
                parser.error("hours 须在项目回看期内，limit 须在 1–100 内")
            if args.action == "brief":
                result = intelligence.brief(collector, now, args.hours, args.limit, {
                    "topics": args.topic, "sectors": args.sector, "audiences": args.audience,
                    "role": args.role, "region": args.region,
                })
            else:
                query = args.query.strip() if args.query else ""
                if len(query) > 120 or args.query is not None and len(query) < 2:
                    parser.error("热点关键词须为 2–120 个字符")
                if args.refresh and (not query or "scheduler" not in collector.config):
                    parser.error("定向检查需要指定已配置的热点并启用调度")
                if query:
                    resolved = None
                    if not args.refresh and intelligence.resolve_watch(collector, query, now)[0] is None:
                        resolved = next(((key, watch)
                            for key, watch in intelligence.discovered_watches(collector, now, args.hours)
                            if query.casefold() == key or any(intelligence.alias_pattern(alias).fullmatch(query)
                                                              for alias in watch["aliases"])), None)
                    result = intelligence.event(collector, now, query, args.hours, args.limit, resolved)
                    if args.refresh:
                        result["refresh_tasks"] = intelligence.request_refresh(collector, query, now, result)
                else:
                    result = {"tracked": [
                        intelligence.event(collector, now, key, args.hours, args.limit, (key, watch))
                        for key, watch in intelligence.discovered_watches(collector, now, args.hours)
                    ]}
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if "scheduler" in collector.config:
            from .scheduler import Scheduler, cli
            result = cli(Scheduler(collector), args, parser)
            if args.action == "watch":
                return 0
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 2 if any(task.get("status") in ("blocked","queue_full")
                            for task in result.get("tasks",[result])) else 0
        if args.action not in ("run", "source", "status"):
            parser.error("此配置未启用调度")
        result = collector.status() if args.action == "status" else collector.run([args.source_id] if args.action == "source" else None)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if all(item.get("status") in ("success", "disabled") for item in result.get("source_results", [])) else 2
    except ValueError as error:
        parser.exit(2, str(error) + "\n")
    finally:
        collector.close()


if __name__ == "__main__":
    raise SystemExit(main())
