"""Pinned, local-only parsing components with a bridge for legacy Python callers."""
import importlib.metadata
import importlib.util
import hashlib
import io
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from datetime import datetime
from xml.sax import SAXParseException


VERSIONS = {"feedparser": "6.0.14", "trafilatura": "2.4.0"}
MAX_INPUT_BYTES = 2_000_000
MAX_FEED_INPUT_BYTES = 4_000_000
MAX_OUTPUT_BYTES = 12_000_000

# Verified first-party newsroom cards. All selectors run against the downloaded
# document only, and the collector separately validates original-link hosts.
NEWS_INDEX_LAYOUTS = {
    "anthropic": {
        "url": "https://www.anthropic.com/news",
        "cards": "//article[.//time and (count(.//h2|.//h3)=1)]",
        "title": "(.//h2|.//h3)[1]",
        "link": "((.//h2|.//h3)[1]/ancestor::a[1]/@href | (.//h2|.//h3)[1]//a/@href)[1]",
        "date": "(.//time)[1]",
        "summary": "",
    },
    "thinkingmachines": {
        "url": "https://thinkingmachines.ai/news/",
        "cards": "//a[.//time and .//h2 and starts-with(@href,'/news/')]",
        "title": "(.//h2)[1]",
        "link": "@href",
        "date": "(.//time/@datetime)[1]",
        "summary": "",
    },
    "microsoft-ai": {
        "url": "https://microsoft.ai/blog/",
        "cards": "//article[.//time and .//h2]",
        "title": "(.//h2)[1]",
        "link": "(.//a[contains(@href,'microsoft.ai/news/')]/@href)[1]",
        "date": "(.//time/@datetime)[1]",
        "summary": "",
    },
    "xai-news": {
        "url": "https://spacexsi.com/news",
        "cards": "//article[.//time and .//h2] | //li[.//time and .//h2]",
        "title": "(.//h2)[1]",
        "link": "(.//a[starts-with(@href,'/news/')]/@href)[1]",
        "date": "(.//time/@datetime)[1]",
        "summary": "",
    },
    "worldlabs": {
        "url": "https://worldlabs.ai/blog",
        "cards": "//a[.//h2 and starts-with(@href,'/blog/')]",
        "title": "(.//h2)[1]",
        "link": "@href",
        "date": "(.//p)[1]/text()[1]",
        "summary": "(.//p)[2]",
    },
    "andrew-letters": {
        "url": "https://www.deeplearning.ai/the-batch/tag/letters",
        "cards": "//article[.//h3 and .//footer/span]",
        "title": "(.//h3)[1]",
        "link": "(.//a[@aria-label and starts-with(@href,'/the-batch/')]/@href)[1]",
        "date": "(.//footer/span)[1]",
        "summary": "(.//p)[1]",
    },
    "deepseek-docs": {
        "url": "https://api-docs.deepseek.com/zh-cn/news/news0725/",
        "cards": "//li[contains(@class,'theme-doc-sidebar-item-link')]/a[starts-with(@href,'/zh-cn/news/')]",
        "title": "substring(normalize-space(.),1,string-length(normalize-space(.))-11)",
        "link": "@href",
        "date": "substring(normalize-space(.),string-length(normalize-space(.))-9)",
        "summary": "",
    },
    "kimi-news": {
        "url": "https://www.kimi.com/news/",
        "cards": "//div[contains(@class,'menu-card')][a[@aria-label and starts-with(@href,'/news/')]]",
        "title": "(.//h2[contains(@class,'card-title')])[1]",
        "link": "(a[@aria-label and starts-with(@href,'/news/')]/@href)[1]",
        "date": "(.//div[contains(@class,'resources-explore-meta-row')]/span)[1]",
        "summary": "(.//p[contains(@class,'card-desc')])[1]",
    },
    "kimi-research": {
        "url": "https://www.kimi.com/blog/",
        "cards": "//div[contains(@class,'menu-card')][a[@aria-label and starts-with(@href,'/en/blog/')]]",
        "title": "(.//h2[contains(@class,'card-title')])[1]",
        "link": "(a[@aria-label and starts-with(@href,'/en/blog/')]/@href)[1]",
        "date": "(.//p[contains(@class,'card-date')])[1]",
        "summary": "",
    },
    "ami-updates": {
        "url": "https://amilabs.xyz/updates",
        "cards": "//div[contains(@class,'div-content-other')]/p[strong/em]",
        "title": "(.//strong)[1]",
        "link": "",
        "date": "",
        "summary": "(following-sibling::p[1])[1]",
        "bulletin": True,
    },
    "ssi-updates": {
        "url": "https://ssi.inc/updates",
        "cards": "//div[@id='maincontent']/div[i]",
        "title": "(.//i)[1]",
        "link": "",
        "date": "",
        "summary": "(.//blockquote)[1]",
        "bulletin": True,
    },
    "horizon": {
        "url": "https://www.horizon.auto/news",
        "cards": "//li[contains(@class,'abts-li') and .//a[starts-with(@href,'/news/')]]",
        "title": "(.//a/@title)[1]",
        "link": "(.//a[starts-with(@href,'/news/')]/@href)[1]",
        "date": "(.//div[contains(@class,'abts-li-time')]//p)[1]",
        "summary": "(.//div[contains(@class,'abts-li-parga')]//p)[1]",
    },
}


def newsroom_rows(action, payload):
    from lxml import etree, html

    layout = NEWS_INDEX_LAYOUTS[action.split(":", 1)[1]]
    try:
        document = html.fromstring(payload)
    except (etree.ParserError, etree.XMLSyntaxError) as error:
        raise ComponentError("公开发布目录无法解析") from error
    rows = []
    for card in document.xpath(layout["cards"])[:100]:
        row = {
            field: " ".join(card.xpath("string(" + layout[field] + ")").split())
            if layout[field] else "" for field in ("title", "link", "date", "summary")
        }
        if layout.get("bulletin"):
            # These publishers maintain one dated updates page without individual permalinks.
            match = re.match(r"^([A-Za-z]+ \d{1,2})(?:st|nd|rd|th)?, (\d{4})\s*[-–—]\s*(.+)$", row["title"])
            if not match:
                continue
            try:
                row["date"] = datetime.strptime(match[1] + ", " + match[2], "%B %d, %Y").date().isoformat()
            except ValueError:
                continue
            row["title"] = match[3]
            row["link"] = layout["url"]
        if all(row[field] for field in ("title", "link", "date")):
            rows.append(row)
    if not rows:
        raise ComponentError("公开发布目录未出现带题名、链接及日期的新闻卡片")
    # A shared bulletin URL represents its latest dated update as one evolving record.
    return [max(rows, key=lambda row: row["date"])] if layout.get("bulletin") else rows


def article_dates(payload):
    from lxml import etree, html

    try:
        document = html.fromstring(payload)
    except (etree.ParserError, etree.XMLSyntaxError) as error:
        raise ComponentError("原文页面无法解析") from error
    values = document.xpath(
        "//meta[@property='article:published_time' or @itemprop='datePublished' or @name='datePublished']/@content"
        " | //time[@itemprop='datePublished']/@datetime"
    )
    if values:
        return values
    for script in document.xpath("//script[@type='application/ld+json']"):
        try:
            structured = json.loads(script.text or "")
        except (ValueError, TypeError, RecursionError):
            continue
        records = structured if isinstance(structured, list) else [structured]
        for record in records:
            if not isinstance(record, dict):
                continue
            candidates = record.get("@graph", [record])
            if not isinstance(candidates, list):
                continue
            for article in candidates:
                if not isinstance(article, dict):
                    continue
                kinds = article.get("@type", [])
                kinds = [kinds] if isinstance(kinds, str) else kinds
                if (isinstance(kinds, list) and any(kind in ("Article", "NewsArticle", "BlogPosting", "TechArticle")
                                                    for kind in kinds)
                        and isinstance(article.get("datePublished"), str)):
                    values.append(article["datePublished"])
    return values


def valid_action(action):
    return action in ("feed", "html", "news-date", "status") or (
        action.startswith("news-index:") and action.split(":", 1)[1] in NEWS_INDEX_LAYOUTS
    )


class ComponentError(ValueError):
    pass


def xhs_status():
    root = Path.home() / ".codex/skills/xiaohongshu-skill"
    files = sorted((root / "scripts").rglob("*.py")) + [root / "pyproject.toml"]
    digest = hashlib.sha256()
    try:
        for path in files:
            digest.update(str(path.relative_to(root)).encode())
            digest.update(b"\0")
            digest.update(path.read_bytes())
        installed = (root / "scripts/cli.py").is_file() and (root / ".venv/bin/python").is_file()
    except OSError:
        installed = False
    return {"name": "xiaohongshu-skill", "installed": installed,
            "source_sha256": digest.hexdigest() if installed else None,
            "upstream": "chang-zy/xiaohongshu-skill", "license": "MIT",
            "upstream_archived": True, "maintenance_checked_on": "2026-12-10",
            "commit": None, "warning": "现用上游已归档，安装提交未知，需专项迁移验证"}


def _local(action, payload):
    if action == "status":
        packages = []
        for name, expected in VERSIONS.items():
            try:
                version = importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError:
                version = None
            packages.append({"name": name, "version": version, "expected_version": expected,
                             "license": "BSD-2-Clause" if name == "feedparser" else "Apache-2.0",
                             "ready": version == expected})
        return {"python": sys.version.split()[0], "packages": packages,
                "ready": all(item["ready"] for item in packages),
                "platform_components": [xhs_status()],
                "network_requests": 0}
    package = "feedparser" if action == "feed" else "trafilatura"
    if importlib.metadata.version(package) != VERSIONS[package]:
        raise ComponentError("采集解析组件版本与冻结版本不符")
    if action == "feed":
        import feedparser

        # A byte stream prevents feedparser from interpreting input as a URL.
        parsed = feedparser.parse(io.BytesIO(payload), resolve_relative_uris=False,
                                  sanitize_html=False)
        return {"version": parsed.get("version"), "entries": parsed.get("entries", []),
                "invalid_xml": isinstance(parsed.get("bozo_exception"), SAXParseException)}
    if action.startswith("news-index:"):
        return newsroom_rows(action, payload)
    if action == "news-date":
        return article_dates(payload)
    from trafilatura import bare_extraction

    document = bare_extraction(payload, include_comments=False, include_images=False,
                                with_metadata=True,
                                date_extraction_params={"original_date": True,
                                                        "extensive_search": False})
    extracted = document.as_dict() if document else {}
    return {key: extracted.get(key) for key in ("title", "author", "date", "description", "text")} if extracted else {}


def execute(action, payload=b""):
    if not isinstance(action, str) or not valid_action(action) or not isinstance(payload, bytes):
        raise ComponentError("解析组件输入无效")
    limit = MAX_FEED_INPUT_BYTES if action == "feed" else MAX_INPUT_BYTES
    if len(payload) > limit:
        raise ComponentError("解析内容超出字节上限")
    package = "feedparser" if action == "feed" else "trafilatura"
    if importlib.util.find_spec(package) is not None:
        try:
            return _local(action, payload)
        except (ValueError, LookupError, TypeError, ImportError, OSError, RecursionError,
                importlib.metadata.PackageNotFoundError):
            raise ComponentError("冻结解析组件未就绪或内容无法解析") from None

    # Keep existing `python3 -m opsloop.collector` callers usable on macOS Python 3.9.
    python = Path(__file__).resolve().parents[1] / ".venv/bin/python"
    if not python.is_file():
        python = Path.home() / "Library/Application Support/ContentCollector/.venv/bin/python"
    if not python.is_file():
        raise ComponentError("采集解析环境未安装，请按使用说明恢复冻结依赖")
    with tempfile.TemporaryFile() as output:
        try:
            result = subprocess.run([str(python), str(Path(__file__).resolve()), action],
                                    input=payload, stdout=output, stderr=subprocess.DEVNULL,
                                    timeout=20, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise ComponentError("本地解析组件启动失败或超时") from None
        output.seek(0)
        content = output.read(MAX_OUTPUT_BYTES + 1)
    if result.returncode or len(content) > MAX_OUTPUT_BYTES:
        raise ComponentError("本地解析组件失败或结果超出上限")
    try:
        return json.loads(content)
    except (ValueError, UnicodeError, RecursionError):
        raise ComponentError("本地解析组件返回无效结果") from None


if __name__ == "__main__":
    try:
        command = sys.argv[1]
        if not valid_action(command):
            raise ComponentError("未知解析动作")
        limit = MAX_FEED_INPUT_BYTES if command == "feed" else MAX_INPUT_BYTES
        body = sys.stdin.buffer.read(limit + 1)
        if len(body) > limit:
            raise ComponentError("解析内容超出字节上限")
        print(json.dumps(_local(command, body), ensure_ascii=False))
    except (ComponentError, ValueError, LookupError, TypeError, ImportError, OSError, RecursionError,
            importlib.metadata.PackageNotFoundError):
        raise SystemExit(2)
