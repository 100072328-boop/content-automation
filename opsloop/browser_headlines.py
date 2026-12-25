"""Bounded reads of verified public pages through ego-browser."""
import json
import subprocess
import tempfile
from pathlib import Path


def read_headlines(settings):
    return read_browser(settings, "browser_headlines.js")


def read_profile(settings, source):
    options = {key: source[key] for key in ("url", "browser_limit")}
    prefix = "const collectorOptions = " + json.dumps(options, ensure_ascii=True) + ";\n"
    script = "browser_bilibili.js" if source["platform_id"] == "bilibili" else "browser_profiles.js"
    return read_browser(settings, script, prefix)


def read_article(settings, source):
    options = {key: source[key] for key in ("url", "platform_id")}
    prefix = "const collectorOptions = " + json.dumps(options, ensure_ascii=True) + ";\n"
    return read_browser(settings, "browser_articles.js", prefix)


def read_browser(settings, script_name, prefix="", *, credential_required=False):
    from .collector import CollectionError, CredentialError

    executable = Path.home() / ".local/bin/ego-browser"
    if not executable.is_file():
        raise CollectionError("公开页面读取需要已安装的 ego-browser")
    script = prefix + Path(__file__).with_name(script_name).read_text(encoding="utf-8")
    with tempfile.TemporaryFile() as output:
        try:
            process = subprocess.run(
                [str(executable), "nodejs"], input=script.encode("utf-8"),
                stdout=output, stderr=subprocess.STDOUT, timeout=settings["timeout_seconds"],
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise CollectionError("浏览器读取超时，须检查专用采集空间后恢复") from None
        except OSError:
            raise CollectionError("浏览器读取程序无法启动") from None
        output.seek(0)
        content = output.read(settings["max_feed_bytes"] + 1)
    if process.returncode or len(content) > settings["max_feed_bytes"]:
        raise CollectionError("浏览器读取失败或输出超出上限")
    marker = b"CONTENT_COLLECTOR_RESULT="
    rows = [line[len(marker):] for line in content.splitlines() if line.startswith(marker)]
    if len(rows) != 1:
        raise CollectionError("浏览器读取缺少唯一结果")
    try:
        result = json.loads(rows[0])
    except (ValueError, RecursionError):
        raise CollectionError("浏览器结果无法解析") from None
    if not isinstance(result, dict):
        raise CollectionError("公开页面读取结果无效")
    diagnostics = {
        "browser_control_required": "公开页面需要登录、人工验证或浏览器控制权",
        "browser_read_failed": "公开页面导航或读取失败",
        "browser_cleanup_required": "公开页面采集空间需要清理",
        "unexpected_page": "公开页面地址与配置不符",
        "missing_author": "公开页面缺少可见作者信息",
        "missing_article": "公开页面缺少题名、作者或可见正文",
        "article_too_large": "公开页面正文超出上限",
    }
    if result.get("error"):
        # Only fixed diagnostic messages enter the task ledger.
        detail = diagnostics.get(str(result["error"]), "公开页面读取暂停，须检查来源状态")
        phases = {"navigation": "页面导航", "content_wait": "等待正文", "dismiss": "关闭可选提示", "extract": "读取可见字段"}
        if result.get("error") == "browser_read_failed" and isinstance(result.get("phase"), str):
            detail += "（" + phases.get(result["phase"], "未知阶段") + "）"
        if credential_required and result.get("error") == "browser_control_required":
            raise CredentialError(detail)
        if result.get("error") == "browser_read_failed" and result.get("phase") == "navigation":
            from .collector import TemporarySourceError
            raise TemporarySourceError(detail)
        raise CollectionError(detail)
    return rows[0], None, None
