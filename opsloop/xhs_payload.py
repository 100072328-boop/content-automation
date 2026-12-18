"""Shared checks for the text that will actually be entered in Xiaohongshu."""
import re


AI_NOTICE = re.compile(r"(?m)^AI\s*参与说明[：:]\s*\S|(?:^|[。；\n])\s*AI\s*辅助撰写(?=[与、及，。\n]|$)")


def text_problem(title, body):
    if (not body.strip() or len(body.encode("utf-16-le")) // 2 > 1000
            or not title.strip() or len(title.encode("utf-16-le")) // 2 > 20):
        return "PAYLOAD_INVALID"
    if not AI_NOTICE.search(body):
        return "AI_DISCLOSURE_MISSING"
    return None


def note_body(title, note):
    heading, _, remainder = note.partition("\n")
    return remainder.strip() if heading == "# " + title else note.strip()
