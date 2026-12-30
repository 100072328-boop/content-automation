"""Long-running safeguards: versioned rules, resumable work, and recovery.

The module keeps its own durable ledger. Harness' coordination database is opened
read-only, so a recovery decision can never change the live work queue directly.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import uuid

from . import production_receipt
from .project_control import LIVE_ROOT, PROJECT, PUBLISH_RUNTIME, ProjectGate, read_json

APP_SUPPORT = Path.home() / "Library" / "Application Support"
LIVE_RUNTIME = APP_SUPPORT / "ContentResilience" / PROJECT
DEPLOYED_RULES_ROOT = APP_SUPPORT / "ContentResilience" / "runtime" / "project-rules"
DEFAULT_HOME = Path.home() / ".dsh" / "bot"
STALE_SECONDS = 15 * 60
RETRY_SECONDS = 10 * 60
UNCONFIRMED_GRACE_SECONDS = 30 * 60
REMINDER_INTERVAL_SECONDS = 30 * 60
MAX_RECOVERY_ATTEMPTS = 3
MAX_RECOVERY_REMINDERS = 3
WORK_TTL = timedelta(hours=36)


def production_shortfall(worker, now, reset):
    """Report a missed daily publish target from a fresh production check."""
    selection = read_json(worker / "data/xhs-publish/daily-selection.json", {})
    if (selection.get("status") != "no_qualified_draft" or selection.get("reset") != reset
            or not selection.get("automatic_intake") or selection.get("verified_public") != 0
            or selection.get("reserved") != 0):
        return None
    checked = datetime.fromisoformat(selection["checked_at"])
    deadline = datetime.fromisoformat(selection["fallback_at"])
    if (selection["date"] != now.astimezone(deadline.tzinfo).date().isoformat()
            or not deadline <= checked <= now or now - checked > timedelta(minutes=15)):
        return None
    return {"account": selection["account"], "checked_at": selection["checked_at"],
            "fallback_at": selection["fallback_at"], "remaining": selection["remaining"]}


def uncertain_publications(worker):
    """Surface real submitted jobs that still lack authoritative platform results."""
    for path in sorted((worker / "data/xhs-publish/attempts").glob("xhs-W*.json")):
        if path.name.endswith(".baseline.json"):
            continue
        try:
            receipt = read_json(path, {})
            if (receipt.get("status") == "UNKNOWN" and not receipt.get("archived")
                    and (receipt.get("commit_at") or "publish_submit" in receipt.get("consumed", []))):
                if receipt.get("job_id") != path.stem or not receipt.get("work"):
                    continue
                yield {key: receipt.get(key) for key in ("job_id", "work", "account_id", "attempted_at",
                           "last_checked_at", "reason", "submission_reason", "reconcile_reason")}
        except (OSError, ValueError, AttributeError, TypeError):
            continue


def control_model_errors(home, now, bot_name):
    """Count recent streamed model errors from the Harness diagnostic receipt."""
    path = home / "logs/diagnostics.jsonl"
    counts = {"TIMEOUT": 0, "PI_AI_ERROR": 0}
    since = int((now - timedelta(hours=1)).timestamp() * 1000)
    until = int(now.timestamp() * 1000)
    with path.open("rb") as log:
        tail = max(0, path.stat().st_size - 128 * 1024)
        log.seek(tail)
        if tail:
            log.readline()
        for line in log:
            try:
                record = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            code, at = record.get("code"), record.get("time")
            if (code in counts and type(at) is int and since < at <= until
                    and record.get("bot") == bot_name and record.get("level") == "error"):
                counts[code] += 1
    return counts if sum(counts.values()) >= 3 else None

# These are the states Harness actually uses for work that still needs attention.
# ``paused`` and ``stopping`` are deliberately excluded: they can reflect a human
# decision, so the recovery loop must never turn them into a duplicate work order.
ACTIVE_WORK_STATUSES = ("queued", "running", "waiting", "needs_verification")
ARTIFACT_ROLES = {"article", "video"}

ROLE_KEYWORDS = (
    ("control", ("总控",)), ("monitor", ("监控",)), ("collector", ("采集",)),
    ("analyzer", ("分析",)), ("topics", ("选题",)), ("planning", ("策划",)),
    ("article", ("图文",)), ("video", ("视频",)), ("quality", ("质检",)),
    ("publisher", ("发布",)), ("interaction", ("互动",)), ("data", ("数据",)),
    ("optimization", ("优化",)),
)
ROLE_LABELS = {
    "control": "总控", "monitor": "监控", "collector": "采集", "analyzer": "分析",
    "topics": "选题", "planning": "策划", "article": "图文", "video": "视频",
    "quality": "质检", "publisher": "发布", "interaction": "互动", "data": "数据",
    "optimization": "优化", "shared": "所有 Bot",
}
ROLE_DOCUMENTS = (
    "总控Bot运行指令.md", "监控Bot运行指令.md", "采集Bot使用说明.md",
    "分析Bot批量分析规则.md", "选题Bot使用说明.md", "选题Bot证据核验规则.md",
    "策划交接与36小时线索规则.md", "策划简报自动交图文.md", "正式题池自动交策划.md",
    "策划Bot运行指令.md", "策划Bot策划方法.md",
    "图文Bot运行指令.md", "小红书图文五风格运行规则.md", "小红书AI设计引擎运行规则.md", "图文具象主体结构质量规则.md", "重要新品发布优先规则.md",
    "质检Bot运行指令.md", "发布Bot运行指令.md", "互动Bot运行指令.md",
    "数据Bot运行指令.md", "优化Bot运行指令.md",
)
VISUAL_DOCUMENTS = (
    "图文Bot出图风格方案.md",
    "视觉参考/小红书五风格-v2/先读我.md",
    "视觉参考/小红书五风格-v2/小红书图文Agent-执行规程.md",
    "视觉参考/小红书五风格-v2/风格标签与索引.md",
    "视觉参考/小红书五风格-v2/本地参考清单.json",
    "视觉参考/小红书开放风格-v3/参考清单.json",
)
BUSINESS_PLANS = {
    "article": ("规则和风格确认", "选题与简报核对", "逐图设计", "生图", "排版渲染", "自审修正", "成品清单与回执"),
    "video": ("规则和风格确认", "选题与简报核对", "脚本与分镜", "素材制作", "合成检查", "成品回执"),
    "planning": ("规则确认", "核对合格选题", "撰写内容简报", "自审与交接"),
    "quality": ("规则确认", "读取成品与来源", "核对内容与画面", "形成质检结论", "回传结果"),
    "control": ("规则确认", "核对项目状态", "核对工单与材料", "安排协作", "汇总结论"),
}
INTERNAL_STEPS = {"receive", "execute", "deliver"}
RECOVERABLE_FAULTS = {
    "PI_AI_ERROR_MALFORMED_SSE", "context_limit", "transient_network", "transient_timeout",
}
RECOVERY_STATUSES = (
    "queued", "sent", "send_failed", "recovery_rejected", "delivery_unconfirmed",
    "progressed", "recovered", "abandoned", "resolved", "needs_manual",
)

FLOW = re.compile(r"\[(FLOW-[A-Za-z0-9_-]+)")
ASSIGNMENT = (
    r'["\']?(?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|client[_ -]?secret|'
    r'secret|password|passwd|token|密码|令牌|密钥)["\']?'
    r'(?:\s*(?:[:=：]|为|是)\s*|\s+)'
)
SECRET_LINE = re.compile(
    r"(?i)(" + ASSIGNMENT + r")(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s，。;；}\]\r\n]+)"
)
BEARER = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+")
SENSITIVE_KEY = re.compile(
    r"(?i)(?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|client[_ -]?secret|"
    r"secret|password|passwd|token|密码|令牌|密钥)"
)


def now_ms(value=None):
    if value is None:
        value = datetime.now(timezone.utc)
    elif not isinstance(value, datetime):
        return int(value)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return int(value.timestamp() * 1000)


def time_ms(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1000)


def iso_time(value):
    if value is None:
        return None
    return datetime.fromtimestamp(int(value) / 1000, timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def digest(value):
    if not isinstance(value, bytes):
        value = str(value).encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def short_id(value, length=20):
    return digest(value)[:length]


def normalized(text):
    return re.sub(r"[\s｜|_\-]+", "", str(text or "")).casefold()


def role_for_name(name):
    value = normalized(name)
    for role, words in ROLE_KEYWORDS:
        if any(word.casefold() in value for word in words):
            return role
    return "shared"


def role_for_document(path, root=None):
    path = Path(path)
    if root is not None:
        try:
            relative = (path if path.is_absolute() else Path(root) / path).resolve().relative_to(Path(root).resolve()).as_posix()
        except (ValueError, TypeError):
            relative = path.as_posix()
    else:
        relative = path.as_posix()
    name = path.name
    if name == "AGENTS.md":
        return "shared"
    visual = relative.removeprefix("/")
    if (visual in VISUAL_DOCUMENTS
            or (visual.startswith("视觉参考/小红书五风格-v2/taste/") and name == "TASTE.md")
            or (visual.startswith("视觉参考/小红书开放风格-v3/")
                and path.suffix.lower() in {".md", ".json"})):
        return "article"
    overlap = {
        "策划交接与36小时线索规则.md": "topics,planning",
        "策划简报自动交图文.md": "planning,article,video",
        "正式题池自动交策划.md": "topics,planning",
        "图文具象主体结构质量规则.md": "article,quality,control,planning",
        "重要新品发布优先规则.md": "shared",
    }
    return overlap.get(name) or role_for_name(name)


def redact_secrets(text):
    text = BEARER.sub(lambda match: match.group(1) + "[已隐藏]", str(text or ""))
    return SECRET_LINE.sub(lambda match: match.group(1) + "[已隐藏]", text)


def _redact_value(value):
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if SENSITIVE_KEY.fullmatch(str(key).strip()):
                cleaned[key] = "[已隐藏]"
            else:
                cleaned[key] = _redact_value(item)
        return cleaned
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, str):
        return redact_secrets(value)
    return value


def redact_json(raw):
    if not isinstance(raw, str):
        return encode(_redact_value(raw))
    text = raw.strip()
    if not text:
        return raw
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return redact_secrets(raw)
    return encode(_redact_value(parsed))


def redact_field(value):
    if value is None:
        return None
    text = str(value)
    stripped = text.strip()
    if stripped[:1] in "[{":
        return redact_json(text)
    return redact_secrets(text)


def json_object(raw):
    """Read an optional JSON object without letting legacy data stop a cycle."""
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def atomic_write(path, text):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def timestamp_text(value_ms):
    if value_ms is None:
        return "未记录"
    offset = datetime.now().astimezone().utcoffset()
    return datetime.fromtimestamp(value_ms / 1000, timezone(offset)).strftime("%Y-%m-%d %H:%M:%S")


def runtime_directory(root):
    root = Path(root).resolve()
    return LIVE_RUNTIME if root == LIVE_ROOT.resolve() else root / "data" / "resilience"


def rule_document_paths(root):
    """Return the versioned rule files that belong to one project."""
    root = Path(root).resolve()
    candidates = [root / "AGENTS.md", *(root / name for name in ROLE_DOCUMENTS + VISUAL_DOCUMENTS)]
    candidates.extend(root.glob("视觉参考/小红书五风格-v2/taste/*/TASTE.md"))
    candidates.extend(path for path in (root / "视觉参考/小红书开放风格-v3").rglob("*")
                      if path.is_file() and path.suffix.lower() in {".md", ".json"})
    found = []
    for path in candidates:
        if path.is_file() and path.resolve().is_relative_to(root):
            found.append(path.resolve())
    return sorted(set(found), key=lambda item: item.relative_to(root).as_posix())


def _add_columns(db, table, columns):
    present = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
    for name, declaration in columns:
        if name not in present:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")


class RuleRegistry:
    """Content-fingerprinted rule history with append-only snapshots."""

    def __init__(self, root, database, runtime):
        self.root = Path(root).resolve()
        self.runtime = Path(runtime)
        self.snapshots = self.runtime / "rules"
        self.packets = self.runtime / "rule-packets"
        self.database = Path(database)
        self._ensure_schema()

    @contextmanager
    def connect(self):
        self.database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=30000")
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _ensure_schema(self):
        with self.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS rules (
              rule_id TEXT PRIMARY KEY, title TEXT NOT NULL, role TEXT NOT NULL,
              source_path TEXT NOT NULL UNIQUE, version INTEGER NOT NULL,
              sha256 TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
              last_read_at INTEGER, updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS rule_versions (
              rule_id TEXT NOT NULL, version INTEGER NOT NULL, sha256 TEXT NOT NULL,
              snapshot_path TEXT NOT NULL, captured_at INTEGER NOT NULL,
              PRIMARY KEY(rule_id, version)
            );
            """)

    def _documents(self):
        return rule_document_paths(self.root)

    def sync(self, at=None):
        at = now_ms(at)
        changed, current = [], []
        documents = self._documents()
        with self.connect() as db:
            known_paths = {row["source_path"] for row in db.execute("SELECT source_path FROM rules")}
            for path in documents:
                relative = path.relative_to(self.root).as_posix()
                cleaned = redact_secrets(path.read_text(encoding="utf-8"))
                fingerprint = digest(cleaned)
                role = role_for_document(path, self.root)
                title = relative.removesuffix(".md") if path.name == "TASTE.md" else path.stem
                existing = db.execute("SELECT * FROM rules WHERE source_path=?", (relative,)).fetchone()
                if existing and existing["sha256"] == fingerprint:
                    db.execute("UPDATE rules SET title=?,role=?,active=1,updated_at=? WHERE rule_id=?",
                               (title, role, at, existing["rule_id"]))
                    current.append(self._row(existing["rule_id"], db))
                    continue
                rule_id = existing["rule_id"] if existing else short_id(relative)
                version = int(existing["version"]) + 1 if existing else 1
                snapshot = self.snapshots / rule_id / f"v{version:04d}-{fingerprint[:12]}.md"
                if not snapshot.exists():
                    atomic_write(snapshot, cleaned)
                if existing:
                    db.execute("UPDATE rules SET title=?,role=?,version=?,sha256=?,active=1,updated_at=? WHERE rule_id=?",
                               (title, role, version, fingerprint, at, rule_id))
                else:
                    db.execute("INSERT INTO rules(rule_id,title,role,source_path,version,sha256,active,updated_at) "
                               "VALUES(?,?,?,?,?,?,1,?)", (rule_id, title, role, relative, version, fingerprint, at))
                db.execute("INSERT OR IGNORE INTO rule_versions(rule_id,version,sha256,snapshot_path,captured_at) "
                           "VALUES(?,?,?,?,?)", (rule_id, version, fingerprint, str(snapshot), at))
                changed.append({"rule_id": rule_id, "name": path.name, "version": version, "sha256": fingerprint})
                current.append(self._row(rule_id, db))
            for relative in known_paths - {path.relative_to(self.root).as_posix() for path in documents}:
                db.execute("UPDATE rules SET active=0,updated_at=? WHERE source_path=?", (at, relative))
        return {"changed": changed, "active": len(current), "rules": current}

    def _row(self, rule_id, db):
        row = db.execute("""SELECT r.*,v.snapshot_path FROM rules r
            LEFT JOIN rule_versions v ON v.rule_id=r.rule_id AND v.version=r.version
            WHERE r.rule_id=?""", (rule_id,)).fetchone()
        return dict(row) if row else None

    def list(self, role=None, at=None, mark_read=False):
        if at is not None:
            self.sync(at)
        with self.connect() as db:
            selected = []
            for row in (self._row(item["rule_id"], db) for item in db.execute("SELECT rule_id FROM rules WHERE active=1")):
                roles = row["role"].split(",")
                if role and role not in roles and roles != ["shared"]:
                    continue
                selected.append(row)
            if mark_read and selected:
                db.executemany("UPDATE rules SET last_read_at=? WHERE rule_id=?",
                               [(now_ms(), row["rule_id"]) for row in selected])
        return sorted(selected, key=lambda row: row["source_path"])

    def snapshot(self, rule_id, version=None):
        with self.connect() as db:
            if version is None:
                row = db.execute("""SELECT v.snapshot_path,r.title,r.version,r.sha256,r.role
                  FROM rules r JOIN rule_versions v ON v.rule_id=r.rule_id AND v.version=r.version
                  WHERE r.rule_id=?""", (rule_id,)).fetchone()
            else:
                row = db.execute("""SELECT v.snapshot_path,r.title,v.version,v.sha256,r.role
                  FROM rules r JOIN rule_versions v ON v.rule_id=r.rule_id
                  WHERE r.rule_id=? AND v.version=?""", (rule_id, version)).fetchone()
        if not row:
            raise KeyError("规则不存在")
        return {**dict(row), "content": Path(row["snapshot_path"]).read_text(encoding="utf-8")}

    def history(self, rule_id=None, *, include_content=False):
        with self.connect() as db:
            if rule_id:
                rows = db.execute("""SELECT r.rule_id,r.title,r.role,r.source_path,r.active,
                    v.version,v.sha256,v.snapshot_path,v.captured_at
                    FROM rules r JOIN rule_versions v ON v.rule_id=r.rule_id
                    WHERE r.rule_id=? ORDER BY v.version DESC""", (rule_id,)).fetchall()
            else:
                rows = db.execute("""SELECT r.rule_id,r.title,r.role,r.source_path,r.active,
                    v.version,v.sha256,v.snapshot_path,v.captured_at
                    FROM rules r JOIN rule_versions v ON v.rule_id=r.rule_id
                    ORDER BY r.source_path,v.version DESC""").fetchall()
        result = [dict(row) for row in rows]
        if include_content:
            for row in result:
                row["content"] = Path(row["snapshot_path"]).read_text(encoding="utf-8")
        return result

    def fingerprint(self, role):
        rows = self.list(role)
        return digest("\n".join(f'{row["rule_id"]}:{row["sha256"]}' for row in rows))

    def packet(self, role, *, mark_read=False):
        rows = self.list(role, mark_read=mark_read)
        packet_digest = digest("\n".join(f'{row["rule_id"]}:{row["sha256"]}' for row in rows))
        path = self.packets / f"{role}-{packet_digest[:12]}.md"
        lines = [f"# {ROLE_LABELS.get(role, role)} 当前规则包", "", f"规则集合指纹：{packet_digest}", ""]
        for row in rows:
            lines.extend([f'## {row["title"]}', f'- 版本：v{row["version"]}', f'- 指纹：{row["sha256"]}',
                          f'- 规则来源：{row["source_path"]}', f'- 永久版本：{row["snapshot_path"]}', ""])
        atomic_write(path, "\n".join(lines))
        return {"role": role, "packet": str(path), "fingerprint": packet_digest,
                "rules": [{"rule_id": row["rule_id"], "title": row["title"], "version": row["version"],
                           "sha256": row["sha256"], "snapshot_path": row["snapshot_path"]} for row in rows]}


class Resilience:
    """Durable task checkpoints plus conservative, duplicate-safe recovery."""

    def __init__(self, root=LIVE_ROOT, home=DEFAULT_HOME, runtime=None, rules_root=None):
        self.root = Path(root).resolve()
        self.home = Path(home).expanduser().resolve()
        self.runtime = Path(runtime).resolve() if runtime else runtime_directory(self.root)
        self.runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.database = self.runtime / "resilience.sqlite"
        self._ensure_schema()
        configured_rules = rules_root or os.environ.get("CONTENT_RESILIENCE_RULES_ROOT")
        if configured_rules:
            resolved_rules = Path(configured_rules).expanduser()
        elif self.root == LIVE_ROOT.resolve() and DEPLOYED_RULES_ROOT.is_dir():
            resolved_rules = DEPLOYED_RULES_ROOT
        else:
            resolved_rules = self.root
        self.rules_root = resolved_rules.resolve()
        self.rules = RuleRegistry(self.rules_root, self.database, self.runtime)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=30000")
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _ensure_schema(self):
        with self.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS works (
              work_id TEXT PRIMARY KEY, work_ref TEXT, flow TEXT, bot_id TEXT, role TEXT,
              stage TEXT, title TEXT, status TEXT, created_at INTEGER, updated_at INTEGER,
              result_ref TEXT, result_summary TEXT, error_json TEXT, first_seen_at INTEGER NOT NULL,
              last_seen_at INTEGER NOT NULL, baseline_at INTEGER NOT NULL, recoverable INTEGER NOT NULL DEFAULT 0,
              expires_at INTEGER, reset_boundary TEXT, rule_digest TEXT, resume_note TEXT,
              progress_signature TEXT, progress_detail_json TEXT,
              business_completed INTEGER NOT NULL DEFAULT 0, verification_json TEXT
            );
            CREATE TABLE IF NOT EXISTS steps (
              task_id TEXT NOT NULL, step TEXT NOT NULL, status TEXT NOT NULL, output_ref TEXT,
              input_digest TEXT, idempotency_key TEXT UNIQUE, detail_json TEXT, updated_at INTEGER NOT NULL,
              finished_at INTEGER, PRIMARY KEY(task_id, step)
            );
            CREATE TABLE IF NOT EXISTS intents (
              intent_key TEXT PRIMARY KEY, flow TEXT, stage TEXT NOT NULL, role TEXT NOT NULL,
              title TEXT, status TEXT NOT NULL, created_at INTEGER NOT NULL, consumed_at INTEGER,
              expires_at INTEGER, detail_json TEXT
            );
            CREATE TABLE IF NOT EXISTS alerts (
              alert_id TEXT PRIMARY KEY, task_id TEXT, work_ref TEXT, flow TEXT, kind TEXT NOT NULL,
              status TEXT NOT NULL, first_seen_at INTEGER NOT NULL, last_seen_at INTEGER NOT NULL,
              detail_json TEXT NOT NULL, resolved_at INTEGER, resolution TEXT
            );
            CREATE TABLE IF NOT EXISTS recoveries (
              recovery_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, work_ref TEXT, flow TEXT,
              stage TEXT, role TEXT, kind TEXT NOT NULL, idempotency_key TEXT NOT NULL UNIQUE,
              status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
              last_sent_at INTEGER, next_attempt_at INTEGER, rule_digest TEXT, detail_json TEXT NOT NULL,
              last_error TEXT, completed_at INTEGER, progress_signature TEXT,
              reminders INTEGER NOT NULL DEFAULT 0, next_reminder_at INTEGER,
              failure_count INTEGER NOT NULL DEFAULT 0, pending_reminder INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS works_flow_stage ON works(flow,stage,status);
            CREATE INDEX IF NOT EXISTS alerts_status ON alerts(status,last_seen_at);
            CREATE INDEX IF NOT EXISTS recoveries_status ON recoveries(status,next_attempt_at);
            """)
            _add_columns(db, "works", (
                ("progress_signature", "TEXT"), ("progress_detail_json", "TEXT"),
                ("business_completed", "INTEGER NOT NULL DEFAULT 0"), ("verification_json", "TEXT"),
            ))
            _add_columns(db, "recoveries", (
                ("progress_signature", "TEXT"), ("reminders", "INTEGER NOT NULL DEFAULT 0"),
                ("next_reminder_at", "INTEGER"), ("failure_count", "INTEGER NOT NULL DEFAULT 0"),
                ("pending_reminder", "INTEGER NOT NULL DEFAULT 0"), ("claim_id", "TEXT"),
            ))
            for table, column in (("works", "error_json"), ("works", "result_summary"),
                                  ("works", "result_ref"), ("steps", "detail_json"),
                                  ("steps", "output_ref"), ("alerts", "detail_json"),
                                  ("recoveries", "detail_json"), ("recoveries", "last_error")):
                for row in db.execute(f"SELECT rowid, {column} FROM {table} WHERE {column} IS NOT NULL").fetchall():
                    cleaned = redact_field(row[1])
                    if cleaned != row[1]:
                        db.execute(f"UPDATE {table} SET {column}=? WHERE rowid=?", (cleaned, row[0]))
            db.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('baseline_at',?)", (str(now_ms()),))

    def meta(self, key, default=None):
        with self.connect() as db:
            row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key, value):
        with self.connect() as db:
            db.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (key, str(value)))

    def _mirror_rules_if_possible(self):
        """Refresh the background-readable copy when this process can read the project.

        macOS may deny the background checker access to Desktop.  Rule history must keep
        working in that case, so a permission error simply keeps the last complete copy.
        """
        if self.rules_root == self.root:
            return False
        try:
            documents = rule_document_paths(self.root)
            if not documents:
                return False
            mirrored = {}
            for path in documents:
                relative = path.relative_to(self.root)
                mirrored[relative] = redact_secrets(path.read_text(encoding="utf-8"))
        except (OSError, PermissionError):
            return False
        for relative, text in mirrored.items():
            destination = self.rules_root / relative
            if not destination.is_file() or destination.read_text(encoding="utf-8") != text:
                atomic_write(destination, text)
        for path in self.rules_root.rglob("*"):
            if not path.is_file():
                continue
            relative = path.relative_to(self.rules_root)
            if relative not in mirrored:
                path.unlink(missing_ok=True)
        return True

    def refresh_rules(self, at=None):
        self._mirror_rules_if_possible()
        result = self.rules.sync(at)
        for role in ROLE_LABELS:
            self.rules.packet(role)
        return result

    def _harness_bots(self):
        state = self.home / "state.json"
        if not state.is_file():
            return {}
        data = json.loads(state.read_text(encoding="utf-8"))
        roles = {}
        for bot in data.get("bots", {}).values():
            if not bot.get("workDir") or bot.get("hidden") or bot.get("private"):
                continue
            if Path(bot["workDir"]).expanduser().resolve() != self.root:
                continue
            roles[bot["id"]] = {"role": role_for_name(bot.get("name", "")), "name": bot.get("name", ""),
                                "sessionId": bot.get("sessionId") or bot.get("session_id")}
        return roles

    def _stage(self, role, title):
        return {"topics": "planning_handoff", "planning": "planning", "article": "graphic", "video": "video",
                "quality": "quality", "publisher": "publish", "analyzer": "analysis",
                "collector": "collection"}.get(role, role or "work")

    def _flow_deadlines(self, reset_at, now):
        try:
            from .content_expiry import flow_deadlines
            return {flow: now_ms(value) for flow, value in flow_deadlines(self.root, reset_at).items()}
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, ImportError):
            return {}

    def _record_harness_step(self, db, task_id, step, status, output_ref=None, at=None):
        """Record an internal runner event without inventing business progress.

        Older releases treated Harness' ``done`` flag as a completed execution and
        delivery.  Internal rows may therefore be corrected in place.  Business
        steps recorded by the bots remain append-only through ``record_step``.
        """
        output_ref = redact_field(output_ref)
        db.execute("""INSERT INTO steps(task_id,step,status,output_ref,input_digest,idempotency_key,
                                      detail_json,updated_at,finished_at) VALUES(?,?,?,?,?,?,?,?,?)
          ON CONFLICT(task_id,step) DO UPDATE SET status=excluded.status,
            output_ref=excluded.output_ref,updated_at=excluded.updated_at,
            finished_at=excluded.finished_at
        """, (task_id, step, status, output_ref, None, f"harness:{task_id}:{step}", "{}", at,
              at if status == "done" else None))
    def _business_progress(self, db, task_id):
        """Fingerprint only results the business actually produced.

        Harness progress signatures and receive/execute/deliver bookkeeping are
        intentionally excluded.  A status change in the runner cannot silence a
        recovery reminder when no real task result has appeared.
        """
        rows = db.execute("""SELECT step,status,output_ref,updated_at FROM steps
            WHERE task_id=? ORDER BY step""", (task_id,)).fetchall()
        meaningful = [{"step": row["step"], "status": row["status"],
                       "output": row["output_ref"], "at": row["updated_at"]}
                      for row in rows if row["step"] not in INTERNAL_STEPS]
        return digest(encode({"steps": meaningful}))

    def _substantive_result(self, result_summary, result_ref=None):
        """Reject empty and tautological completion messages from non-artifact roles."""
        text = re.sub(r"[*_`#>\[\](){}|]", " ", str(result_summary or ""))
        text = re.sub(r"\s+", " ", text).strip(" .。:：;；,-—")
        compact = re.sub(r"[\s\W_]+", "", text, flags=re.UNICODE)
        generic = {
            "完成", "已完成", "已处理", "处理完成", "交付完成", "已交付", "可以", "好的",
            "ok", "okay", "done", "completed", "finished", "success", "successful",
        }
        if len(compact) < 8 or compact.casefold() in generic:
            return {"verified": False, "reason": "result_missing_or_empty"}
        letters_or_cjk = sum(1 for char in compact if char.isalnum())
        if letters_or_cjk < 8:
            return {"verified": False, "reason": "result_not_substantive"}
        return {"verified": True, "kind": "business_result",
                "summary_sha256": digest(text), "summary_chars": len(text)}

    def _verify_result(self, role, work_ref, flow, result_summary, result_ref=None):
        """Return a small durable verification receipt for a completed work item."""
        if not result_summary and not result_ref:
            return {"verified": False, "reason": "result_missing_or_empty"}
        if role in ARTIFACT_ROLES:
            media = "video" if role == "video" else "article"
            return production_receipt.verify_receipt(
                self.root, work_ref=work_ref, flow=flow, project=PROJECT,
                result_summary=production_receipt.delivery_result(self.home, result_ref, result_summary), media=media,
            )
        return self._substantive_result(result_summary, result_ref)

    def _scope_block(self, work, project, reset_at, baseline, at, *, respect_pause=True):
        """Return the first reason recovery must stop, in priority order."""
        if respect_pause and project.get("mode") != "running":
            return "project_paused"
        if int(work.get("privacy_scoped") or 0):
            return "privacy_scoped"
        workspace = work.get("workspace_dir")
        if workspace:
            try:
                if Path(workspace).expanduser().resolve() != self.root:
                    return "different_project"
            except (OSError, RuntimeError):
                return "different_project"
        from .graphic_handoff import retired
        if retired(self.root, work.get("flow"), str(work.get("work_ref") or "").lstrip("#")):
            return "retired_work"
        control_fault = self._fault("failed", work.get("error_json"), None)
        if control_fault in {"manual_stopped", "turn_aborted", "permission_error", "quota_exceeded"}:
            return control_fault
        created = int(work.get("created_at") or 0)
        if not created or created < baseline:
            return "before_baseline"
        if reset_at and created <= reset_at:
            return "before_reset"
        if work.get("flow") and work.get("expires_at") is None:
            return "deadline_missing"
        if work.get("expires_at") is not None and at > work["expires_at"]:
            return "expired"
        return None
    def _call_verification(self, call, roles=None):
        """Verify the child's real result before allowing a receipt to be returned."""
        roles = roles if roles is not None else self._harness_bots()
        if call.get("child_status") != "done":
            return {"verified": False, "reason": "child_not_done"}, None
        if int(call.get("child_privacy") or 0):
            return {"verified": False, "reason": "privacy_scoped"}, None
        workspace = call.get("workspace_dir")
        if workspace:
            try:
                if Path(workspace).expanduser().resolve() != self.root:
                    return {"verified": False, "reason": "different_project"}, None
            except (OSError, RuntimeError):
                return {"verified": False, "reason": "different_project"}, None
        combined_error = " ".join(str(value or "") for value in
                                  (call.get("error_json"), call.get("call_error_json")))
        fault = self._fault("failed", combined_error, None)
        if fault in {"manual_stopped", "turn_aborted", "permission_error", "quota_exceeded"}:
            return {"verified": False, "reason": fault}, None
        bot_id = call.get("bot_id") or call.get("callee_bot_id")
        role = roles.get(bot_id, {}).get("role") or role_for_name(bot_id or call.get("title") or "")
        title = call.get("title") or ""
        match = FLOW.search(title)
        flow = match[1] if match else None
        summaries = []
        for candidate in (call.get("call_result_summary"), call.get("result_summary")):
            if candidate and candidate not in summaries:
                summaries.append(candidate)
        result_ref = call.get("call_result_ref") or call.get("result_ref")
        last = {"verified": False, "reason": "result_missing_or_empty"}
        if not summaries:
            return last, {"role": role, "flow": flow, "result_ref": redact_field(result_ref)}
        for summary in summaries:
            last = self._verify_result(role, call.get("work_ref"), flow, summary, result_ref)
            if last.get("verified"):
                break
        return last, {"role": role, "flow": flow, "result_ref": redact_field(result_ref)}
    @staticmethod
    def _fault(status, error_json, result_summary=None):
        if status == "done":
            return None
        raw = " ".join(str(value or "") for value in (error_json, result_summary))
        lower = raw.casefold()
        # Specific recoverable faults take priority over words such as "中止" or
        # "手动停止" that an error message may mention at the same time.
        if any(word in lower for word in ("context_length_exceeded", "context window", "context overflow",
                                           "context limit", "上下文已满", "上下文超限")):
            return "context_limit"
        if any(word in lower for word in ("quota_exceeded", "quota", "额度不足", "额度用完", "余额不足")):
            return "quota_exceeded"
        if any(word in lower for word in ("permission denied", "permission_error", "unauthorized", "forbidden",
                                           "权限不足", "无权限", "认证失败")):
            return "permission_error"
        if "malformed server-sent event json" in lower or "malformed sse" in lower:
            return "PI_AI_ERROR_MALFORMED_SSE"
        if any(word in lower for word in ("temporarily unavailable", "connection reset", "connection aborted",
                                           "network error", "网络异常")):
            return "transient_network"
        if any(word in lower for word in ("gateway timeout", "request timeout", "temporarily timed out", "临时超时")):
            return "transient_timeout"
        if any(word in lower for word in ("turn/aborted", "user_aborted", "用户中止")):
            return "turn_aborted"
        if any(word in lower for word in ("work/stopped", "manual_stop", "人工暂停", "手动停止")):
            return "manual_stopped"
        return "unknown_failure"

    def _finish_intent_recoveries(self, db, intent_key, status, at):
        db.execute("""UPDATE recoveries SET status=?, completed_at=?
            WHERE task_id=? AND kind='handoff_not_picked'
            AND status IN ('queued','sent','send_failed','delivery_unconfirmed')""",
                   (status, at, intent_key))

    def _harness_rows(self, sql, params=()):
        harness = self.home / "coordination.sqlite"
        if not harness.is_file():
            return []
        uri = harness.resolve().as_uri() + "?mode=ro"
        source = sqlite3.connect(uri, uri=True, timeout=4)
        try:
            source.row_factory = sqlite3.Row
            source.execute("BEGIN")
            return [dict(row) for row in source.execute(sql, params).fetchall()]
        finally:
            source.close()

    @staticmethod
    def _table_columns(db, table):
        return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}

    @staticmethod
    def _column(alias, columns, name, fallback="NULL"):
        return f"{alias}.{name}" if name in columns else fallback

    def _harness_connection(self):
        harness = self.home / "coordination.sqlite"
        if not harness.is_file():
            return None
        return sqlite3.connect(harness.resolve().as_uri() + "?mode=ro", uri=True, timeout=4)

    def _harness_call(self, call_id):
        source = self._harness_connection()
        if source is None:
            return None
        try:
            source.row_factory = sqlite3.Row
            call_columns = self._table_columns(source, "calls")
            work_columns = self._table_columns(source, "works")
            def call_field(name):
                return self._column("c", call_columns, name, "NULL")
            def work_field(name, fallback="NULL"):
                return self._column("child", work_columns, name, fallback)
            call_updated = call_field("updated_at") if "updated_at" in call_columns else call_field("created_at")
            child_updated = work_field("updated_at", work_field("created_at"))
            workspace = work_field("workspace_dir")
            privacy = work_field("privacy_scoped", "0")
            row = source.execute(f"""SELECT c.call_id,c.parent_work_id,c.status,c.delivery_status,
                       c.caller_bot_id,c.callee_bot_id,
                       {call_field("result_summary")} AS call_result_summary,
                       {call_field("result_ref")} AS call_result_ref,
                       {call_field("error_json")} AS call_error_json,
                       {call_updated} AS updated_at,
                       child.work_id,child.work_ref,child.title,child.bot_id,
                       {work_field("result_summary")} AS result_summary,
                       {work_field("result_ref")} AS result_ref,
                       {work_field("error_json")} AS error_json,
                       child.status AS child_status,{work_field("created_at")} AS child_created_at,
                       {child_updated} AS child_updated,{workspace} AS workspace_dir,
                       COALESCE({privacy},0) AS child_privacy
                FROM calls c JOIN works child ON child.work_id=c.child_work_id
                WHERE c.call_id=?""", (call_id,)).fetchone()
            return dict(row) if row else None
        finally:
            source.close()

    def _harness_work(self, work_id):
        source = self._harness_connection()
        if source is None:
            return None
        try:
            source.row_factory = sqlite3.Row
            columns = self._table_columns(source, "works")
            selected = []
            for name in ("work_id", "work_ref", "bot_id", "title", "status", "created_at", "updated_at",
                         "result_ref", "result_summary", "error_json", "progress_signature",
                         "workspace_dir", "privacy_scoped"):
                if name in columns:
                    expression = f"COALESCE(privacy_scoped,0) AS privacy_scoped" if name == "privacy_scoped" else name
                    selected.append(expression)
                else:
                    alias = "0" if name == "privacy_scoped" else "NULL"
                    selected.append(f"{alias} AS {name}")
            row = source.execute(f"SELECT {','.join(selected)} FROM works WHERE work_id=?", (work_id,)).fetchone()
            return dict(row) if row else None
        finally:
            source.close()

    def _harness_project_works(self):
        source = self._harness_connection()
        if source is None:
            return []
        try:
            source.row_factory = sqlite3.Row
            columns = self._table_columns(source, "works")
            if "workspace_dir" not in columns:
                return []
            selected = []
            for name in ("work_id", "work_ref", "bot_id", "title", "status", "created_at",
                         "progress_signature", "workspace_dir", "privacy_scoped"):
                if name in columns:
                    expression = "COALESCE(privacy_scoped,0) AS privacy_scoped" if name == "privacy_scoped" else name
                    selected.append(expression)
                else:
                    alias = "0" if name == "privacy_scoped" else "NULL"
                    selected.append(f"{alias} AS {name}")
            rows = source.execute(f"""SELECT {','.join(selected)} FROM works
                WHERE workspace_dir=? AND COALESCE({"privacy_scoped" if "privacy_scoped" in columns else "0"},0)=0""",
                                  (str(self.root),)).fetchall()
            return [dict(row) for row in rows]
        finally:
            source.close()

    def _harness_flows(self, rows, roles=None):
        roles = roles if roles is not None else self._harness_bots()
        result = []
        for row in rows:
            bot = roles.get(row["bot_id"], {"role": role_for_name(row["bot_id"])})
            role = bot["role"]
            match = FLOW.search(row["title"] or "")
            result.append({**row, "role": role, "stage": self._stage(role, row["title"]),
                           "flow": match[1] if match else None})
        return result

    def sync_works(self, at=None):
        at = now_ms(at)
        baseline = int(self.meta("baseline_at", str(at)))
        project = ProjectGate(self.root).state()
        reset_at = time_ms(project.get("lastResetAt")) if project.get("lastResetAt") else None
        roles = self._harness_bots()
        deadlines = self._flow_deadlines(project.get("lastResetAt"), at)
        harness = self.home / "coordination.sqlite"
        if not harness.is_file():
            return {"observed": 0, "reason": "harness_missing"}
        uri = harness.resolve().as_uri() + "?mode=ro"
        observed = 0
        source = sqlite3.connect(uri, uri=True, timeout=4)
        try:
            source.row_factory = sqlite3.Row
            source.execute("BEGIN")
            columns = {row[1] for row in source.execute("PRAGMA table_info(works)")}
            progress_column = ",progress_signature" if "progress_signature" in columns else ",NULL AS progress_signature"
            rows = list(source.execute(f"""SELECT work_id,work_ref,bot_id,title,status,created_at,updated_at,
                    result_ref,result_summary,error_json{progress_column} FROM works
                WHERE workspace_dir=? AND COALESCE(privacy_scoped,0)=0
                  AND work_ref IS NOT NULL AND title IS NOT NULL ORDER BY created_at""", (str(self.root),)))
        finally:
            source.close()
        with self.connect() as db:
            for row in rows:
                bot = roles.get(row["bot_id"], {"role": role_for_name(row["bot_id"]), "name": row["bot_id"]})
                role, stage = bot["role"], self._stage(bot["role"], row["title"])
                match = FLOW.search(row["title"] or "")
                flow = match[1] if match else None
                deadline = deadlines.get(flow) if flow else None
                created = time_ms(row["created_at"]) or 0
                updated = time_ms(row["updated_at"]) or created
                expires = deadline if flow else (created + int(WORK_TTL.total_seconds() * 1000) if created else None)
                reset_old = bool(reset_at and created and created <= reset_at)
                expired = bool(expires and at > expires)
                fault = self._fault(row["status"], row["error_json"], row["result_summary"])
                recoverable = bool(created >= baseline and not reset_old and not expired
                                   and fault in RECOVERABLE_FAULTS and row["status"] == "failed")
                result_ref = redact_field(row["result_ref"])
                result_summary = redact_field(row["result_summary"])
                error_json = redact_field(row["error_json"])
                previous = db.execute("""SELECT business_completed,result_ref,result_summary
                    FROM works WHERE work_id=?""", (row["work_id"],)).fetchone()
                stable_result = bool(previous and previous["business_completed"])
                db.execute("""INSERT INTO works(work_id,work_ref,flow,bot_id,role,stage,title,status,
                    created_at,updated_at,result_ref,result_summary,error_json,first_seen_at,last_seen_at,
                    baseline_at,recoverable,expires_at,reset_boundary,rule_digest,resume_note)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                  ON CONFLICT(work_id) DO UPDATE SET work_ref=excluded.work_ref,flow=excluded.flow,
                    bot_id=excluded.bot_id,role=excluded.role,stage=excluded.stage,title=excluded.title,
                    status=excluded.status,created_at=excluded.created_at,updated_at=excluded.updated_at,
                    result_ref=CASE WHEN works.business_completed=1 THEN works.result_ref
                        ELSE COALESCE(NULLIF(excluded.result_ref,''),works.result_ref) END,
                    result_summary=CASE WHEN works.business_completed=1 THEN works.result_summary
                        ELSE COALESCE(NULLIF(excluded.result_summary,''),works.result_summary) END,
                    error_json=excluded.error_json,last_seen_at=excluded.last_seen_at,
                    recoverable=excluded.recoverable,expires_at=excluded.expires_at,
                    reset_boundary=excluded.reset_boundary,rule_digest=excluded.rule_digest""",
                           (row["work_id"], row["work_ref"], flow, row["bot_id"], role, stage, row["title"],
                            row["status"], created, updated, result_ref, result_summary, error_json,
                            at, at, baseline, int(recoverable), expires, project.get("lastResetAt"),
                            self.rules.fingerprint(role), None))
                if not stable_result:
                    self._record_harness_step(db, row["work_id"], "receive", "done", row["work_ref"], created or at)
                    execution = "done" if row["status"] == "done" else ("failed" if row["status"] in {"failed", "stopped"} else "running")
                    output = result_ref or (f"summary-sha256:{digest(result_summary)[:16]}" if result_summary else None)
                    self._record_harness_step(db, row["work_id"], "execute", execution, output, updated)
                    if row["status"] == "done":
                        self._record_harness_step(db, row["work_id"], "deliver", "done", output, updated)
                stored = db.execute("SELECT business_completed,result_ref,result_summary,verification_json FROM works WHERE work_id=?",
                                    (row["work_id"],)).fetchone()
                eligible_for_verification = bool(
                    created >= baseline and not reset_old
                    and (row["status"] == "done" or stored["business_completed"])
                )
                if eligible_for_verification:
                    # A verified result is a stable receipt.  Later reruns cannot
                    # replace it, but its real files are still re-read below so a
                    # changed or missing artifact always cancels completion.
                    if stored["business_completed"]:
                        effective_summary = stored["result_summary"]
                        effective_ref = stored["result_ref"]
                    else:
                        effective_summary = row["result_summary"] or stored["result_summary"]
                        effective_ref = result_ref or stored["result_ref"]
                    verification = self._verify_result(role, row["work_ref"], flow, effective_summary, effective_ref)
                    clean_verification = _redact_value(verification)
                    completed = 1 if verification.get("verified") else 0
                    if verification.get("unknown") and stored["business_completed"]:
                        # A background permission error cannot invalidate a previously verified
                        # receipt. The next foreground claim rechecks it against real files.
                        completed = 1
                        clean_verification = json_object(stored["verification_json"])
                    progress = self._business_progress(db, row["work_id"])
                    db.execute("""UPDATE works SET business_completed=?,verification_json=?,
                        progress_signature=?,progress_detail_json=? WHERE work_id=?""",
                               (completed, encode(clean_verification), progress,
                                encode({"harness": row["progress_signature"]}), row["work_id"]))
                else:
                    progress = self._business_progress(db, row["work_id"])
                    db.execute("""UPDATE works SET progress_signature=?,progress_detail_json=?
                        WHERE work_id=?""", (progress, encode({"harness": row["progress_signature"]}), row["work_id"]))
                if flow:
                    for intent in db.execute("""SELECT intent_key,flow,stage FROM intents WHERE status='ready'
                            AND stage=? AND flow=? AND created_at<=? ORDER BY created_at DESC""",
                                             (stage, flow, created or at)).fetchall():
                        if intent["flow"] != flow or not intent["flow"] or created < intent["created_at"]:
                            continue
                        db.execute("UPDATE intents SET status='consumed',consumed_at=? WHERE intent_key=?",
                                   (created or at, intent["intent_key"]))
                        self._finish_intent_recoveries(db, intent["intent_key"], "resolved", created or at)
                        break
                observed += 1
        return {"observed": observed, "baseline_at": baseline}
    def register_intent(self, flow, stage, role, title, *, request_id=None, expires_at=None, at=None):
        at = now_ms(at)
        identity = f"{PROJECT}:{flow}:{stage}:{request_id or title}"
        key = short_id(identity, 32)
        expires = time_ms(expires_at) if expires_at is not None else (at + int(WORK_TTL.total_seconds() * 1000))
        with self.connect() as db:
            existing = db.execute("SELECT * FROM intents WHERE intent_key=?", (key,)).fetchone()
            if existing:
                return {"status": existing["status"], "intent_key": key}
            db.execute("""INSERT INTO intents(intent_key,flow,stage,role,title,status,created_at,expires_at,detail_json)
                VALUES(?,?,?,?,?,'ready',?,?,?)""", (key, flow, stage, role, title, at, expires,
                                                        encode({"request_id": request_id})))
        return {"status": "ready", "intent_key": key}

    def _sync_progress_for_task(self, db, task_id):
        row = db.execute("SELECT work_id FROM works WHERE work_id=? OR work_ref=?", (task_id, task_id)).fetchone()
        if not row:
            return
        previous = db.execute("SELECT progress_detail_json FROM works WHERE work_id=?", (row["work_id"],)).fetchone()
        try:
            harness = json.loads(previous[0] or "{}").get("harness")
        except (TypeError, ValueError, sqlite3.Error):
            harness = None
        db.execute("UPDATE works SET progress_signature=? WHERE work_id=?",
                   (self._business_progress(db, row["work_id"]), row["work_id"]))

    def record_step(self, task_id, step, status, *, work_ref=None, output_ref=None,
                    input_digest=None, idempotency_key=None, detail=None, at=None):
        allowed = {"pending", "running", "done", "failed", "blocked", "skipped"}
        if status not in allowed:
            raise ValueError("步骤状态无效")
        at = now_ms(at)
        self.sync_works(at)
        clean_output = redact_field(output_ref)
        clean_detail = _redact_value(detail or {})
        with self.connect() as db:
            lookup = work_ref or task_id
            found = db.execute("""SELECT work_id FROM works WHERE work_ref=? OR work_id=?
                ORDER BY CASE WHEN work_id=? THEN 0 ELSE 1 END, created_at DESC LIMIT 1""",
                               (lookup, lookup, lookup)).fetchone()
            if work_ref and not found:
                return {"status": "not_found", "work": work_ref}
            if found:
                task_id = found["work_id"]
            elif work_ref:
                return {"status": "not_found", "work": work_ref}
            key = idempotency_key or f"{task_id}:{step}:{status}:{clean_output or ''}"
            used = db.execute("SELECT * FROM steps WHERE idempotency_key=?", (key,)).fetchone()
            if used and (used["task_id"], used["step"]) != (task_id, step):
                return {"status": "conflict", "task_id": task_id, "step": step, "reason": "同一请求编号已用于其他步骤"}
            existing = db.execute("SELECT * FROM steps WHERE task_id=? AND step=?", (task_id, step)).fetchone()
            if existing and existing["status"] == "done":
                if status == "done" and (not clean_output or existing["output_ref"] == clean_output):
                    return {"status": "already_done", "task_id": task_id, "step": step,
                            "output_ref": existing["output_ref"]}
                return {"status": "conflict", "task_id": task_id, "step": step,
                        "reason": "已完成步骤不能降级或被另一份结果覆盖"}
            if existing and (existing["status"], existing["output_ref"], existing["input_digest"]) == (status, clean_output, input_digest):
                return {"status": "already_recorded", "task_id": task_id, "step": step}
            db.execute("""INSERT INTO steps(task_id,step,status,output_ref,input_digest,idempotency_key,detail_json,updated_at,finished_at)
                VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(task_id,step) DO UPDATE SET status=excluded.status,
                output_ref=excluded.output_ref,input_digest=excluded.input_digest,idempotency_key=excluded.idempotency_key,
                detail_json=excluded.detail_json,updated_at=excluded.updated_at,finished_at=excluded.finished_at""",
                       (task_id, step, status, clean_output, input_digest, key,
                        encode(clean_detail), at, at if status == "done" else None))
            self._sync_progress_for_task(db, task_id)
        return {"status": "recorded", "task_id": task_id, "step": step}
    def work(self, work_ref):
        self.sync_works()
        with self.connect() as db:
            row = db.execute("SELECT * FROM works WHERE work_ref=? OR work_id=? ORDER BY created_at DESC LIMIT 1",
                             (work_ref, work_ref)).fetchone()
            if not row:
                return {"status": "not_found", "work": work_ref}
            recorded = {item["step"]: dict(item) for item in db.execute("SELECT * FROM steps WHERE task_id=?", (row["work_id"],))}
        plan = list(BUSINESS_PLANS.get(row["role"], ("读取规则与材料", "执行任务", "核对结果", "交付回执")))
        steps = []
        for name in plan:
            item = recorded.get(name)
            steps.append({"step": name, "status": item["status"] if item else "pending",
                          "output_ref": item["output_ref"] if item else None,
                          "updated_at": iso_time(item["updated_at"]) if item else None})
        for name, item in recorded.items():
            if name not in plan and name not in INTERNAL_STEPS:
                steps.append({"step": name, "status": item["status"], "output_ref": item["output_ref"],
                              "updated_at": iso_time(item["updated_at"])})
        done = [item["step"] for item in steps if item["status"] == "done"]
        remaining = [item["step"] for item in steps if item["status"] != "done"]
        return {"status": "found", "work": dict(row), "steps": steps, "done_steps": done,
                "remaining_steps": remaining, "resume_from": remaining[0] if remaining else None,
                "rule_digest": row["rule_digest"]}

    def _alert(self, task_id, work_ref, flow, kind, at, detail, db=None):
        identity = f"{task_id}:{kind}:{detail.get('fault', '')}" if isinstance(detail, dict) else f"{task_id}:{kind}"
        alert_id = short_id(identity, 28)
        with (self.connect() if db is None else nullcontext(db)) as connection:
            connection.execute("""INSERT INTO alerts(alert_id,task_id,work_ref,flow,kind,status,first_seen_at,last_seen_at,detail_json)
              VALUES(?,?,?,?,?,'open',?,?,?) ON CONFLICT(alert_id) DO UPDATE SET status='open',
                last_seen_at=excluded.last_seen_at,detail_json=excluded.detail_json,resolved_at=NULL,resolution=NULL""",
                       (alert_id, task_id, work_ref, flow, kind, at, at, encode(_redact_value(detail))))
        return {"alert_id": alert_id, "task_id": task_id, "work_ref": work_ref, "flow": flow,
                "kind": kind, "detail": detail}

    def _close_missing_alerts(self, current_ids, at, db=None):
        with (self.connect() if db is None else nullcontext(db)) as connection:
            for row in connection.execute("SELECT alert_id FROM alerts WHERE status='open'").fetchall():
                if row["alert_id"] not in current_ids:
                    connection.execute("UPDATE alerts SET status='resolved',resolved_at=?,resolution='condition_cleared' WHERE alert_id=?",
                               (at, row["alert_id"]))

    def _inspect_live_work(self, work_id, roles=None, stored=None):
        """Read one work item live from Harness and verify its current real result."""
        live = self._harness_work(work_id)
        if not live:
            return None
        roles = roles if roles is not None else self._harness_bots()
        bot = roles.get(live.get("bot_id"), {})
        role = bot.get("role") or role_for_name(live.get("bot_id") or live.get("title") or "")
        match = FLOW.search(live.get("title") or "")
        flow = match[1] if match else None
        summary, result_ref = live.get("result_summary") or "", live.get("result_ref")
        if isinstance(stored, (dict, sqlite3.Row)) and stored["business_completed"]:
            summary = stored["result_summary"] or ""
            result_ref = stored["result_ref"]
        verification = self._verify_result(
            role, live.get("work_ref"), flow, summary, result_ref
        )
        return {**live, "role": role, "stage": self._stage(role, live.get("title") or ""),
                "flow": flow, "created_ms": time_ms(live.get("created_at")) if live.get("created_at") else 0,
                "verification": _redact_value(verification)}

    def _live_scope_block(self, live, stored, project, reset_at, baseline, at):
        candidate = dict(stored or {})
        candidate.update(live)
        candidate["created_at"] = live.get("created_ms") or candidate.get("created_at") or 0
        candidate["expires_at"] = stored["expires_at"] if stored is not None else None
        candidate["flow"] = live.get("flow") or candidate.get("flow")
        candidate["error_json"] = live.get("error_json") or candidate.get("error_json")
        return self._scope_block(candidate, project, reset_at, baseline, at)

    def _recovery_for_alert(self, alert, at, project):
        work = alert.get("work")
        if work:
            if alert["kind"] == "completed_without_valid_result":
                return {"task_id": work["work_id"], "work_ref": work.get("work_ref"),
                        "flow": work.get("flow"), "stage": work.get("stage"), "role": work.get("role"),
                        "kind": "completed_result_missing",
                        "key": f"{work['work_id']}:completed_result_missing",
                        "progress_signature": work.get("progress_signature"),
                        "detail": alert["detail"]}
            if work.get("business_completed") or work.get("status") == "done":
                return None
            fault = alert["detail"].get("fault", alert["kind"])
            return {"task_id": work["work_id"], "work_ref": work["work_ref"], "flow": work["flow"],
                    "stage": work["stage"], "role": work["role"], "kind": "transient_failure",
                    "key": f"{work['work_id']}:transient_failure:{fault}:{work['progress_signature']}",
                    "progress_signature": work["progress_signature"], "detail": alert["detail"]}
        intent = alert.get("intent")
        if intent:
            if intent["status"] != "ready":
                return None
            return {"task_id": intent["intent_key"], "work_ref": None, "flow": intent["flow"], "stage": intent["stage"],
                    "role": intent["role"], "kind": "handoff_not_picked",
                    "key": f"{intent['intent_key']}:handoff_not_picked", "progress_signature": None,
                    "detail": alert["detail"]}
        call = alert.get("call")
        if call:
            return {"task_id": call["work_id"], "work_ref": call["work_ref"], "flow": alert["flow"],
                    "stage": "receipt", "role": "control", "kind": "receipt_not_delivered",
                    "key": f"{call['call_id']}:receipt_not_delivered", "progress_signature": None,
                    "detail": alert["detail"]}
        return None
    def _verified_quota_retry(self, work, works, roles):
        """Recognize a later, explicitly linked manual retry with a real business result."""
        ref = str(work["work_ref"] or "").lstrip("#")
        if not re.fullmatch(r"W[0-9]+", ref):
            return None
        link = re.compile(r"^重试[：:].*?重新执行\s+#?" + re.escape(ref) + r"(?![0-9])")
        for candidate in works:
            if candidate["bot_id"] != work["bot_id"] or candidate["status"] != "done":
                continue
            if candidate["created_at"] <= work["updated_at"] or not link.search(candidate["title"] or ""):
                continue
            live = self._inspect_live_work(candidate["work_id"], roles)
            if (not live or live["status"] != "done" or live["privacy_scoped"]
                    or live["workspace_dir"] != str(self.root) or not live["verification"].get("verified")):
                continue
            return {"replacement_work_ref": live["work_ref"], "replacement_work_id": live["work_id"],
                    "verification": live["verification"]}
        return None

    def _settle_transient_recovery(self, db, work, at, status, resolution):
        db.execute("""UPDATE recoveries SET status=?,completed_at=?,pending_reminder=0,
            next_attempt_at=NULL,next_reminder_at=NULL,detail_json=json_set(detail_json,'$.resolution',?)
            WHERE task_id=? AND kind='transient_failure'
            AND status IN ('queued','sent','send_failed','delivery_unconfirmed')""",
                   (status, at, resolution, work["work_id"]))
        db.execute("""UPDATE alerts SET status='resolved',resolved_at=?,resolution=?
            WHERE task_id=? AND kind='transient_failure' AND status='open'""",
                   (at, resolution, work["work_id"]))

    def detect(self, at=None, stale_seconds=STALE_SECONDS):
        at = now_ms(at)
        observation = self.sync_works(at)
        if observation.get("reason") == "harness_missing":
            raise ValueError("Harness 工单账本暂不可读，保留上一次告警结果")
        project = ProjectGate(self.root).state()
        reset_at = time_ms(project.get("lastResetAt")) if project.get("lastResetAt") else None
        baseline = int(self.meta("baseline_at", str(at)))
        roles = self._harness_bots()
        deadlines = self._flow_deadlines(project.get("lastResetAt"), at)
        active = ",".join("?" for _ in ACTIVE_WORK_STATUSES)
        current, recoverable = [], []
        with self.connect() as db:
            works = [dict(row) for row in db.execute("SELECT * FROM works ORDER BY created_at")]
            from . import planning_handoff
            from .graphic_handoff import GRAPHIC_TAG, retired
            from .quality_receipt import REVIEW_TITLE

            def replacement_key(work):
                title = work["title"] or ""
                if work["role"] == "article":
                    tag = GRAPHIC_TAG.match(title)
                    source = None
                elif work["role"] == "quality":
                    tag = REVIEW_TITLE.match(title)
                    source = tag[2] if tag else None
                else:
                    return None
                if tag and tag[1] == work["flow"]:
                    return work["role"], work["bot_id"], work["flow"], source
                return None

            backup_flows = set()
            pool_verified = False
            if project.get("mode") == "running" and any(
                work["role"] == "quality" and work["status"] == "failed" and work["flow"]
                and (work["expires_at"] is None or at <= work["expires_at"])
                for work in works
            ):
                try:
                    _, pool = planning_handoff.live_pool_state(self.root, datetime.fromtimestamp(at / 1000, timezone.utc))
                    if pool is not None:
                        active_flows = {planning_handoff.flow_for(card, project.get("lastResetAt"))
                                        for slot in pool["active"] for card in slot["angles"]}
                        backup_flows = {planning_handoff.flow_for(card, project.get("lastResetAt"))
                                        for slot in pool["backups"] for card in slot["angles"]} - active_flows
                        pool_verified = True
                except (OSError, ValueError, TypeError, AttributeError, KeyError, sqlite3.Error):
                    pass
            replacements = {}
            for candidate in works:
                if candidate["status"] == "done" and (key := replacement_key(candidate)) is not None:
                    replacements[key] = candidate
            for work in works:
                old = (work["created_at"] or 0) < int(work["baseline_at"] or baseline)
                reset_old = bool(reset_at and work["created_at"] and work["created_at"] <= reset_at)
                if old or reset_old:
                    continue
                expires = work["expires_at"]
                if work["flow"] and expires is None:
                    current.append(self._alert(work["work_id"], work["work_ref"], work["flow"],
                                               "flow_deadline_missing", at,
                                               {"message": "找不到原始线索的36小时截止时间，不能自动恢复"}, db=db))
                    continue
                expired = expires is not None and at > expires
                if work["status"] == "done":
                    if expired or project.get("mode") != "running":
                        continue
                    live = self._inspect_live_work(work["work_id"], roles, work)
                    if not live or live.get("privacy_scoped") or live.get("status") != "done":
                        continue
                    scope = self._live_scope_block(live, work, project, reset_at, baseline, at)
                    if scope is not None:
                        continue
                    verification = live["verification"]
                    if self._closed_disposition_matches(db, work, live):
                        continue
                    if verification.get("unknown"):
                        # Absence of permission is not evidence of an invalid result or recovery.
                        # Preserve any existing alert until the next actual foreground inspection.
                        for old_alert in db.execute("""SELECT * FROM alerts WHERE task_id=? AND kind='completed_without_valid_result' AND status='open'""", (work["work_id"],)):
                            current.append({**dict(old_alert), "detail": json_object(old_alert["detail_json"])})
                        continue
                    if verification.get("verified"):
                        db.execute("""UPDATE works SET business_completed=1,verification_json=? WHERE work_id=?""",
                                   (encode(verification), work["work_id"]))
                        continue
                    db.execute("""UPDATE works SET business_completed=0,verification_json=? WHERE work_id=?""",
                               (encode(verification), work["work_id"]))
                    live["progress_signature"] = work["progress_signature"]
                    detail = {"fault": "completed_without_valid_result", "status": "done",
                              "verification": verification, "role": live.get("role"),
                              "title": redact_field(live.get("title")),
                              "result_ref": redact_field(live.get("result_ref"))}
                    alert = self._alert(work["work_id"], work["work_ref"], work["flow"],
                                        "completed_without_valid_result", at, detail, db=db)
                    current.append(alert)
                    recoverable.append({**alert, "work": live})
                    continue
                if expired:
                    continue
                fault = self._fault(work["status"], work["error_json"], work["result_summary"])
                stale = at - int(work["updated_at"] or work["created_at"] or at) >= stale_seconds * 1000
                if work["status"] == "failed" and fault in RECOVERABLE_FAULTS:
                    replacement = replacements.get(replacement_key(work))
                    if (replacement and replacement["created_at"] > work["updated_at"]
                            and not retired(self.root, work["flow"], replacement["work_ref"])):
                        live = self._inspect_live_work(replacement["work_id"], roles, replacement)
                        if (live and live["status"] == "done"
                                and self._live_scope_block(live, replacement, project, reset_at, baseline, at) is None):
                            resolution = "verified_replacement:" + live["work_ref"]
                            fingerprint = self._disposition_fingerprint(replacement, live)
                            if live["verification"].get("verified"):
                                self._settle_transient_recovery(db, work, at, "recovered", resolution)
                                db.execute("""UPDATE alerts SET
                                    detail_json=json_set(detail_json,'$.replacement_fingerprint',?)
                                    WHERE task_id=? AND kind='transient_failure' AND resolution=?""",
                                           (fingerprint, work["work_id"], resolution))
                                continue
                            if live["verification"].get("unknown") and db.execute(
                                """SELECT 1 FROM alerts WHERE task_id=? AND kind='transient_failure'
                                   AND status='resolved' AND resolution=?
                                   AND json_extract(detail_json,'$.replacement_fingerprint')=?""",
                                (work["work_id"], resolution, fingerprint),
                            ).fetchone():
                                continue
                    if work["role"] == "quality":
                        known_backup = work["flow"] in backup_flows
                        if not pool_verified:
                            known_backup = db.execute("""SELECT 1 FROM recoveries
                                WHERE task_id=? AND kind='transient_failure' AND status='abandoned'
                                AND progress_signature IS ?
                                AND json_extract(detail_json,'$.resolution')='topic_in_backup'""",
                                                      (work["work_id"], work["progress_signature"])).fetchone() is not None
                        if known_backup:
                            self._settle_transient_recovery(db, work, at, "abandoned", "topic_in_backup")
                            continue
                    detail = {"fault": fault, "status": work["status"], "error": work["error_json"],
                              "progress_signature": work["progress_signature"]}
                    alert = self._alert(work["work_id"], work["work_ref"], work["flow"], "transient_failure", at, detail, db=db)
                    current.append(alert)
                    if project.get("mode") == "running" and work["recoverable"]:
                        recoverable.append({**alert, "work": work})
                elif work["status"] == "failed":
                    detail = {"fault": fault, "status": work["status"], "error": work["error_json"]}
                    replacement = self._verified_quota_retry(work, works, roles) if fault == "quota_exceeded" else None
                    if replacement:
                        detail["verified_retry"] = replacement
                        db.execute("""UPDATE alerts SET status='resolved',resolved_at=?,resolution=?,detail_json=?
                            WHERE task_id=? AND kind='manual_intervention' AND status='open'""",
                                   (at, "verified_manual_retry", encode(_redact_value(detail)), work["work_id"]))
                        continue
                    current.append(self._alert(work["work_id"], work["work_ref"], work["flow"], "manual_intervention", at, detail, db=db))
                elif work["status"] in ACTIVE_WORK_STATUSES and stale:
                    current.append(self._alert(work["work_id"], work["work_ref"], work["flow"], "work_stalled", at,
                                               {"progress_signature": work["progress_signature"]}, db=db))
            duplicates = db.execute(f"""SELECT flow,stage,COUNT(*) count FROM works
                WHERE status IN ({active}) AND flow IS NOT NULL
                GROUP BY flow,stage HAVING count>1""", ACTIVE_WORK_STATUSES).fetchall()
            for row in duplicates:
                current.append(self._alert(f"duplicate:{row['flow']}:{row['stage']}", None, row["flow"], "duplicate_open_work",
                                           at, {"stage": row["stage"], "count": row["count"]}, db=db))
            for intent in db.execute("SELECT * FROM intents WHERE status='ready'").fetchall():
                if reset_at and intent["created_at"] <= reset_at:
                    db.execute("UPDATE intents SET status='abandoned' WHERE intent_key=?", (intent["intent_key"],))
                    self._finish_intent_recoveries(db, intent["intent_key"], "abandoned", at)
                    continue
                if intent["expires_at"] and at > intent["expires_at"]:
                    db.execute("UPDATE intents SET status='expired' WHERE intent_key=?", (intent["intent_key"],))
                    self._finish_intent_recoveries(db, intent["intent_key"], "abandoned", at)
                    continue
                if at - intent["created_at"] < stale_seconds * 1000:
                    continue
                detail = {"stage": intent["stage"], "role": intent["role"], "title": intent["title"]}
                alert = self._alert(intent["intent_key"], None, intent["flow"], "handoff_not_picked", at, detail, db=db)
                current.append(alert)
                if project.get("mode") == "running":
                    recoverable.append({**alert, "intent": dict(intent)})
            harness = self.home / "coordination.sqlite"
            if harness.is_file():
                uri = harness.resolve().as_uri() + "?mode=ro"
                source = sqlite3.connect(uri, uri=True, timeout=4)
                try:
                    source.row_factory = sqlite3.Row
                    pending = source.execute("""SELECT c.call_id
                        FROM calls c JOIN works child ON child.work_id=c.child_work_id
                        WHERE COALESCE(c.delivery_status,'')!='delivered'
                          AND child.status='done' AND child.workspace_dir=?
                          AND COALESCE(child.privacy_scoped,0)=0""", (str(self.root),)).fetchall()
                finally:
                    source.close()
                for candidate in pending:
                    call = self._harness_call(candidate["call_id"])
                    if not call or call.get("delivery_status") == "delivered":
                        continue
                    child_created = time_ms(call.get("child_created_at")) if call.get("child_created_at") else 0
                    if (not child_created or child_created < baseline
                            or (reset_at and child_created <= reset_at)
                            or at - child_created > WORK_TTL.total_seconds() * 1000):
                        continue
                    live_updated = time_ms(call.get("child_updated") or call.get("updated_at")) or child_created
                    if at - live_updated < stale_seconds * 1000:
                        continue
                    match = FLOW.search(call.get("title") or "")
                    flow = match[1] if match else None
                    deadline = deadlines.get(flow) if flow else (child_created + int(WORK_TTL.total_seconds() * 1000))
                    if deadline is None or at > deadline:
                        continue
                    verification, info = self._call_verification(call, roles)
                    if not verification.get("verified"):
                        continue
                    detail = {"call_id": call["call_id"], "delivery_status": call.get("delivery_status"),
                              "result_ref": redact_field(call.get("result_ref") or call.get("call_result_ref")),
                              "child_work_id": call["work_id"], "child_created_at": child_created,
                              "verification": verification}
                    alert = self._alert(call.get("parent_work_id") or call["work_id"], call.get("work_ref"), flow,
                                        "receipt_not_delivered", at, detail, db=db)
                    current.append(alert)
                    if project.get("mode") == "running":
                        recoverable.append({**alert, "call": call})
            if self.root == LIVE_ROOT and project["mode"] == "running":
                now = datetime.fromtimestamp(at / 1000, timezone.utc)
                try:
                    shortfall = production_shortfall(PUBLISH_RUNTIME, now, project["lastResetAt"])
                    if shortfall:
                        current.append(self._alert("远朔每日精选", None, None, "daily_production_shortfall", at,
                                                   shortfall, db=db))
                except (OSError, KeyError, TypeError, ValueError):
                    pass
                for receipt in uncertain_publications(PUBLISH_RUNTIME):
                    current.append(self._alert(receipt["job_id"], receipt["work"], None,
                                               "publication_uncertain", at, receipt, db=db))
                try:
                    errors = control_model_errors(self.home, now, "跨行业内容总控 Bot")
                    if errors:
                        current.append(self._alert("跨行业内容总控 Bot", None, None, "control_model_errors", at,
                                                   errors, db=db))
                except OSError:
                    pass
            self._close_missing_alerts({item["alert_id"] for item in current}, at, db=db)
            db.execute("""INSERT INTO meta(key,value) VALUES('last_scan_at',?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value""", (str(at),))
        return {"alerts": current, "recoverable": recoverable, "project": project}
    def _revalidate(self, db, item, project, at):
        if project.get("mode") != "running":
            return False
        reset_at = time_ms(project.get("lastResetAt")) if project.get("lastResetAt") else None
        baseline = int(self.meta("baseline_at", "0"))
        active = ",".join("?" for _ in ACTIVE_WORK_STATUSES)
        if item["kind"] in {"transient_failure", "completed_result_missing"}:
            work = db.execute("SELECT * FROM works WHERE work_id=?", (item["task_id"],)).fetchone()
            if not work:
                return False
            live = self._inspect_live_work(work["work_id"], stored=work)
            if not live:
                return False
            scope = self._live_scope_block(live, work, project, reset_at, baseline, at)
            if scope is not None:
                return False
            if item["kind"] == "completed_result_missing":
                if item.get("flow") and db.execute(f"""SELECT 1 FROM works WHERE flow=? AND stage=? AND work_id!=?
                    AND status IN ({active}) LIMIT 1""", (item["flow"], item["stage"], item["task_id"], *ACTIVE_WORK_STATUSES)).fetchone():
                    return False
                return (live.get("status") == "done" and not work["business_completed"]
                        and not live["verification"].get("verified") and not live["verification"].get("unknown"))
            if live.get("status") != "failed":
                return False
            fault = self._fault(live.get("status"), live.get("error_json"), live.get("result_summary"))
            if fault not in RECOVERABLE_FAULTS:
                return False
            if work["progress_signature"] != item.get("progress_signature"):
                return False
            params = (item["flow"], item["stage"], item["task_id"], *ACTIVE_WORK_STATUSES)
            other = db.execute(f"""SELECT 1 FROM works WHERE flow=? AND stage=? AND work_id!=?
                AND status IN ({active}) LIMIT 1""", params).fetchone()
            return other is None
        if item["kind"] == "handoff_not_picked":
            intent = db.execute("SELECT * FROM intents WHERE intent_key=?", (item["task_id"],)).fetchone()
            if not intent or intent["status"] != "ready" or (intent["expires_at"] and at > intent["expires_at"]):
                return False
            if reset_at and intent["created_at"] <= reset_at:
                return False
            return db.execute("SELECT 1 FROM works WHERE flow=? AND stage=? AND created_at>=? LIMIT 1",
                              (intent["flow"], intent["stage"], intent["created_at"])).fetchone() is None
        if item["kind"] == "receipt_not_delivered":
            call_id = item["detail"].get("call_id")
            if not call_id:
                return False
            call = self._harness_call(call_id)
            if not call or call.get("child_status") != "done" or call.get("delivery_status") == "delivered":
                return False
            child_created = time_ms(call.get("child_created_at")) if call.get("child_created_at") else 0
            if (not child_created or child_created < baseline
                    or (reset_at and child_created <= reset_at)
                    or at - child_created > WORK_TTL.total_seconds() * 1000):
                return False
            verification, _info = self._call_verification(call)
            return bool(verification.get("verified"))
        return False
    def prepare_recovery(self, detection, at=None, *, retry_legacy=False):
        at = now_ms(at)
        project = ProjectGate(self.root).state()
        with self.connect() as db:
            if project.get("mode") == "running":
                for alert in detection["recoverable"]:
                    item = self._recovery_for_alert(alert, at, project)
                    if not item or not self._revalidate(db, item, project, at):
                        continue
                    existing = db.execute("SELECT * FROM recoveries WHERE idempotency_key=?", (item["key"],)).fetchone()
                    if existing:
                        if existing["status"] in {"queued", "send_failed"} and existing["failure_count"] >= MAX_RECOVERY_ATTEMPTS:
                            db.execute("UPDATE recoveries SET status='needs_manual',completed_at=? WHERE recovery_id=?",
                                       (at, existing["recovery_id"]))
                        # Only migrate explicit one-shot preset refusals; they failed before the
                        # conversation received anything. Leave the old receipt intact.
                        if not (retry_legacy and existing["status"] == "recovery_rejected"
                                and re.search(r'runs under agent preset "standard", which the one-shot runner does not compose',
                                              existing["last_error"] or "")
                                and existing["attempts"] == 1 and not existing["last_sent_at"]
                                and not existing["reminders"]):
                            continue
                        item["key"] += ":control-pull-v1"
                        if db.execute("SELECT 1 FROM recoveries WHERE idempotency_key=?", (item["key"],)).fetchone():
                            continue
                        item["detail"] = {**item["detail"], "previous_recovery_id": existing["recovery_id"]}
                    busy = db.execute("""SELECT 1 FROM recoveries WHERE task_id=? AND kind=? AND status IN
                        ('queued','sent','send_failed','delivery_unconfirmed') LIMIT 1""", (item["task_id"], item["kind"])).fetchone()
                    if busy:
                        continue
                    db.execute("""INSERT INTO recoveries(recovery_id,task_id,work_ref,flow,stage,role,kind,idempotency_key,
                        status,attempts,failure_count,created_at,next_attempt_at,rule_digest,detail_json,progress_signature)
                        VALUES(?,?,?,?,?,?,?,?,'queued',0,0,?,?,?,?,?)""",
                               (short_id(item["key"], 28), item["task_id"], item["work_ref"], item["flow"], item["stage"],
                                item["role"], item["kind"], item["key"], at, at,
                                self.rules.fingerprint(item["role"] if item["role"] in ROLE_LABELS else "control"),
                                encode(_redact_value(item["detail"])), item.get("progress_signature")))
            self._reconcile_rows(db, at, project)
        return self.recoveries()
    def _reconcile_rows(self, db, at, project):
        if project.get("mode") != "running":
            return
        reset_at = time_ms(project.get("lastResetAt")) if project.get("lastResetAt") else None
        rows = db.execute("""SELECT * FROM recoveries WHERE status IN
            ('queued','sent','send_failed','delivery_unconfirmed')""").fetchall()
        for row in rows:
            if row["kind"] == "handoff_not_picked":
                intent = db.execute("SELECT * FROM intents WHERE intent_key=?", (row["task_id"],)).fetchone()
                if intent:
                    if intent["status"] == "consumed":
                        db.execute("UPDATE recoveries SET status='resolved',completed_at=? WHERE recovery_id=?",
                                   (at, row["recovery_id"]))
                    elif intent["status"] in {"abandoned", "expired"} or (intent["expires_at"] and at > intent["expires_at"]):
                        db.execute("UPDATE recoveries SET status='abandoned',completed_at=? WHERE recovery_id=?",
                                   (at, row["recovery_id"]))
                continue
            work = db.execute("SELECT * FROM works WHERE work_id=?", (row["task_id"],)).fetchone()
            if not work:
                continue
            live = self._inspect_live_work(work["work_id"], stored=work)
            effective_error = (live or {}).get("error_json") or work["error_json"]
            fault = self._fault("failed", effective_error, None)
            if fault in {"manual_stopped", "turn_aborted"}:
                db.execute("UPDATE recoveries SET status='abandoned',completed_at=? WHERE recovery_id=?",
                           (at, row["recovery_id"]))
                continue
            if fault in {"permission_error", "quota_exceeded"}:
                db.execute("""UPDATE recoveries SET status='needs_manual',completed_at=?,
                    pending_reminder=0,next_reminder_at=NULL WHERE recovery_id=?""",
                           (at, row["recovery_id"]))
                continue
            created = ((live or {}).get("created_ms") or work["created_at"] or 0)
            expires = work["expires_at"]
            if expires is None and work["flow"] and live and live.get("flow"):
                expires = self._flow_deadlines(project.get("lastResetAt"), at).get(live["flow"])
            if (reset_at and created and created <= reset_at) or (expires is not None and at > expires):
                db.execute("UPDATE recoveries SET status='abandoned',completed_at=? WHERE recovery_id=?",
                           (at, row["recovery_id"]))
                continue
            if row["kind"] == "receipt_not_delivered":
                call_id = json_object(row["detail_json"]).get("call_id")
                call = self._harness_call(call_id) if call_id else None
                if call and call.get("delivery_status") == "delivered":
                    verification, _info = self._call_verification(call)
                    if verification.get("verified"):
                        db.execute("UPDATE recoveries SET status='recovered',completed_at=? WHERE recovery_id=?",
                                   (at, row["recovery_id"]))
                continue
            if live and live.get("verification", {}).get("verified") and live.get("status") == "done":
                db.execute("UPDATE recoveries SET status='recovered',completed_at=? WHERE recovery_id=?",
                           (at, row["recovery_id"]))
                db.execute("UPDATE works SET business_completed=1,verification_json=? WHERE work_id=?",
                           (encode(live["verification"]), work["work_id"]))
                continue
            if row["progress_signature"]:
                current_progress = self._business_progress(db, work["work_id"])
                if current_progress != row["progress_signature"]:
                    db.execute("UPDATE recoveries SET status='progressed',completed_at=? WHERE recovery_id=?",
                               (at, row["recovery_id"]))
                    continue
            if row["status"] == "send_failed" and row["failure_count"] >= MAX_RECOVERY_ATTEMPTS:
                db.execute("""UPDATE recoveries SET status='needs_manual',completed_at=?,
                    pending_reminder=0,next_reminder_at=NULL WHERE recovery_id=?""",
                           (at, row["recovery_id"]))
            elif (row["status"] in {"sent", "delivery_unconfirmed"}
                  and not row["pending_reminder"] and row["reminders"] >= MAX_RECOVERY_REMINDERS):
                db.execute("UPDATE recoveries SET next_reminder_at=NULL WHERE recovery_id=?", (row["recovery_id"],))
            elif (row["status"] == "delivery_unconfirmed" and row["pending_reminder"]
                  and row["reminders"] >= MAX_RECOVERY_REMINDERS
                  and row["next_reminder_at"] is not None and at >= row["next_reminder_at"]):
                # The final reminder may already have reached the control bot.
                # Retrying forever would be noisy, so surface it for a person after
                # the delivery grace period instead.
                db.execute("""UPDATE recoveries SET status='needs_manual',completed_at=?,
                    pending_reminder=0,next_reminder_at=NULL,last_error=? WHERE recovery_id=?""",
                           (at, "最后一次提醒的送达结果无法确认", row["recovery_id"]))
    def recoveries(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM recoveries ORDER BY created_at DESC LIMIT 100")]

    def alerts(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM alerts ORDER BY last_seen_at DESC LIMIT 100")]

    def _control_session(self):
        for data in self._harness_bots().values():
            if data["role"] == "control" and data.get("sessionId"):
                return data["sessionId"]
        raise ValueError("没有找到项目总控 Bot 的会话")

    def _prompt(self, rows, control_session, reminders=None):
        reminders = set(reminders or ())
        lines = [f"项目 {PROJECT} 自动恢复单。生成时间：{timestamp_text(now_ms())}。"]
        if rows and all(row["recovery_id"] in reminders for row in rows):
            lines.append("这是进度提醒，不要重新派工或重做成品。")
        lines.extend([
            "先运行 python3 -B -m opsloop.project_control status，只有 running 才能处理。",
            "再核对最近重置时间、原始线索36小时截止时间、人工暂停、用户中止、退池、冻结及已有新版工单；任何一项不满足就跳过。",
            "读取当前《图文具象主体结构质量规则.md》，W221 已冻结，禁止恢复或复用。",
            "先读当前规则包和工单断点记录，从第一个未完成步骤继续：",
            "python3 -B -m opsloop.resilience rules --role control --show",
            "用 python3 -B -m opsloop.resilience work <工单号> 查看断点。",
            "已经合格的成品不能重做。补交回执只能使用已有真实成果，必须核对真实文件。",
            "不能相信运行器显示完成、空回执、旧格式回执或口头完成；文件缺失、被改、大小或内容不符都不算完成。",
            "展示或保存时，密码、令牌、密钥等敏感内容必须隐藏。",
            "图文或视频回执核验合格也不能自动发布。",
            "",
        ])
        for row in rows:
            target = row["work_ref"] or row["flow"] or row["task_id"]
            if row["recovery_id"] in reminders:
                lines.append(f"- 进度提醒：{target}｜流程 {row['flow'] or '未标记'}｜阶段 {row['stage']}｜原因为 {row['kind']}")
                lines.append("  此前通知发出后还没有看到真实业务进展，总控是否已收到尚不确定。只核对原工单和断点，不要重复派工、不要重做。")
                continue
            lines.append(f"- {target}｜流程 {row['flow'] or '未标记'}｜阶段 {row['stage']}｜原因 {row['kind']}")
            if row["kind"] == "handoff_not_picked":
                module = {"planning_handoff": "planning_handoff", "graphic": "graphic_handoff",
                          "quality": "quality_handoff"}.get(row["stage"], "resilience")
                suffix = "" if module == "resilience" else " batch"
                lines.append(f"  重新取得同一流程的合格交接项并派给对应 Bot：python3 -B -m opsloop.{module}{suffix}；只处理流程 {row['flow']}。")
            elif row["kind"] == "receipt_not_delivered":
                lines.append("  子工单已有真实成果，只把已有回执交回父工单，禁止重新制作。")
            elif row["kind"] == "completed_result_missing":
                lines.append("  工单显示完成但未通过真实成果核验。只检查、核对并补交已有真实回执，禁止重新制作。")
            else:
                lines.append("  从剩余步骤续接原工单；先核对已有成品，能继续就继续，不能借恢复之名重做已完成部分。")
        return "\n".join(lines)
    def dispatch(self, notifier=None, at=None):
        at = now_ms(at)
        project = ProjectGate(self.root).state()
        if project["mode"] != "running":
            return {"status": "paused", "sent": 0}
        with self.connect() as db:
            self._reconcile_rows(db, at, project)
            initial = [dict(row) for row in db.execute("""SELECT * FROM recoveries WHERE
                status='queued' OR (status='send_failed' AND failure_count<? AND COALESCE(next_attempt_at,0)<=?)
                ORDER BY created_at LIMIT 20""", (MAX_RECOVERY_ATTEMPTS, at))]
            reminders = [dict(row) for row in db.execute("""SELECT * FROM recoveries WHERE
                status IN ('sent','delivery_unconfirmed') AND reminders<?
                AND COALESCE(pending_reminder,0)=1 AND COALESCE(next_reminder_at,0)<=?
                ORDER BY created_at LIMIT 20""", (MAX_RECOVERY_REMINDERS, at))]
            reminders = [row for row in reminders
                         if row["recovery_id"] not in {item["recovery_id"] for item in initial}]
            due = initial + reminders
            if not due:
                return {"status": "idle", "sent": 0, "candidates": 0}
            if notifier is None:
                # Background service cannot open the desktop project or adopt a standard
                # Harness session. The existing scheduled control Bot pulls from this ledger.
                return {"status": "queued", "sent": 0, "candidates": len(due)}
            session_id = self._control_session()
            reminder_ids = {row["recovery_id"] for row in reminders}
            prompt = self._prompt(due, session_id, reminder_ids)
            # Commit the conservative state *before* calling out.  If this process
            # dies mid-send, a later cycle sees "delivery unconfirmed" instead of
            # dispatching the same recovery a second time.
            for row in initial:
                db.execute("""UPDATE recoveries SET status='delivery_unconfirmed',attempts=attempts+1,
                    next_attempt_at=NULL,next_reminder_at=?,pending_reminder=1,last_error=? WHERE recovery_id=?""",
                           (at + UNCONFIRMED_GRACE_SECONDS * 1000, "发送结果待确认", row["recovery_id"]))
            for row in reminders:
                db.execute("""UPDATE recoveries SET status='delivery_unconfirmed',reminders=reminders+1,
                    pending_reminder=1,next_reminder_at=?,last_error=?
                    WHERE recovery_id=?""",
                           (at + UNCONFIRMED_GRACE_SECONDS * 1000, "提醒发送结果待确认", row["recovery_id"]))
            db.commit()
            try:
                result = notifier.send(session_id, prompt)
            except RecoveryRejected as error:
                message = redact_secrets(str(error))[:500]
                for row in due:
                    db.execute("""UPDATE recoveries SET status='recovery_rejected',completed_at=?,last_error=?,
                        next_attempt_at=NULL,next_reminder_at=NULL,pending_reminder=0 WHERE recovery_id=?""",
                               (at, message, row["recovery_id"]))
                return {"status": "recovery_rejected", "sent": 0, "candidates": len(due), "error": message}
            except (TimeoutError, DeliveryUncertain) as error:
                message = redact_secrets(str(error))[:500]
                for row in initial:
                    db.execute("""UPDATE recoveries SET status='delivery_unconfirmed',next_reminder_at=?,
                        pending_reminder=1,last_error=? WHERE recovery_id=?""",
                               (at + UNCONFIRMED_GRACE_SECONDS * 1000, message, row["recovery_id"]))
                for row in reminders:
                    db.execute("""UPDATE recoveries SET pending_reminder=1,next_reminder_at=?,last_error=?
                        WHERE recovery_id=?""",
                               (at + UNCONFIRMED_GRACE_SECONDS * 1000, message, row["recovery_id"]))
                return {"status": "delivery_unconfirmed", "sent": 0, "candidates": len(due), "error": message}
            except Exception as error:
                message = redact_secrets(str(error))[:500]
                for row in initial:
                    failures = row["failure_count"] + 1
                    status = "needs_manual" if failures >= MAX_RECOVERY_ATTEMPTS else "send_failed"
                    db.execute("""UPDATE recoveries SET status=?,failure_count=?,next_attempt_at=?,
                        next_reminder_at=?,pending_reminder=?,last_error=?,
                        completed_at=CASE WHEN ?='needs_manual' THEN ? ELSE completed_at END WHERE recovery_id=?""",
                               (status, failures, at + RETRY_SECONDS * 1000,
                                None if status == "needs_manual" else at + RETRY_SECONDS * 1000,
                                0 if status == "needs_manual" else 1, message, status, at, row["recovery_id"]))
                for row in reminders:
                    failures = row["failure_count"] + 1
                    status = "needs_manual" if failures >= MAX_RECOVERY_ATTEMPTS else row["status"]
                    next_reminder = None if status == "needs_manual" else at + RETRY_SECONDS * 1000
                    db.execute("""UPDATE recoveries SET status=?,failure_count=?,pending_reminder=?,
                        reminders=?,next_reminder_at=?,last_error=?,
                        completed_at=CASE WHEN ?='needs_manual' THEN ? ELSE completed_at END WHERE recovery_id=?""",
                               (status, failures, 0 if status == "needs_manual" else 1,
                                row["reminders"], next_reminder, message, status, at, row["recovery_id"]))
                return {"status": "send_failed", "sent": 0, "candidates": len(due), "error": message}
            for row in initial:
                next_reminder = at + REMINDER_INTERVAL_SECONDS * 1000 if MAX_RECOVERY_REMINDERS > 0 else None
                db.execute("""UPDATE recoveries SET status='sent',last_sent_at=?,next_attempt_at=NULL,
                    next_reminder_at=?,pending_reminder=?,failure_count=0,rule_digest=?,last_error=NULL,
                    progress_signature=COALESCE(progress_signature,?) WHERE recovery_id=?""",
                           (at, next_reminder, 1 if next_reminder is not None else 0,
                            self.rules.fingerprint("control"), row["progress_signature"], row["recovery_id"]))
            for row in reminders:
                count = row["reminders"] + 1
                next_reminder = at + REMINDER_INTERVAL_SECONDS * 1000 if count < MAX_RECOVERY_REMINDERS else None
                db.execute("""UPDATE recoveries SET status='sent',reminders=?,last_sent_at=?,next_reminder_at=?,
                    pending_reminder=?,failure_count=0,rule_digest=?,last_error=NULL WHERE recovery_id=?""",
                           (count, at, next_reminder, 1 if next_reminder is not None else 0,
                            self.rules.fingerprint("control"), row["recovery_id"]))
        return {"status": "sent", "sent": len(due), "candidates": len(due), "notifier_result": result}
    def claim(self, at=None, *, preview=False):
        """Check or claim due recoveries with actual project access; a preview never reserves them."""
        at = now_ms(at)
        # Do not claim on the background mirror: it cannot verify the current project rules.
        if self.root == LIVE_ROOT.resolve():
            (self.root / "AGENTS.md").read_text(encoding="utf-8")
        with (self.runtime / "cycle.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"status": "already_running", "count": 0}
            self.refresh_rules(at)
            detection = self.detect(at)
            self.prepare_recovery(detection, at, retry_legacy=True)
            project = ProjectGate(self.root).state()
            if project.get("mode") != "running":
                return {"status": "paused", "count": 0}
            with self.connect() as db:
                self._reconcile_rows(db, at, project)
                db.execute("INSERT INTO meta(key,value) VALUES('last_claim_at',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(at),))
                candidates = db.execute("""SELECT * FROM recoveries WHERE status='queued'
                    OR (status='send_failed' AND failure_count<? AND COALESCE(next_attempt_at,0)<=?)
                    OR (status IN ('sent','delivery_unconfirmed') AND reminders<?
                        AND pending_reminder=1 AND COALESCE(next_reminder_at,0)<=?)
                    ORDER BY created_at,recovery_id""", (MAX_RECOVERY_ATTEMPTS, at, MAX_RECOVERY_REMINDERS, at)).fetchall()
                due, reminders = [], []
                for row in candidates:
                    item = dict(row)
                    item["detail"] = json_object(item["detail_json"])
                    if not self._revalidate(db, item, project, at):
                        continue
                    due.append(item)
                    if row["status"] in {"sent", "delivery_unconfirmed"}:
                        reminders.append(row["recovery_id"])
                    if len(due) >= 20:
                        break
                if not due:
                    return {"status": "idle", "count": 0}
                if ProjectGate(self.root).state() != project:
                    return {"status": "project_changed", "count": 0}
                if preview:
                    return {"status": "ready", "count": len(due)}
                # Preserve evidence of the actual delivery attempt before writing stdout.
                # If the agent loses the response, wait for a reminder; do not repeat initial delivery.
                claim_id = uuid.uuid4().hex
                for row in due:
                    reminder = row["recovery_id"] in reminders
                    db.execute("""UPDATE recoveries SET status='delivery_unconfirmed',claim_id=?,
                        attempts=attempts+?,reminders=reminders+?,next_attempt_at=NULL,
                        pending_reminder=1,next_reminder_at=?,last_error=? WHERE recovery_id=?""",
                               (claim_id, int(not reminder), int(reminder), at + UNCONFIRMED_GRACE_SECONDS * 1000,
                                "总控领取结果待确认", row["recovery_id"]))
                return {"status": "claimed", "count": len(due), "claim_id": claim_id,
                        "recovery_ids": [row["recovery_id"] for row in due],
                        "instructions": self._prompt(due, self._control_session(), reminders)}

    def acknowledge_claim(self, claim_id, at=None):
        """Receipt of reading the recovery list, never proof that a work recovered."""
        at = now_ms(at)
        if not re.fullmatch(r"[a-f0-9]{32}", claim_id):
            raise ValueError("无效领取编号")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT * FROM recoveries WHERE claim_id=? AND status='delivery_unconfirmed'", (claim_id,)).fetchall()
            if rows:
                db.execute("INSERT INTO meta(key,value) VALUES('last_ack_at',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(at),))
            for row in rows:
                next_at = at + REMINDER_INTERVAL_SECONDS * 1000 if row["reminders"] < MAX_RECOVERY_REMINDERS else None
                db.execute("""UPDATE recoveries SET status='sent',last_sent_at=?,next_reminder_at=?,
                    pending_reminder=?,failure_count=0,last_error=NULL WHERE recovery_id=? AND claim_id=?""",
                           (at, next_at, int(next_at is not None), row["recovery_id"], claim_id))
            return {"status": "acknowledged" if rows else "no_pending_claim", "count": len(rows)}

    @staticmethod
    def _disposition_fingerprint(work, live):
        return digest(encode({"status": live.get("status"), "result_summary": redact_field(live.get("result_summary")),
                              "result_ref": redact_field(live.get("result_ref")), "progress": work["progress_signature"]}))

    def _closed_disposition_matches(self, db, work, live):
        if live.get("verification", {}).get("verified"):
            return False
        fingerprint = self._disposition_fingerprint(work, live)
        for row in db.execute("""SELECT detail_json FROM recoveries WHERE task_id=?
                AND kind='completed_result_missing' AND status='abandoned'""", (work["work_id"],)):
            disposition = json_object(row["detail_json"]).get("disposition", {})
            if disposition.get("fingerprint") == fingerprint:
                return True
        return False

    def close_recovery(self, claim_id, work_ref, reason, evidence, at=None):
        """Persist the control Bot's verified decision to end an obsolete work, not its recovery."""
        at = now_ms(at)
        if reason not in {"expired", "withdrawn", "superseded", "frozen"} or not evidence.strip():
            raise ValueError("终止原因或核验依据缺失")
        if not re.fullmatch(r"[a-f0-9]{32}", claim_id):
            raise ValueError("无效领取编号")
        project = ProjectGate(self.root).state()
        if project.get("mode") != "running":
            return {"status": "paused", "work": work_ref}
        self.sync_works(at)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT * FROM recoveries WHERE claim_id=? AND work_ref=?
                AND kind='completed_result_missing' AND status='sent'""", (claim_id, work_ref)).fetchone()
            if not row:
                return {"status": "no_acknowledged_recovery", "work": work_ref}
            work = db.execute("SELECT * FROM works WHERE work_id=?", (row["task_id"],)).fetchone()
            live = self._inspect_live_work(row["task_id"], stored=work) if work else None
            if (not live or live.get("status") != "done" or live["verification"].get("unknown")
                    or live["verification"].get("verified") or work["progress_signature"] != row["progress_signature"]):
                return {"status": "needs_current_verification", "work": work_ref}
            if ProjectGate(self.root).state() != project:
                return {"status": "project_changed", "work": work_ref}
            detail = json_object(row["detail_json"])
            detail["disposition"] = {"reason": reason, "evidence": redact_secrets(evidence)[:1000],
                                     "fingerprint": self._disposition_fingerprint(work, live), "recorded_at": at}
            db.execute("""UPDATE recoveries SET status='abandoned',completed_at=?,pending_reminder=0,
                next_reminder_at=NULL,next_attempt_at=NULL,detail_json=? WHERE recovery_id=?""",
                       (at, encode(detail), row["recovery_id"]))
            db.execute("""UPDATE alerts SET status='closed',resolved_at=?,resolution=? WHERE task_id=?
                AND kind='completed_without_valid_result' AND status='open'""", (at, "disposition:" + reason, row["task_id"]))
            return {"status": "closed", "work": work_ref, "reason": reason, "recovery_id": row["recovery_id"]}

    def cycle(self, at=None, *, dispatch_allowed=False, notifier=None, stale_seconds=STALE_SECONDS):
        at = now_ms(at)
        with (self.runtime / "cycle.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"status": "already_running", "at": iso_time(at)}
            self.refresh_rules(at)
            detection = self.detect(at, stale_seconds)
            self.prepare_recovery(detection, at)
            dispatch = ({"status": "disabled", "sent": 0} if not dispatch_allowed else self.dispatch(notifier, at))
            with self.connect() as db:
                counts = {status: db.execute("SELECT COUNT(*) FROM recoveries WHERE status=?", (status,)).fetchone()[0]
                          for status in RECOVERY_STATUSES}
                db.executemany("""INSERT INTO meta(key,value) VALUES(?,?)
                    ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                    [("last_cycle_at", str(at)), ("last_dispatch_status", dispatch["status"])])
            return {"status": "ok", "at": iso_time(at), "project": detection["project"]["mode"],
                    "alerts": len(detection["alerts"]), "recoverable": len(detection["recoverable"]),
                    "dispatch": dispatch, "recovery_counts": counts}

    def status(self):
        self.sync_works()
        project = ProjectGate(self.root).state()
        with self.connect() as db:
            active_alerts = db.execute("SELECT COUNT(*) FROM alerts WHERE status='open'").fetchone()[0]
            pending = db.execute("SELECT COUNT(*) FROM recoveries WHERE status IN ('queued','sent','send_failed','delivery_unconfirmed')").fetchone()[0]
            works = db.execute("SELECT COUNT(*) FROM works").fetchone()[0]
            counts = {status: db.execute("SELECT COUNT(*) FROM recoveries WHERE status=?", (status,)).fetchone()[0]
                      for status in RECOVERY_STATUSES}
        return {"project": project["mode"], "works": works, "active_alerts": active_alerts,
                "pending_recoveries": pending, "recovery_counts": counts, "database": str(self.database),
                "baseline_at": iso_time(int(self.meta("baseline_at", "0")))}


class DeliveryUncertain(RuntimeError):
    """The command may have reached the control bot, so it must not be sent again."""


class RecoveryRejected(RuntimeError):
    """The control bot explicitly did not accept the recovery request."""


def _json_print(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description="规则版本、任务断点与异常恢复")
    sub = parser.add_subparsers(dest="action", required=True)
    cycle = sub.add_parser("cycle")
    cycle.add_argument("--dispatch", action="store_true", help="将符合条件的异常排队，等待总控定时领取")
    sub.add_parser("status")
    sub.add_parser("claim", help="总控 Bot 领取待处置恢复单（从项目本地执行）")
    ack = sub.add_parser("ack", help="确认已收到领取结果，不代表业务恢复")
    ack.add_argument("claim_id")
    close = sub.add_parser("close-recovery", help="总控依据真实证据终止已签收的无效旧工单")
    close.add_argument("claim_id")
    close.add_argument("work_ref")
    close.add_argument("--reason", required=True, choices=("expired", "withdrawn", "superseded", "frozen"))
    close.add_argument("--evidence", required=True)
    sub.add_parser("sync-rules")
    rules = sub.add_parser("rules")
    rules.add_argument("--role", default=None, choices=sorted(ROLE_LABELS))
    rules.add_argument("--show", action="store_true", help="显示规则包关联的现行原文")
    rules.add_argument("--history", action="store_true", help="查看历史版本")
    rules.add_argument("--version", type=int, help="指定要查看的版本号")
    rules.add_argument("--rule", help="按规则 ID 查询")
    work = sub.add_parser("work")
    work.add_argument("work_ref")
    step = sub.add_parser("step")
    step.add_argument("--work")
    step.add_argument("--task")
    step.add_argument("--name", required=True)
    step.add_argument("--status", required=True)
    step.add_argument("--output-ref")
    step.add_argument("--input-digest")
    step.add_argument("--idempotency-key")
    sub.add_parser("alerts")
    sub.add_parser("recoveries")
    args = parser.parse_args(argv)
    engine = Resilience()
    try:
        if args.action == "cycle":
            result = engine.cycle(dispatch_allowed=args.dispatch)
        elif args.action == "status":
            result = engine.status()
        elif args.action == "claim":
            result = engine.claim()
        elif args.action == "ack":
            result = engine.acknowledge_claim(args.claim_id)
        elif args.action == "close-recovery":
            result = engine.close_recovery(args.claim_id, args.work_ref, args.reason, args.evidence)
        elif args.action == "sync-rules":
            result = engine.refresh_rules()
        elif args.action == "rules":
            engine.refresh_rules()
            if args.history and (args.show or args.version is not None):
                _json_print({"status": "blocked", "reason": "--history 不能和 --show 或 --version 一起使用"})
                return 2
            if args.history and args.role:
                _json_print({"status": "blocked", "reason": "--history 不能和 --role 一起使用"})
                return 2
            if args.version is not None and not args.rule:
                _json_print({"status": "blocked", "reason": "--version 需要同时指定 --rule"})
                return 2
            if args.version is not None and args.show:
                _json_print({"status": "blocked", "reason": "--version 不能和 --show 一起使用"})
                return 2
            if args.rule and (args.role or args.show):
                _json_print({"status": "blocked", "reason": "--rule 不能和 --role 或 --show 一起使用"})
                return 2
            if args.history:
                result = {"status": "history", "versions": engine.rules.history(args.rule)}
            elif args.version is not None:
                result = {"status": "snapshot", **engine.rules.snapshot(args.rule, args.version)}
            elif args.rule:
                result = {"status": "snapshot", **engine.rules.snapshot(args.rule)}
            else:
                role = args.role or "control"
                packet = engine.rules.packet(role, mark_read=args.show)
                result = packet
                if args.show:
                    result["documents"] = [engine.rules.snapshot(item["rule_id"]) for item in packet["rules"]]
        elif args.action == "work":
            result = engine.work(args.work_ref)
        elif args.action == "step":
            if not args.work and not args.task:
                parser.error("step 需要 --work 或 --task")
            result = engine.record_step(args.task or args.work, args.name, args.status, work_ref=args.work,
                                        output_ref=args.output_ref, input_digest=args.input_digest,
                                        idempotency_key=args.idempotency_key)
        elif args.action == "alerts":
            result = {"alerts": engine.alerts()}
        else:
            result = {"recoveries": engine.recoveries()}
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        _json_print({"status": "blocked", "reason": str(error)})
        return 2
    _json_print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
