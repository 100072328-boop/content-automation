"""Shared checks for the text that will actually be entered in Xiaohongshu."""
import re


AI_NOTICE = re.compile(
    r"(?im)^\s*AI\s*参与说明[：:]\s*\S"
    r"|(?:^|[。；\n])\s*AI\s*辅助撰写(?=[与、及，。\n]|$)"
    r"|(?:本文|本篇|本稿|以上内容|全文|正文)(?:内容)?(?:由|使用|经|采用|借助)"
    r"[^。；\n]{0,12}AI[^。；\n]{0,12}(?:辅助|参与|生成|撰写|写作|研究|整理|制作)"
)
READER_URL = re.compile(
    r"(?i)(?:https?://|www\.|//(?:[a-z0-9-]+\.)+[a-z]{2,}(?![a-z0-9-]))"
)
SOURCE_HEADING = re.compile(r"(?m)^[ \t]*(?:#{1,6}[ \t]*)?(?:参考来源|来源)[ \t]*[：:]?[ \t]*$")
SOURCE_LINK_PROBLEM = "SOURCE_LINK_IN_READER_TEXT"
SOURCE_HEADING_PROBLEM = "SOURCE_HEADING_IN_READER_TEXT"
AI_NOTICE_PROBLEM = "AI_NOTICE_IN_READER_TEXT"


def reader_url(value):
    """Return the first reader-visible source link found in the text, if any."""
    if not isinstance(value, str):
        return None
    match = READER_URL.search(value)
    return match.group(0) if match else None


def has_reader_url(value):
    return reader_url(value) is not None


def text_problem(title, body):
    if (not body.strip() or len(body.encode("utf-16-le")) // 2 > 1000
            or not title.strip() or len(title.encode("utf-16-le")) // 2 > 20):
        return "PAYLOAD_INVALID"
    if has_reader_url(title) or has_reader_url(body):
        return SOURCE_LINK_PROBLEM
    if SOURCE_HEADING.search(title) or SOURCE_HEADING.search(body):
        return SOURCE_HEADING_PROBLEM
    if AI_NOTICE.search(title) or AI_NOTICE.search(body):
        return AI_NOTICE_PROBLEM
    return None


def reporting_attribution(title, body, publisher):
    if not publisher:
        return True
    attributed = re.search(r"据|称|报道|披露|爆料|消息", title) or re.search(
        rf"{re.escape(publisher)}\s*(?:评测|测评|实测)", title)
    return publisher in body[:250] and bool(attributed)


def note_body(title, note):
    heading, _, remainder = note.partition("\n")
    return remainder.strip() if heading == "# " + title else note.strip()
