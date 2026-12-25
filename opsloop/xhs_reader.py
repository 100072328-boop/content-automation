"""Bounded Xiaohongshu search through the authorized Ego Lite browser."""
import json

from .browser_headlines import read_browser


def read_search(settings, source):
    options = {key: source[key] for key in ("url", "search_limit", "search_sort")}
    prefix = "const collectorOptions = " + json.dumps(options, ensure_ascii=True) + ";\n"
    return read_browser(settings, "browser_xhs_search.js", prefix, credential_required=True)
