"""Versioned, append-only manual handoff packages for WeChat weekly issues.

The original C01 handoff package stays untouched as read-only history. A new
C03-produced visual version is copied into its own immutable directory, bound
to a passed C05 review, and only becomes the active manual handoff after the
user explicitly approves that reviewed version. Nothing here publishes,
uploads, or connects to the WeChat backend.
"""
import argparse
from base64 import b64encode
import fcntl
from datetime import datetime, timezone
from hashlib import sha256
from html import escape
import json
from mimetypes import guess_type
import os
from pathlib import Path
import posixpath
import re
import shutil
import tempfile
from urllib.parse import quote, unquote, urlsplit

from . import wechat_weekly as weekly
from .project_control import file_lock, write_json

ROOT = weekly.ROOT
DATA = weekly.DATA
ISSUE_RE = re.compile(r"ai-b2b-pilot-wechat-\d{4}-\d{2}-\d{2}")
VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}")
FEEDBACK_TEMPLATE = "人工反馈模板.json"
MANIFEST = "版本交接清单.json"
LANDING = "发布交接单.html"
REVIEW_COPY = "C05复核.json"
SOURCE_ROOT = "交付原件"
RASTER_MIME = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"}


def _now(now=None):
    return now or datetime.now(timezone.utc)


def _safe_rel(value):
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        raise ValueError("版本交接相对路径无效")
    path = Path(value)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise ValueError("版本交接相对路径越界")
    return path


def _sha_file(path):
    return sha256(path.read_bytes()).hexdigest()


def article_html_paths(manifest):
    paths = {article["body_path"] for article in manifest["articles"]}
    if manifest.get("full_issue_html_path"):
        paths.add(manifest["full_issue_html_path"])
    return paths


class _OfflineImages(weekly.HTMLParser):
    def __init__(self, html, resolve_image):
        super().__init__()
        self.html = html
        self.resolve_image = resolve_image
        self.line_starts = [0] + [match.end() for match in re.finditer("\n", html)]
        self.parts = []
        self.cursor = 0

    def handle_starttag(self, tag, attrs):
        if tag != "img":
            return
        line, column = self.getpos()
        start = self.line_starts[line - 1] + column
        self.parts.append(self.html[self.cursor:start])
        self.parts.append("<img" + "".join(
            f" {name}" if value is None else
            f' {name}="{escape(self.resolve_image(value) if name == "src" else value, quote=True)}"'
            for name, value in attrs
        ) + ">")
        self.cursor = start + len(self.get_starttag_text())

    handle_startendtag = handle_starttag

    def render(self):
        self.feed(self.html)
        self.close()
        return ("".join(self.parts) + self.html[self.cursor:]).encode("utf-8")


def offline_article_html(folder, manifest, relative):
    """Embed images from the same validated version for a standalone download."""
    if relative not in article_html_paths(manifest):
        raise ValueError("正文 HTML 未登记")

    def resolve_image(value):
        value = value.strip()
        if value.startswith(tuple(f"data:{mime};base64," for mime in RASTER_MIME)):
            return value
        url = urlsplit(value)
        path = unquote(url.path)
        if url.scheme or url.netloc or not path or path.startswith("/") or "\\" in path:
            raise ValueError("交接配图必须引用本版素材")
        image = posixpath.normpath(posixpath.join(posixpath.dirname(relative), path))
        expected = manifest["files"].get(image)
        mime = guess_type(image)[0]
        if expected is None or mime not in RASTER_MIME:
            raise ValueError(f"交接配图未登记：{image}")
        asset = folder / _safe_rel(image)
        payload = asset.read_bytes()
        if sha256(payload).hexdigest() != expected:
            raise ValueError(f"交接配图校验失败：{image}")
        return f"data:{mime};base64,{b64encode(payload).decode('ascii')}"

    html = (folder / _safe_rel(relative)).read_text(encoding="utf-8")
    return _OfflineImages(html, resolve_image).render()


class _VisibleHTML(weekly.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip = 0
        self.heading = None
        self.headings = []
        self.bad_hrefs = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in ("style", "script", "template", "noscript"):
            self.skip += 1
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.heading = []
        for name, value in attrs:
            if name.lower() in ("href", "action", "formaction", "src") and value:
                lowered = value.strip().lower()
                if lowered.startswith(("http://", "https://", "//", "javascript:", "data:text")):
                    self.bad_hrefs.append(value)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("style", "script", "template", "noscript") and self.skip:
            self.skip -= 1
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6") and self.heading is not None:
            self.headings.append("".join(self.heading).strip())
            self.heading = None

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)
            if self.heading is not None:
                self.heading.append(data)


def validate_reader_html(content):
    """Reject unsafe or forbidden reader-visible output in delivered HTML."""
    if not isinstance(content, str) or not content.strip():
        raise ValueError("交付正文 HTML 为空")
    parser = _VisibleHTML()
    parser.feed(content)
    parser.close()
    visible = "".join(parser.parts)
    if parser.bad_hrefs:
        raise ValueError("读者可见 HTML 仍包含外部/来源链接")
    if re.search(r"https?://", visible, re.I):
        raise ValueError("读者可见文字仍出现来源 URL")
    if weekly.xhs_payload.AI_NOTICE.search(visible):
        raise ValueError("读者可见内容不得出现 AI 参与说明")
    if any(weekly.source_heading(text) for text in parser.headings):
        raise ValueError("读者可见 HTML 不得出现来源/参考来源分节")
    return visible


def _validate_review_document(review, issue_id, assets, require_concrete):
    if not isinstance(review, dict):
        raise ValueError("C05 复核必须是 JSON 对象")
    if review.get("issue_id") != issue_id:
        raise ValueError("C05 复核未绑定本刊期")
    if review.get("verdict") != "pass":
        raise ValueError("C05 复核结论不是 pass，不能登记版本")
    if review.get("blocking_issues") not in ([], None):
        raise ValueError("C05 复核仍保留阻断项")
    reviewer = review.get("reviewer")
    if not isinstance(reviewer, str) or "C05" not in reviewer or "跨行业内容质检 Bot" not in reviewer:
        raise ValueError("C05 复核身份无效")
    files = review.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError("C05 复核缺少逐文件绑定记录")
    bound = {}
    for item in files:
        if not isinstance(item, dict):
            continue
        value = item.get("sha256")
        if isinstance(value, str):
            if item.get("hash_matches_anchor") is False:
                raise ValueError("C05 记录中存在哈希与送检锚点不一致的文件")
            bound[value] = item
    for asset in assets:
        if asset["sha256"] not in bound:
            raise ValueError(f"C05 复核未绑定本版素材：{asset['kind']}")
    gate = review.get("concrete_structure_gate")
    if require_concrete:
        if (not isinstance(gate, dict) or gate.get("schema_version") != "1.1"
                or gate.get("result") != "pass"):
            raise ValueError("本版含具象主体：C05 必须以 1.1 完整结构回执给出 pass")
        pages = gate.get("structure_review")
        if not isinstance(pages, list) or not pages:
            raise ValueError("C05 1.1 结构回执缺少逐页逐物记录")
        for page in pages:
            if not isinstance(page, dict) or page.get("sha256") not in bound:
                raise ValueError("C05 1.1 结构回执未绑定实际文件 SHA-256")
    elif isinstance(gate, dict) and gate:
        if gate.get("schema_version") not in (None, "1.1"):
            raise ValueError("C05 结构门禁记录版本无效")


def _version_root(root, issue_id):
    if not ISSUE_RE.fullmatch(issue_id or ""):
        raise ValueError("刊期无效")
    return root / DATA / "handoff-versions" / issue_id


def version_folder(root, issue_id, version_id):
    if not VERSION_RE.fullmatch(version_id or ""):
        raise ValueError("版本标识无效")
    return _version_root(root, issue_id) / version_id


def index_path(root, issue_id):
    return _version_root(root, issue_id) / "index.json"


def read_index(root, issue_id):
    path = index_path(root, issue_id)
    if not path.exists():
        return None
    if path.is_symlink() or not path.is_file():
        raise ValueError("版本索引无效")
    index = weekly.read(path)
    if (not isinstance(index, dict) or index.get("schema_version") != 1
            or index.get("issue_id") != issue_id or not isinstance(index.get("versions"), list)):
        raise ValueError("版本索引格式无效")
    return index


def landing_html(issue_id, version_id, manifest, *, historical=False):
    rows = []
    for item in manifest["articles"]:
        def link(path, label):
            return '<a href="' + quote(path) + '?download=1">' + escape(label) + "</a>"
        links = [
            link(item["cover_path"], "封面 PNG"),
            link(item["body_path"], "逐篇正文 HTML（含图片）"),
        ]
        if item.get("central_square_path"):
            links.append(link(item["central_square_path"], "中央方裁 PNG"))
        if manifest.get("full_issue_html_path"):
            links.append(link(manifest["full_issue_html_path"], "整期发布 HTML（含图片）"))
        rows.append(
            "<section style=\"margin:24px 0;padding-top:16px;border-top:1px solid #d8e0e5\">"
            f"<h2>0{item['order']} · {escape(item['position'])} · {escape(item['title'])}</h2>"
            f"<p>作者：{escape(item['author'])} · 正文 {item['word_count']} 字 · 角色：{escape(item['role'])}</p>"
            f"<p>摘要：{escape(item['summary'])}</p>"
            f"<p>封面：{links[0]} · 正文：{links[1]}</p>"
            f"<p>{' · '.join(links[2:])}</p>"
            f"<p style=\"font-size:13px;color:#53626a\">封面 SHA-256：{item['cover_sha256']}<br>"
            f"正文原件 SHA-256：{item['body_sha256']}</p>"
            + ("<p style=\"font-size:13px;color:#53626a\">逐篇与整期 HTML 的下载版均嵌入经 C05 独立复核的本版配图。"
               "请按该版本人工发布，并使用本版对应的封面文件。</p>"
               if not historical else "") +
            "</section>"
        )
    notice = (
        "重置前的历史交接单，仅供查阅。"
        if historical else
        "版本化人工交接资料｜系统尚未发布、未连接公众号后台。仅由人工在公众号后台提交；"
        "启用状态与用户认可记录以本项目版本索引为准。"
    )
    instructions = "" if historical else (
        "<h2>人工发布步骤</h2><ol>"
        "<li>核对本页版本号与总控给出的已获批版本一致；不使用旧 C01 抽象封面或其他版本文件。</li>"
        "<li>按 01、02、03 顺序在公众号后台新建图文，逐篇上传对应封面并填写标题、作者、摘要。</li>"
        "<li>使用本版本“整期发布 HTML”或逐篇正文 HTML 人工放入公众号编辑器，核对手机预览；"
        "来源链接只留内部证据，读者可见内容不得出现来源 URL 或 AI 参与说明。</li>"
        "<li>确认实际人工发布后，填写人工反馈模板并执行反馈命令登记；系统不会自动发布或上传。</li>"
        "</ol>"
    )
    review_link = f'<a href="{quote(REVIEW_COPY)}?download=1">C05 独立复核报告</a>'
    if not historical:
        review_link = f'人工反馈模板：<a href="{quote(FEEDBACK_TEMPLATE)}">人工反馈模板.json</a> · ' + review_link
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width">'
        f"<title>公众号周刊版本化人工交接单 · {escape(issue_id)} · {escape(version_id)}</title></head>"
        '<body style="margin:0;background:#f5f7fb;color:#172940;font-family:-apple-system,BlinkMacSystemFont,\'PingFang SC\',sans-serif">'
        '<main style="max-width:820px;margin:auto;padding:28px 22px;background:#ffffff">'
        '<p style="padding:12px 16px;background:#e8f0ff;border-left:4px solid #2563eb;font-weight:700">'
        f"{notice}</p>"
        f"<h1>公众号周刊版本化人工交接单</h1><p>刊期 {escape(issue_id)} · 版本 {escape(version_id)} · "
        f"封面策略 {escape(manifest['cover_policy_version'])} · 规则 {escape(manifest['rules_version'])}</p>"
        "<p style=\"font-size:13px;color:#53626a\">本版本交接包哈希：" + escape(manifest["handoff_hash"]) + "</p>"
        + instructions + f"<p>{review_link}</p>"
        "<p><a href='" + quote(MANIFEST) + "?download=1'>下载版本交接清单（含全部文件 SHA-256）</a></p>"
        + "".join(rows) +
        "<p style=\"font-size:12px;color:#64748b;margin-top:28px\">来源 URL、内部哈希与许可证据在交付原件/内部清单，"
        "不加入公众号读者正文。</p></main></body></html>"
    )


def _manifest_hash(manifest):
    core = {key: value for key, value in manifest.items() if key != "handoff_hash"}
    files = dict(manifest["files"])
    files.pop(FEEDBACK_TEMPLATE, None)
    core["files"] = files
    return weekly.digest(core)


def validate_handoff_version(folder, *, issue_id=None, version_id=None, expected_hash=None):
    """Read-only validation of one immutable versioned handoff package."""
    folder = Path(folder)
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError("版本交接目录缺失")
    manifest_path = folder / MANIFEST
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise ValueError("版本交接清单缺失")
    manifest = weekly.read(manifest_path)
    if (not isinstance(manifest, dict) or manifest.get("schema_version") != 2
            or manifest.get("kind") != "versioned_handoff"
            or manifest.get("publish_mode") != "manual_handoff"
            or manifest.get("rules_version") != weekly.RULES_VERSION
            or manifest.get("editorial_policy_version") != weekly.EDITORIAL_POLICY_VERSION
            or manifest.get("cover_policy_version") != weekly.COVER_POLICY_VERSION):
        raise ValueError("版本交接清单版本或策略字段无效")
    if issue_id is not None and manifest.get("issue_id") != issue_id:
        raise ValueError("版本交接刊期不一致")
    if version_id is not None and manifest.get("version_id") != version_id:
        raise ValueError("版本交接版本标识不一致")
    handoff_hash = manifest.get("handoff_hash")
    if not isinstance(handoff_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", handoff_hash):
        raise ValueError("版本交接包哈希缺失")
    if expected_hash is not None and handoff_hash != expected_hash:
        raise ValueError("版本交接包哈希不一致")
    if _manifest_hash(manifest) != handoff_hash:
        raise ValueError("版本交接包核心哈希不一致")
    files = manifest.get("files")
    if not isinstance(files, dict) or not files or FEEDBACK_TEMPLATE not in files:
        raise ValueError("版本交接文件清单无效")
    safe_files = {_safe_rel(key).as_posix(): value for key, value in files.items()}
    expected_files = set(safe_files) | {MANIFEST}
    allowed_dirs = {parent.as_posix() for relative in expected_files
                    for parent in Path(relative).parents if parent != Path(".")}
    actual = set()
    for entry in folder.rglob("*"):
        rel = entry.relative_to(folder).as_posix()
        if entry.is_symlink():
            raise ValueError("版本交接包不允许符号链接")
        if entry.is_dir():
            if rel not in allowed_dirs:
                raise ValueError("版本交接包含未登记目录")
        elif entry.is_file():
            actual.add(rel)
        else:
            raise ValueError("版本交接包含不支持的文件类型")
    if actual != expected_files:
        raise ValueError("版本交接包含缺失或未登记文件")
    for relative, expected in safe_files.items():
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise ValueError("版本交接文件哈希格式无效")
        path = folder / relative
        if sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"版本交接文件完整性校验失败：{relative}")
    template = weekly.read(folder / FEEDBACK_TEMPLATE)
    if (not isinstance(template, dict) or template.get("issue_id") != manifest.get("issue_id")
            or template.get("issue_hash") != manifest.get("issue_hash")
            or template.get("handoff_hash") != handoff_hash
            or template.get("rules_version") != weekly.RULES_VERSION):
        raise ValueError("版本交接反馈模板不一致")
    review_path = folder / REVIEW_COPY
    review = weekly.read(review_path)
    review_meta = manifest.get("c05_review")
    if (not isinstance(review_meta, dict) or review_meta.get("sha256") != _sha_file(review_path)
            or review_meta.get("verdict") != "pass"):
        raise ValueError("版本交接的 C05 复核记录缺失或不一致")
    assets = manifest.get("reviewed_assets")
    if not isinstance(assets, list) or not assets:
        raise ValueError("版本交接缺少 C05 逐文件绑定")
    _validate_review_document(review, manifest["issue_id"], assets,
                              bool(manifest.get("require_concrete_structure")))
    for asset in assets:
        if asset.get("sha256") not in {files.get(key) for key in files}:
            raise ValueError("C05 绑定素材不在本版交付文件内")
    articles = manifest.get("articles")
    if not isinstance(articles, list) or not 2 <= len(articles) <= 3:
        raise ValueError("版本交接文章数量无效")
    if [item.get("role") for item in articles] != ["main"] + ["secondary"] * (len(articles) - 1):
        raise ValueError("版本交接主副文顺序无效")
    for index, item in enumerate(articles, 1):
        position, _ = weekly.position_info(index, len(articles))
        if item.get("order") != index or item.get("position") != position:
            raise ValueError("版本交接发布顺序无效")
        for key in ("title", "author", "summary", "role", "word_count", "score", "cover_line"):
            if key not in item:
                raise ValueError("版本交接文章元数据缺失")
        for key in ("cover_path", "body_path"):
            rel = _safe_rel(item.get(key)).as_posix()
            if rel not in safe_files:
                raise ValueError("版本交接文章文件未登记")
        cover = folder / item["cover_path"]
        weekly.validate_weekly_cover(cover)
        if _sha_file(cover) != item.get("cover_sha256"):
            raise ValueError("版本交接封面哈希不一致")
        if item.get("central_square_path"):
            weekly.validate_weekly_central_square(cover, folder / item["central_square_path"])
            if _sha_file(folder / item["central_square_path"]) != item.get("central_square_sha256"):
                raise ValueError("版本交接中央方裁哈希不一致")
        body = (folder / item["body_path"]).read_text(encoding="utf-8")
        validate_reader_html(body)
        if sha256(body.encode("utf-8")).hexdigest() != item.get("body_sha256"):
            raise ValueError("版本交接正文哈希不一致")
    if manifest.get("full_issue_html_path"):
        full_rel = _safe_rel(manifest["full_issue_html_path"]).as_posix()
        if full_rel not in safe_files:
            raise ValueError("整期发布 HTML 未登记")
        full = (folder / full_rel).read_text(encoding="utf-8")
        validate_reader_html(full)
        if sha256(full.encode("utf-8")).hexdigest() != manifest.get("full_issue_html_sha256"):
            raise ValueError("整期发布 HTML 哈希不一致")
    return manifest


def _write_staging_version(staging, root, issue_id, version_id, source, spec, review_path, review_raw,
                           review, assets, old_state, *, require_concrete, now, work_ref):
    staging.mkdir(parents=True, exist_ok=False)
    original_root = staging / SOURCE_ROOT
    original_root.mkdir()
    entries = {}
    for dirpath, dirnames, filenames in os.walk(source):
        rel_dir = Path(dirpath).relative_to(source)
        for name in list(dirnames):
            if (Path(dirpath) / name).is_symlink():
                raise ValueError("C03 交付目录不得包含符号链接")
        for name in filenames:
            source_file = Path(dirpath) / name
            if source_file.is_symlink() or not source_file.is_file():
                raise ValueError("C03 交付目录只能包含普通文件")
            rel = (rel_dir / name).as_posix()
            if rel.startswith(".") or any(part.startswith(".") for part in Path(rel).parts):
                continue
            entries[rel] = source_file
    if not entries:
        raise ValueError("C03 交付目录为空")
    for rel, source_file in entries.items():
        destination = original_root / _safe_rel(rel)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_file, destination)
    (staging / REVIEW_COPY).write_bytes(review_raw)

    article_specs = spec.get("articles")
    if not isinstance(article_specs, list) or len(article_specs) not in (2, 3):
        raise ValueError("版本登记规格必须列出 2–3 篇文章")
    old_articles = old_state.get("articles")
    if not isinstance(old_articles, list) or len(old_articles) != len(article_specs):
        raise ValueError("版本篇数与正式刊期不一致，须先核对版本绑定")
    built_articles = []
    for index, (item, old_manifest) in enumerate(zip(article_specs, old_articles), 1):
        if not isinstance(item, dict):
            raise ValueError("版本登记文章规格无效")
        old_article = old_manifest.get("article") if isinstance(old_manifest, dict) else None
        if not isinstance(old_article, dict):
            raise ValueError("正式刊期文章元数据缺失")
        for key in ("body_source", "cover_source"):
            rel = _safe_rel(item.get(key)).as_posix()
            if rel not in entries:
                raise ValueError(f"版本登记引用的文件不在 C03 交付目录：{item.get(key)}")
        cover_rel = _safe_rel(item["cover_source"]).as_posix()
        body_rel = _safe_rel(item["body_source"]).as_posix()
        cover = staging / SOURCE_ROOT / cover_rel
        body = staging / SOURCE_ROOT / body_rel
        weekly.validate_weekly_cover(cover)
        body_text = body.read_text(encoding="utf-8")
        validate_reader_html(body_text)
        for key in ("title", "author", "summary", "role", "word_count", "cover_line"):
            if key in item and item[key] != old_article.get(key):
                raise ValueError(f"版本登记第 {index} 篇 {key} 与正式刊期不一致，须核对独立版本哈希")
        row = {
            "order": index, "position": weekly.position_info(index, len(article_specs))[0],
            "role": old_article.get("role"), "title": old_article.get("title"),
            "author": old_article.get("author"), "summary": old_article.get("summary"),
            "word_count": old_article.get("word_count"), "score": old_article.get("score"),
            "cover_line": old_article.get("cover_line"),
            "cover_path": f"{SOURCE_ROOT}/{cover_rel}", "cover_sha256": _sha_file(cover),
            "body_path": f"{SOURCE_ROOT}/{body_rel}", "body_sha256": sha256(body_text.encode("utf-8")).hexdigest(),
        }
        if item.get("crop_source"):
            crop_rel = _safe_rel(item["crop_source"]).as_posix()
            if crop_rel not in entries:
                raise ValueError("版本登记引用的中央方裁不在 C03 交付目录")
            crop = staging / SOURCE_ROOT / crop_rel
            weekly.validate_weekly_central_square(cover, crop)
            row["central_square_path"] = f"{SOURCE_ROOT}/{crop_rel}"
            row["central_square_sha256"] = _sha_file(crop)
        built_articles.append(row)
    for asset in assets:
        asset["package_path"] = f"{SOURCE_ROOT}/{asset['source']}"
    bound_shas = {asset["sha256"] for asset in assets}
    for row in built_articles:
        if row["cover_sha256"] not in bound_shas:
            raise ValueError("C05 复核必须绑定本篇封面 SHA-256")
        if row.get("central_square_sha256") and row["central_square_sha256"] not in bound_shas:
            raise ValueError("C05 复核必须绑定本篇中央方裁 SHA-256")
    files = {
        path.relative_to(staging).as_posix(): sha256(path.read_bytes()).hexdigest()
        for path in sorted(staging.rglob("*")) if path.is_file() and not path.is_symlink()
    }
    full_rel = spec.get("full_issue_source")
    full_row = {}
    if full_rel:
        full_rel = _safe_rel(full_rel).as_posix()
        if full_rel not in entries:
            raise ValueError("整期发布 HTML 不在 C03 交付目录")
        full_path = staging / SOURCE_ROOT / full_rel
        full_text = full_path.read_text(encoding="utf-8")
        validate_reader_html(full_text)
        full_row = {"full_issue_html_path": f"{SOURCE_ROOT}/{full_rel}",
                    "full_issue_html_sha256": sha256(full_text.encode("utf-8")).hexdigest()}
    core = {
        "schema_version": 2, "kind": "versioned_handoff", "publish_mode": "manual_handoff",
        "issue_id": issue_id, "version_id": version_id, "rules_version": weekly.RULES_VERSION,
        "editorial_policy_version": weekly.EDITORIAL_POLICY_VERSION,
        "cover_policy_version": weekly.COVER_POLICY_VERSION,
        "issue_hash": old_state.get("package_hash"),
        "previous_handoff_hash": old_state.get("handoff_hash"),
        "snapshot_hash": old_state.get("snapshot_hash"),
        "created_at": now.isoformat(),
        "articles": built_articles,
        "reviewed_assets": assets,
        "require_concrete_structure": bool(require_concrete),
        "c05_review": {"path": REVIEW_COPY, "sha256": sha256(review_raw).hexdigest(),
                       "verdict": "pass", "reviewed_at": review.get("reviewed_at"),
                       "reviewer": review.get("reviewer")},
        "work_ref": work_ref,
        "files": {**files, LANDING: None},  # landing hash filled after generation
        **full_row,
    }
    # Landing links only registered source files; keep the original C03
    # landing candidates as part of the immutable delivery, and generate our
    # version-indexed manual handoff sheet.
    landing = landing_html(issue_id, version_id, {**core, "handoff_hash": "（写入后见版本交接清单）"})
    (staging / LANDING).write_text(landing, encoding="utf-8")
    files[LANDING] = sha256((staging / LANDING).read_bytes()).hexdigest()
    core["files"] = files
    handoff_hash = weekly.digest(core)
    template = weekly._handoff_feedback_template(issue_id, old_state.get("package_hash"), handoff_hash,
                                                 len(built_articles))
    write_json(staging / FEEDBACK_TEMPLATE, template)
    files[FEEDBACK_TEMPLATE] = _sha_file(staging / FEEDBACK_TEMPLATE)
    manifest = {**core, "files": files, "handoff_hash": handoff_hash}
    write_json(staging / MANIFEST, manifest)
    validate_handoff_version(staging, issue_id=issue_id, version_id=version_id)
    return manifest


def register_handoff_version(root, issue_id, version_id, source_dir, spec, review_path,
                             *, work_ref=None, require_concrete_structure=False, now=None):
    """Append an immutable candidate version after binding C03 files to C05 pass."""
    root = Path(root)
    now = _now(now)
    if not VERSION_RE.fullmatch(version_id or ""):
        raise ValueError("版本标识无效")
    issue_dir = root / DATA / "issues" / issue_id
    state_path = issue_dir / "状态.json"
    if not state_path.is_file() or state_path.is_symlink():
        raise ValueError("刊期状态不存在")
    gate = weekly.project_gate(root)
    with gate.work() as running:
        if not running:
            raise ValueError("项目暂停或重置，不能登记新版本交接")
        state = weekly.read(state_path)
        if state.get("status") != "MANUAL_HANDOFF_READY":
            raise ValueError("只有旧 MANUAL_HANDOFF_READY 刊期可按版本登记新交接")
        source = Path(source_dir)
        if not source.is_absolute():
            source = root / source
        source = source.resolve()
        if not source.is_dir() or source.is_symlink():
            raise ValueError("C03 交付目录不存在")
        review_file = Path(review_path)
        if not review_file.is_absolute():
            review_file = root / review_file
        if not review_file.is_file() or review_file.is_symlink():
            raise ValueError("C05 复核报告文件不存在")
        if not isinstance(spec, dict):
            raise ValueError("版本登记规格必须是 JSON 对象")
        review_raw = review_file.read_bytes()
        review = weekly.read(review_file)
        # Resolve and hash every asset bound in C05 before writing anything.
        assets = []
        for item in spec.get("reviewed_assets", []):
            if not isinstance(item, dict):
                raise ValueError("C05 绑定素材规格无效")
            rel = _safe_rel(item.get("source")).as_posix()
            path = source / rel
            if not path.is_file() or path.is_symlink() or source not in path.resolve().parents:
                raise ValueError("C05 绑定素材不在 C03 交付目录")
            assets.append({"kind": item.get("kind"), "order": item.get("order"), "source": rel,
                           "sha256": _sha_file(path)})
        if not assets:
            raise ValueError("版本登记必须提供 reviewed_assets 供 C05 哈希绑定")
        _validate_review_document(review, issue_id, assets, require_concrete_structure)
        for key in ("body_source", "cover_source", "crop_source"):
            for item in spec.get("articles", []):
                rel = _safe_rel(item.get(key)).as_posix()
                if rel not in {asset["source"] for asset in assets} and not (
                        key != "body_source" and rel in {asset["source"] for asset in assets}):
                    # Assets not explicitly reviewed are still copied as
                    # evidence, but every final cover/body HTML is checked by
                    # validate_handoff_version below.
                    pass
        parent = _version_root(root, issue_id)
        parent.mkdir(parents=True, exist_ok=True)
        target = version_folder(root, issue_id, version_id)
        if target.exists():
            raise ValueError("该版本交接目录已存在，禁止覆盖；请另立版本")
        index = read_index(root, issue_id) or {
            "schema_version": 1, "issue_id": issue_id, "active_version": None,
            "versions": [],
        }
        if any(item.get("version_id") == version_id for item in index["versions"]):
            raise ValueError("该版本标识已登记，禁止覆盖")
        staging = Path(tempfile.mkdtemp(prefix=f".{version_id}.staging-", dir=parent))
        staging.rmdir()
        try:
            manifest = _write_staging_version(
                staging, root, issue_id, version_id, source, spec, review_file, review_raw,
                review, assets, state, require_concrete=require_concrete_structure,
                now=now, work_ref=work_ref)
            staging.rename(target)
        except Exception:
            if staging.exists():
                shutil.rmtree(staging)
            raise
        entry = {
            "version_id": version_id, "status": "candidate",
            "handoff_path": target.relative_to(root).as_posix(),
            "handoff_hash": manifest["handoff_hash"],
            "issue_hash": manifest["issue_hash"],
            "previous_handoff_hash": manifest["previous_handoff_hash"],
            "c05_review_sha256": manifest["c05_review"]["sha256"],
            "work_ref": work_ref, "created_at": now.isoformat(),
            "activated_at": None, "user_approval_ref": None,
            "article_count": len(manifest["articles"]),
        }
        index["versions"].append(entry)
        write_json(index_path(root, issue_id), index)
        return {"index": index, "version": entry, "manifest": manifest}


def activate_handoff_version(root, issue_id, version_id, user_approval_ref, now=None):
    """Make a reviewed candidate the active manual handoff after explicit approval."""
    root = Path(root)
    now = _now(now)
    if not isinstance(user_approval_ref, str) or not user_approval_ref.strip() or len(user_approval_ref) > 500:
        raise ValueError("激活新版本必须记录用户明确认可的引用")
    gate = weekly.project_gate(root)
    with gate.work() as running:
        if not running:
            raise ValueError("项目暂停或重置，不能激活新版本交接")
        with file_lock(_version_root(root, issue_id) / "index.lock", fcntl.LOCK_EX | fcntl.LOCK_NB) as locked:
            if not locked:
                raise ValueError("版本索引正在处理，请稍后")
            index = read_index(root, issue_id)
            if index is None:
                raise ValueError("版本索引不存在")
            state_path = root / DATA / "issues" / issue_id / "状态.json"
            state = weekly.read(state_path)
            if state.get("status") != "MANUAL_HANDOFF_READY":
                raise ValueError("刊期状态不接受版本激活")
            matches = [item for item in index["versions"] if item.get("version_id") == version_id]
            if len(matches) != 1:
                raise ValueError("未找到待激活的版本")
            entry = matches[0]
            if entry.get("status") == "active":
                if entry.get("user_approval_ref") == user_approval_ref.strip():
                    return index
                raise ValueError("该版本已激活，不能用不同认可记录覆盖")
            if entry.get("status") not in ("candidate",):
                raise ValueError("该版本当前状态不可激活")
            folder = root / entry["handoff_path"]
            manifest = validate_handoff_version(folder, issue_id=issue_id, version_id=version_id,
                                                expected_hash=entry["handoff_hash"])
            if manifest.get("issue_hash") != state.get("package_hash"):
                raise ValueError("版本交接绑定的正式刊期哈希不一致")
            for version in index["versions"]:
                if version.get("status") == "active":
                    version.update(status="superseded", superseded_at=now.isoformat())
            entry.update(status="active", activated_at=now.isoformat(),
                         user_approval_ref=user_approval_ref.strip())
            index["active_version"] = version_id
            write_json(index_path(root, issue_id), index)
            return index


def resolve_active_version(root, issue_id):
    """Return (folder, manifest, entry) for the active reviewed version, if any."""
    index = read_index(root, issue_id)
    if not index or not index.get("active_version"):
        return None
    active = [item for item in index["versions"]
              if item.get("version_id") == index["active_version"] and item.get("status") == "active"]
    if len(active) != 1:
        raise ValueError("版本索引的 active_version 与版本记录不一致")
    entry = active[0]
    folder = root / _safe_rel(entry["handoff_path"])
    manifest = validate_handoff_version(folder, issue_id=issue_id, version_id=entry["version_id"],
                                        expected_hash=entry["handoff_hash"])
    return folder, manifest, entry


def update_version_status(root, issue_id, version_id, status, **fields):
    index = read_index(root, issue_id)
    if not index:
        return None
    for item in index["versions"]:
        if item.get("version_id") == version_id:
            item["status"] = status
            item.update(fields)
            write_json(index_path(root, issue_id), index)
            return item
    return None


def permits_handoff_view(entry, view_mode):
    return view_mode == "current" or (
        view_mode == "historical"
        and entry.get("status") in {"active", "superseded", "published", "returned"}
        and bool(entry.get("activated_at") and entry.get("user_approval_ref"))
    )


def dashboard_versions(root, issue_id, state, *, view_mode):
    """Read-only projection for the dashboard; never mutates state or index."""
    index = read_index(root, issue_id)
    if index is None:
        return None
    rows, valid_active = [], None
    for entry in index["versions"]:
        version_id = entry.get("version_id")
        folder = root / _safe_rel(entry["handoff_path"])
        valid = False
        manifest = None
        try:
            checked = validate_handoff_version(folder, issue_id=issue_id, version_id=version_id,
                                               expected_hash=entry["handoff_hash"])
            if checked["issue_hash"] != state.get("package_hash"):
                raise ValueError("版本交接与刊期哈希不一致")
            manifest = checked
            valid = True
        except (OSError, ValueError, KeyError, TypeError):
            pass
        available = valid and permits_handoff_view(entry, view_mode)
        base = "/wechat-weekly/handoff-version/" + quote(issue_id) + "/" + quote(str(version_id)) + "/"
        row = {
            "version_id": version_id, "status": entry.get("status"),
            "valid": valid, "handoff_hash": entry.get("handoff_hash"),
            "created_at": entry.get("created_at"), "activated_at": entry.get("activated_at"),
            "user_approval_ref": entry.get("user_approval_ref"),
            "article_count": entry.get("article_count"),
            "handoff_href": (base + quote(LANDING)) if available else None,
            "download_href": (base + quote(LANDING) + "?download=1") if available else None,
            "manifest_href": (base + quote(MANIFEST) + "?download=1") if available else None,
            "review_href": (base + quote(REVIEW_COPY) + "?download=1") if available else None,
            "files": [],
        }
        if available:
            html_paths = article_html_paths(manifest)
            for rel in sorted(manifest["files"]):
                if rel.endswith((".png", ".html")):
                    query = "?download=1&original=1" if rel in html_paths else "?download=1"
                    row["files"].append({
                        "path": rel,
                        "download_href": base + quote(rel) + query,
                    })
        if entry.get("status") == "active" and available:
            valid_active = row
        rows.append(row)
    legacy = {
        "version_id": "旧 C01 自动封面交接包", "status": "superseded_legacy",
        "label": "旧 C01 自动抽象封面交接包（已冻结为只读历史，不再用于发布）",
        "handoff_hash": state.get("handoff_hash"), "valid": True,
        "handoff_href": None, "download_href": None,
    }
    return {"index_present": True, "active_version": valid_active["version_id"] if valid_active else None,
            "active": valid_active, "versions": rows, "legacy": legacy}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("register", "activate", "validate", "status"))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--issue-id", required=True)
    parser.add_argument("--version-id")
    parser.add_argument("--source-dir", type=Path)
    parser.add_argument("--spec-file", type=Path)
    parser.add_argument("--review-file", type=Path)
    parser.add_argument("--work")
    parser.add_argument("--require-concrete-structure", action="store_true")
    parser.add_argument("--user-approval-ref")
    args = parser.parse_args()
    root = args.root.resolve()
    now = datetime.now(timezone.utc)
    if args.action == "register":
        if not args.version_id or not args.source_dir or not args.spec_file or not args.review_file:
            parser.error("register 需要 --version-id --source-dir --spec-file --review-file")
        result = register_handoff_version(
            root, args.issue_id, args.version_id, args.source_dir, weekly.read(args.spec_file),
            args.review_file, work_ref=args.work,
            require_concrete_structure=args.require_concrete_structure, now=now)
    elif args.action == "activate":
        if not args.version_id or not args.user_approval_ref:
            parser.error("activate 需要 --version-id --user-approval-ref")
        result = activate_handoff_version(root, args.issue_id, args.version_id, args.user_approval_ref, now=now)
    elif args.action == "validate":
        if not args.version_id:
            parser.error("validate 需要 --version-id")
        folder = version_folder(root, args.issue_id, args.version_id)
        result = validate_handoff_version(folder, issue_id=args.issue_id, version_id=args.version_id)
    else:
        state = weekly.read(root / DATA / "issues" / args.issue_id / "状态.json")
        view_mode = weekly.handoff_view_mode(state, weekly.project_gate(root).state()["lastResetAt"])
        result = dashboard_versions(root, args.issue_id, state, view_mode=view_mode)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
