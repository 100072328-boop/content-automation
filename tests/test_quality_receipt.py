import base64
import hashlib
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from opsloop import quality_handoff, quality_receipt
from opsloop.project_control import ProjectGate


MINIMAL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAAC0lEQVR4nGNgAAIAAAUAAXpeqz8AAAAASUVORK5CYII=")


class QualityReceiptTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE works (work_id, bot_id, parent_work_id, work_ref, status, title,
                workspace_dir, privacy_scoped, visibility);
            CREATE TABLE calls (call_id, parent_work_id, child_work_id, caller_bot_id, callee_bot_id,
                visible_scope, status, delivery_status, created_at, delivered_at, result_summary);
        """)
        self.matches = {role: (role, role, 0) for role in ("control", "article", "quality")}
        self.db.execute("INSERT INTO works VALUES ('root', 'control', NULL, NULL, 'idle', NULL, ?, 0, 'direct')",
                        (str(self.root),))
        self.flow = "FLOW-20261217-01"
        self.manifest = "交付/稿件/成品清单.json"
        target = self.root / self.manifest
        target.parent.mkdir(parents=True)
        entries = []
        for name, data in (("正文.md", b"note"), ("封面.png", MINIMAL_PNG)):
            (target.parent / name).write_bytes(data)
            entries.append({"path": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        target.write_text(json.dumps({
            "candidate_result": {"project_id": quality_receipt.PROJECT, "mode": "internal",
                                 "production_status": "local_files_created", "delivery_status": "not_submitted"},
            "package_manifest": {"internal_only": True, "inputs": {"flow_ref": self.flow, "work_ref": "#W1"},
                                 "files": entries},
            "content_variant": {"project_id": quality_receipt.PROJECT, "title": "验收稿件", "format": "image_note",
                                "note_file": "正文.md", "card_order": ["封面.png"]},
        }), encoding="utf-8")
        self.sha = hashlib.sha256(target.read_bytes()).hexdigest()
        self.add_work("W1", "article", f"[{self.flow} 自动图文制作] 题目", 1,
                      "图文回执 " + json.dumps({"manifest": self.manifest}))
        self.receipt = {"schema_version": "1.0", "mode": "internal", "project_id": quality_receipt.PROJECT,
                        "flow": self.flow, "review_work": "W2", "source_work": "W1", "manifest": self.manifest,
                        "package_sha256": self.sha, "result_code": "QUALITY_UNVERIFIED", "summary": "许可待核实",
                        "issues": [{"location": "封面", "problem": "缺少字体许可", "owner": "C03"}],
                        "external_call_count": 0, "policy_decision_ref": None, "emitted_events": []}

    def add_work(self, work, role, title, at, result, visibility="direct"):
        self.db.execute("INSERT INTO works VALUES (?, ?, 'root', ?, 'done', ?, ?, 0, ?)",
                        (work, role, work, title, str(self.root), visibility))
        self.db.execute("INSERT INTO calls VALUES (?, 'root', ?, 'control', ?, ?, 'done', 'delivered', ?, ?, ?)",
                        (work, work, role, visibility, at, at, result))

    def quality_title(self):
        return f"[{self.flow} 内部质检] ReviewContentVariant｜W1｜题目"

    def read(self):
        return quality_receipt.receipts(self.db, self.matches, self.root)

    def mark_structure_required(self):
        target = self.root / self.manifest
        manifest = json.loads(target.read_text(encoding="utf-8"))
        manifest.setdefault("production_check", {})["concrete_structure_review"] = "pass"
        target.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        self.sha = hashlib.sha256(target.read_bytes()).hexdigest()
        return hashlib.sha256(MINIMAL_PNG).hexdigest()

    def structure_review(self, cover_sha, state="pass"):
        return [{
            "page": 1, "sha256": cover_sha, "presence": "present",
            "evidence": "逐张查看实际渲染 PNG，并核对首图车辆的整体结构",
            "objects": [{
                "name": "合成测试车辆", "kind": "vehicle",
                "checks": {key: state for key in
                           ("structure", "proportion", "perspective", "connections")},
                "evidence": "核对轮拱、轴距、车窗、车门与车身连接及透视关系",
                "reference": "可靠车型三视图，已核对使用许可",
            }],
        }]

    def structured_receipt(self, *, state="pass", result_code="QUALITY_CLEAR"):
        cover_sha = self.mark_structure_required()
        issues = [] if result_code == "QUALITY_CLEAR" else [
            {"location": "首图 card-01.png", "problem": "车辆结构或连接不成立，须重做", "owner": "C03"}]
        return {
            **self.receipt,
            "schema_version": "1.1",
            "package_sha256": self.sha,
            "result_code": result_code,
            "summary": "结构与许可均已逐张核验" if result_code == "QUALITY_CLEAR" else "具象结构硬失败，退回重做",
            "issues": issues,
            "card_order": ["封面.png"],
            "card_sha256": [cover_sha],
            "structure_review": self.structure_review(cover_sha, state),
        }

    def add_quality_receipt(self, receipt, work="W2", at=2):
        self.add_work(work, "quality", self.quality_title(), at,
                      "质检回执 " + json.dumps(receipt, ensure_ascii=False))

    def test_same_project_delivery_and_current_digest_required(self):
        self.add_work("W2", "quality", self.quality_title(), 2,
                      "质检回执 " + json.dumps(self.receipt, ensure_ascii=False))
        self.add_work("W3", "quality", self.quality_title(), 3, "假结果", visibility="private")
        results = self.read()
        self.assertEqual(1, len(results))
        self.assertEqual("W2", results[0]["work"])
        self.assertEqual("QUALITY_UNVERIFIED", results[0]["code"])
        self.assertEqual("C03", results[0]["issues"][0]["owner"])
        with (self.root / self.manifest).open("a", encoding="utf-8") as handle:
            handle.write("\n")
        self.assertNotIn("code", self.read()[0])
        ProjectGate(self.root).save("running", lastResetAt="2026-12-17T00:00:00+08:00")
        self.assertEqual([], self.read())

    def test_legacy_refusal_is_not_a_quality_result(self):
        self.add_work("W2", "quality", self.quality_title(), 2,
                      "**C05 工单：#W2｜受理状态：未正式受理（存在阻断）**")
        self.assertEqual("送检未受理", self.read()[0]["label"])
        self.assertFalse(self.read()[0]["structured"])

    def test_pass_identity_is_bound_to_the_latest_review_of_the_source(self):
        self.receipt.update(result_code="QUALITY_CLEAR", summary="质检通过", issues=[])
        self.add_work("W2", "quality", self.quality_title(), 2,
                      "质检回执 " + json.dumps(self.receipt, ensure_ascii=False))
        result, = self.read()
        self.assertEqual("QUALITY_CLEAR", result["code"])
        self.assertEqual(quality_receipt.publish_archive.package_identity(self.manifest, self.sha),
                         result["packageIdentity"])

        self.add_work("W3", "quality", self.quality_title(), 3, "等待确认")
        result, = self.read()
        self.assertEqual("W3", result["work"])
        self.assertNotIn("code", result)

    def test_automatic_dispatch_only_enqueues_a_current_delivered_unreviewed_package(self):
        def queue(active):
            return quality_handoff.candidates(self.db, self.matches, self.root, active, None,
                                              now=datetime.fromtimestamp(1, timezone.utc))

        self.assertEqual([], queue(set())["items"])
        first, = queue({self.flow})["items"]
        self.assertEqual(f"{self.flow}-C05-W1-{self.sha}", first["request_id"])
        self.assertEqual(first, queue({self.flow})["items"][0])

        self.add_work("W2", "quality", self.quality_title(), 2, None)
        self.db.execute("UPDATE calls SET status='open', delivery_status='pending' WHERE call_id='W2'")
        queued = queue({self.flow})
        self.assertEqual(1, queued["in_flight"])
        self.assertEqual([], queued["items"])
        self.db.execute("UPDATE calls SET status='done', delivery_status='delivered' WHERE call_id='W2'")
        self.assertEqual([], queue({self.flow})["items"])

    def test_full_receipt_file_is_bound_to_review_work_and_hash(self):
        receipt = self.structured_receipt()
        source = quality_receipt.review_source(self.root, "W1", {
            "manifest": self.manifest, "sha256": self.sha})
        receipt["summary"] = "逐页核验图片结构和证据"
        link = quality_receipt.save_receipt(self.root, self.flow, "W2", source, receipt)
        self.add_work("W2", "quality", self.quality_title(), 2, link)
        self.assertEqual("QUALITY_CLEAR", self.read()[0]["code"])
        self.assertIsNone(quality_receipt.parse_receipt(link, self.flow, "W3", source, root=self.root))
        path = next((self.root / quality_receipt.RECEIPT_DIRECTORY).glob("*.json"))
        path.write_text(path.read_text() + " ")
        self.assertFalse(self.read()[0]["structured"])

    def test_truncated_harness_review_is_retried_once(self):
        self.add_work("W2", "quality", self.quality_title(), 2,
                      ('质检回执 {"summary":"' + "核" * 2000)[:2000])
        first, = quality_handoff.candidates(self.db, self.matches, self.root, {self.flow}, None,
                                            now=datetime.fromtimestamp(1, timezone.utc))["items"]
        self.assertTrue(first["request_id"].endswith("-retry-W2"))
        self.add_work("W3", "quality", self.quality_title(), 3, "等待确认")
        self.assertEqual([], quality_handoff.candidates(self.db, self.matches, self.root, {self.flow}, None,
                                                         now=datetime.fromtimestamp(1, timezone.utc))["items"])

    def test_active_transient_quality_failure_retries_once(self):
        self.db.execute("ALTER TABLE works ADD COLUMN error_json")
        self.db.execute("""INSERT INTO works VALUES ('W2','quality','root','W2','failed',?, ?,0,'direct',
                                                   'Malformed server-sent event JSON')""",
                        (self.quality_title(), str(self.root)))
        self.db.execute("""INSERT INTO calls VALUES ('W2','root','W2','control','quality','direct',
                                                  'failed','delivered',2,3,NULL)""")
        now = datetime.fromtimestamp(1, timezone.utc)
        def queue(active):
            return quality_handoff.candidates(self.db, self.matches, self.root, active, None,
                                              now=now)["items"]

        self.assertEqual(queue(set()), [])
        [retry] = queue({self.flow})
        self.assertTrue(retry["request_id"].endswith("-retry-W2"))
        self.db.execute("UPDATE works SET error_json='user_aborted' WHERE work_id='W2'")
        self.assertEqual(queue({self.flow}), [])
        self.db.execute("UPDATE works SET error_json='connection reset' WHERE work_id='W2'")
        self.db.execute("""INSERT INTO works VALUES ('W3','quality','root','W3','failed',?, ?,0,'direct',
                                                   'connection reset')""",
                        (self.quality_title(), str(self.root)))
        self.db.execute("""INSERT INTO calls VALUES ('W3','root','W3','control','quality','direct',
                                                  'failed','delivered',4,5,NULL)""")
        self.assertEqual(queue({self.flow}), [])

    def test_unreviewed_delivery_expires_after_36_hours(self):
        deadline = datetime.fromtimestamp(.001, timezone.utc) + timedelta(hours=36)
        self.assertEqual(1, len(quality_handoff.candidates(
            self.db, self.matches, self.root, {self.flow}, None, now=deadline)["items"]))
        self.assertEqual([], quality_handoff.candidates(
            self.db, self.matches, self.root, {self.flow}, None, now=deadline + timedelta(seconds=1))["items"])

    def test_expired_original_source_removes_passed_quality_receipt(self):
        self.receipt.update(result_code="QUALITY_CLEAR", summary="质检通过", issues=[])
        self.add_work("W2", "quality", self.quality_title(), 2,
                      "质检回执 " + json.dumps(self.receipt, ensure_ascii=False))
        deadline = datetime.fromtimestamp(100, timezone.utc)
        deadlines = {self.flow: deadline}
        self.assertEqual("QUALITY_CLEAR", quality_receipt.receipts(
            self.db, self.matches, self.root, now=deadline, deadlines=deadlines)[0]["code"])
        self.assertEqual([], quality_receipt.receipts(
            self.db, self.matches, self.root, now=deadline + timedelta(seconds=1), deadlines=deadlines))

    def test_preflight_rejects_changed_asset_with_same_size(self):
        source = {"manifest": self.manifest, "sha256": self.sha}
        self.assertEqual(self.sha, quality_receipt.review_source(self.root, "W1", source)["package_sha256"])
        (self.root / "交付/稿件/正文.md").write_bytes(b"edit")
        with self.assertRaisesRegex(ValueError, "哈希不符"):
            quality_receipt.review_source(self.root, "W1", source)

    def test_structure_marked_package_rejects_schema_1_0_even_with_clear(self):
        self.mark_structure_required()
        self.receipt.update(schema_version="1.0", package_sha256=self.sha,
                            result_code="QUALITY_CLEAR", summary="质检通过", issues=[])
        self.add_quality_receipt(self.receipt)
        result, = self.read()
        self.assertFalse(result["structured"])
        self.assertNotIn("code", result)

    def test_structure_marked_package_accepts_bound_schema_1_1_clear(self):
        receipt = self.structured_receipt()
        self.add_quality_receipt(receipt)
        result, = self.read()
        self.assertEqual("QUALITY_CLEAR", result["code"])
        self.assertEqual(receipt["card_order"], quality_receipt.review_source(
            self.root, "W1", {"manifest": self.manifest, "sha256": self.sha})["card_order"])

    def test_schema_1_1_rejects_wrong_card_order_or_hash(self):
        receipt = self.structured_receipt()
        source = quality_receipt.review_source(
            self.root, "W1", {"manifest": self.manifest, "sha256": self.sha})
        bad_order = {**receipt, "card_order": ["另一张.png"]}
        bad_hash = {**receipt, "card_sha256": ["0" * 64]}
        for changed in (bad_order, bad_hash):
            line = "质检回执 " + json.dumps(changed, ensure_ascii=False)
            self.assertIsNone(quality_receipt.parse_receipt(line, self.flow, "W2", source))

    def test_schema_1_1_rejects_missing_pages_and_empty_evidence(self):
        receipt = self.structured_receipt()
        source = quality_receipt.review_source(
            self.root, "W1", {"manifest": self.manifest, "sha256": self.sha})
        missing_page = {**receipt, "structure_review": []}
        empty_evidence = json.loads(json.dumps(receipt, ensure_ascii=False))
        empty_evidence["structure_review"][0]["objects"][0]["evidence"] = ""
        missing_check = json.loads(json.dumps(receipt, ensure_ascii=False))
        missing_check["structure_review"][0]["objects"][0]["checks"].pop("connections")
        for changed in (missing_page, empty_evidence, missing_check):
            line = "质检回执 " + json.dumps(changed, ensure_ascii=False)
            self.assertIsNone(quality_receipt.parse_receipt(line, self.flow, "W2", source))

    def test_failed_structure_check_cannot_be_cleared(self):
        failed_clear = self.structured_receipt(state="fail", result_code="QUALITY_CLEAR")
        source_fail = {**failed_clear, "issues": []}
        self.add_quality_receipt(source_fail)
        result, = self.read()
        self.assertFalse(result["structured"])
        self.assertNotIn("code", result)

    def test_failed_structure_check_with_rework_receipt_is_accepted(self):
        receipt = self.structured_receipt(state="fail", result_code="QUALITY_REWORK")
        self.add_quality_receipt(receipt)
        result, = self.read()
        self.assertEqual("QUALITY_REWORK", result["code"])
        self.assertEqual("C03", result["issues"][0]["owner"])

    def test_unknown_structure_check_cannot_clear(self):
        receipt = self.structured_receipt(state="unknown", result_code="QUALITY_CLEAR")
        self.add_quality_receipt(receipt)
        result, = self.read()
        self.assertFalse(result["structured"])
        self.assertNotIn("code", result)

    def test_retired_work_cannot_retain_a_quality_pass(self):
        self.receipt.update(result_code="QUALITY_CLEAR", summary="质检通过", issues=[])
        self.add_quality_receipt(self.receipt)
        self.assertEqual("QUALITY_CLEAR", self.read()[0]["code"])
        rule_file = self.root / "config/graphic-retirements.json"
        rule_file.parent.mkdir()
        rule_file.write_text(json.dumps({"discarded_works": ["W1"]}), encoding="utf-8")
        self.assertEqual([], self.read())
