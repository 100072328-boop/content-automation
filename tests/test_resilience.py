"""End-to-end safety checks for versioned rules, checkpoints, and recovery."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from opsloop import production_receipt, resilience as resilience_module
from opsloop.project_control import ProjectGate
from opsloop.resilience import (
    DeliveryUncertain,
    RecoveryRejected,
    Resilience,
    redact_secrets,
)

HOUR = 60 * 60 * 1000
MINUTE = 60 * 1000
STALE = 15 * MINUTE
FLOW = "FLOW-20261216-TEST0001"
RESET_FLOW = "FLOW-20261216-TEST0002"
MISSING_FLOW = "FLOW-20261216-TEST0003"


class FakeNotifier:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def send(self, session_id, prompt):
        self.calls.append({"session_id": session_id, "prompt": prompt})
        if self.outcomes:
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
        return {"ok": True}


class ResilienceTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = (Path(directory.name) / "project").resolve()
        self.home = (Path(directory.name) / "harness").resolve()
        (self.root / "交付").mkdir(parents=True)
        self.home.mkdir()
        self.now = 1_800_000_000_000
        self.deadlines = {FLOW: self.now + 36 * HOUR, RESET_FLOW: self.now + 36 * HOUR}
        self.gate = ProjectGate(self.root)
        self.gate.save("running")
        self.harness = self.home / "coordination.sqlite"
        self._create_harness()
        self._write_bots()
        self.engine = Resilience(self.root, self.home)
        self.engine.set_meta("baseline_at", str(self.now))
        self.engine._flow_deadlines = lambda reset_at, now: dict(self.deadlines)

    def _create_harness(self):
        with sqlite3.connect(self.harness) as db:
            db.executescript("""
                CREATE TABLE works (
                    work_id TEXT PRIMARY KEY, work_ref TEXT, bot_id TEXT, status TEXT,
                    title TEXT, workspace_dir TEXT, privacy_scoped INTEGER,
                    created_at INTEGER, updated_at INTEGER, result_ref TEXT,
                    result_summary TEXT, error_json TEXT, progress_signature TEXT
                );
                CREATE TABLE calls (
                    call_id TEXT PRIMARY KEY, parent_work_id TEXT, child_work_id TEXT,
                    caller_bot_id TEXT, callee_bot_id TEXT, status TEXT,
                    delivery_status TEXT, created_at INTEGER, updated_at INTEGER,
                    delivered_at INTEGER, result_summary TEXT, result_ref TEXT,
                    error_json TEXT
                );
            """)

    def test_daily_shortfall_requires_a_current_fallback_receipt(self):
        worker = self.root / "worker"
        path = worker / "data/xhs-publish/daily-selection.json"
        path.parent.mkdir(parents=True)
        checked = datetime.fromisoformat("2026-12-27T11:38:00+08:00")
        data = dict(date="2026-12-27", status="no_qualified_draft", automatic_intake=True, reset=None,
                    fallback_at="2026-12-27T11:30:00+08:00", checked_at=checked.isoformat(),
                    account="测试", remaining=3, reserved=0, verified_public=0)
        path.write_text(json.dumps(data))
        self.assertEqual(resilience_module.production_shortfall(worker, checked, None)["remaining"], 3)
        self.assertIsNone(resilience_module.production_shortfall(worker, checked + timedelta(minutes=16), None))
        self.assertIsNone(resilience_module.production_shortfall(worker, checked, checked.isoformat()))
        path.write_text(json.dumps(dict(data, status="registered", reserved=1)))
        self.assertIsNone(resilience_module.production_shortfall(worker, checked, None))

    def test_unknown_submission_remains_visible_until_reconciled(self):
        worker = self.root / "worker"
        attempts = worker / "data/xhs-publish/attempts"
        attempts.mkdir(parents=True)
        committed = {"job_id": "xhs-W1", "work": "W1", "status": "UNKNOWN",
                     "consumed": ["publish_submit"], "reason": "WAIT_RESULT_UNCONFIRMED"}
        path = attempts / "xhs-W1.json"
        path.write_text(json.dumps(committed))
        (attempts / "xhs-W2.json").write_text(json.dumps(dict(committed, job_id="xhs-W2", work="W2", consumed=[])))
        (attempts / "xhs-W1.baseline.json").write_text("[]")
        receipts = list(resilience_module.uncertain_publications(worker))
        self.assertEqual([receipt["work"] for receipt in receipts], ["W1"])
        path.write_text(json.dumps(dict(committed, status="VERIFIED_PUBLIC", archived=True)))
        self.assertEqual(list(resilience_module.uncertain_publications(worker)), [])

    def test_control_model_alert_counts_only_recent_project_bot_errors(self):
        path = self.home / "logs/diagnostics.jsonl"
        path.parent.mkdir()
        now = datetime.fromtimestamp(self.now / 1000, timezone.utc)
        recent = dict(time=self.now - MINUTE, level="error", bot="总控Bot")
        records = [dict(recent, code="TIMEOUT"), dict(recent, code="PI_AI_ERROR"), dict(recent, code="TIMEOUT"),
                   dict(recent, code="TIMEOUT", bot="其他Bot"), dict(recent, code="TIMEOUT", time=self.now - 2 * HOUR)]
        path.write_text("\n".join(map(json.dumps, records)))
        self.assertEqual(resilience_module.control_model_errors(self.home, now, "总控Bot"),
                         {"TIMEOUT": 2, "PI_AI_ERROR": 1})
        self.assertIsNone(resilience_module.control_model_errors(self.home, now + timedelta(hours=1), "总控Bot"))

    def _write_bots(self):
        bots = {}
        for bot_id, name, session in (
            ("control", "总控Bot", "control-session"),
            ("monitor", "监控Bot", "monitor-session"),
            ("article", "图文Bot", "article-session"),
            ("quality", "质检Bot", "quality-session"),
            ("planning", "策划Bot", "planning-session"),
            ("analyzer", "分析Bot", "analyzer-session"),
        ):
            bot = {"id": bot_id, "name": name, "workDir": str(self.root)}
            if session:
                bot["sessionId"] = session
            bots[bot_id] = bot
        (self.home / "state.json").write_text(json.dumps({"bots": bots}, ensure_ascii=False), encoding="utf-8")

    def add_work(
        self,
        work_id,
        work_ref,
        bot_id="analyzer",
        status="failed",
        title="测试工单",
        created=None,
        updated=None,
        result_ref=None,
        result_summary=None,
        error_json=None,
        progress_signature=None,
        privacy=0,
        workspace=None,
    ):
        created = self.now + 1000 if created is None else created
        updated = created if updated is None else updated
        with sqlite3.connect(self.harness) as db:
            db.execute(
                "INSERT OR REPLACE INTO works VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    work_id,
                    work_ref,
                    bot_id,
                    status,
                    title,
                    str(self.root if workspace is None else workspace),
                    privacy,
                    created,
                    updated,
                    result_ref,
                    result_summary,
                    error_json,
                    progress_signature,
                ),
            )

    def add_call(
        self,
        call_id,
        parent_work,
        child_work,
        caller="control",
        callee="article",
        status="done",
        delivery="pending",
        created=None,
        updated=None,
        result_summary=None,
        result_ref=None,
        error_json=None,
    ):
        created = self.now + 1000 if created is None else created
        updated = created if updated is None else updated
        with sqlite3.connect(self.harness) as db:
            db.execute(
                "INSERT OR REPLACE INTO calls VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    call_id,
                    parent_work,
                    child_work,
                    caller,
                    callee,
                    status,
                    delivery,
                    created,
                    updated,
                    updated if delivery == "delivered" else None,
                    result_summary,
                    result_ref,
                    error_json,
                ),
            )

    def prepare(self, at=None, stale_seconds=STALE // 1000):
        at = self.now + 1000 if at is None else at
        detection = self.engine.detect(at, stale_seconds=stale_seconds)
        recoveries = self.engine.prepare_recovery(detection, at)
        return detection, recoveries

    def queued_recovery(self, ref="#W1", error="connection reset"):
        work_id = f"work-{ref}"
        self.add_work(work_id, ref, error_json=json.dumps({"message": error}))
        self.prepare(self.now + STALE)
        rows = self.engine.recoveries()
        self.assertEqual(len(rows), 1)
        return rows[0]

    def make_package(self, work_ref, flow=FLOW, note=b"# \xe6\xad\xa3\xe6\x96\x87\n\xe8\xbf\x99\xe6\x98\xaf\xe7\xac\xa6\xe5\x90\x88\xe8\xa6\x81\xe6\xb1\x82\xe7\x9a\x84\xe6\xad\xa3\xe6\x96\x87\xe5\x86\x85\xe5\xae\xb9\xe3\x80\x82", image=b"\x89PNG\r\n\x1a\npng-data"):
        folder = self.root / "交付" / f"{work_ref}-{flow}"
        folder.mkdir(parents=True, exist_ok=True)
        note_path = folder / "正文.md"
        image_path = folder / "封面.png"
        note_path.write_bytes(note)
        image_path.write_bytes(image)
        manifest = {
            "candidate_result": {
                "project_id": "ai-b2b-pilot",
                "mode": "internal",
                "production_status": "local_files_created",
                "delivery_status": "not_submitted",
            },
            "package_manifest": {
                "internal_only": True,
                "inputs": {"flow_ref": flow, "work_ref": "#" + work_ref},
                "files": [
                    {"path": "正文.md", "bytes": len(note), "sha256": hashlib.sha256(note).hexdigest()},
                    {"path": "封面.png", "bytes": len(image), "sha256": hashlib.sha256(image).hexdigest()},
                ],
            },
            "content_variant": {
                "project_id": "ai-b2b-pilot",
                "title": "测试成品",
                "format": "image_note",
                "note_file": "正文.md",
                "card_order": ["封面.png"],
                "card_titles": ["封面"],
            },
        }
        path = folder / "成品清单.json"
        path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return path, manifest

    def save_manifest(self, path, manifest):
        path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    def test_rules_keep_history_after_changes_and_removal(self):
        document = self.root / "总控Bot运行指令.md"
        document.write_text("## 第一条\n原始规则。\n", encoding="utf-8")
        self.engine.refresh_rules(self.now)

        current = self.engine.rules.list(role="control")
        self.assertEqual(len(current), 1)
        rule_id = current[0]["rule_id"]
        self.assertEqual(current[0]["version"], 1)

        document.write_text("## 第一条\n修改后的规则。\n", encoding="utf-8")
        self.engine.refresh_rules(self.now + 1)
        versions = self.engine.rules.history(rule_id)
        self.assertEqual([item["version"] for item in versions], [2, 1])
        self.assertIn("原始规则", self.engine.rules.snapshot(rule_id, 1)["content"])
        self.assertIn("修改后的规则", self.engine.rules.snapshot(rule_id, 2)["content"])

        document.unlink()
        self.engine.refresh_rules(self.now + 2)
        self.assertEqual(self.engine.rules.list(role="control"), [])
        self.assertEqual(len(self.engine.rules.history(rule_id)), 2)

    def test_concrete_structure_rule_is_visible_to_make_review_and_control(self):
        name = "图文具象主体结构质量规则.md"
        self.assertEqual(
            set(resilience_module.role_for_document(name).split(",")),
            {"article", "quality", "control", "planning"},
        )
        (self.root / name).write_text("逐张核对具象物体结构", encoding="utf-8")
        self.engine.refresh_rules(self.now)
        for role in ("article", "quality", "control", "planning"):
            titles = {rule["title"] for rule in self.engine.rules.list(role=role)}
            self.assertIn("图文具象主体结构质量规则", titles)

    def test_readable_rule_copy_keeps_background_history_working(self):
        mirror = self.root.parent / "background-rules"
        (self.root / "总控Bot运行指令.md").write_text("第一版规则", encoding="utf-8")
        engine = Resilience(self.root, self.home, rules_root=mirror)

        engine.refresh_rules(self.now)
        self.assertEqual((mirror / "总控Bot运行指令.md").read_text(encoding="utf-8"), "第一版规则")
        rule = engine.rules.list(role="control")[0]

        (self.root / "总控Bot运行指令.md").write_text("第二版规则", encoding="utf-8")
        engine.refresh_rules(self.now + 1)

        self.assertEqual((mirror / "总控Bot运行指令.md").read_text(encoding="utf-8"), "第二版规则")
        self.assertEqual(len(engine.rules.history(rule["rule_id"])), 2)

    def test_unreadable_source_does_not_delete_the_background_rule_copy(self):
        mirror = self.root.parent / "background-rules"
        mirror.mkdir()
        (mirror / "总控Bot运行指令.md").write_text("保留规则", encoding="utf-8")
        engine = Resilience(self.root, self.home, rules_root=mirror)

        original = resilience_module.rule_document_paths

        def denied(path):
            if Path(path).resolve() == self.root:
                raise PermissionError("desktop access denied")
            return original(path)

        try:
            resilience_module.rule_document_paths = denied
            engine.refresh_rules(self.now)
        finally:
            resilience_module.rule_document_paths = original

        self.assertEqual((mirror / "总控Bot运行指令.md").read_text(encoding="utf-8"), "保留规则")
        self.assertEqual(engine.rules.list(role="control")[0]["title"], "总控Bot运行指令")

    def test_secrets_are_removed_from_rules_steps_alerts_recoveries_and_prompts(self):
        secrets = ("alpha-secret", "beta-secret", "gamma-secret", "delta-secret")
        document = self.root / "总控Bot运行指令.md"
        document.write_text(
            "password=alpha-secret\ntoken: beta-secret\nAuthorization: Bearer gamma-secret\n密码：delta-secret\n",
            encoding="utf-8",
        )
        self.engine.refresh_rules(self.now)
        rule = self.engine.rules.list(role="control")[0]
        snapshot = self.engine.rules.snapshot(rule["rule_id"])["content"]
        for secret in secrets:
            self.assertNotIn(secret, snapshot)

        self.add_work("work-secret", "#W90", error_json=json.dumps({
            "message": "connection reset password=alpha-secret token: beta-secret Bearer gamma-secret",
        }))
        self.engine.record_step(
            "#W90", "撰写初稿", "done", output_ref="Authorization: Bearer gamma-secret",
            detail={"password": "alpha-secret", "note": "Bearer delta-secret"}, at=self.now + 1000,
        )
        self.prepare(self.now + STALE)
        notifier = FakeNotifier()
        self.engine.dispatch(notifier, self.now + STALE)

        with self.engine.connect() as db:
            for table in ("works", "steps", "alerts", "recoveries"):
                for row in db.execute(f"SELECT * FROM {table}"):
                    text = json.dumps(list(row), ensure_ascii=False, default=str)
                    for secret in secrets:
                        self.assertNotIn(secret, text, f"{table} 中出现了原始机密")
        prompt = notifier.calls[0]["prompt"]
        for secret in secrets:
            self.assertNotIn(secret, prompt)

    def test_duplicate_request_is_ignored_and_finished_step_cannot_be_overwritten(self):
        self.add_work("work-step", "#W2", status="running")
        first = self.engine.record_step("#W2", "撰写初稿", "done", output_ref="草稿一", idempotency_key="req-1", at=self.now + 1000)
        same = self.engine.record_step("#W2", "撰写初稿", "done", output_ref="草稿一", idempotency_key="req-1", at=self.now + 1001)
        retry = self.engine.record_step("#W2", "撰写初稿", "done", idempotency_key="req-2", at=self.now + 1002)
        downgrade = self.engine.record_step("#W2", "撰写初稿", "failed", at=self.now + 1003)
        overwrite = self.engine.record_step("#W2", "撰写初稿", "done", output_ref="草稿二", at=self.now + 1004)
        reused = self.engine.record_step("#W2", "排版", "running", idempotency_key="req-1", at=self.now + 1005)

        self.assertEqual(first["status"], "recorded")
        self.assertEqual(same["status"], "already_done")
        self.assertEqual(retry["status"], "already_done")
        self.assertEqual(downgrade["status"], "conflict")
        self.assertEqual(overwrite["status"], "conflict")
        self.assertEqual(reused["status"], "conflict")
        work = self.engine.work("#W2")
        self.assertIn("撰写初稿", work["done_steps"])
        self.assertEqual(work["remaining_steps"][0], work["resume_from"])

    def test_four_recoverable_faults_create_recovery(self):
        faults = {
            "W100": "malformed server-sent event json",
            "W101": "context_length_exceeded",
            "W102": "connection reset by peer",
            "W103": "gateway timeout",
        }
        for number, (ref, message) in enumerate(faults.items(), 1):
            self.add_work(f"work-{number}", ref, error_json=json.dumps({"message": message}))
        detection, recoveries = self.prepare(self.now + STALE)
        self.assertEqual(len(detection["recoverable"]), 4)
        self.assertEqual({item["work_ref"] for item in recoveries}, set(faults.keys()))

    def test_manual_stop_permissions_and_quota_are_not_automatically_retried(self):
        faults = {
            "W110": "permission denied",
            "W111": "quota_exceeded",
            "W112": "work/stopped",
            "W113": "user_aborted",
        }
        for number, (ref, message) in enumerate(faults.items(), 1):
            self.add_work(f"manual-{number}", ref, error_json=json.dumps({"message": message}))
        detection, recoveries = self.prepare(self.now + STALE)
        self.assertEqual(detection["recoverable"], [])
        self.assertEqual(recoveries, [])

    def test_quota_alert_resolves_only_after_verified_explicit_manual_retry(self):
        self.add_work("quota-original", "W111", error_json='{"message":"quota_exceeded"}')
        first = self.engine.detect(self.now + 2000)
        self.assertEqual([row["work_ref"] for row in first["alerts"]], ["W111"])
        self.add_work("wrong-retry", "W112", status="done", title="重试：重新执行 W1110",
                      created=self.now + 3000, result_summary="原始证据核验已完成并写入复核报告")
        self.add_work("empty-retry", "W113", status="done", title="重试：重新执行 W111",
                      created=self.now + 4000, result_summary="完成")
        second = self.engine.detect(self.now + 5000)
        self.assertIn("W111", [row["work_ref"] for row in second["alerts"]])
        self.add_work("verified-retry", "W114", status="done", title="重试：配额恢复后重新执行 W111 的原始复核",
                      created=self.now + 6000, result_summary="已核实来源并完成原始证据复核报告")
        third = self.engine.detect(self.now + 7000)
        self.assertNotIn("W111", [row["work_ref"] for row in third["alerts"]])
        with self.engine.connect() as db:
            row = db.execute("SELECT status,resolution,detail_json FROM alerts WHERE work_ref='W111'").fetchone()
        self.assertEqual(row["status"], "resolved")
        self.assertEqual(row["resolution"], "verified_manual_retry")
        self.assertEqual(json.loads(row["detail_json"])["verified_retry"]["replacement_work_ref"], "W114")

    def test_context_overflow_wins_over_an_abort_wording(self):
        self.add_work("work-context", "#W114", error_json=json.dumps({
            "message": "context_length_exceeded; user_aborted",
        }))
        detection, recoveries = self.prepare(self.now + STALE)
        self.assertEqual(len(detection["recoverable"]), 1)
        self.assertEqual(len(recoveries), 1)

    def test_only_real_active_states_are_reported_as_stalled(self):
        for number, status in enumerate(("queued", "running", "waiting", "needs_verification"), 1):
            self.add_work(f"active-{number}", f"#W12{number}", status=status, title="活动任务")
        self.add_work("paused-work", "#W130", status="paused", title="人工暂停任务")
        self.add_work("stopping-work", "#W131", status="stopping", title="正在停止任务")
        detection = self.engine.detect(self.now + STALE + 1000)
        stalled = {item["work_ref"] for item in detection["alerts"] if item["kind"] == "work_stalled"}
        self.assertEqual(stalled, {"#W121", "#W122", "#W123", "#W124"})

    def test_pause_keeps_the_same_queued_recovery_until_resumed(self):
        recovery = self.queued_recovery()
        self.gate.save("paused")
        paused_notifier = FakeNotifier()
        self.assertEqual(self.engine.dispatch(paused_notifier, self.now + STALE)["status"], "paused")
        self.assertEqual(paused_notifier.calls, [])
        self.assertEqual(self.engine.recoveries()[0]["recovery_id"], recovery["recovery_id"])

        self.gate.save("running")
        notifier = FakeNotifier()
        result = self.engine.dispatch(notifier, self.now + STALE)
        self.assertEqual(result["status"], "sent")
        self.assertEqual(len(notifier.calls), 1)
        self.assertEqual(self.engine.recoveries()[0]["status"], "sent")

    def test_old_reset_and_expired_work_are_not_recovered(self):
        self.add_work("before-baseline", "#W140", created=self.now - 1000)
        from opsloop.resilience import iso_time
        self.gate.save("running", lastResetAt=iso_time(self.now + 2000))
        self.add_work("before-reset", "#W141", created=self.now + 1000)
        detection, recoveries = self.prepare(self.now + STALE)
        self.assertEqual(recoveries, [])

    def test_work_older_than_36_hours_is_ignored(self):
        self.add_work("expired", "#W142", created=self.now + 1000)
        detection, recoveries = self.prepare(self.now + 37 * HOUR)
        self.assertEqual(recoveries, [])
        self.assertFalse(any(item["work_ref"] == "#W142" for item in detection["alerts"]))

    def test_monitor_scan_receipts_and_missing_harness_preserve_truth(self):
        from importlib.util import module_from_spec, spec_from_file_location
        from unittest.mock import patch
        import sys

        server_path = Path(__file__).resolve().parents[1] / "实时总看板" / "server.py"
        spec = spec_from_file_location("content_dashboard_test", server_path)
        dashboard = module_from_spec(spec)
        with patch.object(sys, "path", [str(server_path.parent), *sys.path]):
            spec.loader.exec_module(dashboard)

        at = self.now + STALE
        self.add_work("monitor-test-work", "W999", error_json=json.dumps({"message": "connection reset"}))
        result = self.engine.cycle(at, dispatch_allowed=True,
                                   notifier=FakeNotifier(RecoveryRejected("Operation not permitted")))
        self.assertEqual(result["dispatch"]["status"], "recovery_rejected")
        self.assertEqual(self.engine.meta("last_scan_at"), str(at))
        self.assertEqual(self.engine.meta("last_cycle_at"), str(at))
        before = self.engine.database.read_bytes()
        current = datetime.fromtimestamp(at / 1000, timezone.utc)
        view = dashboard.read_monitor(self.root, current)
        self.assertEqual(view["stage"]["serviceState"], "waiting")
        monitor = view["stage"]["monitor"]
        self.assertEqual(monitor["activeAlerts"], 1)
        self.assertEqual(monitor["totalReceipts"], 1)
        self.assertEqual(monitor["receipts"][0]["status"], "恢复请求被拒绝")
        self.assertEqual(view["alerts"][0]["stage"], "monitor")
        self.assertEqual(before, self.engine.database.read_bytes())

        self.harness.unlink()
        with self.assertRaisesRegex(ValueError, "Harness 工单账本暂不可读"):
            self.engine.detect(at + MINUTE)
        self.assertEqual(self.engine.meta("last_scan_at"), str(at))
        stale = dashboard.read_monitor(self.root, datetime.fromtimestamp((at + 11 * MINUTE) / 1000, timezone.utc))
        self.assertEqual(stale["stage"]["serviceState"], "offline")
        self.assertEqual(stale["stage"]["monitor"]["activeAlerts"], 1)
        self.assertEqual(stale["alerts"][0]["title"], "监控巡检超时")

        # Closed alerts leave the active list, but the historical receipt remains available.
        with self.engine.connect() as db:
            db.execute("UPDATE alerts SET status='resolved',resolved_at=?", (at + MINUTE,))
        self.engine.set_meta("last_scan_at", at + MINUTE)
        closed = dashboard.read_monitor(self.root, datetime.fromtimestamp((at + MINUTE) / 1000, timezone.utc))
        self.assertEqual(closed["alerts"], [])
        self.assertEqual(closed["stage"]["monitor"]["closedAlerts"], 1)
        self.assertEqual(closed["stage"]["monitor"]["totalReceipts"], 1)
        self.assertEqual(closed["stage"]["serviceState"], "ok")

    def test_flow_without_a_deadline_alerts_but_never_dispatches_recovery(self):
        self.add_work("missing-deadline", "#W143", title=f"[{MISSING_FLOW} 测试]", error_json="connection reset")
        detection, recoveries = self.prepare(self.now + STALE)
        self.assertEqual(recoveries, [])
        self.assertTrue(any(item["kind"] == "flow_deadline_missing" for item in detection["alerts"]))

    def test_verified_child_receipt_is_only_returned_and_scanned_once(self):
        self.add_work(
            "parent-receipt", "#W150", bot_id="control", status="waiting", title="查看子工单",
            created=self.now + STALE, updated=self.now + STALE,
        )
        manifest, _ = self.make_package("W151")
        receipt = "图文回执 " + json.dumps({"manifest": manifest.relative_to(self.root).as_posix()}, ensure_ascii=False)
        self.add_work(
            "child-receipt", "W151", bot_id="article", status="done", title=f"[{FLOW} 图文制作]",
            created=self.now + 1000, updated=self.now + 1000, result_summary=receipt,
        )
        self.add_call("call-receipt", "parent-receipt", "child-receipt", result_summary=receipt)

        at = self.now + STALE + 1000
        detection, recoveries = self.prepare(at)
        receipt_alerts = [item for item in detection["recoverable"] if item["kind"] == "receipt_not_delivered"]
        self.assertEqual(len(receipt_alerts), 1)
        self.assertEqual([item["kind"] for item in recoveries], ["receipt_not_delivered"])

        _, again = self.prepare(at)
        self.assertEqual(len([item for item in again if item["kind"] == "receipt_not_delivered"]), 1)
        self.assertEqual(len(self.engine.recoveries()), 1)

        notifier = FakeNotifier()
        self.engine.dispatch(notifier, at)
        self.assertIn("只把已有回执交回父工单，禁止重新制作", notifier.calls[0]["prompt"])

    def test_real_progress_removes_recovery_from_pending(self):
        self.queued_recovery(ref="#W160")
        self.engine.record_step("#W160", "核对证据", "done", output_ref="已完成三项事实核对", at=self.now + STALE + 1)
        detection, _ = self.prepare(self.now + STALE + 2)
        rows = self.engine.recoveries()
        self.assertEqual(rows[0]["status"], "progressed")

    def test_uncertain_first_send_waits_at_least_thirty_minutes(self):
        self.queued_recovery(ref="#W161")
        at = self.now + STALE
        first = FakeNotifier(DeliveryUncertain("无法确认是否送到"))
        result = self.engine.dispatch(first, at)
        self.assertEqual(result["status"], "delivery_unconfirmed")
        row = self.engine.recoveries()[0]
        self.assertGreaterEqual(row["next_reminder_at"], at + 30 * MINUTE)
        self.assertEqual(row["attempts"], 1)

        too_early = FakeNotifier()
        self.assertEqual(self.engine.dispatch(too_early, at + 29 * MINUTE)["status"], "idle")
        self.assertEqual(too_early.calls, [])
        due = FakeNotifier()
        self.assertEqual(self.engine.dispatch(due, at + 30 * MINUTE)["status"], "sent")
        self.assertEqual(len(due.calls), 1)

    def test_explicit_rejection_is_recorded_and_not_retried(self):
        self.queued_recovery(ref="#W162")
        at = self.now + STALE
        rejected = FakeNotifier(RecoveryRejected("总控明确拒绝"))
        self.assertEqual(self.engine.dispatch(rejected, at)["status"], "recovery_rejected")
        self.assertEqual(self.engine.recoveries()[0]["status"], "recovery_rejected")
        later = FakeNotifier()
        self.assertEqual(self.engine.dispatch(later, at + HOUR)["status"], "idle")
        self.assertEqual(later.calls, [])

    def test_acknowledged_obsolete_work_can_close_without_faking_recovery(self):
        self.add_work("obsolete", "W197", bot_id="article", status="done", title=f"[{FLOW} 图文制作]",
                      result_summary="旧稿已暂停、未交付")
        at = self.now + STALE
        claimed = self.engine.claim(at)
        claim_id = claimed["claim_id"]
        self.assertEqual(self.engine.close_recovery(claim_id, "W197", "superseded", "新版已接续", at)["status"], "no_acknowledged_recovery")
        self.engine.acknowledge_claim(claim_id, at)
        self.assertEqual(self.engine.close_recovery(claim_id, "W197", "superseded", "新版已接续", at)["status"], "closed")
        self.assertEqual(self.engine.recoveries()[0]["status"], "abandoned")
        self.assertEqual(self.engine.alerts()[0]["status"], "closed")
        self.assertEqual(self.engine.claim(at + 31 * MINUTE)["status"], "idle")
        self.assertEqual(self.engine.alerts()[0]["status"], "closed")
        with sqlite3.connect(self.harness) as db:
            db.execute("UPDATE works SET result_summary='后续出现了不同的结果' WHERE work_id='obsolete'")
        self.engine.detect(at + 32 * MINUTE)
        self.assertEqual(self.engine.alerts()[0]["status"], "open")

    def test_inaccessible_artifact_never_creates_invalid_result_or_reopens_alert(self):
        from unittest.mock import patch
        manifest, _ = self.make_package("W198")
        receipt = "图文回执 " + json.dumps({"manifest": manifest.relative_to(self.root).as_posix()}, ensure_ascii=False)
        self.add_work("readable-artifact", "W198", bot_id="article", status="done",
                      title=f"[{FLOW} 图文制作]", result_summary=receipt)
        at = self.now + STALE
        self.prepare(at)
        with patch.object(production_receipt, "_read_verified_package", side_effect=PermissionError("desktop denied")):
            invalid = self.engine.detect(at + MINUTE)
            self.assertFalse(any(alert["work_ref"] == "W198" for alert in invalid["alerts"]))
            self.assertFalse(any(alert["work_ref"] == "W198" for alert in invalid["recoverable"]))
            with self.engine.connect() as db:
                self.assertEqual(db.execute("SELECT business_completed FROM works WHERE work_id='readable-artifact'").fetchone()[0], 1)
        manifest.unlink()
        invalid = self.engine.detect(at + 2 * MINUTE)
        self.assertTrue(any(alert["work_ref"] == "W198" for alert in invalid["recoverable"]))
        with patch.object(production_receipt, "_read_verified_package", side_effect=PermissionError("desktop denied")):
            unknown = self.engine.detect(at + 3 * MINUTE)
            self.assertTrue(any(alert["work_ref"] == "W198" for alert in unknown["alerts"]))
            self.assertFalse(any(alert["work_ref"] == "W198" for alert in unknown["recoverable"]))

    def test_named_receipt_after_progress_resolves_same_flow_failure(self):
        flow = "FLOW-20261216-1234567890123456"
        self.deadlines[flow] = self.now + 36 * HOUR
        title = f"[{flow} 自动图文制作] 测试选题"
        self.add_work("failed-article", "W197", bot_id="article", title=title,
                      error_json="connection reset")
        at = self.now + STALE
        self.prepare(at)
        manifest, _ = self.make_package("W198", flow=flow)
        receipt = "图文回执 " + json.dumps({"manifest": manifest.relative_to(self.root).as_posix()})
        self.add_work("replacement-article", "W198", bot_id="article", title=title,
                      status="done", created=at + 1000, result_summary=f"制作进度\n{receipt}\n完成")
        detection = self.engine.detect(at + MINUTE)
        self.assertFalse(any(alert["work_ref"] in {"W197", "W198"} for alert in detection["alerts"]))
        self.assertEqual(self.engine.alerts()[0]["resolution"], "verified_replacement:W198")
        recovery = next(row for row in self.engine.recoveries() if row["work_ref"] == "W197")
        self.assertEqual(recovery["status"], "recovered")
        self.assertEqual(json.loads(recovery["detail_json"])["resolution"], "verified_replacement:W198")
        manifest.unlink()
        detection = self.engine.detect(at + 2 * MINUTE)
        self.assertTrue(any(alert["work_ref"] == "W197" for alert in detection["recoverable"]))

    def test_failed_quality_stops_recovery_when_topic_moves_to_backup(self):
        from unittest.mock import patch
        from opsloop import planning_handoff

        flow = "FLOW-20261216-1234567890123456"
        self.deadlines[flow] = self.now + 36 * HOUR
        self.add_work("failed-quality", "W201", bot_id="quality",
                      title=f"[{flow} 内部质检] ReviewContentVariant｜W198｜测试",
                      error_json="connection reset")
        at = self.now + STALE
        self.prepare(at)
        backup = {"active": [], "backups": [{"angles": [{}]}]}
        with patch.object(planning_handoff, "live_pool_state", return_value=(2, backup)), \
                patch.object(planning_handoff, "flow_for", return_value=flow):
            detection = self.engine.detect(at + MINUTE)
        self.assertFalse(any(alert["work_ref"] == "W201" for alert in detection["alerts"]))
        recovery = next(row for row in self.engine.recoveries() if row["work_ref"] == "W201")
        self.assertEqual(recovery["status"], "abandoned")
        self.assertEqual(json.loads(recovery["detail_json"])["resolution"], "topic_in_backup")
        with patch.object(planning_handoff, "live_pool_state", return_value=(2, None)):
            detection = self.engine.detect(at + 2 * MINUTE)
        self.assertFalse(any(alert["work_ref"] == "W201" for alert in detection["alerts"]))

    def test_control_pull_migrates_only_confirmed_legacy_rejection_and_acks(self):
        self.queued_recovery(ref="W190")
        at = self.now + STALE
        error = ('shell-init: Operation not permitted; dsh: session "session-old" runs under '
                 'agent preset "standard", which the one-shot runner does not compose')
        self.engine.dispatch(FakeNotifier(RecoveryRejected(error)), at)
        original = self.engine.recoveries()[0]
        self.assertEqual(self.engine.dispatch(at=at + MINUTE)["status"], "idle")
        claimed = self.engine.claim(at + MINUTE)
        self.assertEqual(claimed["status"], "claimed")
        self.assertEqual(claimed["count"], 1)
        self.assertIn("W190", claimed["instructions"])
        rows = {row["recovery_id"]: row for row in self.engine.recoveries()}
        self.assertEqual(rows[original["recovery_id"]]["status"], "recovery_rejected")
        new_id = claimed["recovery_ids"][0]
        self.assertEqual(rows[new_id]["status"], "delivery_unconfirmed")
        self.assertEqual(self.engine.claim(at + 2 * MINUTE)["status"], "idle")
        self.assertEqual(self.engine.acknowledge_claim(claimed["claim_id"], at + 2 * MINUTE)["count"], 1)
        self.assertEqual(self.engine.acknowledge_claim(claimed["claim_id"], at + 2 * MINUTE)["count"], 0)
        self.assertEqual({row["recovery_id"]: row for row in self.engine.recoveries()}[new_id]["status"], "sent")

    def test_control_pull_never_reopens_frozen_expired_or_unrelated_rejection(self):
        self.add_work("frozen", "W191", title=f"[{FLOW} 测试]", error_json="connection reset")
        self.add_work("expired", "W192", title=f"[{RESET_FLOW} 测试]", error_json="connection reset")
        self.add_work("unrelated", "W193", error_json="connection reset")
        at = self.now + STALE
        self.prepare(at)
        self.engine.dispatch(FakeNotifier(RecoveryRejected('runs under agent preset "standard", which the one-shot runner does not compose')), at)
        with self.engine.connect() as db:
            db.execute("UPDATE recoveries SET last_error='用户拒绝' WHERE work_ref='W193'")
        (self.root / "config").mkdir()
        (self.root / "config/graphic-retirements.json").write_text(json.dumps({"discarded_works": ["W191"]}))
        self.deadlines[RESET_FLOW] = at
        self.assertEqual(self.engine.claim(at + MINUTE)["status"], "idle")
        self.assertEqual(len(self.engine.recoveries()), 3)
        self.assertTrue(all(row["status"] == "recovery_rejected" for row in self.engine.recoveries()))

    def test_background_only_queues_and_unconfirmed_claim_waits(self):
        self.queued_recovery(ref="W194")
        at = self.now + STALE
        self.assertEqual(self.engine.dispatch(at=at)["status"], "queued")
        self.assertEqual(self.engine.recoveries()[0]["attempts"], 0)
        preview = self.engine.claim(at, preview=True)
        self.assertEqual(preview, {"status": "ready", "count": 1})
        self.assertEqual(self.engine.recoveries()[0]["attempts"], 0)
        self.assertEqual(self.engine.recoveries()[0]["reminders"], 0)
        first = self.engine.claim(at)
        self.assertEqual(first["status"], "claimed")
        self.assertEqual(self.engine.claim(at + 29 * MINUTE)["status"], "idle")
        reminder = self.engine.claim(at + 30 * MINUTE)
        self.assertEqual(reminder["status"], "claimed")
        self.assertIn("进度提醒", reminder["instructions"])
        self.assertEqual(self.engine.acknowledge_claim(first["claim_id"], at + 30 * MINUTE)["count"], 0)
        self.assertEqual(self.engine.acknowledge_claim(reminder["claim_id"], at + 30 * MINUTE)["count"], 1)

    def test_multiple_recoveries_are_combined_into_one_message(self):
        self.add_work("merge-1", "#W170", error_json="connection reset")
        self.add_work("merge-2", "#W171", error_json="gateway timeout")
        self.prepare(self.now + STALE)
        self.assertEqual(len(self.engine.recoveries()), 2)
        notifier = FakeNotifier()
        result = self.engine.dispatch(notifier, self.now + STALE)
        self.assertEqual(result["sent"], 2)
        self.assertEqual(len(notifier.calls), 1)
        self.assertIn("#W170", notifier.calls[0]["prompt"])
        self.assertIn("#W171", notifier.calls[0]["prompt"])

    def test_reminders_run_every_thirty_minutes_for_at_most_three_times(self):
        self.queued_recovery(ref="#W180")
        at = self.now + STALE
        self.assertEqual(self.engine.dispatch(FakeNotifier(), at)["status"], "sent")
        for number, delay in enumerate((30, 60, 90), 1):
            result = self.engine.dispatch(FakeNotifier(), at + delay * MINUTE)
            self.assertEqual(result["status"], "sent")
            self.assertEqual(self.engine.recoveries()[0]["reminders"], number)
        no_more = FakeNotifier()
        self.assertEqual(self.engine.dispatch(no_more, at + 120 * MINUTE)["status"], "idle")
        self.assertEqual(no_more.calls, [])

    def test_failed_reminders_do_not_use_up_successful_reminder_count(self):
        self.queued_recovery(ref="#W181")
        at = self.now + STALE
        self.assertEqual(self.engine.dispatch(FakeNotifier(), at)["status"], "sent")
        for delay in (30, 40, 50):
            result = self.engine.dispatch(FakeNotifier(RuntimeError("普通发送失败")), at + delay * MINUTE)
            self.assertEqual(result["status"], "send_failed")
        row = self.engine.recoveries()[0]
        self.assertEqual(row["status"], "needs_manual")
        self.assertEqual(row["reminders"], 0)
        self.assertEqual(row["failure_count"], 3)

    def test_three_failed_initial_sends_go_to_manual(self):
        self.queued_recovery(ref="#W182")
        at = self.now + STALE
        for delay in (0, 10, 20):
            result = self.engine.dispatch(FakeNotifier(RuntimeError("普通发送失败")), at + delay * MINUTE)
            self.assertEqual(result["status"], "send_failed")
        row = self.engine.recoveries()[0]
        self.assertEqual(row["status"], "needs_manual")
        self.assertEqual(row["failure_count"], 3)

    def test_last_uncertain_reminder_turns_manual_after_the_wait(self):
        self.queued_recovery(ref="#W183")
        at = self.now + STALE
        self.engine.dispatch(FakeNotifier(), at)
        self.engine.dispatch(FakeNotifier(), at + 30 * MINUTE)
        self.engine.dispatch(FakeNotifier(), at + 60 * MINUTE)
        uncertain = FakeNotifier(DeliveryUncertain("最后一次可能已送达"))
        self.assertEqual(self.engine.dispatch(uncertain, at + 90 * MINUTE)["status"], "delivery_unconfirmed")
        self.assertEqual(self.engine.recoveries()[0]["reminders"], 3)
        no_retry = FakeNotifier()
        self.assertEqual(self.engine.dispatch(no_retry, at + 119 * MINUTE)["status"], "idle")
        self.assertEqual(no_retry.calls, [])
        self.assertEqual(self.engine.dispatch(FakeNotifier(), at + 120 * MINUTE)["status"], "idle")
        self.assertEqual(self.engine.recoveries()[0]["status"], "needs_manual")

    def test_historical_orders_are_ignored_on_first_scan(self):
        self.add_work("old-W41", "#W41", status="done", result_summary="完成", created=self.now - 2000)
        self.add_work("old-W89", "#W89", status="failed", error_json="connection reset", created=self.now - 1000)
        detection, recoveries = self.prepare(self.now + 1000)
        self.assertEqual(recoveries, [])
        self.assertFalse(any(item["work_ref"] in {"#W41", "#W89"} for item in detection["alerts"]))

    def test_done_work_without_a_real_result_is_flagged_but_old_done_work_is_not(self):
        self.add_work("false-done", "#W190", bot_id="control", status="done", result_summary="完成")
        self.add_work("old-false-done", "#W189", bot_id="control", status="done", result_summary="完成", created=self.now - 1000)
        detection, recoveries = self.prepare(self.now + 1000)
        flagged = [item for item in detection["alerts"] if item["work_ref"] == "#W190"]
        self.assertTrue(flagged)
        self.assertTrue(any(item["kind"] == "completed_result_missing" for item in recoveries))
        self.assertFalse(any(item["work_ref"] in {"#W189", "#W190"} for item in detection["alerts"] if item["work_ref"] == "#W189"))

    def test_verified_package_survives_an_empty_rerun_then_fails_when_a_file_changes(self):
        manifest, _ = self.make_package("W200")
        receipt = "图文回执 " + json.dumps({"manifest": manifest.relative_to(self.root).as_posix()}, ensure_ascii=False)
        self.add_work(
            "verified", "W200", bot_id="article", status="done", title=f"[{FLOW} 图文制作]",
            result_summary=receipt,
        )
        self.engine.sync_works(self.now + 1000)
        self.assertEqual(self.engine.work("W200")["work"]["business_completed"], 1)

        with sqlite3.connect(self.harness) as db:
            db.execute("UPDATE works SET result_summary=NULL, result_ref=NULL, status='running' WHERE work_id='verified'")
        self.engine.sync_works(self.now + 2000)
        work = self.engine.work("W200")["work"]
        self.assertEqual(work["business_completed"], 1)
        self.assertIn("图文回执", work["result_summary"])

        (manifest.parent / "正文.md").write_bytes(b"changed-content")
        self.engine.sync_works(self.now + 3000)
        self.assertEqual(self.engine.work("W200")["work"]["business_completed"], 0)

    def test_receipt_rejects_missing_changed_wrong_size_wrong_hash_bad_image_and_bad_text(self):
        cases = ("missing", "changed", "size", "hash", "image", "text")
        for index, case in enumerate(cases, 1):
            with self.subTest(case=case):
                ref = f"W21{index}"
                manifest, data = self.make_package(ref, flow=f"FLOW-20261216-CHECK{index}")
                folder = manifest.parent
                note = folder / "正文.md"
                image = folder / "封面.png"
                summary = "图文回执 " + json.dumps({"manifest": manifest.relative_to(self.root).as_posix()}, ensure_ascii=False)
                valid = production_receipt.verify_receipt(
                    self.root, work_ref=ref, flow=f"FLOW-20261216-CHECK{index}",
                    project="ai-b2b-pilot", result_summary=summary,
                )
                self.assertTrue(valid["verified"])
                if case == "missing":
                    note.unlink()
                elif case == "changed":
                    original = note.read_bytes()
                    note.write_bytes(b"X" + original[1:])
                elif case == "size":
                    note.write_bytes(note.read_bytes() + b"x")
                elif case == "hash":
                    record = data["package_manifest"]["files"][0]
                    record["sha256"] = "0" * 64
                    self.save_manifest(manifest, data)
                elif case == "image":
                    bad = b"notapng!" + b"x" * 8
                    image.write_bytes(bad)
                    record = data["package_manifest"]["files"][1]
                    record["bytes"] = len(bad)
                    record["sha256"] = hashlib.sha256(bad).hexdigest()
                    self.save_manifest(manifest, data)
                else:
                    bad = b"\xff\xfe\x00"
                    note.write_bytes(bad)
                    record = data["package_manifest"]["files"][0]
                    record["bytes"] = len(bad)
                    record["sha256"] = hashlib.sha256(bad).hexdigest()
                    self.save_manifest(manifest, data)
                invalid = production_receipt.verify_receipt(
                    self.root, work_ref=ref, flow=f"FLOW-20261216-CHECK{index}",
                    project="ai-b2b-pilot", result_summary=summary,
                )
                self.assertFalse(invalid["verified"])
                self.assertEqual(invalid["reason"], "artifact_invalid")

    def test_redaction_helper_also_handles_json_fields(self):
        cleaned = redact_secrets("网络异常 Bearer abc.def token=some-secret 密码：中文口令")
        self.assertNotIn("abc.def", cleaned)
        self.assertNotIn("some-secret", cleaned)
        self.assertNotIn("中文口令", cleaned)


if __name__ == "__main__":
    unittest.main()
