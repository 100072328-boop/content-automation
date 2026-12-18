"""Long-running safeguards: versioned rules, resumable work, and recovery.

This module keeps its own durable ledger.  Harness' coordination database is
read read-only so a recovery decision can never damage the live work queue.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile

from .project_control import LIVE_ROOT, PROJECT, ProjectGate, timestamp

APP_SUPPORT = Path.home() / "Library" / "Application Support"
LIVE_RUNTIME = APP_SUPPORT / "ContentResilience" / PROJECT
DEFAULT_HOME = Path.home() / ".dsh" / "bot"
DEFAULT_DSH = Path("/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh")
STALE_SECONDS = 15 * 60
RETRY_SECONDS = 10 * 60
MAX_RECOVERY_ATTEMPTS = 3
WORK_TTL = timedelta(hours=36)

ROLE_KEYWORDS = (
    ("control", ("总控",)),
    ("monitor", ("监控",)),
    ("collector", ("采集",)),
    ("analyzer", ("分析",)),
    ("topics", ("选题",)),
    ("planning", ("策划",)),
    ("article", ("图文",)),
    ("video", ("视频",)),
    ("quality", ("质检",)),
    ("publisher", ("发布",)),
    ("interaction", ("互动",)),
    ("data", ("数据",)),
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
    "图文Bot运行指令.md", "小红书图文五风格运行规则.md", "重要新品发布优先规则.md",
    "质检Bot运行指令.md", "发布Bot运行指令.md", "互动Bot运行指令.md",
    "数据Bot运行指令.md", "优化Bot运行指令.md",
)
FLOW = re.compile(r"\[(FLOW-[A-Za-z0-9_-]+)")
SECRET_LINE = re.compile(
    r"(?i)((?:api[_ -]?key|access[_ -]?token|secret|password|令牌|密码)\s*[:=：]\s*)[^\s，。;；]+"
)
BEARER = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+")


def now_ms(value=None):
    if value is None:
        value = datetime.now(timezone.utc)
    elif isinstance(value, datetime):
        pass
    else:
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


def role_for_document(path):
    name = Path(path).name
    if name == "AGENTS.md":
        return "shared"
    and_overlap = {
        "策划交接与36小时线索规则.md": "topics,planning",
        "策划简报自动交图文.md": "planning,article,video",
        "正式题池自动交策划.md": "topics,planning",
        "重要新品发布优先规则.md": "shared",
    }
    if name in and_overlap:
        return and_overlap[name]
    role = role_for_name(name)
    return role


def redact_secrets(text):
    text = BEARER.sub(lambda match: match.group(1) + "[已隐藏]", text)
    return SECRET_LINE.sub(lambda match: match.group(1) + "[已隐藏]", text)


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
    return datetime.fromtimestamp(value_ms / 1000, timezone(datetime.now().astimezone().utcoffset())).strftime("%Y-%m-%d %H:%M:%S")


def runtime_directory(root):
    root = Path(root).resolve()
    if root == LIVE_ROOT.resolve():
        return LIVE_RUNTIME
    return root / "data" / "resilience"


class RuleRegistry:
    """Content-fingerprinted rule history with append-only snapshots."""

    def __init__(self, root, database, runtime):
        self.root = Path(root).resolve()
        self.database = Path(database)
        self.runtime = Path(runtime)
        self.snapshots = self.runtime / "rules"
        self.packets = self.runtime / "rule-packets"
        self._ensure_schema()

    def connect(self):
        self.database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=30000")
        return db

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
        found = []
        agents = self.root / "AGENTS.md"
        if agents.is_file():
            found.append(agents)
        for name in ROLE_DOCUMENTS:
            path = self.root / name
            if path.is_file():
                found.append(path)
        return sorted(set(found), key=lambda item: str(item.relative_to(self.root)))

    def sync(self, at=None):
        at = now_ms(at)
        changed, current = [], []
        with self.connect() as db:
            known_paths = {row["source_path"] for row in db.execute("SELECT source_path FROM rules")}
            for path in self._documents():
                relative = path.relative_to(self.root).as_posix()
                original = path.read_text(encoding="utf-8")
                cleaned = redact_secrets(original)
                fingerprint = digest(cleaned)
                existing = db.execute("SELECT * FROM rules WHERE source_path=?", (relative,)).fetchone()
                if existing and existing["sha256"] == fingerprint:
                    db.execute(
                        "UPDATE rules SET title=?,role=?,active=1,updated_at=? WHERE rule_id=?",
                        (path.stem, role_for_document(path), at, existing["rule_id"]),
                    )
                    current.append(self._row(existing["rule_id"], db))
                    continue
                rule_id = existing["rule_id"] if existing else short_id(relative)
                version = int(existing["version"]) + 1 if existing else 1
                snapshot = self.snapshots / rule_id / f"v{version:04d}-{fingerprint[:12]}.md"
                if not snapshot.exists():
                    atomic_write(snapshot, cleaned)
                if existing:
                    db.execute(
                        "UPDATE rules SET title=?,role=?,version=?,sha256=?,active=1,updated_at=? WHERE rule_id=?",
                        (path.stem, role_for_document(path), version, fingerprint, at, rule_id),
                    )
                else:
                    db.execute(
                        "INSERT INTO rules(rule_id,title,role,source_path,version,sha256,active,updated_at) "
                        "VALUES(?,?,?,?,?,?,1,?)",
                        (rule_id, path.stem, role_for_document(path), relative, version, fingerprint, at),
                    )
                db.execute(
                    "INSERT OR IGNORE INTO rule_versions(rule_id,version,sha256,snapshot_path,captured_at) "
                    "VALUES(?,?,?,?,?)",
                    (rule_id, version, fingerprint, str(snapshot), at),
                )
                changed.append({"rule_id": rule_id, "name": path.name, "version": version, "sha256": fingerprint})
                current.append(self._row(rule_id, db))
            for relative in known_paths - {path.relative_to(self.root).as_posix() for path in self._documents()}:
                db.execute("UPDATE rules SET active=0,updated_at=? WHERE source_path=?", (at, relative))
        return {"changed": changed, "active": len(current), "rules": current}

    def _row(self, rule_id, db):
        row = db.execute("SELECT * FROM rules WHERE rule_id=?", (rule_id,)).fetchone()
        return dict(row) if row else None

    def list(self, role=None, at=None, mark_read=False):
        if at is not None:
            self.sync(at)
        with self.connect() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM rules WHERE active=1 ORDER BY title")]
            selected = []
            for row in rows:
                roles = row["role"].split(",")
                if role and role not in roles and roles != ["shared"]:
                    continue
                selected.append(row)
            if mark_read and selected:
                db.executemany("UPDATE rules SET last_read_at=? WHERE rule_id=?",
                               [(now_ms(), row["rule_id"]) for row in selected])
        return selected

    def snapshot(self, rule_id):
        with self.connect() as db:
            row = db.execute("""SELECT v.snapshot_path,r.title,r.version,r.sha256,r.role
              FROM rules r JOIN rule_versions v ON v.rule_id=r.rule_id AND v.version=r.version
              WHERE r.rule_id=?""", (rule_id,)).fetchone()
        if not row:
            raise KeyError("规则不存在")
        return {**dict(row), "content": Path(row["snapshot_path"]).read_text(encoding="utf-8")}

    def fingerprint(self, role):
        rows = self.list(role)
        combined = "\n".join(f'{row["rule_id"]}:{row["sha256"]}' for row in rows)
        return digest(combined)

    def packet(self, role):
        rows = self.list(role, mark_read=True)
        packet_digest = digest("\n".join(f'{row["rule_id"]}:{row["sha256"]}' for row in rows))
        path = self.packets / f"{role}-{packet_digest[:12]}.md"
        if not path.exists():
            lines = [
                f"# {ROLE_LABELS.get(role, role)} 当前规则包",
                "",
                f"规则集合指纹：{packet_digest}",
                "",
            ]
            for row in rows:
                lines.extend([
                    f'## {row["title"]}',
                    f'- 版本：v{row["version"]}',
                    f'- 指纹：{row["sha256"]}',
                    f'- 永久快照：{row["source_path"]} → {self.runtime / "rules" / row["rule_id"]}',
                    "",
                ])
            atomic_write(path, "\n".join(lines))
        return {"role": role, "packet": str(path), "fingerprint": packet_digest,
                "rules": [{"rule_id": row["rule_id"], "title": row["title"], "version": row["version"],
                           "sha256": row["sha256"]} for row in rows]}


class Resilience:
    """Durable task checkpoints plus conservative, duplicate-safe recovery."""

    def __init__(self, root=LIVE_ROOT, home=DEFAULT_HOME, runtime=None):
        self.root = Path(root).resolve()
        self.home = Path(home).expanduser().resolve()
        self.runtime = Path(runtime).resolve() if runtime else runtime_directory(self.root)
        self.runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.database = self.runtime / "resilience.sqlite"
        self.rules = RuleRegistry(self.root, self.database, self.runtime)
        self._ensure_schema()

    def connect(self):
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=30000")
        return db

    def _ensure_schema(self):
        with self.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS works (
              work_id TEXT PRIMARY KEY, work_ref TEXT, flow TEXT, bot_id TEXT, role TEXT,
              stage TEXT, title TEXT, status TEXT, created_at INTEGER, updated_at INTEGER,
              result_ref TEXT, result_summary TEXT, error_json TEXT, first_seen_at INTEGER NOT NULL,
              last_seen_at INTEGER NOT NULL, baseline_at INTEGER NOT NULL, recoverable INTEGER NOT NULL DEFAULT 0,
              expires_at INTEGER, reset_boundary TEXT, rule_digest TEXT, resume_note TEXT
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
              last_error TEXT, completed_at INTEGER
            );
            CREATE INDEX IF NOT EXISTS works_flow_stage ON works(flow,stage,status);
            CREATE INDEX IF NOT EXISTS alerts_status ON alerts(status,last_seen_at);
            CREATE INDEX IF NOT EXISTS recoveries_status ON recoveries(status,next_attempt_at);
            """)
            db.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('baseline_at',?)",
                       (str(now_ms()),))

    def meta(self, key, default=None):
        with self.connect() as db:
            row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key, value):
        with self.connect() as db:
            db.execute("INSERT INTO meta(key,value) VALUES(?,?) "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    def refresh_rules(self, at=None):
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
            role = role_for_name(bot.get("name", ""))
            roles[bot["id"]] = {"role": role, "name": bot.get("name", "")}
        return roles

    def _stage(self, role, title):
        if role == "topics":
            return "planning_handoff"
        if role == "planning":
            return "planning"
        if role == "article":
            return "graphic"
        if role == "video":
            return "video"
        if role == "quality":
            return "quality"
        if role == "publisher":
            return "publish"
        if role == "analyzer":
            return "analysis"
        if role == "collector":
            return "collection"
        return role or "work"

    def _flow_deadlines(self, reset_at, now):
        try:
            from .content_expiry import flow_deadlines
            values = flow_deadlines(self.root, reset_at)
            return {flow: now_ms(value) for flow, value in values.items()}
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, ImportError):
            return {}

    def _record_harness_step(self, db, task_id, step, status, output_ref=None, at=None):
        existing = db.execute("SELECT status FROM steps WHERE task_id=? AND step=?", (task_id, step)).fetchone()
        if existing and existing["status"] == "done" and status != "done":
            return
        db.execute("""INSERT INTO steps(task_id,step,status,output_ref,input_digest,idempotency_key,
                                      detail_json,updated_at,finished_at)
          VALUES(?,?,?,?,?,?,?,?,?)
          ON CONFLICT(task_id,step) DO UPDATE SET
            status=CASE WHEN steps.status='done' THEN 'done' ELSE excluded.status END,
            output_ref=CASE WHEN steps.status='done' THEN steps.output_ref ELSE excluded.output_ref END,
            updated_at=excluded.updated_at,
            finished_at=CASE WHEN steps.status='done' THEN steps.finished_at ELSE excluded.finished_at END
        """, (task_id, step, status, output_ref, None, f"harness:{task_id}:{step}", "{}", at,
              at if status == "done" else None))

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
        with sqlite3.connect(uri, uri=True, timeout=4) as source:
            source.row_factory = sqlite3.Row
            source.execute("BEGIN")
            rows = list(source.execute("""SELECT work_id,work_ref,bot_id,title,status,created_at,updated_at,
                    result_ref,result_summary,error_json FROM works
                WHERE workspace_dir=? AND COALESCE(privacy_scoped,0)=0
                  AND work_ref IS NOT NULL AND title IS NOT NULL
                ORDER BY updated_at""", (str(self.root),)))
        with self.connect() as db:
            for row in rows:
                bot = roles.get(row["bot_id"], {"role": role_for_name(row["bot_id"]), "name": row["bot_id"]})
                role = bot["role"]
                stage = self._stage(role, row["title"])
                flow_match = FLOW.search(row["title"] or "")
                flow = flow_match[1] if flow_match else None
                deadline = deadlines.get(flow) if flow else None
                created = int(row["created_at"] or 0)
                updated = int(row["updated_at"] or created)
                expires = deadline or (created + int(WORK_TTL.total_seconds() * 1000) if created else None)
                eligible_time = updated >= baseline or created >= baseline
                reset_old = bool(reset_at and created and created <= reset_at)
                expired = bool(expires and at > expires)
                recoverable = bool(
                    eligible_time and not reset_old and not expired
                    and (row["status"] == "failed" or
                         (row["status"] == "stopped" and bool(row["error_json"])))
                )
                digest_for_role = self.rules.fingerprint(role)
                db.execute("""INSERT INTO works(work_id,work_ref,flow,bot_id,role,stage,title,status,
                    created_at,updated_at,result_ref,result_summary,error_json,first_seen_at,last_seen_at,
                    baseline_at,recoverable,expires_at,reset_boundary,rule_digest,resume_note)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                  ON CONFLICT(work_id) DO UPDATE SET
                    work_ref=excluded.work_ref,flow=excluded.flow,bot_id=excluded.bot_id,
                    role=excluded.role,stage=excluded.stage,title=excluded.title,status=excluded.status,
                    created_at=excluded.created_at,updated_at=excluded.updated_at,
                    result_ref=excluded.result_ref,result_summary=excluded.result_summary,
                    error_json=excluded.error_json,last_seen_at=excluded.last_seen_at,
                    recoverable=excluded.recoverable,expires_at=excluded.expires_at,
                    reset_boundary=excluded.reset_boundary,rule_digest=excluded.rule_digest
                """, (row["work_id"], row["work_ref"], flow, row["bot_id"], role, stage, row["title"],
                      row["status"], created, updated, row["result_ref"], row["result_summary"],
                      row["error_json"], at, at, baseline, int(recoverable), expires,
                      project.get("lastResetAt"), digest_for_role, None))
                self._record_harness_step(db, row["work_id"], "receive", "done", row["work_ref"], created or at)
                execution = "done" if row["status"] == "done" else (
                    "failed" if row["status"] in {"failed", "stopped"} else "running")
                output = row["result_ref"] or (f"summary-sha256:{digest(row['result_summary'])[:16]}"
                                               if row["result_summary"] else None)
                self._record_harness_step(db, row["work_id"], "execute", execution, output, updated)
                if row["status"] == "done":
                    self._record_harness_step(db, row["work_id"], "deliver", "done", output, updated)
                if flow:
                    intent = db.execute("""SELECT intent_key FROM intents WHERE flow=? AND stage=?
                        AND status='ready' AND created_at<=? ORDER BY created_at DESC LIMIT 1""",
                        (flow, stage, created + 5000)).fetchone()
                    if intent:
                        db.execute("UPDATE intents SET status='consumed',consumed_at=? WHERE intent_key=?",
                                   (created or at, intent["intent_key"]))
                observed += 1
        return {"observed": observed, "baseline_at": baseline}

    def register_intent(self, flow, stage, role, title, *, request_id=None, expires_at=None, at=None):
        at = now_ms(at)
        identity = f"{PROJECT}:{flow}:{stage}:{request_id or title}"
        key = short_id(identity, 32)
        expires = time_ms(expires_at) if expires_at is not None else (
            at + int(WORK_TTL.total_seconds() * 1000))
        with self.connect() as db:
            existing = db.execute("SELECT * FROM intents WHERE intent_key=?", (key,)).fetchone()
            if existing:
                return {"status": existing["status"], "intent_key": key}
            db.execute("""INSERT INTO intents(intent_key,flow,stage,role,title,status,created_at,
                         expires_at,detail_json) VALUES(?,?,?,?,?, 'ready',?,?,?)""",
                       (key, flow, stage, role, title, at, expires, encode({"request_id": request_id})))
        return {"status": "ready", "intent_key": key}

    def record_step(self, task_id, step, status, *, work_ref=None, output_ref=None,
                    input_digest=None, idempotency_key=None, detail=None, at=None):
        allowed = {"pending", "running", "done", "failed", "blocked", "skipped"}
        if status not in allowed:
            raise ValueError("步骤状态无效")
        at = now_ms(at)
        with self.connect() as db:
            if work_ref:
                found = db.execute("SELECT work_id FROM works WHERE work_ref=? ORDER BY updated_at DESC LIMIT 1",
                                   (work_ref,)).fetchone()
                task_id = found["work_id"] if found else work_ref
            key = idempotency_key or f"{task_id}:{step}:{status}:{output_ref or ''}"
            if input_digest:
                existing_key = db.execute("SELECT * FROM steps WHERE idempotency_key=?", (key,)).fetchone()
                if existing_key:
                    return {"status": "already_recorded", "step": existing_key["step"],
                            "task_id": existing_key["task_id"]}
            existing = db.execute("SELECT * FROM steps WHERE task_id=? AND step=?", (task_id, step)).fetchone()
            if existing and existing["status"] == "done":
                if status == "done" and (not output_ref or existing["output_ref"] == output_ref):
                    return {"status": "already_done", "task_id": task_id, "step": step,
                            "output_ref": existing["output_ref"]}
                return {"status": "conflict", "task_id": task_id, "step": step,
                        "reason": "已完成步骤不能降级或被另一份结果覆盖"}
            db.execute("""INSERT INTO steps(task_id,step,status,output_ref,input_digest,idempotency_key,
                                           detail_json,updated_at,finished_at)
              VALUES(?,?,?,?,?,?,?,?,?)
              ON CONFLICT(task_id,step) DO UPDATE SET status=excluded.status,
                output_ref=excluded.output_ref,input_digest=excluded.input_digest,
                idempotency_key=excluded.idempotency_key,detail_json=excluded.detail_json,
                updated_at=excluded.updated_at,finished_at=excluded.finished_at""",
                       (task_id, step, status, output_ref, input_digest, key,
                        encode(detail or {}), at, at if status == "done" else None))
        return {"status": "recorded", "task_id": task_id, "step": step}

    def work(self, work_ref):
        self.sync_works()
        with self.connect() as db:
            row = db.execute("""SELECT * FROM works WHERE work_ref=? OR work_id=?
                                ORDER BY updated_at DESC LIMIT 1""", (work_ref, work_ref)).fetchone()
            if not row:
                return {"status": "not_found", "work": work_ref}
            steps = [{"step": item["step"], "status": item["status"], "output_ref": item["output_ref"],
                      "updated_at": iso_time(item["updated_at"])}
                     for item in db.execute("SELECT * FROM steps WHERE task_id=? ORDER BY updated_at,step",
                                            (row["work_id"],))]
        done = [item["step"] for item in steps if item["status"] == "done"]
        remaining = [item["step"] for item in steps if item["status"] != "done"]
        return {"status": "found", "work": dict(row), "steps": steps, "done_steps": done,
                "remaining_steps": remaining, "resume_from": remaining[0] if remaining else None,
                "rule_digest": row["rule_digest"]}

    def _alert(self, task_id, work_ref, flow, kind, at, detail):
        alert_id = short_id(f"{task_id}:{kind}", 28)
        with self.connect() as db:
            db.execute("""INSERT INTO alerts(alert_id,task_id,work_ref,flow,kind,status,
                          first_seen_at,last_seen_at,detail_json)
              VALUES(?,?,?,?,?, 'open',?,?,?)
              ON CONFLICT(alert_id) DO UPDATE SET status='open',last_seen_at=excluded.last_seen_at,
                detail_json=excluded.detail_json,resolved_at=NULL,resolution=NULL""",
                       (alert_id, task_id, work_ref, flow, kind, at, at, encode(detail)))
        return {"alert_id": alert_id, "task_id": task_id, "work_ref": work_ref, "flow": flow,
                "kind": kind, "detail": detail}

    def _close_missing_alerts(self, current_ids, at):
        with self.connect() as db:
            rows = db.execute("SELECT alert_id FROM alerts WHERE status='open'").fetchall()
            for row in rows:
                if row["alert_id"] not in current_ids:
                    db.execute("""UPDATE alerts SET status='resolved',resolved_at=?,
                        resolution='condition_cleared' WHERE alert_id=?""", (at, row["alert_id"]))

    def detect(self, at=None, stale_seconds=STALE_SECONDS):
        at = now_ms(at)
        self.sync_works(at)
        project = ProjectGate(self.root).state()
        reset_at = time_ms(project.get("lastResetAt")) if project.get("lastResetAt") else None
        current, recoverable = [], []
        with self.connect() as db:
            works = [dict(row) for row in db.execute("SELECT * FROM works ORDER BY updated_at DESC")]
            for work in works:
                terminal = work["status"] == "done"
                expired = work["expires_at"] is not None and at > work["expires_at"]
                reset_old = bool(reset_at and work["created_at"] and work["created_at"] <= reset_at)
                if terminal or expired or reset_old:
                    continue
                stale = at - int(work["updated_at"] or work["created_at"] or at) >= stale_seconds * 1000
                reason = None
                if work["status"] == "failed":
                    reason = "work_failed"
                elif work["status"] == "stopped" and work["error_json"]:
                    reason = "work_stopped_with_error"
                elif work["status"] == "open" and stale:
                    reason = "work_stalled"
                if reason:
                    detail = {"status": work["status"], "updated_at": iso_time(work["updated_at"]),
                              "result_ref": work["result_ref"], "error": work["error_json"]}
                    alert = self._alert(work["work_id"], work["work_ref"], work["flow"], reason, at, detail)
                    current.append(alert)
                    baseline = int(work["baseline_at"] or at)
                    eligible = (work["updated_at"] or 0) >= baseline and not (work["recoverable"] and False)
                    if eligible and project.get("mode") == "running":
                        recoverable.append({**alert, "work": work})
                        db.execute("UPDATE works SET recoverable=1 WHERE work_id=?", (work["work_id"],))
            # Several open copies of the same stage are a real duplicate-dispatch risk.
            duplicates = db.execute("""SELECT flow,stage,COUNT(*) count FROM works
                WHERE status='open' AND flow IS NOT NULL GROUP BY flow,stage HAVING count>1""").fetchall()
            for row in duplicates:
                key = f"duplicate:{row['flow']}:{row['stage']}"
                current.append(self._alert(key, None, row["flow"], "duplicate_open_work", at,
                                           {"stage": row["stage"], "count": row["count"]}))
            # A completed planner handoff that has not been picked up is detected separately
            # from the work ledger so a lost control-bot turn cannot make the item disappear.
            intents = db.execute("""SELECT * FROM intents WHERE status='ready'""").fetchall()
            for intent in intents:
                if intent["expires_at"] and at > intent["expires_at"]:
                    db.execute("UPDATE intents SET status='expired' WHERE intent_key=?", (intent["intent_key"],))
                    continue
                reset_old = bool(reset_at and intent["created_at"] <= reset_at)
                if reset_old or at - intent["created_at"] < stale_seconds * 1000:
                    continue
                detail = {"stage": intent["stage"], "role": intent["role"], "title": intent["title"]}
                alert = self._alert(intent["intent_key"], None, intent["flow"], "handoff_not_picked", at, detail)
                current.append(alert)
                if project.get("mode") == "running":
                    recoverable.append({**alert, "intent": dict(intent)})
            # Calls whose child is already finished but whose result was never delivered.
            harness = self.home / "coordination.sqlite"
            if harness.is_file():
                uri = harness.resolve().as_uri() + "?mode=ro"
                with sqlite3.connect(uri, uri=True, timeout=4) as source:
                    source.row_factory = sqlite3.Row
                    pending = source.execute("""SELECT c.call_id,c.status,c.delivery_status,c.updated_at,
                               child.work_id,child.work_ref,child.title,child.result_ref,child.updated_at child_updated
                        FROM calls c JOIN works child ON child.work_id=c.child_work_id
                        WHERE c.status='open' AND child.status='done' AND COALESCE(c.delivery_status,'')!='delivered'
                          AND child.workspace_dir=? AND COALESCE(child.privacy_scoped,0)=0""",
                                             (str(self.root),)).fetchall()
                for call in pending:
                    if at - int(call["child_updated"] or call["updated_at"] or at) < stale_seconds * 1000:
                        continue
                    flow_match = FLOW.search(call["title"] or "")
                    flow = flow_match[1] if flow_match else None
                    detail = {"call_id": call["call_id"], "delivery_status": call["delivery_status"],
                              "result_ref": call["result_ref"]}
                    alert = self._alert(call["work_id"], call["work_ref"], flow,
                                        "receipt_not_delivered", at, detail)
                    current.append(alert)
                    if project.get("mode") == "running":
                        recoverable.append({**alert, "call": dict(call)})
        self._close_missing_alerts({item["alert_id"] for item in current}, at)
        return {"alerts": current, "recoverable": recoverable, "project": project}

    def _recovery_for_alert(self, alert, at, project):
        work = alert.get("work")
        if work:
            if work["status"] == "done":
                return None
            return {"task_id": work["work_id"], "work_ref": work["work_ref"], "flow": work["flow"],
                    "stage": work["stage"], "role": work["role"], "kind": alert["kind"],
                    "key": f"{work['work_id']}:{alert['kind']}:{work['updated_at']}", "detail": alert["detail"]}
        intent = alert.get("intent")
        if intent:
            if intent["status"] != "ready":
                return None
            return {"task_id": intent["intent_key"], "work_ref": None, "flow": intent["flow"],
                    "stage": intent["stage"], "role": intent["role"], "kind": alert["kind"],
                    "key": f"{intent['intent_key']}:handoff_not_picked:{intent['created_at']}",
                    "detail": alert["detail"]}
        call = alert.get("call")
        if call:
            return {"task_id": call["work_id"], "work_ref": call["work_ref"], "flow": alert["flow"],
                    "stage": "receipt", "role": "control", "kind": alert["kind"],
                    "key": f"{call['call_id']}:receipt_not_delivered", "detail": alert["detail"]}
        return None

    def prepare_recovery(self, detection, at=None):
        at = now_ms(at)
        project = detection["project"]
        current_keys = set()
        with self.connect() as db:
            for alert in detection["recoverable"]:
                item = self._recovery_for_alert(alert, at, project)
                if not item:
                    continue
                current_keys.add(item["key"])
                existing = db.execute("SELECT * FROM recoveries WHERE idempotency_key=?", (item["key"],)).fetchone()
                if existing:
                    continue
                recovery_id = short_id(item["key"], 28)
                rule_role = "control" if item["role"] not in ROLE_LABELS else item["role"]
                db.execute("""INSERT INTO recoveries(recovery_id,task_id,work_ref,flow,stage,role,kind,
                    idempotency_key,status,attempts,created_at,next_attempt_at,rule_digest,detail_json)
                    VALUES(?,?,?,?,?,?,?,?, 'queued',0,?,?,?,?)""",
                           (recovery_id, item["task_id"], item["work_ref"], item["flow"], item["stage"],
                            item["role"], item["kind"], item["key"], at, at,
                            self.rules.fingerprint(rule_role), encode(item["detail"])))
            active = [dict(row) for row in db.execute(
                "SELECT * FROM recoveries WHERE status IN ('queued','sent','send_failed','progressed')")]
            for row in active:
                work = db.execute("SELECT * FROM works WHERE work_id=?", (row["task_id"],)).fetchone()
                if work and work["status"] == "done":
                    db.execute("UPDATE recoveries SET status='recovered',completed_at=? WHERE recovery_id=?",
                               (at, row["recovery_id"]))
                elif work and work["expires_at"] and at > work["expires_at"]:
                    db.execute("UPDATE recoveries SET status='abandoned',completed_at=? WHERE recovery_id=?",
                               (at, row["recovery_id"]))
                elif row["last_sent_at"] and work and (work["updated_at"] or 0) > row["last_sent_at"]:
                    db.execute("UPDATE recoveries SET status='progressed',completed_at=? WHERE recovery_id=?",
                               (at, row["recovery_id"]))
                elif row["idempotency_key"] not in current_keys and row["status"] != "send_failed":
                    db.execute("UPDATE recoveries SET status='resolved',completed_at=? WHERE recovery_id=?",
                               (at, row["recovery_id"]))
        return self.recoveries()

    def recoveries(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM recoveries ORDER BY created_at DESC LIMIT 100")]

    def alerts(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM alerts ORDER BY last_seen_at DESC LIMIT 100")]

    def _control_session(self):
        for bot_id, data in self._harness_bots().items():
            if data["role"] == "control":
                return bot_id
        raise ValueError("没有找到项目总控 Bot")

    def _prompt(self, rows, control_role):
        lines = [
            f"项目 {PROJECT} 自动恢复单。这是系统根据持久化任务记录生成的提醒，时间是 {timestamp()}。",
            "先运行 python3 -B -m opsloop.project_control status；只有 running 才能处理。",
            "只继续下面列出的未完成步骤。已经完成的结果不要重做，旧于项目重置时间或超过36小时的一律丢弃。",
            "用 python3 -B -m opsloop.resilience work <工单号> 查看已完成步骤和剩余步骤。",
            "恢复完成后在本会话汇总实际处理结果；不要只回复已收到。",
            "",
        ]
        for row in rows:
            detail = json.loads(row["detail_json"] or "{}")
            target = row["work_ref"] or row["flow"] or row["task_id"]
            lines.append(f"- {target}｜流程 {row['flow'] or '未标记'}｜阶段 {row['stage']}｜原因 {row['kind']}")
            if row["kind"] == "handoff_not_picked":
                command = {"planning_handoff": "planning_handoff batch",
                           "graphic": "graphic_handoff batch", "quality": "quality_handoff batch"}.get(
                               row["stage"], "resilience work " + str(target))
                lines.append(f"  重新取得同一流程的合格交接项并派给对应 Bot：python3 -B -m opsloop.{command}；只处理流程 {row['flow']}。")
            elif row["kind"] == "receipt_not_delivered":
                lines.append("  子工单已经完成，只把已有回执交回父工单，禁止重新制作。")
            else:
                lines.append("  原工单中断或长时间无进展。请从剩余步骤继续原工单；若原会话已无法继续，再补派同一流程的续做工单并明确引用原工单。")
        lines.extend(["", "本轮只处理这些恢复项。项目已暂停、已重置、已过期或已有新有效结果时，跳过并说明。"])
        return "\n".join(lines)

    def dispatch(self, notifier=None, at=None):
        at = now_ms(at)
        project = ProjectGate(self.root).state()
        if project["mode"] != "running":
            return {"status": "paused", "sent": 0}
        with self.connect() as db:
            due = [dict(row) for row in db.execute("""SELECT * FROM recoveries r
                WHERE (r.status IN ('queued','send_failed') OR
                       (r.status IN ('sent','progressed') AND r.attempts<? AND r.next_attempt_at<=?))
                  AND r.status NOT IN ('recovered','abandoned','resolved')
                ORDER BY r.created_at LIMIT 20""", (MAX_RECOVERY_ATTEMPTS, at))]
            if not due:
                return {"status": "idle", "sent": 0, "candidates": 0}
            for row in due:
                if row["status"] in {"sent", "progressed"}:
                    work = db.execute("SELECT status,updated_at FROM works WHERE work_id=?", (row["task_id"],)).fetchone()
                    if work and work["status"] == "done":
                        db.execute("UPDATE recoveries SET status='recovered',completed_at=? WHERE recovery_id=?",
                                   (at, row["recovery_id"]))
                        continue
            due = [row for row in due if row["status"] != "recovered"]
            if not due:
                return {"status": "idle", "sent": 0, "candidates": 0}
            control_role = self._control_session()
            prompt = self._prompt(due, control_role)
            if notifier is None:
                notifier = self._dsh_notifier(control_role)
            try:
                result = notifier.send(control_role, prompt)
            except Exception as error:  # delivery failure is recorded and retried, never hidden
                for row in due:
                    db.execute("""UPDATE recoveries SET status='send_failed',attempts=attempts+1,
                        next_attempt_at=?,last_error=? WHERE recovery_id=?""",
                               (at + RETRY_SECONDS * 1000, str(error)[:500], row["recovery_id"]))
                return {"status": "send_failed", "sent": 0, "candidates": len(due), "error": str(error)}
            for row in due:
                db.execute("""UPDATE recoveries SET status='sent',attempts=attempts+1,last_sent_at=?,
                    next_attempt_at=?,rule_digest=?,last_error=NULL WHERE recovery_id=?""",
                           (at, at + RETRY_SECONDS * 1000, self.rules.fingerprint("control"),
                            row["recovery_id"]))
        return {"status": "sent", "sent": len(due), "candidates": len(due), "notifier_result": result}

    def _dsh_notifier(self, control_role):
        return DshNotifier(self.root, self._dsh_path(), control_role)

    def _dsh_path(self):
        override = os.environ.get("OPSLOOP_DSH_PATH")
        return Path(override) if override else DEFAULT_DSH

    def cycle(self, at=None, *, dispatch_allowed=False, notifier=None,
              stale_seconds=STALE_SECONDS):
        at = now_ms(at)
        lock_path = self.runtime / "cycle.lock"
        with lock_path.open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"status": "already_running", "at": iso_time(at)}
            self.refresh_rules(at)
            detection = self.detect(at, stale_seconds)
            rows = self.prepare_recovery(detection, at)
            dispatch = ({"status": "disabled", "sent": 0} if not dispatch_allowed
                        else self.dispatch(notifier, at))
            with self.connect() as db:
                counts = {status: db.execute("SELECT COUNT(*) FROM recoveries WHERE status=?", (status,)).fetchone()[0]
                          for status in ("queued", "sent", "recovered", "send_failed", "abandoned")}
            return {"status": "ok", "at": iso_time(at), "project": detection["project"]["mode"],
                    "alerts": len(detection["alerts"]), "recoverable": len(detection["recoverable"]),
                    "dispatch": dispatch, "recovery_counts": counts}

    def status(self):
        self.sync_works()
        project = ProjectGate(self.root).state()
        with self.connect() as db:
            active_alerts = db.execute("SELECT COUNT(*) FROM alerts WHERE status='open'").fetchone()[0]
            pending = db.execute("""SELECT COUNT(*) FROM recoveries WHERE status IN
                ('queued','sent','send_failed','progressed')""").fetchone()[0]
            works = db.execute("SELECT COUNT(*) FROM works").fetchone()[0]
        return {"project": project["mode"], "works": works, "active_alerts": active_alerts,
                "pending_recoveries": pending, "database": str(self.database),
                "baseline_at": iso_time(int(self.meta("baseline_at", "0")))}


class DshNotifier:
    def __init__(self, root, executable, session_id, timeout=240):
        self.root = Path(root)
        self.executable = Path(executable)
        self.session_id = session_id
        self.timeout = timeout

    def send(self, session_id, prompt):
        if session_id != self.session_id:
            raise ValueError("恢复通知只能发回已核对的总控 Bot 会话")
        completed = subprocess.run([
            str(self.executable), "--profile", "headless", "--session-id", self.session_id,
            "--permission-mode", "workspace-write", "--approval-policy", "never", "-",
        ], input=prompt, text=True, capture_output=True, cwd=self.root, timeout=self.timeout)
        if completed.returncode != 0:
            raise RuntimeError((completed.stderr or completed.stdout or "总控 Bot 未接受恢复任务").strip()[:500])
        return (completed.stdout or "已发送").strip()[:500]


def _json_print(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description="规则版本、任务断点与异常恢复")
    sub = parser.add_subparsers(dest="action", required=True)
    cycle = sub.add_parser("cycle")
    cycle.add_argument("--dispatch", action="store_true", help="发现有依据的异常时唤醒总控 Bot")
    sub.add_parser("status")
    sub.add_parser("sync-rules")
    rules = sub.add_parser("rules")
    rules.add_argument("--role", default="control", choices=sorted(ROLE_LABELS))
    rules.add_argument("--show", action="store_true", help="显示规则包关联的现行原文")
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
        elif args.action == "sync-rules":
            result = engine.refresh_rules()
        elif args.action == "rules":
            packet = engine.rules.packet(args.role)
            result = packet
            if args.show:
                result["documents"] = [engine.rules.snapshot(item["rule_id"]) for item in packet["rules"]]
        elif args.action == "work":
            result = engine.work(args.work_ref)
        elif args.action == "step":
            if not args.work and not args.task:
                parser.error("step 需要 --work 或 --task")
            result = engine.record_step(args.task or args.work, args.name, args.status,
                                        work_ref=args.work, output_ref=args.output_ref,
                                        input_digest=args.input_digest,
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
