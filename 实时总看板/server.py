"""Loopback-only content operations dashboard and protected controls."""
import argparse
import functools
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import mimetypes
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, quote, urlsplit

APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR.parent))
from opsloop import content_expiry, graphic_handoff, planning_handoff, publish_archive, quality_receipt, selection, xhs_schedule
from opsloop.project_control import LIVE_ROOT, PUBLISH_RUNTIME, ProjectGate
from opsloop import publication_corrections, resilience, wechat_weekly, wechat_weekly_versions
from project_actions import ProjectActions
import operating_insights
from opsloop.production_receipt import MAX_CARD_BYTES, MAX_NOTE_BYTES, IMAGE_SIGNATURES, asset_bytes, graphic_works, package_for

PROJECT = "ai-b2b-pilot"
POLL_SECONDS = 5
ROLES = (
    ("control", "总控调度", ("总控", "中控")),
    ("collector", "信息采集", ("采集",)),
    ("analysis", "热点分析", ("分析",)),
    ("topics", "选题管理", ("选题",)),
    ("planning", "内容策划", ("策划",)),
    ("article", "图文制作", ("图文",)),
    ("video", "视频制作", ("视频",)),
    ("quality", "内容质检", ("质检",)),
    ("publish", "平台发布", ("发布",)),
    ("metrics", "运营数据", ("数据",)),
    ("optimize", "运营优化", ("优化",)),
    ("engage", "评论与私信", ("互动",)),
    ("monitor", "系统监控", ("监控",)),
)
ROLE_TITLES = {role: title for role, title, _ in ROLES}
ROLE_NAMES = {name: role for role, _, names in ROLES for name in names}
WORK_STATES = {
    "running": "执行中", "stopping": "停止中", "queued": "排队中", "waiting": "等待依赖",
    "paused": "已暂停", "needs_verification": "待核实", "done": "执行完成",
    "failed": "执行失败", "stopped": "已停止",
}
ALERT_TYPES = {
    "authorization_blocked": ("来源授权受限", "critical"),
    "source_invalid": ("来源不可用", "critical"),
    "task_failed": ("采集任务失败", "critical"),
    "source_stale": ("来源久未更新", "warning"),
    "coverage_gap": ("采集覆盖缺口", "warning"),
    "global_request_budget": ("采集实例额度达限", "warning"),
    "project_request_budget": ("采集项目额度达限", "warning"),
    "component_maintenance": ("采集组件维护", "info"),
}
BUSINESS_PENDING = {
    "control": "暂无可见的总控交接记录",
    "planning": "暂无可见的选题直交与策划回执",
    "article": "暂无图文交付回执",
    "video": "视频成品回执待接入",
    "quality": "暂无已送检工单",
    "publish": "等待今日精选或指定工单",
    "metrics": "授权指标快照待接入",
    "optimize": "策略回写回执待接入",
    "engage": "评论与私信回执待接入",
    "monitor": "E01 告警账本暂不可读",
}

def utc_now():
    return datetime.now(timezone.utc)


def iso(value):
    return value.isoformat(timespec="seconds")


def recent(timestamp, now, seconds):
    if not timestamp:
        return False
    return 0 <= (now - datetime.fromisoformat(timestamp)).total_seconds() < seconds


@contextmanager
def database(path):
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        connection.execute("BEGIN")
        yield connection
    finally:
        connection.close()


def event(key, stage, title, detail, when, tone="neutral"):
    return {"id": key, "stage": stage, "title": title, "detail": detail, "at": when, "tone": tone}


def source(name, label, at=None, state="ok", hint=""):
    return {"id": name, "label": label, "at": at, "state": state, "hint": hint}


WEEKLY_HANDOFF_MIME = {
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".md": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}


def weekly_handoff_file(root, issue_id, parts):
    """Read one registered file from a validated weekly manual handoff package."""
    root = Path(root)
    if root.resolve() == LIVE_ROOT.resolve() and (wechat_weekly.RUNTIME / wechat_weekly.CONFIG).exists():
        root = wechat_weekly.RUNTIME
    if (not isinstance(issue_id, str)
            or not re.fullmatch(r"ai-b2b-pilot-wechat-\d{4}-\d{2}-\d{2}", issue_id)):
        raise ValueError("刊期无效")
    if (not isinstance(parts, (list, tuple)) or not parts
            or any(not isinstance(part, str) or not part or part in (".", "..")
                   or any(token in part for token in ("/", "\\", "\x00")) for part in parts)):
        raise ValueError("交接文件路径无效")
    base = root / wechat_weekly.DATA
    issue_dir = base / "issues" / issue_id
    state_path = issue_dir / "状态.json"
    if issue_dir.is_symlink() or not state_path.is_file() or state_path.is_symlink():
        raise ValueError("刊期状态不存在")
    state = wechat_weekly.read(state_path)
    if not isinstance(state, dict) or state.get("issue_id") != issue_id:
        raise ValueError("刊期状态无效")
    gate_state = wechat_weekly.project_gate(root).state()
    if wechat_weekly.handoff_view_mode(state, gate_state["lastResetAt"]) != "current":
        raise ValueError("刊期已失效")
    folder = base / "handoffs" / issue_id
    manifest = wechat_weekly.validate_handoff(
        folder, expected_issue_hash=state.get("package_hash"),
        expected_hash=state.get("handoff_hash"), issue_id=issue_id)
    relative = "/".join(parts)
    if relative not in set(manifest["files"]) | {"交接清单.json"}:
        raise ValueError("交接文件未登记")
    path = folder.joinpath(*parts)
    if not path.is_file() or path.is_symlink():
        raise ValueError("交接文件不可读取")
    mime = WEEKLY_HANDOFF_MIME.get(path.suffix.lower())
    if mime is None:
        raise ValueError("交接文件类型不受支持")
    return path.read_bytes(), mime


def weekly_handoff_version_file(root, issue_id, version_id, parts, *, download=False, original=False):
    """Read one registered file from an immutable, hash-verified handoff version."""
    root = Path(root)
    if root.resolve() == LIVE_ROOT.resolve() and (wechat_weekly.RUNTIME / wechat_weekly.CONFIG).exists():
        root = wechat_weekly.RUNTIME
    if not isinstance(issue_id, str) or not re.fullmatch(r"ai-b2b-pilot-wechat-\d{4}-\d{2}-\d{2}", issue_id):
        raise ValueError("刊期无效")
    if not isinstance(version_id, str) or not wechat_weekly_versions.VERSION_RE.fullmatch(version_id):
        raise ValueError("版本标识无效")
    if (not isinstance(parts, (list, tuple)) or not parts
            or any(not isinstance(part, str) or not part or part in (".", "..")
                   or any(token in part for token in ("/", "\\", "\x00")) for part in parts)):
        raise ValueError("交接文件路径无效")
    base = root / wechat_weekly.DATA
    issue_dir = base / "issues" / issue_id
    state_path = issue_dir / "状态.json"
    if issue_dir.is_symlink() or not state_path.is_file() or state_path.is_symlink():
        raise ValueError("刊期状态不存在")
    state = wechat_weekly.read(state_path)
    if not isinstance(state, dict) or state.get("issue_id") != issue_id:
        raise ValueError("刊期状态无效")
    gate_state = wechat_weekly.project_gate(root).state()
    view_mode = wechat_weekly.handoff_view_mode(state, gate_state["lastResetAt"])
    if view_mode is None:
        raise ValueError("刊期已失效")
    index = wechat_weekly_versions.read_index(root, issue_id)
    if not index:
        raise ValueError("版本索引不存在")
    matched = [item for item in index["versions"] if item.get("version_id") == version_id]
    if len(matched) != 1:
        raise ValueError("版本未登记")
    entry = matched[0]
    if not wechat_weekly_versions.permits_handoff_view(entry, view_mode):
        raise ValueError("该版本没有可查阅的历史交接")
    folder = root / wechat_weekly_versions._safe_rel(entry["handoff_path"])
    manifest = wechat_weekly_versions.validate_handoff_version(
        folder, issue_id=issue_id, version_id=version_id, expected_hash=entry["handoff_hash"])
    if manifest["issue_hash"] != state.get("package_hash"):
        raise ValueError("版本交接与刊期哈希不一致")
    relative = "/".join(parts)
    if relative not in set(manifest["files"]) | {wechat_weekly_versions.MANIFEST}:
        raise ValueError("版本交接文件未登记")
    path = folder.joinpath(*parts)
    if not path.is_file() or path.is_symlink():
        raise ValueError("版本交接文件不可读取")
    mime = WEEKLY_HANDOFF_MIME.get(path.suffix.lower())
    if mime is None:
        raise ValueError("版本交接文件类型不受支持")
    if view_mode == "historical" and relative == wechat_weekly_versions.LANDING and not download:
        return wechat_weekly_versions.landing_html(issue_id, version_id, manifest, historical=True).encode(), mime
    if download and not original and relative in wechat_weekly_versions.article_html_paths(manifest):
        return wechat_weekly_versions.offline_article_html(folder, manifest, relative), mime
    return path.read_bytes(), mime


def harness_host_online(home):
    try:
        lock = json.loads((home / "state.lock").read_text(encoding="utf-8"))
        pid = lock.get("pid")
        if type(pid) is not int or pid < 2:
            return False
        proc = subprocess.run(
            ["/bin/ps", "-p", str(pid), "-o", "comm="], capture_output=True, text=True, timeout=1
        )
        executable = proc.stdout.strip()
        return proc.returncode == 0 and (
            "/DeepSeek Harness.app/" in executable or Path(executable).name in {"dsh", "dsh-web"}
        )
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
        return False


FLOW_ID = r"FLOW-\d{8}-\d{2,}"
FLOW_TAG = re.compile(rf"^\[({FLOW_ID})(?=\s|[｜|\]])")
COLLECTION_FLOW_TAG = re.compile(rf"^({FLOW_ID})(?=$|\s|[｜|:：])")
FLOW_ROLES = {"control", "collector", "analysis", "topics", "planning"}
GRAPHIC_ASSET = re.compile(r"/api/dashboard/graphics/(W\d+)/(text|cards/[1-9]\d?)")
VIDEO_ASSET = re.compile(r"/api/dashboard/videos/(W\d+)")
ARCHIVE_ASSET = re.compile(r"/api/dashboard/published-archive/([a-f0-9]{64})/(\d{1,4})")


def harness_at(value):
    return iso(datetime.fromtimestamp(value / 1000, tz=timezone.utc)) if value else None


def graphic_available(row, root):
    match = FLOW_TAG.match(row["title"])
    return match and not graphic_handoff.retired(root, match[1], row["work_ref"])


def preview_current(row, flow, package, deadlines, reviewed, now):
    if content_expiry.expired(content_expiry.source_deadline(flow, deadlines, package), now):
        return False
    key = (flow, f'#{row["work_ref"]}', package["identity"])
    return key in reviewed or not content_expiry.expired(content_expiry.work_deadline(row["delivered_at"]), now)


TOPIC_PREVIEW_LABELS = {
    "active": "选题有效",
    "backup": "已转备选",
    "removed": "已退出题池",
    "unknown": "选题状态待核实",
}


def preview_topic_states(root, now):
    project = ProjectGate(root).state()
    if project["mode"] in ("resetting", "reset_failed"):
        return None
    try:
        _, pool = planning_handoff.live_pool_state(root, now)
        if pool is None:
            return None
        return {
            planning_handoff.flow_for(card, project["lastResetAt"]): status
            for category, status in (("active", "active"), ("backups", "backup"))
            for slot in pool.get(category, []) for card in slot["angles"]
        }
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
        return None


def annotate_preview(preview, package, deadlines, reviewed, topics, quality_by_work, quality_available):
    flow = preview["flow"]
    work = preview["work"].removeprefix("#")
    identity = package["identity"]
    topic_state = topics.get(flow, "removed") if topics is not None else "unknown"
    quality = quality_by_work.get((flow, work), {})
    if quality.get("structured") and quality.get("packageIdentity") != identity:
        quality = {}
    passed = quality.get("code") == "QUALITY_CLEAR"
    label = ("质检通过" if passed else quality.get("label")
             or ("待送检" if quality_available else "质检状态待核实"))
    source_deadline = content_expiry.source_deadline(flow, deadlines, package)
    review_deadline = content_expiry.work_deadline(package.get("deliveredAt")) if (
        flow, preview["work"], identity) not in reviewed else None
    expiry = min((value for value in (source_deadline, review_deadline) if value is not None), default=None)
    preview.update(topicCurrent=topic_state == "active", topicState=topic_state,
                   topicStatus=TOPIC_PREVIEW_LABELS[topic_state],
                   qualityPassed=passed, qualityStatus=label,
                   expiresAt=iso(expiry) if expiry else None)


def preview_summary(previews):
    quality_counts = Counter(item["qualityStatus"] for item in previews)
    topic_counts = Counter(item["topicStatus"] for item in previews if item["topicState"] != "active")
    return " · ".join([f"已交付成品 {len(previews)} 份"]
                      + [f"{label} {count}" for label, count in quality_counts.items()]
                      + [f"{label} {count}" for label, count in topic_counts.items()])


def graphic_stage(row, root, package=None):
    if row is None:
        return {"business": BUSINESS_PENDING["article"], "serviceState": "idle"}
    match = FLOW_TAG.match(row["title"])
    ref = row["work_ref"]
    if not match or not re.fullmatch(r"W\d+", ref):
        return {"business": BUSINESS_PENDING["article"], "serviceState": "idle"}
    flow = match[1]
    receipt = {"flow": flow, "work": f"#{ref}", "deliveredAt": harness_at(row["delivered_at"])}
    data = {"businessAt": harness_at(row["delivered_at"] or row["created_at"]), "graphicReceipt": receipt}
    if package:
        base = f"/api/dashboard/graphics/{ref}"
        cards = [
            {"href": f"{base}/cards/{position}", "label": label}
            for position, label in enumerate(package["labels"], 1)
        ]
        receipt.update(title=package["title"], textHref=f"{base}/text", cards=cards, identity=package["identity"],
                       delivery="本地审阅稿 · 未正式提交")
        return {**data, "business": f"本地审阅稿已完成 · {len(cards)} 张图卡", "serviceState": "ok"}
    if row["status"] in {"failed", "stopped"}:
        business = "图文制作中断"
    elif row["delivery_status"] == "undeliverable":
        business = "图文回复未送达"
    elif row["status"] == "done" and row["delivery_status"] == "delivered":
        business = "图文已回传 · 交付文件待核对"
    else:
        business = "图文已派单 · 等待交付"
    return {**data, "business": business, "serviceState": "waiting"}


def video_package(row, root):
    match = FLOW_TAG.match(row["title"])
    if match and not graphic_handoff.retired(root, match[1]):
        return package_for(root, row, match[1], PROJECT, media="video")
    return None


def published_archive_rows(entries):
    rows = []
    for entry, variant, files in entries:
        receipt = entry["receipt"]
        identity = entry["id"]
        urls = {name: f"/api/dashboard/published-archive/{identity}/{index}" for index, name in enumerate(files)}
        cards = [
            {"label": "封面" if index == 0 else f"图卡 {index + 1}", "href": f"{urls[name]}?preview=1"}
            for index, name in enumerate(variant.get("card_order") or [])
            if name in urls and Path(name).suffix.lower() in IMAGE_SIGNATURES
        ]
        note = urls.get(variant.get("note_file"))
        rows.append({
            "id": identity, "title": variant["title"], "format": variant["format"],
            "platform": receipt["platform"], "account": receipt["account_id"],
            "platformObjectId": receipt.get("platform_content_id"), "receiptRef": receipt.get("receipt_ref"),
            "publishedAt": receipt.get("published_at"), "verifiedAt": receipt["verified_at"],
            "publicUrl": receipt.get("public_url"), "work": receipt["publish_job_id"],
            "archivedAt": entry["archivedAt"],
            "flow": variant.get("archive_flow") if re.fullmatch(FLOW_ID, variant.get("archive_flow") or "") else None,
            "sourceWork": variant.get("archive_work") if re.fullmatch(r"#W\d+", variant.get("archive_work") or "") else None,
            "angleRef": variant.get("archive_angle"), "planningWork": variant.get("archive_plan"),
            "coverHref": cards[0]["href"] if cards else None, "cards": cards,
            "textHref": f"{note}?preview=1" if note else None,
            "files": [{"name": name, "href": url} for name, url in urls.items()],
        })
    return rows


def planning_receipt(row, *, root=None, flow=None):
    result = (row["result_summary"] or "").strip()
    if row["status"] != "done" or row["delivery_status"] != "delivered" or not result:
        return None
    if "【真实内部策划】" in row["title"]:
        mode = "真实内部策划"
    elif any(mark in row["title"] for mark in ("【内部模拟】", "合成样件直交｜仅内部模拟")):
        mode = "内部模拟"
    else:
        return None

    lines = result.splitlines()
    if lines[0].startswith("策划回执 "):
        try:
            payload = json.loads(lines[0].removeprefix("策划回执 "))
            decision, title = (payload[key] for key in ("decision", "title"))
            if payload.get("schema") == 2:
                record = planning_handoff.load_plan_record(root, payload, flow=flow) if root else None
                if record is None:
                    return None
                brief = record["brief"] if decision == "接单" else [record["reason"]]
            else:
                brief = payload["brief"]
        except (ValueError, TypeError, KeyError):
            return None
    elif mode == "内部模拟" and lines[0] == "1) 接单。":
        decision = "接单"
        title = re.search(r"《([^》]+)》", result)
        title = title[1] if title else ""
        brief = [line.removeprefix("- ").replace("**", "").replace("`", "")
                 for line in lines if line.startswith("- ")]
    else:
        return None

    if (decision not in ("接单", "暂缓", "退回") or not isinstance(title, str) or not 0 < len(title.strip()) <= 120
            or not isinstance(brief, list) or not ((3 if decision == "接单" else 1) <= len(brief) <= 5)
            or any(not isinstance(line, str) or not line.strip() for line in brief)):
        return None
    display_lines = [line if len(line) <= 500 else line[:500] + "…" for line in brief]
    return {"decision": decision, "title": title, "lines": display_lines, "fullLines": brief, "mode": mode}


def flow_receipts(db, matches, root, now, deadlines, reset=None):
    bot_roles = {item[0]: role for role, item in matches.items() if role in FLOW_ROLES}
    if "control" not in matches:
        return {}
    rows = db.execute("""
        SELECT parent.bot_id AS sender, child.bot_id AS recipient, child.work_ref, child.title,
               parent.work_id AS parent_id, child.work_id AS child_id,
               c.status, c.delivery_status, c.created_at, c.delivered_at,
               request.read_at, c.result_summary
        FROM calls c
        JOIN works parent ON parent.work_id=c.parent_work_id AND parent.bot_id=c.caller_bot_id
        JOIN works child ON child.work_id=c.child_work_id AND child.bot_id=c.callee_bot_id
                        AND child.parent_work_id=parent.work_id
        JOIN inbox request ON request.work_id=child.work_id AND request.call_id=c.call_id
                          AND request.kind='request' AND request.sender_bot_id=parent.bot_id
        WHERE c.visible_scope='direct' AND child.visibility='direct' AND parent.visibility='direct'
          AND child.privacy_scoped=0 AND parent.privacy_scoped=0
          AND child.workspace_dir=? AND parent.workspace_dir=?
          AND child.title GLOB '[[]FLOW-*' AND child.work_ref IS NOT NULL AND c.created_at>=?
        ORDER BY c.created_at DESC, child.work_ref DESC
    """, (str(root), str(root), publish_archive.aware_time(reset).timestamp() * 1000 if reset else 0)).fetchall()
    flows, direct_topics, planning = {}, {}, []
    for row in reversed(rows):
        sender, recipient = bot_roles.get(row["sender"]), bot_roles.get(row["recipient"])
        tag = FLOW_TAG.match(row["title"])
        if not tag or not sender or not recipient:
            continue
        flow = tag[1]
        if sender == "control" and recipient in {"collector", "analysis", "topics"}:
            flows.setdefault(flow, []).append((sender, recipient, row))
            if recipient == "topics":
                direct_topics[row["child_id"]] = flow
        elif (sender, recipient) == ("topics", "planning") and direct_topics.get(row["parent_id"]) == flow:
            flows[flow].append((sender, recipient, row))
            planning.append((flow, row))

    if not flows:
        return {}
    flow = max(flows, key=lambda key: flows[key][-1][2]["created_at"])
    steps = []
    latest_by_role = {}
    for sender, recipient, row in flows[flow]:
        if row["delivery_status"] == "undeliverable":
            label = "结果未送达"
        elif row["status"] in {"failed", "stopped"}:
            label = "执行失败" if row["status"] == "failed" else "已停止"
        elif row["delivery_status"] == "delivered" and row["status"] == "done":
            label = "结果已回传"
        else:
            label = "已读，等待结果" if row["read_at"] else "等待接收"
        detail = {"from": ROLE_TITLES[sender], "to": ROLE_TITLES[recipient],
                  "work": f'#{row["work_ref"]}', "status": label,
                  "at": harness_at(row["delivered_at"] or row["read_at"] or row["created_at"])}
        latest_by_role[recipient] = detail
        steps.append(detail)
    confirmed = sum(item["status"] == "结果已回传" for item in latest_by_role.values())
    control = {"business": f"{flow} · {confirmed} 个环节已回传",
               "businessAt": max(step["at"] for step in steps),
               "serviceState": "ok" if confirmed == len(latest_by_role) else "waiting",
               "flow": flow, "flowSteps": steps, "notice": "来自 Harness 的实际交接记录。结果已回传表示对方已回复。"}
    if not planning:
        return {"control": control}
    planning = [(key, row) for key, row in planning
                if not graphic_handoff.retired(root, key)
                and not content_expiry.expired(deadlines.get(key) or content_expiry.work_deadline(row["created_at"]), now)]
    if not planning:
        return {"control": control}
    plan_flow, row = planning[-1]
    previews = []
    latest_receipt = None
    for receipt_flow, work_row in reversed(planning):
        receipt = {"flow": receipt_flow, "work": f'#{work_row["work_ref"]}', "prior": receipt_flow != flow,
                   "receivedAt": harness_at(work_row["read_at"]), **(planning_receipt(work_row, root=root, flow=receipt_flow) or {})}
        if latest_receipt is None:
            latest_receipt = receipt
        if "lines" in receipt:
            previews.append(receipt)
    result = latest_receipt if "decision" in latest_receipt else None
    if result:
        business = f'{result["mode"]} · 已接单并回传简报' if result["decision"] == "接单" else f'{result["mode"]} · 已退回'
    elif row["status"] in {"failed", "stopped"}:
        business = "选题已直交 · 策划执行中断"
    elif row["delivery_status"] == "undeliverable":
        business = "选题已直交 · 策划回复未送达"
    else:
        business = "选题已直交 · 待确认接单与简报"
    prior = plan_flow != flow
    return {
        "control": control,
        "planning": {
            "business": "本轮还未交给策划" if prior else business,
            "serviceState": "ok" if not prior and result and result["decision"] == "接单" else "waiting",
            "businessAt": None if prior else harness_at(row["delivered_at"] or row["read_at"] or row["created_at"]),
            "planningReceipt": latest_receipt,
            "planningPreviews": previews,
        },
    }


def project_bots(home, root):
    state_file = home / "state.json"
    data = json.loads(state_file.read_text(encoding="utf-8"))
    matches = {}
    for bot in data["bots"].values():
        if not bot.get("workDir") or bot.get("hidden") or bot.get("private"):
            continue
        if Path(bot["workDir"]).expanduser().resolve() != root:
            continue
        name = bot.get("name", "")
        normalized = re.sub(r"\s+", "", name.casefold())
        match = re.fullmatch(r"(?:跨行业(?:ai)?内容)?(.+?)bot", normalized)
        role = ROLE_NAMES.get(match[1]) if match else None
        if role and (role not in matches or bot.get("createdAt", 0) > matches[role][2]):
            matches[role] = (bot["id"], name, bot.get("createdAt", 0))
    return matches


def project_harness_busy(home, root):
    if not harness_host_online(home):
        return False
    ids = tuple(item[0] for item in project_bots(home, root).values())
    if not ids:
        return False
    placeholders = ",".join("?" for _ in ids)
    with database(home / "coordination.sqlite") as db:
        return bool(db.execute(f"""SELECT 1 FROM works WHERE bot_id IN ({placeholders})
            AND status IN ('running','stopping') AND COALESCE(privacy_scoped, 0)=0 LIMIT 1""", ids).fetchone())


def read_harness(home, root, now, archived=frozenset()):
    matches = project_bots(home, root)
    live = harness_host_online(home)
    by_bot, events, receipts = {}, [], {}
    if matches:
        reset = ProjectGate(root).state()["lastResetAt"]
        deadlines = content_expiry.flow_deadlines(root, reset)
        ids = tuple(item[0] for item in matches.values())
        marks = ",".join("?" for _ in ids)
        with database(home / "coordination.sqlite") as db:
            rows = db.execute(f"""
                SELECT bot_id, work_id, work_ref, status, updated_at, kind,
                  (SELECT group_concat(DISTINCT waits.kind) FROM waits
                   WHERE waits.work_id = works.work_id AND waits.status = 'open') AS waiting_on
                FROM works
                WHERE bot_id IN ({marks})
                  AND COALESCE(origin_kind, '') != 'request_dedup'
                  AND COALESCE(privacy_scoped, 0) = 0
                  AND status != 'idle'
                ORDER BY updated_at DESC
            """, ids).fetchall()
            receipts = flow_receipts(db, matches, root, now, deadlines, reset)
            article = graphic_works(db, matches, root)
            video = graphic_works(db, matches, root, role="video")
            quality = quality_receipt.receipts(db, matches, root, limit=None, now=now, deadlines=deadlines)
        quality_by_work = {(item["flow"], item["sourceWork"]): item for item in quality}
        reviewed = {(item["flow"], f'#{item["sourceWork"]}', item["packageIdentity"])
                    for item in quality if item.get("structured")}
        if "quality" in matches:
            recent_quality = quality[:10]
            for item in recent_quality:
                item["at"] = harness_at(item["at"])
            latest_quality = recent_quality[0] if recent_quality else None
            receipts["quality"] = {"serviceState": "idle", "qualityReceipts": recent_quality}
            if latest_quality:
                code = latest_quality.get("code")
                state = "ok" if code == "QUALITY_CLEAR" else "waiting"
                if code == "QUALITY_BLOCKED" or latest_quality["label"] == "送检未受理":
                    state = "attention"
                receipts["quality"].update(business=latest_quality["label"], businessAt=latest_quality["at"],
                                           serviceState=state)
        if "article" in matches or "video" in matches:
            topics = preview_topic_states(root, now) if article or video else {}
            approved = {flow for flow, status in (topics or {}).items() if status == "active"}
        if "article" in matches:
            # Current previews are for active and backup topics. Files remain in the work history.
            deliveries = []
            packaged_flows = set()
            for row in article:
                if not graphic_available(row, root):
                    continue
                flow = FLOW_TAG.match(row["title"])[1]
                if flow in packaged_flows or (root == LIVE_ROOT and topics is not None and flow not in topics):
                    continue
                if content_expiry.expired(deadlines.get(flow), now):
                    continue
                package = package_for(root, row, flow, PROJECT)
                if package and not preview_current(row, flow, package, deadlines, reviewed, now):
                    continue
                if flow in approved or quality_receipt.delivered(row):
                    stage = graphic_stage(row, root, package)
                    if package:
                        packaged_flows.add(flow)
                        annotate_preview(stage["graphicReceipt"], {**package, "deliveredAt": row["delivered_at"]},
                                         deadlines, reviewed, topics, quality_by_work, "quality" in matches)
                    deliveries.append(stage)
            pending = [item for item in deliveries if item.get("graphicReceipt", {}).get("identity") not in archived]
            previews = [
                item["graphicReceipt"] for item in pending if item.get("graphicReceipt", {}).get("textHref")
            ]
            active_pending = [item for item in pending if item.get("graphicReceipt", {}).get("flow") in approved]
            latest = active_pending[0] if active_pending else graphic_stage(None, root)
            if previews:
                if not active_pending:
                    latest = next(item for item in pending if item.get("graphicReceipt", {}).get("textHref"))
                latest = {**latest, "business": preview_summary(previews),
                          "businessAt": previews[0]["deliveredAt"],
                          "serviceState": "ok" if any(item["topicCurrent"] for item in previews) else "waiting"}
            elif deliveries and not pending:
                latest = {"business": "当前图文成品已归档", "serviceState": "idle"}
            receipts["article"] = {**latest, "graphicPreviews": previews}
        if "video" in matches:
            video_previews = []
            for row in video:
                package = video_package(row, root)
                if package and package["identity"] not in archived and re.fullmatch(r"W\d+", row["work_ref"]):
                    ref = row["work_ref"]
                    flow = FLOW_TAG.match(row["title"])[1]
                    if not preview_current(row, flow, package, deadlines, reviewed, now):
                        continue
                    preview = {
                        "flow": flow, "work": f"#{ref}", "title": package["title"],
                        "deliveredAt": harness_at(row["delivered_at"]), "videoHref": f"/api/dashboard/videos/{ref}",
                        "identity": package["identity"], "delivery": "视频审阅稿",
                    }
                    annotate_preview(preview, {**package, "deliveredAt": row["delivered_at"]},
                                     deadlines, reviewed, topics, quality_by_work, "quality" in matches)
                    video_previews.append(preview)
            receipts["video"] = {"videoPreviews": video_previews}
        for row in rows:
            by_bot.setdefault(row["bot_id"], []).append(row)
    stage_data = {}
    for role, (bot_id, name, _) in matches.items():
        work = by_bot.get(bot_id, [])
        current = [row for row in work if row["status"] not in {"done", "stopped", "failed"}]
        running = sum(row["status"] in {"running", "stopping"} for row in current)
        pending = len(current) - running
        latest = next(iter(current or work), None)
        state = "offline" if not live else "running" if running else "waiting" if pending else "idle"
        row = {"bot": name, "state": state, "running": running if live else None, "pending": pending if live else None}
        row["workHistory"] = [
            {"work": item["work_ref"], "status": WORK_STATES.get(item["status"], "状态待核实"),
             "code": item["status"], "at": harness_at(item["updated_at"])}
            for item in work[:20] if item["work_ref"]
        ]
        if latest is not None:
            row["currentWork"] = latest["work_ref"] if current else None
            at = iso(datetime.fromtimestamp(latest["updated_at"] / 1000, tz=timezone.utc))
            row.update(harnessStatus=WORK_STATES.get(latest["status"], "状态待核实"), harnessAt=at)
            if latest["waiting_on"]:
                waits = set(latest["waiting_on"].split(","))
                if "approval" in waits:
                    row["harnessStatus"] = "等待审批"
            if latest["updated_at"] > (now - timedelta(hours=24)).timestamp() * 1000:
                events.append(event(f"harness-{role}", role, f'{ROLE_TITLES[role]} · {row["harnessStatus"]}',
                                    "Harness 执行记录", at, "critical" if latest["status"] == "failed" else state))
        stage_data[role] = {**row, **receipts.get(role, {})}
    return {"stages": stage_data, "events": events, "source": source(
        "harness", "DeepSeek Harness", iso(now), "ok" if live else "offline",
        "本机进程 · 协调任务账本" if live else "运行进程未观测到，名单为最后保存状态",
    )}


def collector_names(root):
    path = root / "config/collector-sources.json"
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
        return {item["source_id"]: item.get("name") or item["source_id"] for item in config.get("sources", [])}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def collection_result(row, names, unchanged):
    state = row["status"]
    if state != "success":
        summary = "采集失败" if state == "failed" else "结果待核实"
    elif row["inserted"]:
        summary = f'成功 · 新增 {row["inserted"]} 条'
    elif row["updated"]:
        summary = f'成功 · 无新增，更新 {row["updated"]} 条'
    elif row["id"] in unchanged:
        summary = "成功 · 来源内容未变"
    elif row["duplicates"] or row["filtered"]:
        reasons = []
        if row["duplicates"]:
            reasons.append(f'重复 {row["duplicates"]} 条')
        if row["filtered"]:
            reasons.append(f'筛掉 {row["filtered"]} 条')
        summary = f'成功 · 无新增（{"，".join(reasons)}）'
    else:
        summary = "成功 · 无新增"
    return {"id": row["id"], "label": names.get(row["source_id"], row["source_id"]),
            "at": row["finished_at"], "status": state, "summary": summary,
            **{key: row[key] for key in ("inserted", "updated", "duplicates", "filtered")}}


def collection_flows(db, names, now):
    labels = {"pending": "已提交，等待调度", "waiting": "排队中", "running": "正在采集",
              "blocked": "采集受阻", "failed": "采集失败", "superseded": "原任务已失效"}
    rows = db.execute("""
        SELECT j.id AS job_id, j.operator_note, j.source, j.status AS job_status,
               j.created, j.due, j.finished,
               json_extract(j.result, '$.not_modified') AS not_modified,
               r.id, r.source_id, r.status, r.finished_at, r.inserted, r.updated, r.duplicates, r.filtered
        FROM dispatch_jobs j
        LEFT JOIN source_runs r ON r.id=json_extract(j.result, '$.run_id')
                              AND r.project_id=j.project AND r.source_id=j.source
        WHERE j.project=? AND j.reason='manual' AND j.operator_note GLOB 'FLOW-*'
          AND (j.created>=? OR j.status IN ('pending','waiting','running'))
        ORDER BY j.created DESC, j.id DESC
    """, (PROJECT, iso(now - timedelta(hours=24)))).fetchall()
    flows = {}
    for row in rows:
        tag = COLLECTION_FLOW_TAG.match(row["operator_note"])
        if not tag:
            continue
        if row["id"] is not None:
            item = collection_result(row, names, {row["id"]} if row["not_modified"] else set())
        else:
            state = row["job_status"]
            item = {"label": names.get(row["source"], row["source"]),
                    "summary": labels.get(state, "结果待核实"), "at": row["finished"] or row["created"],
                    "status": state, "nextAt": row["due"] if state in {"pending", "waiting"} and row["due"] > iso(now) else None}
        flows.setdefault(tag[1], []).append({"key": row["job_id"], **item})
    return flows


def read_collector(root, now):
    names = collector_names(root)
    floor = now.replace(hour=now.hour - now.hour % 2, minute=0, second=0, microsecond=0)
    start = now - timedelta(hours=24)
    reset = ProjectGate(root).state()["lastResetAt"]
    reset_at = publish_archive.aware_time(reset) if reset else None
    coverage_start = max(start, reset_at) if reset_at else start
    coverage_label = "重置后" if coverage_start > start else "近 24 小时"
    first = floor - timedelta(hours=24)
    buckets = {}
    for offset in range(13):
        at = first + timedelta(hours=2 * offset)
        buckets[iso(at)] = {"at": iso(at), "success": 0, "failed": 0, "other": 0}
    with database(root / "data/collector.db") as db:
        runtime = db.execute("SELECT heartbeat, backpressure FROM dispatch_runtime WHERE project=?", (PROJECT,)).fetchone()
        jobs = dict(db.execute("SELECT status, COUNT(*) FROM dispatch_jobs WHERE project=? GROUP BY status", (PROJECT,)))
        health = dict(db.execute("SELECT status, COUNT(*) FROM source_health WHERE project_id=? GROUP BY status", (PROJECT,)))
        runs = db.execute("""
            SELECT id, source_id, status, finished_at, inserted, updated, duplicates, filtered
            FROM source_runs WHERE project_id=? AND finished_at >= ? AND finished_at <= ?
            ORDER BY finished_at DESC, id DESC
        """, (PROJECT, iso(start), iso(now))).fetchall()
        last = runs[0] if runs else db.execute("""
            SELECT id, source_id, status, finished_at, inserted, updated, duplicates, filtered
            FROM source_runs WHERE project_id=? ORDER BY finished_at DESC, id DESC LIMIT 1
        """, (PROJECT,)).fetchone()
        alert_rows = db.execute("""
            SELECT source, kind, updated, opened FROM dispatch_alerts WHERE project=? AND closed IS NULL
            ORDER BY updated DESC
        """, (PROJECT,)).fetchall()
        recent_rows = runs[:10] or ([last] if last else [])
        unchanged = {row[0] for row in db.execute("""
            SELECT json_extract(result, '$.run_id') FROM dispatch_jobs
            WHERE project=? AND finished >= ?
              AND json_extract(result, '$.not_modified')=1
        """, (PROJECT, recent_rows[-1]["finished_at"] if recent_rows else iso(start)))}
        flow_results = collection_flows(db, names, now)

    totals = Counter()
    inserts = Counter()
    for run in runs:
        at = datetime.fromisoformat(run["finished_at"]).astimezone(timezone.utc)
        step = iso(at.replace(hour=at.hour - at.hour % 2, minute=0, second=0, microsecond=0))
        status = run["status"] if run["status"] in {"success", "failed"} else "other"
        buckets[step][status] += 1
        totals[status] += 1
        if run["inserted"] and at >= coverage_start:
            inserts[run["source_id"]] += run["inserted"]

    alerts = {}
    for row in alert_rows:
        kind = row["kind"]
        label, severity = ALERT_TYPES.get(kind, ("其他采集告警", "info"))
        group = alerts.setdefault(kind, {"id": kind, "stage": "collector", "title": label,
                                         "severity": severity, "at": row["updated"], "items": []})
        group["items"].append({"label": names.get(row["source"], row["source"]), "at": row["updated"],
                               "sourceId": row["source"], "code": kind, "firstAt": row["opened"]})
    rank = {"critical": 0, "warning": 1, "info": 2}
    sorted_alerts = sorted(alerts.values(), key=lambda group: (rank[group["severity"]], -len(group["items"])))

    heartbeat = runtime["heartbeat"] if runtime else None
    alive = recent(heartbeat, now, 180)
    status = "offline" if not alive else "running" if jobs.get("running") else "waiting" if jobs.get("waiting") else "ok"
    results = [collection_result(row, names, unchanged) for row in recent_rows]
    detail = f'{results[0]["label"]} · {results[0]["summary"]}' if results else "暂无运行记录"
    coverage = f"{coverage_label}暂无新增线索"
    if inserts:
        top, added = inserts.most_common(1)[0]
        total = sum(inserts.values())
        coverage = (f"{coverage_label}新增 {total} 条，来自 {len(inserts)} 个来源"
                    f" · {names.get(top, top)} 占 {added / total:.0%}")
    run_events = [event(
        f'collection-{row["id"]}', "collector", row["label"], row["summary"], row["at"],
        "ok" if row["status"] == "success" else "critical",
    ) for row in results[:min(6, len(runs))]]
    if not alive:
        sorted_alerts.insert(0, status_alert("collector", "采集心跳超时", "critical", heartbeat, "采集调度器"))
    return {
        "stage": {"business": detail, "businessAt": last["finished_at"] if last else None,
                  "serviceState": status, "queue": jobs.get("waiting", 0) + jobs.get("pending", 0),
                  "lastRun": last["id"] if last else None,
                  "collectionRuns": results, "notice": coverage,
                  "resultTone": "critical" if last and last["status"] == "failed" else status},
        "trend": list(buckets.values()), "totals": dict(totals), "health": health,
        "alerts": sorted_alerts, "events": run_events, "flows": flow_results,
        "source": source("collector", "采集调度", heartbeat, "ok" if alive else "offline",
                         f"最近有成功记录的来源 {health.get('success', 0)} 个" if alive else "心跳超过 180 秒或暂无记录"),
    }


def status_alert(stage, title, severity, at, label):
    return {"id": f"status-{stage}", "stage": stage, "title": title, "severity": severity, "at": at,
            "items": [{"label": label, "at": at}]}


def read_analyzer(path, now):
    with database(path) as db:
        runtime = db.execute("SELECT heartbeat, status, pending FROM runtime").fetchone()
        batches = db.execute("SELECT batch_id, finished_at FROM batches ORDER BY finished_at DESC LIMIT 3").fetchall()
    heartbeat = runtime["heartbeat"] if runtime else None
    raw_status = runtime["status"] if runtime else None
    alive = recent(heartbeat, now, 180 if raw_status == "analyzing" else 45)
    backlog = runtime["pending"] if runtime else None
    labels = {"daily_budget_reached": "今天的分析额度已用完",
              "blocked": "分析执行已阻断", "retry_wait": "分析出错，等待重试"}
    issue = labels.get(raw_status)
    status = "offline" if not alive else "waiting" if issue else "running" if raw_status == "analyzing" else "ok"
    last = batches[0] if batches else None
    stage = {"business": f"待分析 {backlog} 条" if backlog is not None else "待分析数量待核实",
             "businessAt": last["finished_at"] if last else None, "serviceState": status,
             "notice": issue if alive else "分析心跳超时", "latestBatch": last["batch_id"][:8] if last else None,
             "analysisPending": backlog}
    if alive and raw_status == "daily_budget_reached":
        stage["quotaResetAt"] = iso(now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1))
    alerts = []
    if issue and alive:
        alerts.append(status_alert("analysis", issue, "warning", heartbeat, f"待分析 {backlog} 条" if backlog is not None else "分析运行器"))
    if not alive:
        alerts.append(status_alert("analysis", "分析心跳超时", "critical", heartbeat, "分析运行器"))
    events = [event(f'analysis-{batch["batch_id"]}', "analysis", "分析批次完成",
                    f'批次 {batch["batch_id"][:8]}', batch["finished_at"], "ok") for batch in batches]
    return {"stage": stage, "events": events, "alerts": alerts,
            "source": source("analysis", "分析运行器", heartbeat, "ok" if alive else "offline", stage["notice"] or "批次与心跳已读取")}


def topic_source_link(value):
    try:
        url = urlsplit(value or "")
        if url.scheme in {"https", "http"} and url.hostname and not url.username and not url.password:
            return url.geturl()
    except ValueError:
        pass
    return None


def topic_angle_detail(angle):
    return {
        "id": angle["angle_ref"], "title": angle["title"], "audience": angle.get("audience"),
        "question": angle.get("business_question"), "angle": angle.get("angle"), "formats": angle.get("formats", []),
        "type": angle.get("topic_type"), "score": angle.get("score"), "validUntil": angle.get("valid_until"),
        "editorialPriority": angle.get("editorial_priority"),
        "priorityScore": angle.get("priority_score"), "priorityDetail": angle.get("priority_detail"),
        "editorialFocus": angle.get("editorial_focus"),
        "editorialRequired": angle.get("editorial_required", False),
        "editorialDecision": angle.get("editorial_decision"),
        "memberTitles": angle.get("member_titles", []),
        "evidence": [
            {"id": evidence["claim_ref"], "claim": evidence["claim"], "publisher": evidence.get("publisher"),
             "url": topic_source_link(evidence.get("source_url")), "locator": evidence.get("source_locator")}
            for evidence in angle.get("evidence", [])
            if evidence.get("status") == "verified" and evidence.get("project_id") == PROJECT
        ],
    }


def topic_slot_detail(slot, reset=None):
    angles = []
    for angle in slot["angles"]:
        detail = topic_angle_detail(angle)
        try:
            detail["flow"] = planning_handoff.flow_for(angle, reset)
        except (KeyError, TypeError, ValueError):
            pass
        detail["scoreDetail"] = {
            key: {"points": part.get("points", part.get("score")),
                  "basis": part.get("basis") if isinstance(part.get("basis"), str) else None}
            for key, part in angle.get("score_detail", {}).items() if isinstance(part, dict)
        }
        angles.append(detail)
    return {
        "id": slot["cluster_id"], "enteredAt": slot.get("entered_at"),
        "angles": angles,
    }


def topic_review_status(root, now, control_mode):
    if control_mode != "running":
        return {"state": "paused", "text": "自动复核已暂停"}
    path = selection.store_root(root) / "data" / "b04-auto-review" / "status.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        checked = datetime.fromisoformat(data["checked_at"])
        counts = data.get("counts", {})
        state = data["state"]
        if state == "error" or (now - checked).total_seconds() > 420:
            return {"state": "attention", "checkedAt": data["checked_at"],
                    "text": "自动复核需要检查"}
        text = f'自动复核 {checked.astimezone(timezone(timedelta(hours=8))):%H:%M}'
        text += f' · 排队 {counts.get("queued", 0)} · 留待核验 {counts.get("hold", 0)}'
        if counts.get("retry"):
            text += f' · 待重试 {counts["retry"]}'
        return {"state": "ok", "checkedAt": data["checked_at"], "counts": counts,
                "lastSubmissionAt": data.get("last_submission_at"), "text": text}
    except (OSError, KeyError, TypeError, ValueError):
        return {"state": "attention", "text": "自动复核状态暂不可读"}


def topic_editorial_status(root):
    from opsloop import topic_editorial
    path = selection.store_root(root) / topic_editorial.DATABASE
    if not path.is_file():
        return None
    try:
        with database(path) as db:
            row = db.execute("SELECT checked_at,result FROM worker_cycles ORDER BY id DESC LIMIT 1").fetchone()
        if row:
            value = json.loads(row["result"])
            return {"mode": value["mode"], "checkedAt": row["checked_at"], "state": value["state"],
                    "scored": value["scored_events"], "missing": value["missing_observation_inputs"],
                    "errors": value["stats"].get("model_errors", 0)}
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return None
    return None


def read_topics(root, now, control_mode="running"):
    cmd = [sys.executable, "-B", "-m", "opsloop.selection", "status", "--project", PROJECT]
    run = subprocess.run(cmd, cwd=root, capture_output=True, text=True, check=True, timeout=3)
    status = json.loads(run.stdout)
    if status.get("project_id") != PROJECT or status.get("mode") != "live":
        raise ValueError("unexpected topic pool scope")
    valid = status["readiness"] == "READY" or (
        status["readiness"] == "NOT_READY" and status.get("result") != "NO_POOL_COMMITTED"
    )
    count = status["active_count"] if valid else None
    capacity = status["capacity"]
    applied = None
    if status["pool_revision"]:
        with database(selection.store_root(root) / f"data/selection/{PROJECT}.sqlite") as db:
            row = db.execute("SELECT applied_at FROM snapshots WHERE pool_revision=? ORDER BY rowid DESC LIMIT 1",
                             (status["pool_revision"],)).fetchone()
            applied = row["applied_at"] if row else None
    has_gap = valid and status.get("gap", 0) > 0
    notice = "交接版本待复核" if not valid else f'缺少 {status["gap"]} 个合格选题' if has_gap else ""
    dispatch = None
    if valid and control_mode == "running":
        try:
            batch = planning_handoff.run(root, planning_handoff.HARNESS_HOME, now, batch=True)
            if batch.get("pool_revision") == status["pool_revision"]:
                dispatch = len(batch.get("items", []))
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
            pass
    supply = f"可新派策划 {dispatch} 题" if dispatch is not None else None
    review = topic_review_status(root, now, control_mode)
    editorial = topic_editorial_status(root)
    warning = notice or (review["text"] if review and review["state"] == "attention" else "")
    detail_notice = " · ".join(part for part in (supply, notice, review["text"] if review else "") if part)
    reset = ProjectGate(root).state()["lastResetAt"]
    details = [topic_slot_detail(slot, reset) for slot in status["active"]] if valid else []
    if valid and len(details) != count:
        raise ValueError("topic count does not match active slots")
    return {
        "count": count, "capacity": capacity,
        "details": {"items": details, "revision": status["pool_revision"], "appliedAt": applied,
                    "notice": detail_notice, "review": review, "editorial": editorial, "dispatchable": dispatch},
        "stage": {"business": " · ".join(filter(None, (f"正式题池 {count} / {capacity}", supply))) if valid else notice,
                  "serviceState": "waiting" if warning else "ok", "businessAt": applied,
                  "notice": detail_notice, "revision": status["pool_revision"]},
        "alerts": [status_alert("topics", warning, "warning", applied, "选题池")] if warning else [],
        "events": [event(f'topics-{status["pool_revision"]}', "topics", "题池版本已提交",
                         f'修订 {status["pool_revision"]}', applied, "ok")] if applied else [],
        "source": source("topics", "选题池", applied, "attention" if warning else "ok",
                         detail_notice or f"修订 {status['pool_revision']}"),
    }


def read_part(key, label, read):
    try:
        return read()
    except (OSError, sqlite3.Error, subprocess.SubprocessError, ValueError, TypeError, AttributeError, KeyError) as error:
        print(f"{key}: {type(error).__name__}", file=sys.stderr, flush=True)
        return {"source": source(key, label, state="unavailable", hint="数据读取失败，等待下次刷新")}


def archive_roots(root):
    return (root, PUBLISH_RUNTIME) if root.resolve() == LIVE_ROOT else (root,)


def read_publishing(root):
    runtime = PUBLISH_RUNTIME if root.resolve() == LIVE_ROOT else root
    jobs = xhs_schedule.dashboard_rows(runtime, limit=250)
    stage = {"publicationJobs": jobs[:12], "publicationHistory": jobs}
    selection_path = runtime / "data/xhs-publish/daily-selection.json"
    if selection_path.is_file():
        daily, _ = publish_archive.read_json(selection_path)
        today = utc_now().astimezone(timezone(timedelta(hours=8))).date().isoformat()
        if daily.get("date") == today and daily.get("reset") == ProjectGate(root).state()["lastResetAt"]:
            stage["dailySelection"] = daily
    active = next((job for job in jobs if not job["historical"] and job["status"] != "PRE_RESET_TASK"), None)
    if active:
        state = active["status"]
        messages = {
            "BLOCKED": "发布受阻", "BLOCKED_BEFORE_SUBMIT": "提交前中止",
            "SCHEDULED": "已排期", "SUBMITTING": "正在提交", "ACCEPTED": "已受理",
            "VERIFIED_PUBLIC": "已验证公开", "UNKNOWN": "等待对账", "IN_REVIEW": "平台审核中",
        }
        label = messages.get(state, "等待核对")
        stage.update(business=f'#{active["work"]} · {label}',
                     serviceState="ok" if state == "VERIFIED_PUBLIC" else "waiting",
                     businessAt=active["attempted_at"])
    corrections = publication_corrections.pending(selection.store_root(root))
    alerts = [{
        "id": "publication-correction", "stage": "publish", "title": "已发布内容待核对更正",
        "severity": "critical", "at": corrections[0]["observed_at"],
        "items": [{"label": f'{entry["title"]} · {entry["notice"]}', "at": entry["observed_at"]}
                  for entry in corrections],
    }] if corrections else []
    if corrections:
        stage["notice"] = f"有 {len(corrections)} 条来源更正或撤稿待处置"
    return {"stage": stage, "alerts": alerts, "source": source("publish", "小红书发布账本",
                                                              hint="每日精选、工单排期和实际发布回执")}

MONITOR_ALERT_TYPES = {
    "flow_deadline_missing": ("原始线索截止时间缺失", "warning"),
    "completed_without_valid_result": ("工单完成但有效结果未核实", "critical"),
    "transient_failure": ("工单执行异常", "critical"),
    "manual_intervention": ("工单需人工处置", "critical"),
    "work_stalled": ("工单进度停滞", "warning"),
    "duplicate_open_work": ("同流程存在重复工单", "warning"),
    "handoff_not_picked": ("交接待接单", "warning"),
    "receipt_not_delivered": ("处置回执未送达", "warning"),
    "daily_production_shortfall": ("已过保底时间，暂无合格待发稿", "warning"),
    "publication_uncertain": ("已尝试发布，平台结果待核验", "critical"),
    "control_model_errors": ("总控模型近一小时多次调用失败", "warning"),
}
RECOVERY_TYPES = {
    "completed_result_missing": "补齐有效结果",
    "transient_failure": "异常恢复",
    "handoff_not_picked": "恢复交接",
    "receipt_not_delivered": "补送回执",
}
RECOVERY_LABELS = {
    "queued": "等待处置", "sent": "已通知总控，等待核实",
    "send_failed": "通知失败，等待重试", "delivery_unconfirmed": "送达待确认",
    "recovery_rejected": "恢复请求被拒绝", "progressed": "已观察到进展",
    "recovered": "已核实恢复", "abandoned": "处置已终止", "resolved": "处置已结束",
    "needs_manual": "需人工处理",
}
MONITOR_SCAN_TIMEOUT_SECONDS = 600


def monitor_subject(row):
    work = row["work_ref"] or row["flow"] or row["task_id"]
    return str(work or "未关联工单")


def monitor_recovery_error(row):
    error = row["last_error"] or ""
    if not error:
        return None
    if "Operation not permitted" in error or "Permission denied" in error:
        return "后台进程访问受限，请检查项目目录权限"
    if row["status"] == "delivery_unconfirmed":
        return "通知结果尚未确认"
    return "请查阅处置账本中的错误记录"


def read_monitor(root, now):
    # Do not instantiate Resilience here: the dashboard must not migrate or write its ledger.
    with database(resilience.runtime_directory(root) / "resilience.sqlite") as db:
        meta = dict(db.execute("SELECT key,value FROM meta WHERE key IN ('last_scan_at','last_cycle_at','last_dispatch_status')"))
        alert_counts = dict(db.execute("SELECT status,COUNT(*) FROM alerts GROUP BY status"))
        recovery_counts = dict(db.execute("SELECT status,COUNT(*) FROM recoveries GROUP BY status"))
        open_rows = db.execute("""SELECT a.alert_id,a.task_id,a.work_ref,a.flow,a.kind,a.first_seen_at,a.last_seen_at,w.role
            FROM alerts a LEFT JOIN works w ON w.work_id=a.task_id
            WHERE a.status='open' ORDER BY a.last_seen_at DESC,a.alert_id""").fetchall()
        recovery_rows = db.execute("""SELECT recovery_id,task_id,work_ref,flow,role,kind,status,attempts,
            created_at,last_sent_at,next_attempt_at,next_reminder_at,completed_at,last_error
            FROM recoveries ORDER BY MAX(COALESCE(completed_at,0),COALESCE(last_sent_at,0),created_at) DESC,
            recovery_id LIMIT 20""").fetchall()
    scan_at = harness_at(int(meta["last_scan_at"])) if meta.get("last_scan_at") else None
    cycle_at = harness_at(int(meta["last_cycle_at"])) if meta.get("last_cycle_at") else None
    fresh = recent(scan_at, now, MONITOR_SCAN_TIMEOUT_SECONDS)
    active_count = alert_counts.get("open", 0)
    total = sum(recovery_counts.values())
    pending = sum(recovery_counts.get(status, 0) for status in
                  ("queued", "sent", "send_failed", "delivery_unconfirmed"))
    groups = {}
    for row in open_rows:
        label, severity = MONITOR_ALERT_TYPES.get(row["kind"], ("其他监控告警", "warning"))
        at = harness_at(row["last_seen_at"])
        group = groups.setdefault(row["kind"], {"id": f'monitor-{row["kind"]}', "stage": "monitor",
            "title": label, "severity": severity, "at": at, "items": []})
        role = resilience.ROLE_LABELS.get(row["role"])
        subject = monitor_subject(row)
        group["items"].append({"id": row["alert_id"], "label": f"{subject} · {role}" if role else subject, "at": at,
            "work": row["work_ref"], "flow": row["flow"], "role": row["role"], "code": row["kind"],
            "firstAt": harness_at(row["first_seen_at"])})
    rank = {"critical": 0, "warning": 1, "info": 2}
    alerts = sorted(groups.values(), key=lambda group: (rank[group["severity"]], -len(group["items"])))
    if not fresh:
        alerts.insert(0, status_alert("monitor", "监控巡检超时" if scan_at else "监控巡检尚未确认",
                                      "critical", scan_at, "E01 后台巡检"))
    receipts = []
    for row in recovery_rows:
        at = max(row["completed_at"] or 0, row["last_sent_at"] or 0, row["created_at"])
        next_at = row["next_attempt_at"] if row["status"] in {"queued", "send_failed"} else (
            row["next_reminder_at"] if row["status"] in {"sent", "delivery_unconfirmed"} else None)
        receipts.append({"id": row["recovery_id"], "subject": monitor_subject(row),
                         "role": resilience.ROLE_LABELS.get(row["role"], "待核实"),
                         "work": row["work_ref"], "flow": row["flow"], "code": row["status"],
                         "kind": RECOVERY_TYPES.get(row["kind"], "其他处置"),
                         "status": RECOVERY_LABELS.get(row["status"], "状态待核实"),
                         "attempts": row["attempts"], "at": harness_at(at),
                         "nextAt": harness_at(next_at), "reason": monitor_recovery_error(row)})
    status = "offline" if not fresh else "waiting" if active_count or pending else "ok"
    business = f"{active_count} 条未关闭 · {total} 条处置回执"
    notice = None if fresh else "处置账本为最后一次已保存结果，等待新的成功巡检"
    return {"stage": {"business": business, "businessAt": scan_at, "serviceState": status,
                      "notice": notice, "monitor": {"scanAt": scan_at, "cycleAt": cycle_at,
                        "lastDispatch": {"disabled": "仅巡检", "idle": "无新增待发送处置", "paused": "项目暂停",
                                         **RECOVERY_LABELS}.get(meta.get("last_dispatch_status")),
                        "activeAlerts": active_count, "closedAlerts": alert_counts.get("resolved", 0) + alert_counts.get("closed", 0),
                        "totalReceipts": total, "pendingReceipts": pending,
                        "receiptCounts": [{"label": RECOVERY_LABELS.get(key, "状态待核实"), "count": value}
                                          for key, value in recovery_counts.items()],
                        "receipts": receipts}},
            "alerts": alerts, "events": [],
            "source": source("monitor", "E01 监控与处置", scan_at, "ok" if fresh else "offline",
                             notice or f"最近巡检 · {active_count} 条未关闭告警")}


def snapshot(root, harness_home, analyzer_path, control_mode="running"):
    now = utc_now()
    entries = {}
    for archive_root in archive_roots(root):
        for item in publish_archive.archive_entries(archive_root, include_inputs=True):
            entries.setdefault(item[0]["id"], item)
    archives = sorted(entries.values(), key=lambda item: publish_archive.aware_time(item[0]["receipt"]["verified_at"]),
                      reverse=True)
    archived = {entry["id"] for entry, _, _ in archives}
    readers = {
        "harness": ("DeepSeek Harness", lambda: read_harness(harness_home, root, now, archived)),
        "collector": ("采集调度", lambda: read_collector(root, now)),
        "analysis": ("分析运行器", lambda: read_analyzer(analyzer_path, now)),
        "topics": ("选题池", lambda: read_topics(root, now, control_mode)),
        "publish": ("小红书发布账本", lambda: read_publishing(root)),
        "monitor": ("E01 监控与处置", lambda: read_monitor(root, now)),
    }
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {key: pool.submit(read_part, key, label, read) for key, (label, read) in readers.items()}
        parts = {key: future.result() for key, future in futures.items()}
    harness, collector, analyzer, topics = (parts[key] for key in ("harness", "collector", "analysis", "topics"))
    if control_mode != "running":
        for part, label in ((collector, "采集调度"), (analyzer, "分析运行器")):
            part["source"] = source(part["source"]["id"], label, part["source"].get("at"),
                                    "attention", "项目暂停，正常等待开启")
            part["alerts"] = [alert for alert in part.get("alerts", [])
                              if alert["title"] not in {"采集心跳超时", "分析心跳超时"}]
            stage = part.setdefault("stage", {})
            if control_mode != "pausing":
                stage.update(serviceState="idle", notice="项目暂停")
    if control_mode in {"resetting", "reset_failed"}:
        topics = {**topics, "count": None, "details": None, "alerts": [],
                  "stage": {"business": "重置完成后显示题池", "serviceState": "idle"}}
    current_flow = harness.get("stages", {}).get("control", {}).get("flow")
    collection_flows_by_id = collector.get("flows", {})
    collection_runs = collection_flows_by_id.get(current_flow)
    other_collection_flows = [
        {"id": flow, "runs": runs}
        for flow, runs in collection_flows_by_id.items()
        if flow != current_flow
    ]

    stage_rows = []
    for role, title, _ in ROLES:
        fallback = "unknown" if harness["source"]["state"] == "unavailable" else "missing"
        runtime = harness.get("stages", {}).get(role, {"state": fallback})
        default_business = BUSINESS_PENDING.get(role, "业务数据读取中断")
        row = {
            "id": role, "title": title, "business": default_business,
            **runtime, **parts.get(role, {}).get("stage", {}),
        }
        if role == "publish" and parts["publish"]["source"]["state"] == "unavailable":
            row.update(business="暂时无法读取小红书发布账本", serviceState="unavailable")
        if role == "monitor" and parts["monitor"]["source"]["state"] == "unavailable":
            row.update(business="E01 监控与处置账本暂不可读", serviceState="unavailable")
        if collection_runs and role in {"control", "collector"}:
            row["collectionFlow"] = {"id": current_flow, "runs": collection_runs}
        if other_collection_flows and role == "collector":
            row["otherCollectionFlows"] = other_collection_flows
        if collection_runs and role == "control":
            states = {item["status"] for item in collection_runs}
            if "running" in states:
                row["business"] += " · 采集中"
                row["serviceState"] = "running"
            elif states & {"pending", "waiting"}:
                row["business"] += " · 采集排队中"
                row["serviceState"] = "waiting"
        stage_rows.append(row)

    alerts = [alert for part in parts.values() for alert in part.get("alerts", [])]
    if parts["monitor"]["source"]["state"] == "unavailable":
        alerts.append(status_alert("monitor", "监控账本读取中断", "critical", None, "E01 后台巡检"))
    weekly = None
    if (root / wechat_weekly.CONFIG).is_file():
        try:
            weekly = wechat_weekly.dashboard(root)
            blocked = next((issue for issue in weekly.get("issues", []) if not issue["preview"]
                            and issue["status"] in ("BLOCKED", "RETURNED_FOR_REVISION", "SKIPPED", "EXPIRED")), None)
            overdue = next((issue for issue in weekly.get("issues", [])
                            if not issue["preview"] and issue["status"] == "MANUAL_HANDOFF_READY"
                            and issue.get("deadline") and publish_archive.aware_time(issue["deadline"]) < now), None)
            if overdue:
                alerts.append(status_alert("wechat-weekly", "公众号周刊等待实发反馈", "warning",
                                           overdue["deadline"], overdue["issue_id"]))
            if blocked:
                alerts.append(status_alert("wechat-weekly", "公众号周刊待处置", "warning",
                                           blocked.get("handoff_at") or blocked.get("updated_at"),
                                           blocked.get("reason") or blocked["status"]))
        except (OSError, ValueError, KeyError, TypeError):
            weekly = {"enabled": True, "account_status": "暂时无法读取公众号周刊账本", "issues": []}
    sources = [part["source"] for part in parts.values()]
    events = [entry for part in parts.values() for entry in part.get("events", [])]
    events.sort(key=lambda entry: datetime.fromisoformat(entry["at"]), reverse=True)
    return {
        "application": "content-operations-dashboard", "project": PROJECT,
        "generatedAt": iso(now), "pollSeconds": POLL_SECONDS,
        "stages": stage_rows, "alerts": alerts, "sources": sources, "events": events[:18],
        "trend": collector.get("trend", []), "totals": collector.get("totals"), "sourceHealth": collector.get("health"),
        "topics": topics.get("details"), "publishedArchive": published_archive_rows(archives),
        "wechatWeekly": weekly,
        "metrics": {
            "registered": len(harness["stages"]) if "stages" in harness else None, "planned": len(ROLES),
            "running": sum(row["state"] == "running" for row in stage_rows) if harness["source"]["state"] == "ok" else None,
            "waiting": sum(row["state"] == "waiting" for row in stage_rows) if harness["source"]["state"] == "ok" else None,
            "collectorAlerts": sum(len(group["items"]) for group in collector.get("alerts", []))
                               if collector["source"]["state"] != "unavailable" else None,
            "businessWaiting": sum(row.get("serviceState") == "waiting" for row in stage_rows),
            "topicCount": topics.get("count"), "topicCapacity": topics.get("capacity"),
        },
    }


def archived_topic(root, archive):
    angle = archive.get("angleRef")
    cutoff = archive.get("publishedAt") or archive.get("verifiedAt")
    if not angle or not cutoff:
        return None
    with database(selection.store_root(root) / f"data/selection/{PROJECT}.sqlite") as db:
        row = db.execute("""SELECT s.applied_at, s.pool_revision, a.value AS angle FROM snapshots s,
            json_each(s.state, '$.active') slot, json_each(slot.value, '$.angles') a
            WHERE json_extract(a.value, '$.angle_ref')=? AND julianday(s.applied_at) <= julianday(?)
            ORDER BY s.pool_revision DESC LIMIT 1""", (angle, cutoff)).fetchone()
    if row:
        return {**topic_angle_detail(json.loads(row["angle"])), "enteredAt": row["applied_at"],
                "revision": row["pool_revision"], "historical": True}
    return None


def read_flow_trace(root, home, flow, archive=None):
    if not re.fullmatch(FLOW_ID, flow):
        return None
    topic = None
    if archive:
        try:
            topic = archived_topic(root, archive)
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError):
            pass
    matches = project_bots(home, root)
    roles = {match[0]: role for role, match in matches.items()}
    if not roles:
        return {"steps": [], "plans": [], "topic": topic}
    steps, plans = [], []
    with database(home / "coordination.sqlite") as db:
        records = db.execute("""SELECT parent.bot_id AS sender, child.bot_id AS recipient, child.work_ref,
            child.title, c.status, c.delivery_status, c.created_at, c.delivered_at, c.result_summary
            FROM calls c
            JOIN works parent ON parent.work_id=c.parent_work_id AND parent.bot_id=c.caller_bot_id
            JOIN works child ON child.work_id=c.child_work_id AND child.bot_id=c.callee_bot_id
                             AND child.parent_work_id=parent.work_id
            WHERE parent.workspace_dir=? AND child.workspace_dir=? AND c.visible_scope='direct'
                 AND child.visibility='direct' AND parent.visibility='direct'
                 AND child.privacy_scoped=0 AND parent.privacy_scoped=0 AND child.title GLOB ?
                 AND child.work_ref IS NOT NULL ORDER BY c.created_at DESC LIMIT 100""",
            (str(root), str(root), f"[[]{flow}*"))
        for row in records:
            sender, recipient = roles.get(row["sender"]), roles.get(row["recipient"])
            tag = FLOW_TAG.match(row["title"])
            if not sender or not recipient or not tag or tag[1] != flow:
                continue
            at = harness_at(row["delivered_at"] or row["created_at"])
            work = f'#{row["work_ref"]}'
            label = ("结果未送达" if row["delivery_status"] == "undeliverable" else
                     "结果已回传" if row["status"] == "done" and row["delivery_status"] == "delivered" else
                     WORK_STATES.get(row["status"], "等待回执"))
            steps.append({"from": ROLE_TITLES[sender], "to": ROLE_TITLES[recipient], "work": work,
                          "status": label, "at": at, "role": recipient})
            if sender == "topics" and recipient == "planning":
                plan = planning_receipt(row, root=root, flow=flow)
                if plan:
                    plans.append({**plan, "flow": flow, "work": work, "receivedAt": at, "prior": True})
    return {"steps": steps, "plans": plans, "topic": topic}



def read_signal_page(root, query):
    names = collector_names(root)
    with database(root / "data/collector.db") as db:
        identity = query.get("id", [""])[0]
        fields = """id, title, summary, source_id, canonical_url, source_published_at,
                    first_discovered_at, last_collected_at, content_version"""
        if identity:
            row = db.execute(f"SELECT {fields} FROM raw_signals WHERE project_id=? AND id=?",
                             (PROJECT, int(identity))).fetchone()
            if row is None:
                return None
            versions = db.execute("""SELECT content_version, title, summary, canonical_url, observed_at
                FROM raw_signal_versions WHERE raw_signal_id=? ORDER BY content_version DESC""", (row["id"],))
            return {"item": signal_view(row, names),
                    "versions": [{**dict(v), "canonical_url": topic_source_link(v["canonical_url"])} for v in versions]}
        needle = query.get("q", [""])[0].strip()[:120]
        requested = min(max(int(query.get("page", ["1"])[0]), 1), 100000)
        sort = {"old": "first_discovered_at ASC, id ASC", "title": "title COLLATE NOCASE, id DESC"}.get(
            query.get("sort", [""])[0], "first_discovered_at DESC, id DESC")
        scope = "FROM raw_signals WHERE project_id=? AND (instr(lower(title), lower(?)) OR instr(lower(source_id), lower(?)) OR CAST(id AS TEXT)=?)"
        args = (PROJECT, needle, needle, needle)
        total = db.execute(f"SELECT COUNT(*) {scope}", args).fetchone()[0]
        limit = 12
        page = min(requested, max(1, (total + limit - 1) // limit))
        rows = db.execute(f"SELECT {fields} {scope} ORDER BY {sort} LIMIT ? OFFSET ?", (*args, limit, (page - 1) * limit))
        return {"items": [signal_view(row, names) for row in rows], "total": total, "page": page, "limit": limit}


def signal_view(row, names):
    return {**dict(row), "source": names.get(row["source_id"], row["source_id"]),
            "canonical_url": topic_source_link(row["canonical_url"])}


def read_monitor_details(root):
    names = collector_names(root)
    result = {"health": None, "collectorHistory": None, "monitorHistory": None}
    try:
        with database(root / "data/collector.db") as db:
            health = db.execute("""SELECT source_id, status, last_checked_at, last_success_at, consecutive_failures, error_code
                FROM source_health WHERE project_id=? ORDER BY source_id""", (PROJECT,))
            result["health"] = [{**dict(row), "source": names.get(row["source_id"], row["source_id"])} for row in health]
            history = db.execute("""SELECT source, kind, opened, updated, closed FROM dispatch_alerts
                WHERE project=? AND closed IS NOT NULL ORDER BY closed DESC LIMIT 250""", (PROJECT,))
            result["collectorHistory"] = [
                {"id": f"collector:{row['source']}:{row['kind']}", "source": names.get(row["source"], row["source"]),
                 "stage": "collector", "title": ALERT_TYPES.get(row["kind"], ("其他采集告警", "info"))[0],
                 "severity": ALERT_TYPES.get(row["kind"], ("", "info"))[1], "code": row["kind"],
                 "firstAt": row["opened"], "at": row["updated"], "closedAt": row["closed"]}
                for row in history]
    except (OSError, sqlite3.Error):
        pass
    try:
        with database(resilience.runtime_directory(root) / "resilience.sqlite") as db:
            history = db.execute("""SELECT a.alert_id,a.task_id,a.work_ref,a.flow,a.kind,a.first_seen_at,
                a.last_seen_at,a.resolved_at,a.resolution,w.role
                FROM alerts a LEFT JOIN works w ON w.work_id=a.task_id
                WHERE a.status IN ('resolved','closed') ORDER BY a.resolved_at DESC,a.last_seen_at DESC LIMIT 250""")
            result["monitorHistory"] = [
                {"id": row["alert_id"], "source": monitor_subject(row), "stage": "monitor",
                 "title": MONITOR_ALERT_TYPES.get(row["kind"], ("其他监控告警", "warning"))[0],
                 "severity": MONITOR_ALERT_TYPES.get(row["kind"], ("", "warning"))[1],
                 "code": row["kind"], "work": row["work_ref"], "flow": row["flow"], "role": row["role"],
                 "firstAt": harness_at(row["first_seen_at"]), "at": harness_at(row["last_seen_at"]),
                 "closedAt": harness_at(row["resolved_at"]), "resolution": row["resolution"]}
                for row in history]
    except (OSError, sqlite3.Error):
        pass
    return result


def read_authorized_metrics(root):
    path = root / "data/metric-import/metrics.db"
    if not path.is_file():
        return {"connected": False, "items": []}
    with database(path) as db:
        rows = db.execute("""SELECT payload_json FROM metric_snapshots WHERE namespace='production'
            AND is_current=1 AND version_status='CURRENT' AND window_match='EXACT' AND window_status='COMPLETE'
            ORDER BY created_at DESC LIMIT 500""")
        snapshots = []
        fields = ("snapshot_ref", "platform", "account_id", "object_type", "object_id", "publish_job_id",
                  "platform_content_id", "receipt_ref", "window_rule_version",
                  "target_window", "window_start", "window_end", "source_as_of", "captured_at", "platform_timezone",
                  "organic_paid_scope", "source_type", "source_id")
        for row in rows:
            data = json.loads(row[0])
            if (data.get("project_id") == PROJECT and data.get("mode") == "PRODUCTION"
                    and data.get("synthetic") is False and data.get("source_type") == "AUTHORIZED_EXPORT"):
                metrics = [{key: m.get(key) for key in ("metric_key", "metric_value", "unit", "availability_status",
                           "availability_reason", "definition_version", "native_field_id", "metric_name_native")}
                           for m in data.get("metrics", [])]
                snapshots.append({**{key: data.get(key) for key in fields}, "metrics": metrics})
    return {"connected": True, "items": snapshots}


def read_learning_records(root):
    from opsloop import content_evolution, topic_editorial
    result = {"reviews": None, "strategies": None, "methods": None, "cases": None, "runs": None}
    try:
        path = selection.store_root(root) / topic_editorial.DATABASE
        with database(path) as db:
            reviews = db.execute("""SELECT period,cycle,observed_at,report FROM learning_runs
                ORDER BY observed_at DESC, period DESC LIMIT 60""")
            result["reviews"] = []
            for row in reviews:
                report = json.loads(row["report"])
                result["reviews"].append({"id": f'{row["cycle"]}:{row["period"]}', "period": row["period"],
                    "cycle": row["cycle"], "at": row["observed_at"], "linked": report.get("linked_b04"),
                    "comparable": report.get("comparable_b04"), "strategy": report.get("strategy"),
                    "action": (report.get("trial_evaluation") or report.get("evaluation") or {}).get("action"),
                    "availability": report.get("availability"), "outcomes": (report.get("outcomes") or [])[:30],
                    "patterns": report.get("topic_patterns"), "trial": report.get("trial_evaluation") or report.get("evaluation")})
            strategies = db.execute("""SELECT version,parent,state,created_at,payload FROM strategy_versions
                ORDER BY created_at DESC LIMIT 100""")
            result["strategies"] = [{**{key: row[key] for key in ("version", "parent", "state", "created_at")},
                                     "shifts": json.loads(row["payload"]).get("shifts")}
                                    for row in strategies]
    except (OSError, sqlite3.Error, ValueError, TypeError):
        pass
    try:
        with database(root / content_evolution.STORE / "evolution.sqlite") as db:
            methods = db.execute("""SELECT m.version,m.role,m.parent,m.created,m.candidate,m.assessment,a.version AS active
                FROM methods m LEFT JOIN active a ON a.role=m.role AND a.version=m.version
                ORDER BY m.created DESC LIMIT 100""")
            result["methods"] = []
            for row in methods:
                candidate, assessment = json.loads(row["candidate"]), json.loads(row["assessment"])
                result["methods"].append({"version": row["version"], "role": row["role"], "parent": row["parent"],
                    "at": row["created"], "active": bool(row["active"]), "method": candidate.get("method"),
                    "scope": candidate.get("scope"), "limitations": assessment.get("limitations"),
                    "cases": len(assessment.get("differences") or []), "promoted": assessment.get("promoted"),
                    "differences": assessment.get("differences"), "fixture": assessment.get("fixture_version")})
            result["cases"] = []
            for row in db.execute("SELECT id,role,created,payload FROM records WHERE kind='case' ORDER BY created DESC LIMIT 20"):
                case = json.loads(row["payload"])
                result["cases"].append({"id": row["id"], "role": row["role"], "at": row["created"],
                                        **{key: case.get(key) for key in ("source_title", "source", "weakness", "method",
                                                                       "effect_evidence", "status")}})
            result["runs"] = [dict(row) for row in db.execute(
                "SELECT period,kind,started,status,calls FROM runs ORDER BY started DESC LIMIT 20")]
    except (OSError, sqlite3.Error, ValueError, TypeError):
        pass
    return result


class DashboardServer(ThreadingHTTPServer):
    def __init__(self, address, handler, root, harness_home, analyzer_path):
        super().__init__(address, handler)
        self.inputs = root, harness_home, analyzer_path
        self.refresh_lock = threading.Lock()
        self.latest = None
        self.checked = 0.0
        self.insights_lock = threading.Lock()
        self.insights_cache = {}
        self.actions = ProjectActions(root, analyzer_path, functools.partial(project_harness_busy, harness_home, root))

    def current(self):
        control = self.actions.status()
        with self.refresh_lock:
            if self.latest is None or time.monotonic() - self.checked > 1 or self.latest.get("control") != control:
                self.latest = {**snapshot(*self.inputs, control_mode=control["mode"]), "control": control}
                self.checked = time.monotonic()
            return self.latest

    def insights(self, period):
        with self.insights_lock:
            stored = self.insights_cache.get(period)
            if stored and time.monotonic() - stored[0] < 45:
                return stored[1]
            root, home, _ = self.inputs
            data = self.current()
            current = utc_now()
            interval, previous = operating_insights.windows(current, period)
            publish = next(row for row in data["stages"] if row["id"] == "publish")
            jobs = publish.get("publicationHistory") or []
            attention = operating_insights.publication_attention(jobs, current)
            learning = read_learning_records(root)
            try:
                roles = project_bots(home, root)
                usage = operating_insights.project_usage(home, root, roles, current, period)
                demand = operating_insights.planning_demand(home, root, roles.get("topics"), roles.get("planning"),
                                                           current, data["control"].get("lastResetAt"))
            except (OSError, sqlite3.Error, KeyError, TypeError, ValueError):
                usage, demand = {"available": False, "rows": []}, None
            try:
                metrics = read_authorized_metrics(root)
            except (OSError, sqlite3.Error, KeyError, TypeError, ValueError):
                metrics = {"connected": None, "items": []}
            result = {
                "period": period, "at": iso(current),
                "results": operating_insights.period_results(data, *interval, closed=period == "yesterday"),
                "previous": operating_insights.period_results(data, *previous, closed=period == "yesterday"),
                "today": operating_insights.period_results(data, *operating_insights.windows(current, "today")[0], closed=False),
                "attention": attention, "usage": usage, "metricsConnected": metrics["connected"],
                "accountMetrics": operating_insights.comparable_account_metrics(
                    metrics["items"], *interval, previous, closed=period == "yesterday"),
                "decision": operating_insights.decision_evidence(data, current, attention, learning, demand),
            }
            self.insights_cache[period] = (time.monotonic(), result)
            return result


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, payload, mime, *, cache="no-store", head=False, download_name=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if download_name:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(download_name))
        try:
            self.end_headers()
            if not head:
                self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def do_GET(self):
        self.serve()

    def do_HEAD(self):
        self.serve(head=True)

    def valid_host(self):
        port = self.server.server_port
        return self.headers.get("Host", "").lower() in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def reply_json(self, status, data, head=False):
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
        self.reply(status, body, "application/json; charset=utf-8", head=head)

    def do_POST(self):
        if not self.valid_host() or self.headers.get("Origin") != f'http://{self.headers["Host"]}':
            self.reply_json(403, {"error": "请从本机总看板操作。"})
            return
        action = {"/api/project/pause": "pause", "/api/project/resume": "resume",
                  "/api/project/reset": "reset"}.get(urlsplit(self.path).path)
        if not action:
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if self.headers.get_content_type() != "application/json" or not 0 < size <= 2048:
                raise ValueError()
            self.connection.settimeout(5)
            data = json.loads(self.rfile.read(size))
            password = data["password"]
        except (OSError, ValueError, TypeError, KeyError):
            self.reply_json(400, {"error": "请重新输入管理密码。"})
            return
        try:
            authorized = self.server.actions.authenticate(password)
            if authorized != 200:
                message = "尝试次数过多，请一分钟后再试。" if authorized == 429 else "管理密码错误。"
                self.reply_json(authorized, {"error": message})
                return
            status = self.server.actions.request(action)
            self.reply_json(202 if action == "reset" else 200, {"control": status})
        except ValueError as error:
            self.reply_json(409, {"error": str(error)})
        except (OSError, sqlite3.Error, KeyError):
            self.reply_json(503, {"error": "暂时无法执行，请刷新后重试。"})

    def serve(self, head=False):
        if not self.valid_host():
            self.send_error(403)
            return
        path = urlsplit(self.path).path
        if path == "/api/dashboard/overview":
            data = json.dumps(self.server.current(), ensure_ascii=False, separators=(",", ":")).encode()
            self.reply(200, data, "application/json; charset=utf-8", head=head)
            return
        query = parse_qs(urlsplit(self.path).query)
        if path == "/api/dashboard/operating-insights":
            period = query.get("period", ["today"])[0]
            if period not in operating_insights.PERIODS:
                self.reply_json(400, {"error": "无效的统计周期。"}, head=head)
            else:
                self.reply_json(200, self.server.insights(period), head=head)
            return
        readers = {"/api/dashboard/monitor-details": read_monitor_details,
                   "/api/dashboard/flow-trace": lambda root: self.flow_trace(root, query),
                   "/api/dashboard/learning-records": read_learning_records,
                   "/api/dashboard/authorized-metrics": read_authorized_metrics,
                   "/api/dashboard/signals": lambda root: read_signal_page(root, query)}
        if path in readers:
            try:
                result = readers[path](self.server.inputs[0])
                self.reply_json(200 if result is not None else 404, result if result is not None else
                                {"error": "未找到线索或记录已归档。"}, head=head)
            except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
                self.reply_json(503, {"error": "本机记录暂不可读。"}, head=head)
            return
        if path == "/api/dashboard/xhs-observations":
            self.serve_xhs_observations(head=head)
            return
        if path.startswith("/wechat-weekly/handoff/"):
            self.serve_weekly_handoff(path, head=head)
            return
        if path.startswith("/wechat-weekly/handoff-version/"):
            self.serve_weekly_handoff_version(path, head=head)
            return
        if path.startswith("/wechat-weekly/"):
            self.serve_weekly(path, head=head)
            return
        graphic_match = GRAPHIC_ASSET.fullmatch(path)
        if graphic_match:
            self.serve_graphic(*graphic_match.groups(), head=head)
            return
        video_match = VIDEO_ASSET.fullmatch(path)
        if video_match:
            self.serve_video(video_match[1], head=head)
            return
        archive_match = ARCHIVE_ASSET.fullmatch(path)
        if archive_match:
            self.serve_archive(archive_match[1], int(archive_match[2]), head=head,
                               preview=urlsplit(self.path).query == "preview=1")
            return
        if path == "/api/project/reset-preview":
            try:
                self.reply_json(200, self.server.actions.preview(), head=head)
            except (OSError, ValueError, KeyError, sqlite3.Error):
                self.reply_json(503, {"error": "暂时无法读取清空范围，请稍后再试。"}, head=head)
            return
        name = "index.html" if path == "/" else path.removeprefix("/")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+\.(?:html|json|js|css|ico|png|woff2?)", name):
            self.send_error(404)
            return
        file = APP_DIR / "dist" / name
        if not file.is_file():
            self.send_error(404)
            return
        mime = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        self.reply(200, file.read_bytes(), mime, head=head)

    def flow_trace(self, root, query):
        flow = query.get("flow", [""])[0]
        identity = query.get("archive", [""])[0]
        archive = None
        if publish_archive.DIGEST.fullmatch(identity):
            archive = next((row for row in self.server.current()["publishedArchive"]
                            if row["id"] == identity and row.get("flow") == flow), None)
        return read_flow_trace(root, self.server.inputs[1], flow, archive)

    def serve_xhs_observations(self, *, head=False):
        from opsloop import xhs_creator_metrics
        root = self.server.inputs[0]
        try:
            payload = xhs_creator_metrics.evidence(root=root)
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
            self.reply_json(503, {"error": "小红书受限观察记录暂不可用。"}, head=head)
            return
        items = []
        for raw in payload.get("items") or []:
            if not isinstance(raw, dict):
                continue
            metrics = []
            for metric in raw.get("metrics") or []:
                if not isinstance(metric, dict):
                    continue
                metrics.append({
                    "name": metric.get("native_name"),
                    "value": metric.get("display_text"),
                    "available": not metric.get("unavailable", False),
                    "reason": metric.get("unavailable_reason"),
                })
            flags = raw.get("quality_flags")
            items.append({
                "platform": raw.get("platform"),
                "periodLabel": raw.get("period_label"),
                "periodDays": raw.get("period_days"),
                "windowDisplay": raw.get("window_display"),
                "capturedAt": raw.get("captured_at"),
                "accountId": raw.get("account_id"),
                "bindingStatus": raw.get("account_binding_status"),
                "comparability": raw.get("comparability"),
                "restricted": bool(raw.get("restricted_observation")),
                "mappedToStandard": bool(raw.get("mapped_to_standard_snapshot")),
                "productionEligible": False,
                "authorizedExport": False,
                "notice": raw.get("page_notice"),
                "qualityFlags": flags if isinstance(flags, list) else [],
                "metrics": metrics,
            })
        items.sort(key=lambda item: (item.get("periodDays") or 0, item.get("periodLabel") or ""))
        self.reply_json(200, {
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "available": True,
            "databaseExists": bool(payload.get("exists")),
            "count": len(items),
            "restrictedObservationOnly": True,
            "productionEligible": False,
            "authorizedExport": False,
            "items": items,
        }, head=head)

    def serve_weekly_handoff(self, path, *, head=False):
        from urllib.parse import unquote
        try:
            encoded = path.removeprefix("/wechat-weekly/handoff/").split("/")
            if len(encoded) < 2:
                raise ValueError("交接文件路径无效")
            parts = [unquote(part) for part in encoded]
            issue_id, relative_parts = parts[0], parts[1:]
            payload, mime = weekly_handoff_file(self.server.inputs[0], issue_id, relative_parts)
        except (OSError, ValueError, KeyError, TypeError):
            self.reply_json(404, {"error": "公众号人工交接文件暂不可用"}, head=head)
            return
        self.reply(200, payload, mime, head=head)

    def serve_weekly_handoff_version(self, path, *, head=False):
        from urllib.parse import parse_qs, unquote
        query = parse_qs(urlsplit(self.path).query)
        download = query.get("download") == ["1"]
        try:
            encoded = path.removeprefix("/wechat-weekly/handoff-version/").split("/")
            if len(encoded) < 3:
                raise ValueError("版本交接文件路径无效")
            parts = [unquote(part) for part in encoded]
            issue_id, version_id, relative_parts = parts[0], parts[1], parts[2:]
            payload, mime = weekly_handoff_version_file(
                self.server.inputs[0], issue_id, version_id, relative_parts,
                download=download, original=query.get("original") == ["1"])
        except (OSError, ValueError, KeyError, TypeError):
            self.reply_json(404, {"error": "公众号版本化人工交接文件暂不可用"}, head=head)
            return
        self.reply(200, payload, mime, head=head,
                   download_name=relative_parts[-1] if download else None)

    def serve_weekly(self, path, *, head=False):
        from urllib.parse import unquote
        try:
            _, _, mode, issue, article, filename = path.split("/")
            if mode not in ("issues", "previews") or not re.fullmatch(r"ai-b2b-pilot-wechat-\d{4}-\d{2}-\d{2}", issue):
                raise ValueError("刊期无效")
            if not re.fullmatch(r"article-\d{2}-v[1-3]", article):
                raise ValueError("文章无效")
            filename = unquote(filename)
            if filename not in ("预览.html", "封面.png", "正文.md"):
                raise ValueError("文件无效")
            root = self.server.inputs[0]
            if root.resolve() == LIVE_ROOT.resolve() and (wechat_weekly.RUNTIME / wechat_weekly.CONFIG).exists():
                runtime_folder = wechat_weekly.RUNTIME / wechat_weekly.DATA / mode / issue
                if runtime_folder.is_dir() or mode == "issues":
                    root = wechat_weekly.RUNTIME
            folder = root / wechat_weekly.DATA / mode / issue
            state = wechat_weekly.read(folder / "状态.json")
            if wechat_weekly.handoff_view_mode(state, wechat_weekly.project_gate(root).state()["lastResetAt"]) != "current":
                raise ValueError("刊期已失效")
            manifest = next(item for item in state.get("articles", []) if item["path"] == article)
            if not wechat_weekly.verify_manifest(folder, manifest):
                raise ValueError("文章完整性校验失败")
            payload = (folder / article / filename).read_bytes()
            mime = {"预览.html": "text/html; charset=utf-8", "封面.png": "image/png",
                    "正文.md": "text/plain; charset=utf-8"}[filename]
            self.reply(200, payload, mime, head=head)
        except (OSError, ValueError, KeyError, StopIteration, TypeError):
            self.reply_json(404, {"error": "公众号文章预览暂不可用"}, head=head)

    def serve_graphic(self, ref, asset, *, head=False):
        root, home, _ = self.server.inputs
        try:
            matches = project_bots(home, root)
            with database(home / "coordination.sqlite") as db:
                row = next(iter(graphic_works(db, matches, root, ref)), None)
            if not row or not graphic_available(row, root):
                raise ValueError("成品已作废或不存在")
            flow = FLOW_TAG.match(row["title"])[1]
            package = package_for(root, row, flow, PROJECT)
            if package is None:
                raise ValueError()
            stages = self.server.current()["stages"]
            if not any(item.get("work") == f"#{ref}" and item.get("identity") == package["identity"]
                       for stage in stages if stage["id"] == "article" for item in stage.get("graphicPreviews", [])):
                raise ValueError("成品已超时或退出预览")
            if asset == "text":
                payload = asset_bytes(package["note"])
                mime = "text/plain; charset=utf-8"
            else:
                image = package["images"][int(asset.split("/")[-1]) - 1]
                payload = asset_bytes(image, image=True)
                mime = "image/png" if image[0].suffix.lower() == ".png" else "image/jpeg"
        except (OSError, ValueError, TypeError, IndexError, KeyError, sqlite3.Error):
            self.reply_json(404, {"error": "图文交付文件已作废或暂不可读。"}, head=head)
            return
        self.reply(200, payload, mime, head=head)

    def serve_video(self, ref, *, head=False):
        root, home, _ = self.server.inputs
        try:
            matches = project_bots(home, root)
            with database(home / "coordination.sqlite") as db:
                row = next(iter(graphic_works(db, matches, root, ref, role="video")), None)
            package = video_package(row, root) if row else None
            if package is None:
                raise ValueError()
            if not any(item.get("work") == f"#{ref}" for stage in self.server.current()["stages"]
                       if stage["id"] == "video" for item in stage.get("videoPreviews", [])):
                raise ValueError("成品已超时或退出预览")
            self.download(package["video"][0], head=head)
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
            self.reply_json(404, {"error": "视频成品暂不可读。"}, head=head)

    def serve_archive(self, identity, index, *, head=False, preview=False):
        root, _, _ = self.server.inputs
        for archive_root in archive_roots(root):
            try:
                _, variant, files = publish_archive.read_archive(archive_root, identity)
                base = archive_root / publish_archive.ARCHIVE / identity
                name = list(files)[index]
                path = publish_archive.confined(base, base / "成品" / name)
            except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
                continue
            if preview:
                image = name in (variant.get("card_order") or []) and path.suffix.lower() in IMAGE_SIGNATURES
                note = name == variant.get("note_file") and path.suffix.lower() in {".md", ".txt"}
                if not (image or note):
                    break
                try:
                    size, digest = files[name]
                    if size > (MAX_CARD_BYTES if image else MAX_NOTE_BYTES):
                        break
                    content = asset_bytes((path, size, digest), image=image)
                except (OSError, ValueError, KeyError):
                    break
                mime = mimetypes.guess_type(name)[0] if image else "text/plain; charset=utf-8"
                self.reply(200, content, mime, cache="private, max-age=300", head=head)
            else:
                self.download(path, head=head)
            return
        self.reply_json(404, {"error": "归档文件暂不可读。"}, head=head)

    def download(self, path, *, head):
        with path.open("rb") as source:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(path.name))
            self.send_header("Content-Length", str(path.stat().st_size))
            self.end_headers()
            if not head:
                try:
                    shutil.copyfileobj(source, self.wfile)
                except (BrokenPipeError, ConnectionResetError):
                    pass

    def log_message(self, fmt, *args):
        if len(args) > 1 and str(args[1]).startswith(("4", "5")):
            super().log_message(fmt, *args)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8793)
    parser.add_argument("--project-root", type=Path, default=APP_DIR.parent)
    parser.add_argument("--harness-home", type=Path, default=Path.home() / ".dsh/bot")
    parser.add_argument("--analyzer-db", type=Path, default=Path.home() / "Library/Application Support/ContentAnalyzer/analysis.sqlite")
    args = parser.parse_args()
    with DashboardServer(("127.0.0.1", args.port), Handler, args.project_root.resolve(), args.harness_home,
                         args.analyzer_db) as server:
        print(f"Dashboard http://127.0.0.1:{server.server_port}/", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
