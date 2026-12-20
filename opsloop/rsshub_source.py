"""Identity and network boundary for the self-hosted X timeline bridge."""
import re


RSSHUB_X_ORIGIN = "http://127.0.0.1:18763"


def is_local_rsshub_x(source):
    handle = source.get("rsshub_x_handle")
    return (isinstance(handle, str) and re.fullmatch(r"[A-Za-z0-9_]{1,15}", handle)
            and source.get("format", "rss") == "rss" and source.get("platform_id") == "x"
            and source.get("url") == f"{RSSHUB_X_ORIGIN}/twitter/user/{handle}"
            and source.get("allowed_hosts") == ["127.0.0.1"]
            and source.get("article_hosts") == ["x.com", "twitter.com"]
            and source.get("request_scope") == "rsshub-x-public"
            and not source.get("credential"))
