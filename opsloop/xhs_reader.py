"""Bounded collection through the installed Xiaohongshu skill CLI."""
import json
import subprocess
import tempfile
import time
from pathlib import Path


def read_search(settings, source):
    from .collector import CollectionError, CredentialError

    skill = Path.home() / ".codex/skills/xiaohongshu-skill"
    python = skill / ".venv/bin/python"
    script = skill / "scripts/cli.py"
    if not python.is_file() or not script.is_file():
        raise CollectionError("小红书采集需要已安装的浏览器连接工具及运行环境")
    deadline = time.monotonic() + settings["timeout_seconds"]

    def execute(arguments, timeout):
        # CLI output may include temporary access parameters. Keep it out of logs.
        with tempfile.TemporaryFile() as output:
            try:
                result = subprocess.run([str(python), str(script), *arguments], cwd=skill,
                                        stdout=output, stderr=subprocess.DEVNULL,
                                        timeout=max(1, timeout), check=False)
            except (OSError, subprocess.TimeoutExpired):
                raise CollectionError("小红书浏览器操作未完成，须检查连接后恢复") from None
            output.seek(0)
            payload = output.read(settings["max_feed_bytes"] + 1)
        if len(payload) > settings["max_feed_bytes"]:
            raise CollectionError("小红书浏览器结果超出上限")
        try:
            data = json.loads(payload)
        except (ValueError, RecursionError):
            raise CollectionError("小红书浏览器未返回有效结果") from None
        return result.returncode, data

    try:
        _, login = execute(["check-login"], deadline - time.monotonic())
        if not isinstance(login, dict) or login.get("logged_in") is not True:
            raise CredentialError("小红书登录或浏览器连接需要人工恢复")
        code, data = execute(["search-feeds", "--keyword", source["search_keyword"],
                              "--sort-by", source["search_sort"]], deadline - time.monotonic())
        if code or not isinstance(data, dict) or not isinstance(data.get("feeds"), list):
            raise CollectionError("小红书搜索未完成，须检查页面或连接")
        items = []
        seen = set()
        for feed in data["feeds"]:
            if not isinstance(feed, dict) or feed.get("modelType") != "note":
                continue
            identifier = feed.get("id")
            title = feed.get("displayTitle")
            author = feed.get("user", {}).get("nickname") if isinstance(feed.get("user"), dict) else None
            if not all(isinstance(value, str) and value.strip() for value in (identifier, title, author)):
                continue
            if identifier in seen:
                continue
            seen.add(identifier)
            items.append({"id": identifier, "title": title, "source": author})
            if len(items) == source["search_limit"]:
                break
        result = {"schema_version": 1, "page_url": source["url"], "items": items}
        return json.dumps(result, ensure_ascii=False).encode(), None, None
    finally:
        # Close only tabs owned by the skill, including after failed reads.
        code, _ = execute(["cleanup"], 15)
        if code:
            raise CollectionError("小红书采集结束后浏览器清理未完成，须人工检查")
