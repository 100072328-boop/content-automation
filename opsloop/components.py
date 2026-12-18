"""Pinned, local-only parsing components with a bridge for legacy Python callers."""
import importlib.metadata
import importlib.util
import hashlib
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax import SAXParseException


VERSIONS = {"feedparser": "6.0.14", "trafilatura": "2.4.0"}
MAX_INPUT_BYTES = 2_000_000
MAX_FEED_INPUT_BYTES = 4_000_000
MAX_OUTPUT_BYTES = 12_000_000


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
    from trafilatura import bare_extraction

    document = bare_extraction(payload, include_comments=False, include_images=False,
                                with_metadata=True,
                                date_extraction_params={"original_date": True,
                                                        "extensive_search": False})
    extracted = document.as_dict() if document else {}
    return {key: extracted.get(key) for key in ("title", "author", "date", "description", "text")} if extracted else {}


def execute(action, payload=b""):
    if action not in ("feed", "html", "status") or not isinstance(payload, bytes):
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
        if command not in ("feed", "html", "status"):
            raise ComponentError("未知解析动作")
        limit = MAX_FEED_INPUT_BYTES if command == "feed" else MAX_INPUT_BYTES
        body = sys.stdin.buffer.read(limit + 1)
        if len(body) > limit:
            raise ComponentError("解析内容超出字节上限")
        print(json.dumps(_local(command, body), ensure_ascii=False))
    except (ComponentError, ValueError, LookupError, TypeError, ImportError, OSError, RecursionError,
            importlib.metadata.PackageNotFoundError):
        raise SystemExit(2)
