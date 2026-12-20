"""Shared editorial ordering for verified, time-sensitive product launches."""

from datetime import timedelta
import re
from unicodedata import normalize


MAJOR = "major_launch"
STANDARD = "standard"
WINDOW = timedelta(hours=24)

RELEASE = re.compile(
    r"\b(?:introducing|launch(?:es|ed|ing)?|releas(?:es|ed|ing)|"
    r"now available|available (?:today|starting today|now)|"
    r"roll(?:ing|s)? out (?:today|now)|open[- ]sourc(?:es|ed|ing))\b|"
    r"发布|上线|推出|开放使用|正式开放|现已开放|今日开放|开源"
)
ROADMAP = re.compile(
    r"\b(?:rumou?rs?|leaks?|leaked|reportedly|coming soon|unconfirmed|"
    r"waitlist|invitation.only|will (?:launch|release|be available)|"
    r"planning to (?:release|launch)|expected to (?:launch|release))\b|"
    r"传闻|据传|曝料|爆料|泄露|网传|预告|拟发布|即将(?:发布|推出|上线)|"
    r"将于.{0,24}(?:发布|推出|上线)|敬请期待|候补名单|仅限邀测|尚未(?:发布|开放|上线)"
)
ROUTINE = re.compile(
    r"\b(?:release notes|changelog|bug fixes?|security patches?|maintenance|"
    r"performance benchmarks?|research paper)\b|"
    r"修复补丁|例行更新|发布说明|更新日志|财报|测评|测试成绩|研究论文"
)
# Known names only nominate leads for early checking. They grant no publishing priority.
KNOWN = re.compile(r"\b(?:sky[\s‐‑–-]*dive|gpt[\s‐‑–-]*6\.3(?:\s+astra)?)\b")


def clean(text):
    return normalize("NFKC", text).casefold() if isinstance(text, str) else ""


def release_statement(text):
    value = clean(text)
    return bool(RELEASE.search(value) and not ROADMAP.search(value) and not ROUTINE.search(value))


def lead_hint(title, summary=""):
    """Move plausible launches forward for verification, including new names."""
    headline = clean(title)
    return (release_statement(headline)
            or (not ROADMAP.search(headline) and not ROUTINE.search(headline)
                and (bool(KNOWN.search(headline)) or release_statement(summary))))


def rank(item):
    return item.get("editorial_priority") != MAJOR


NEWS_TIERS = ("frontier", "industry", "routine", "brand_only")


def valid_news_value(value):
    return (isinstance(value, dict) and value.get("tier") in NEWS_TIERS
            and isinstance(value.get("basis"), str) and 0 < len(value["basis"].strip()) <= 1600)


def news_rank(item):
    value = item.get("news_value")
    if valid_news_value(value):
        return NEWS_TIERS.index(value["tier"])
    return 3 if item.get("topic_type") == "evergreen" else 1
