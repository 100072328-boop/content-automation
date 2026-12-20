"""Local management actions. Keep reset scope limited to this project's working data."""
from contextlib import closing, contextmanager
from datetime import timedelta, datetime, timezone
import json
import sqlite3
import threading
import time

from opsloop import selection
from opsloop.project_control import PROJECT, ProjectGate, read_json, timestamp

OPEN_JOBS = "('pending','waiting','running','failed','blocked')"


@contextmanager
def connect(path, readonly=False):
    uri = path.resolve().as_uri() + ("?mode=ro" if readonly else "?mode=rw")
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            if not readonly:
                db.execute("BEGIN IMMEDIATE")
            yield db


class ProjectActions:
    def __init__(self, root, analyzer_db, harness_busy):
        self.gate = ProjectGate(root)
        self.collector_db = root / "data/collector.db"
        self.analyzer_db = analyzer_db
        self.analysis_status = root / "data/b03-runtime-status.json"
        storage = selection.store_root(root)
        self.pool_db = storage / f"data/selection/{PROJECT}.sqlite"
        self.handoff = storage / f"data/b03-handoff/{PROJECT}.json"
        self.harness_busy = harness_busy
        self.auth_lock = threading.Lock()
        self.failures = 0
        self.locked_until = 0
        if self.gate.state()["mode"] == "resetting":
            self.start_reset()

    def status(self):
        state = self.gate.state()
        mode = state["mode"]
        if mode == "paused":
            with self.gate.exclusive() as idle:
                if not idle or self.harness_busy():
                    mode = "pausing"
        return {
            "mode": mode, "changedAt": state["changedAt"], "lastResetAt": state["lastResetAt"],
            "passwordReady": self.gate.password_path.is_file(), "cleared": state.get("cleared"),
        }

    def authenticate(self, password):
        with self.auth_lock:
            if time.monotonic() < self.locked_until:
                return 429
            if self.gate.verify_password(password):
                self.failures = 0
                return 200
            self.failures += 1
            if self.failures >= 5:
                self.failures = 0
                self.locked_until = time.monotonic() + 60
            return 403

    def preview(self):
        now = datetime.now(timezone.utc)
        with connect(self.collector_db, readonly=True) as collector:
            signals, live_backups = collector.execute("""SELECT COUNT(*),
                COALESCE(SUM(julianday(source_published_at) < julianday(?)
                    AND julianday(source_published_at) >= julianday(?)),0)
                FROM raw_signals WHERE project_id=?""",
                ((now - timedelta(hours=24)).isoformat(), (now - timedelta(hours=36)).isoformat(), PROJECT)).fetchone()
            jobs = collector.execute(f"SELECT COUNT(*) FROM dispatch_jobs WHERE project=? AND status IN {OPEN_JOBS}",
                                     (PROJECT,)).fetchone()[0]
        batches = active = standby = 0
        if self.analyzer_db.is_file():
            with connect(self.analyzer_db, readonly=True) as db:
                batches = db.execute("SELECT COUNT(*) FROM batches WHERE json_extract(report,'$.project_id')=?", (PROJECT,)).fetchone()[0]
        if self.pool_db.is_file():
            with connect(self.pool_db, readonly=True) as db:
                state = selection.latest(db)[4]
                active = len(state.get("active", []))
                standby = len(state.get("waiting", []))
        handoff = read_json(self.handoff, None)
        return {"signals": signals, "analysisBatches": batches, "backupSignals": live_backups,
                "standbyTopics": standby, "officialTopics": active, "collectorTasks": jobs,
                "handoffAngles": len(handoff["angles"]) if handoff else 0}

    def request(self, action):
        with self.gate.update_lock():
            state = self.gate.state()
            mode = state["mode"]
            if mode == "resetting":
                raise ValueError("项目正在重置，请等这一轮完成。")
            if action == "pause" and mode == "running":
                self.gate.save("paused")
            elif action == "resume" and mode == "paused":
                with self.gate.exclusive() as idle:
                    if not idle or self.harness_busy():
                        raise ValueError("还有任务正在收尾，请等项目显示已暂停。")
                    self.gate.save("running")
            elif action == "reset" and mode in {"running", "paused", "reset_failed"}:
                if state.get("resetApplying"):
                    self.gate.save("resetting")
                else:
                    self.gate.save("resetting", resetStartedAt=timestamp(), cleared=self.preview())
                self.start_reset()
            else:
                raise ValueError("项目状态已改变，请刷新后重试。")
        return self.status()

    def start_reset(self):
        threading.Thread(target=self.finish_reset, name="project-reset", daemon=True).start()

    def finish_reset(self):
        deadline = time.monotonic() + 300
        try:
            while time.monotonic() < deadline:
                with self.gate.update_lock():
                    state = self.gate.state()
                    if state["mode"] != "resetting":
                        return
                    with self.gate.exclusive() as idle:
                        if idle and not self.harness_busy():
                            # Count again after in-flight workers finish. Keep those counts across a retry.
                            if not state.get("resetApplying"):
                                state = self.gate.save("resetting", cleared=self.preview(), resetApplying=True)
                            self.clear(state["resetStartedAt"])
                            self.gate.save("paused", lastResetAt=timestamp(), resetApplying=False)
                            return
                time.sleep(1)
            raise TimeoutError("等待项目任务结束超时")
        except (OSError, sqlite3.Error, ValueError, KeyError, TimeoutError) as error:
            print(f"Project reset stopped: {type(error).__name__}: {error}", flush=True)
            with self.gate.update_lock():
                if self.gate.state()["mode"] == "resetting":
                    self.gate.save("reset_failed")

    def clear(self, started):
        with connect(self.collector_db) as db:
            # Keep request history for source cooldowns and auditing while replenishing project quotas.
            db.execute("""CREATE TABLE IF NOT EXISTS collection_quota_reset
                          (project_id TEXT PRIMARY KEY, last_request_id INTEGER NOT NULL)""")
            db.execute("""INSERT OR REPLACE INTO collection_quota_reset
                          SELECT ?, COALESCE(MAX(id),0) FROM source_requests WHERE project_id=?""", (PROJECT, PROJECT))
            db.execute("""CREATE TABLE IF NOT EXISTS signal_id_watermark
                          (singleton INTEGER PRIMARY KEY CHECK(singleton=1), last_id INTEGER NOT NULL)""")
            db.execute("""INSERT OR REPLACE INTO signal_id_watermark SELECT 1,
                MAX(COALESCE((SELECT MAX(id) FROM raw_signals),0),
                    COALESCE((SELECT last_id FROM signal_id_watermark WHERE singleton=1),0))""")
            db.execute("DELETE FROM collection_events WHERE project_id=?", (PROJECT,))
            db.execute("""DELETE FROM raw_signal_versions WHERE raw_signal_id IN
                       (SELECT id FROM raw_signals WHERE project_id=?)""", (PROJECT,))
            db.execute("DELETE FROM raw_signals WHERE project_id=?", (PROJECT,))
            db.execute(f"""UPDATE dispatch_jobs SET status='cancelled', error='project_reset',
                finished=?, token=NULL, lease_until=NULL
                WHERE project=? AND status IN {OPEN_JOBS}""", (started, PROJECT))
            db.execute("UPDATE dispatch_jobs SET staged=NULL WHERE project=? AND staged IS NOT NULL", (PROJECT,))
            db.execute("""UPDATE dispatch_state SET etag=NULL, modified=NULL, visible_from=NULL,
                       coverage_end=NULL, next_due=? WHERE project=?""", (started, PROJECT))
            db.execute("""UPDATE source_state SET cursor_published_at=NULL, lease_token=NULL,
                       lease_until=NULL WHERE project_id=?""", (PROJECT,))
        if self.analyzer_db.is_file():
            with connect(self.analyzer_db) as db:
                predicate = "json_extract(report,'$.project_id')=?"
                db.execute(f"DELETE FROM analyzed WHERE batch_id IN (SELECT batch_id FROM batches WHERE {predicate})", (PROJECT,))
                db.execute(f"DELETE FROM batches WHERE {predicate}", (PROJECT,))
                db.execute("""CREATE TABLE IF NOT EXISTS analysis_quota_reset
                              (singleton INTEGER PRIMARY KEY CHECK(singleton=1), last_call_rowid INTEGER NOT NULL)""")
                db.execute("""INSERT OR REPLACE INTO analysis_quota_reset
                              SELECT 1, COALESCE(MAX(rowid),0) FROM calls""")
                db.execute("INSERT OR REPLACE INTO runtime VALUES (1,?,'paused',0,NULL,NULL)", (timestamp(),))
            (self.analyzer_db.parent / "last-model-reply.json").unlink(missing_ok=True)
        self.handoff.unlink(missing_ok=True)
        self.analysis_status.unlink(missing_ok=True)
        (self.handoff.parents[1] / "b04-auto-review" / "status.json").unlink(missing_ok=True)
        with closing(selection.connect(self.pool_db)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            revision, source_revision, fingerprint, _, state = selection.latest(db)
            if not revision or source_revision or fingerprint:
                empty = {"project_id": PROJECT, "mode": "live",
                         "capacity": state.get("capacity", 15), "changes": []}
                db.execute("DELETE FROM snapshots")
                db.execute("INSERT INTO snapshots VALUES(?,0,'',?,?)",
                           (revision + 1, started, selection.encode(empty)))
