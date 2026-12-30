import base64
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import sqlite3
import threading
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from opsloop import xhs_policy as policy, xhs_publish as publisher, xhs_schedule as schedule
from opsloop.project_control import ProjectGate, write_json
from opsloop.publish_archive import archive_entries, read_json


FIRST_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg==")
SECOND_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYPj/HwADAgH/5ncLrgAAAABJRU5ErkJggg==")


class XiaohongshuPublishTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.worker = self.root / "worker"
        self.worker.mkdir()
        self.home = self.root / "harness"
        self.home.mkdir()
        self.db = sqlite3.connect(self.home / "coordination.sqlite")
        self.addCleanup(self.db.close)
        workspace = self.root
        evidence_reader = policy.source_evidence

        def real_receipt(root, work, reset, **kwargs):
            return evidence_reader(root, work, reset, **{**kwargs, "home": self.home, "workspace": workspace})

        fixture_clock = patch.object(publisher, "now", side_effect=lambda: self.current)
        fixtures = patch.object(policy, "source_evidence", side_effect=real_receipt)
        for mock in (fixture_clock, fixtures):
            mock.start()
            self.addCleanup(mock.stop)
        self.current = datetime(2026, 12, 17, 5, 55, tzinfo=timezone.utc)
        self.config = self.worker / policy.CONFIG
        self.account = {
            "id": "fixture", "name": "隔离账号", "browser_account": "a" * 64,
            "author_id": "1" * 24,
            "enabled": True, "timezone": "Asia/Shanghai",
            "daily_limit": 1, "weekly_limit": 2, "min_interval_minutes": 60,
            "windows": {str(day): [["14:00", "16:00"]] for day in range(1, 8)},
            "blackouts": {},
        }
        self.configure_account()
        self.db.executescript("""
            CREATE TABLE works (work_id, bot_id, parent_work_id, work_ref, status, title,
                workspace_dir, privacy_scoped, visibility);
            CREATE TABLE calls (call_id, parent_work_id, child_work_id, caller_bot_id, callee_bot_id,
                visible_scope, status, delivery_status, created_at, delivered_at, result_summary);
        """)
        self.db.execute("INSERT INTO works VALUES ('root', 'control', NULL, NULL, 'idle', NULL, ?, 0, 'direct')",
                        (str(self.root),))
        write_json(self.home / "state.json", {"bots": {role: {
            "id": role, "name": name, "workDir": str(self.root),
        } for name, role in policy.quality.ROLE_NAMES.items()}})
        self.delivery("W1", "W11")

    def add_work(self, work, role, title, when, result, *, status="done"):
        self.db.execute("INSERT INTO works VALUES (?, ?, 'root', ?, ?, ?, ?, 0, 'direct')",
                        (work, role, work, status, title, str(self.root)))
        self.db.execute("INSERT INTO calls VALUES (?, 'root', ?, 'control', ?, 'direct', ?, ?, ?, ?, ?)",
                        (work, work, role, status, "delivered" if status == "done" else "pending",
                         when, when if status == "done" else None, result))
        self.db.commit()

    def delivery(self, work, review_work, flow="FLOW-20261217-01", priority="standard", source_published_at=None,
                 note="# 隔离验收\n正文。示例来源。"):
        folder = self.root / "交付" / work
        folder.mkdir(parents=True)
        assets = {"正文.md": note.encode(), "首图.png": FIRST_PNG, "尾图.png": SECOND_PNG}
        variant = {"project_id": publisher.PROJECT, "title": "隔离验收", "format": "image_note",
                   "note_file": "正文.md", "card_order": ["首图.png", "尾图.png"]}
        entries = []
        for name, content in assets.items():
            (folder / name).write_bytes(content)
            entries.append({"path": name, "bytes": len(content), "sha256": sha256(content).hexdigest()})
        package = folder / "成品清单.json"
        self.flow = flow
        write_json(package, {
            "candidate_result": {"project_id": publisher.PROJECT, "mode": "internal",
                                 "production_status": "local_files_created", "delivery_status": "not_submitted"},
            "package_manifest": {"internal_only": True, "inputs": {
                "work_ref": "#" + work, "flow_ref": self.flow, "editorial_priority": priority}, "files": entries},
            "content_variant": variant,
            "citation_map": {"note": [{"status": "verified", "use_scope": "external_reference_allowed",
                "rights_ref": "fixture", "publisher": "示例来源", "source_url": "https://example.invalid/",
                **({"source_published_at": source_published_at} if source_published_at else {}),
                "valid_until": "2026-12-21T16:00:00+08:00"}]},
        })
        manifest = package.relative_to(self.root).as_posix()
        self.add_work(work, "article", f"[{self.flow} 自动图文制作] 隔离验收", 1,
                      "图文回执 " + json.dumps({"manifest": manifest}))
        self.add_work(review_work, "quality", self.review_title(work), 2, "质检回执 " + json.dumps({
            "schema_version": "1.0", "mode": "internal", "project_id": publisher.PROJECT, "flow": self.flow,
            "review_work": review_work, "source_work": work, "manifest": manifest,
            "package_sha256": sha256(package.read_bytes()).hexdigest(), "result_code": "QUALITY_CLEAR",
            "summary": "隔离验收", "rule_ref": "fixture-rule-v1", "issues": [],
            "policy_decision_ref": None, "external_call_count": 0, "emitted_events": [],
        }))

    def review_title(self, work):
        return f"[{self.flow} 内部质检] ReviewContentVariant｜{work}｜隔离验收"

    def configure_account(self):
        write_json(self.config / "accounts.json", {"accounts": [self.account]})

    def request(self, work="#w1", **kwargs):
        return publisher.new_intent(self.root, self.worker, work, **kwargs)

    def due(self):
        self.current = datetime(2026, 12, 17, 6, 1, tzinfo=timezone.utc)

    def consume(self, options, action):
        publisher.checkpoint(self.worker, options["jobId"], action, options["gate"]["token"])

    def test_opt_in_only_and_idempotent_schedule_without_platform_gateway(self):
        self.delivery("W2", "W12")
        self.assertEqual([], publisher.dispatch(self.worker))
        first = self.request()
        self.assertEqual("SCHEDULED", first["status"])
        self.assertEqual("2026-12-17T14:00:00+08:00", first["starts_at"])
        self.assertEqual(first, self.request("W1"))
        with patch.object(publisher, "browser", side_effect=AssertionError("unexpected browser")):
            self.assertEqual([], publisher.dispatch(self.worker))
        self.assertIsNone(schedule.get_intent(self.worker, "W2"))
        self.assertIsNone(publisher.attempt_for(self.worker, "xhs-W1"))

    def test_truncated_graphic_receipt_uses_only_bound_harness_result(self):
        self.db.executescript("""
            ALTER TABLE works ADD COLUMN result_ref;
            ALTER TABLE works ADD COLUMN result_summary;
            ALTER TABLE calls ADD COLUMN result_ref;
        """)
        receipt, = self.db.execute("SELECT result_summary FROM calls WHERE call_id='W1'").fetchone()
        summary = "制作进度" * 500
        result_ref = "3c88f388-ced3-49fb-953a-e2954e138c06.txt"
        folder = self.home / "handoff-results"
        folder.mkdir()
        (folder / result_ref).write_text(summary + "\n" + receipt, encoding="utf-8")
        self.db.execute("UPDATE works SET result_summary=?, result_ref=? WHERE work_ref='W1'",
                        (summary, result_ref))
        self.db.execute("UPDATE calls SET result_summary=?, result_ref=? WHERE call_id='W1'",
                        (summary, result_ref))
        self.db.commit()
        self.assertEqual("W11", policy.source_evidence(self.root, "W1", None)["quality_ref"])

        self.db.execute("UPDATE works SET result_ref=NULL WHERE work_ref='W1'")
        self.db.commit()
        with self.assertRaisesRegex(policy.Block, "PACKAGE_INVALID"):
            policy.source_evidence(self.root, "W1", None)

    def test_background_publication_uses_hash_bound_receipt_mirror(self):
        line, = self.db.execute("SELECT result_summary FROM calls WHERE call_id='W11'").fetchone()
        receipt = json.loads(line[len(policy.quality.PREFIX):])
        source = policy.source_evidence(self.root, "W1", None, require_review=False)
        with (patch.object(policy.quality, "LIVE_ROOT", self.root),
              patch.object(policy.quality, "PUBLISH_RUNTIME", self.worker)):
            link = policy.quality.save_receipt(self.root, self.flow, "W11", source, receipt)
        self.db.execute("UPDATE calls SET result_summary=? WHERE call_id='W11'", (link,))
        self.db.commit()
        digest = json.loads(link[len(policy.quality.FILE_PREFIX):])["sha256"]
        original = policy.quality.receipt_file(self.root, "W11", digest)
        mirror = policy.quality.receipt_file(self.worker, "W11", digest)
        self.assertEqual(original.read_bytes(), mirror.read_bytes())
        original.unlink()  # The background worker cannot read the Desktop receipt.
        self.assertEqual("SCHEDULED", self.request()["status"])
        mirror.write_bytes(mirror.read_bytes() + b" ")
        with self.assertRaisesRegex(policy.Block, "QUALITY_RECEIPT_INVALID"):
            policy.source_evidence(self.worker, "W1", None)

    def test_original_source_deadline_blocks_expired_unpublished_content(self):
        source = self.current - timedelta(hours=37)
        self.delivery("W2", "W12", source_published_at=source.isoformat())
        result = self.request("W2")
        self.assertEqual("BLOCKED", result["status"])
        self.assertEqual("SOURCE_OVER_36_HOURS", result["reason"])
        self.assertIsNone(publisher.attempt_for(self.worker, "xhs-W2"))

    def test_regular_fallback_starts_at_1130_and_registers_only_one(self):
        from opsloop import xhs_daily

        first_flow = self.flow
        self.delivery("W2", "W12", "FLOW-20261217-02")
        self.delivery("W3", "W13", "FLOW-20261217-03")
        self.account.update(auto_select_daily=True, daily_limit=3,
                            windows={str(day): [["10:00", "16:00"]] for day in range(1, 8)})
        self.configure_account()
        end = "2026-12-17T16:00:00+08:00"
        cards = [{"flow": flow, "score": score, "handoff_until": end,
                  "editorial_priority": "standard"} for flow, score in
                 [(first_flow, 72), ("FLOW-20261217-02", 84), ("FLOW-20261217-03", 69)]]
        real_shortlist = xhs_daily.shortlist
        with (patch.object(xhs_daily.planning, "live_pool_state", return_value=(4, {"active": [], "backups": []})),
              patch.object(xhs_daily.planning, "eligible_cards", return_value=cards),
              patch.object(xhs_daily, "shortlist", side_effect=lambda r, w, n: real_shortlist(r, w, n, self.home))):
            self.current = datetime(2026, 12, 17, 3, 29, 59, tzinfo=timezone.utc)
            result = publisher.daily_pick(self.root, self.worker)
            self.assertEqual("waiting_for_fallback", result["status"])
            self.assertEqual("2026-12-17T11:30:00+08:00", result["fallback_at"])
            self.assertEqual(["W2", "W1"], [c["work"] for c in result["candidates"]])
            self.assertEqual([], schedule.intents(self.worker))
            self.current += timedelta(seconds=1)
            result = publisher.daily_pick(self.root, self.worker)
            self.assertEqual("registered", result["status"])
            self.assertEqual("W2", result["registration"]["work"])
            status = publisher.daily_pick(self.root, self.worker)
            self.assertEqual(("fallback_pending", 1, 2), (status["status"], status["reserved"], status["remaining"]))
            self.assertEqual(1, len(schedule.intents(self.worker)))

    def test_hotspots_use_remaining_slots_after_a_regular_post_and_then_stop(self):
        from opsloop import xhs_daily

        self.account.update(auto_select_daily=True, daily_limit=3, weekly_limit=21, min_interval_minutes=1,
                            windows={str(day): [["00:00", "23:59:59"]] for day in range(1, 8)})
        self.configure_account()
        cards = [{"flow": self.flow, "score": 99, "handoff_until": "2026-12-18T00:00:00+08:00"}]
        self.current = datetime(2026, 12, 17, 3, 30, tzinfo=timezone.utc)
        real_shortlist = xhs_daily.shortlist

        def submit(work, status="ACCEPTED"):
            def fake_connector(options):
                self.consume(options, "media_upload")
                self.consume(options, "publish_submit")
                return {"status": status}

            self.current += timedelta(minutes=1)
            return publisher.submit(self.worker, schedule.job_id(work), fake_connector)

        with (patch.object(xhs_daily.planning, "live_pool_state", return_value=(1, {"active": [], "backups": []})),
              patch.object(xhs_daily.planning, "eligible_cards", side_effect=lambda *args: cards),
              patch.object(xhs_daily, "shortlist", side_effect=lambda r, w, n: real_shortlist(r, w, n, self.home))):
            regular = publisher.daily_pick(self.root, self.worker)
            self.assertEqual("fallback", regular["recommended"]["selection_reason"])
            self.assertEqual("ACCEPTED", submit("W1")["status"])
            for number in range(2, 5):
                flow = f"FLOW-20261217-0{number}"
                self.delivery(f"W{number}", f"W1{number}", flow)
                cards.append({"flow": flow, "score": 80, "topic_type": "hot_event",
                              "handoff_until": "2026-12-18T00:00:00+08:00",
                              "priority_detail": {"attention": {"state": "observed",
                                   "recent_publisher_count": 2, "previous_publisher_count": 1}}})
            for work in ("W2", "W3"):
                result = publisher.daily_pick(self.root, self.worker)
                self.assertEqual((work, "hotspot"),
                                 (result["registration"]["work"], result["recommended"]["selection_reason"]))
                self.assertEqual("UNKNOWN", submit(work, "UNKNOWN")["status"])
            result = publisher.daily_pick(self.root, self.worker)
            self.assertEqual(("day_reserved_or_used", 3, 0),
                             (result["status"], result["reserved"], result["remaining"]))
            self.assertIsNone(schedule.get_intent(self.worker, "W4"))
            blocked = self.request("W4", immediate=True)
            self.assertEqual("ACCOUNT_QUOTA_OR_INTERVAL", blocked["reason"])
            # A confirmed platform failure releases a slot. An unknown one still reserves it.
            path = publisher.attempt_path(self.worker, "xhs-W2")
            write_json(path, {**publisher.attempt_for(self.worker, "xhs-W2"), "status": "FAILED"})
            result = publisher.daily_pick(self.root, self.worker)
            self.assertEqual((2, 1), (result["reserved"], result["remaining"]))

    def test_daily_with_no_qualified_draft_is_empty(self):
        from opsloop import xhs_daily

        self.account["auto_select_daily"] = True
        self.configure_account()
        real_shortlist = xhs_daily.shortlist
        with (patch.object(xhs_daily.planning, "live_pool_state", return_value=(1, {"active": [], "backups": []})),
              patch.object(xhs_daily.planning, "eligible_cards", return_value=[]),
              patch.object(xhs_daily, "shortlist", side_effect=lambda r, w, n: real_shortlist(r, w, n, self.home))):
            result = publisher.daily_pick(self.root, self.worker)
            self.assertEqual("no_qualified_draft", result["status"])
            self.assertEqual([], result["candidates"])
            self.assertEqual([], schedule.intents(self.worker))

    def test_daily_early_major_launch_and_expired_candidate(self):
        from opsloop import xhs_daily

        ordinary = self.flow
        launch = "FLOW-20261217-02"
        expired = "FLOW-20261217-03"
        self.delivery("W2", "W12", launch, "major_launch")
        self.delivery("W3", "W13", expired,
                      source_published_at="2026-12-15T22:00:00+08:00")
        self.account["auto_select_daily"] = True
        self.account["windows"] = {str(day): [["10:00", "12:00"], ["14:00", "16:00"]]
                                   for day in range(1, 8)}
        self.configure_account()
        cards = [{"flow": flow, "score": score, "editorial_priority": priority, "handoff_until": deadline}
                 for flow, score, priority, deadline in [
                     (ordinary, 95, "standard", "2026-12-17T16:00:00+08:00"),
                     (launch, 65, "major_launch", "2026-12-17T16:00:00+08:00"),
                     (expired, 98, "standard", "2026-12-17T10:00:00+08:00")]]
        self.current = datetime(2026, 12, 17, 2, 5, tzinfo=timezone.utc)
        real_shortlist = xhs_daily.shortlist
        with (patch.object(xhs_daily.planning, "live_pool_state", return_value=(1, {"active": [], "backups": []})),
              patch.object(xhs_daily.planning, "eligible_cards", return_value=cards),
              patch.object(xhs_daily, "shortlist", side_effect=lambda r, w, n: real_shortlist(r, w, n, self.home))):
            result = publisher.daily_pick(self.root, self.worker)
            self.assertEqual("registered", result["status"])
            self.assertEqual(["W2", "W1"], [c["work"] for c in result["candidates"]])
            self.assertEqual("W3", result["excluded"][0]["work"])
            self.assertEqual("W2", result["registration"]["work"])
            self.assertEqual("day_reserved_or_used", publisher.daily_pick(self.root, self.worker)["status"])

    def test_quality_cleared_backup_is_selectable_until_its_source_deadline(self):
        from opsloop import xhs_daily

        self.current = datetime(2026, 12, 17, 5, 55, tzinfo=timezone.utc)
        published = self.current - timedelta(hours=30)
        self.account.update(daily_limit=3)
        self.configure_account()
        backup = {"score": 70, "angle_ref": "backup@1",
                  "evidence": [{"source_published_at": published.isoformat()}],
                  "score_detail": {"freshness": {"basis": published.isoformat()}}}
        self.flow = xhs_daily.planning.flow_for(backup, None)
        self.delivery("W2", "W12", self.flow, source_published_at=published.isoformat())
        pool = {"active": [], "backups": [{"angles": [backup]}]}
        with patch.object(xhs_daily.planning, "live_pool_state", return_value=(1, pool)):
            result = xhs_daily.shortlist(self.root, self.worker, self.current, self.home)
            self.assertEqual(["W2"], [item["work"] for item in result["candidates"]])
            self.assertEqual("fallback", result["recommended"]["selection_reason"])
            self.assertEqual((published + timedelta(hours=36)).isoformat(),
                             result["recommended"]["editorial_expires_at"])
            self.current += timedelta(hours=6, seconds=1)
            result = xhs_daily.shortlist(self.root, self.worker, self.current, self.home)
            self.assertEqual([], result["candidates"])
            self.assertEqual("SOURCE_OVER_36_HOURS", result["excluded"][0]["reason"])

    def test_daily_does_not_select_superseded_delivery_under_review(self):
        from opsloop import xhs_daily

        self.delivery("W2", "W12")
        self.db.execute("UPDATE works SET status='open' WHERE work_ref='W12'")
        self.db.execute("UPDATE calls SET status='open', delivery_status='pending' WHERE child_work_id='W12'")
        self.db.commit()
        self.account["auto_select_daily"] = True
        self.configure_account()
        card = {"flow": self.flow, "score": 80, "handoff_until": "2026-12-17T16:00:00+08:00",
                "editorial_priority": "standard"}
        real_shortlist = xhs_daily.shortlist
        with (patch.object(xhs_daily.planning, "live_pool_state", return_value=(1, {"active": [], "backups": []})),
              patch.object(xhs_daily.planning, "eligible_cards", return_value=[card]),
              patch.object(xhs_daily, "shortlist", side_effect=lambda r, w, n: real_shortlist(r, w, n, self.home))):
            result = publisher.daily_pick(self.root, self.worker)
            self.assertEqual("no_qualified_draft", result["status"])
            self.assertEqual([], schedule.intents(self.worker))

    def test_time_zone_blackout_and_quota_conflicts(self):
        self.delivery("W2", "W12")
        self.delivery("W3", "W13")
        self.account["blackouts"] = {"4": [["14:00", "14:20"]]}
        self.configure_account()
        self.assertEqual("REQUESTED_SLOT_UNAVAILABLE", self.request(at="2026-12-17T06:00:00+00:00")["reason"])
        one = self.request(at="2026-12-17T06:20:00+00:00")
        self.assertEqual("2026-12-17T14:20:00+08:00", one["starts_at"])
        self.assertEqual("2026-12-18T14:00:00+08:00", self.request("W2")["starts_at"])
        self.assertEqual("2026-12-21T14:00:00+08:00", self.request("W3")["starts_at"])
        revised = self.request(at="2026-12-17T06:45:00+00:00")
        self.assertEqual("xhs-W1:plan:2", revised["plan_ref"])
        self.assertEqual("2026-12-17T14:45:00+08:00", revised["starts_at"])

    def test_reader_visible_source_link_or_ai_notice_blocks_request(self):
        self.delivery("W2", "W12", note="# 隔离验收\n正文。示例来源 https://example.invalid/")
        blocked = self.request("W2")
        self.assertEqual("BLOCKED", blocked["status"])
        self.assertEqual("SOURCE_LINK_IN_READER_TEXT", blocked["reason"])
        self.delivery("W3", "W13", note="# 隔离验收\n正文。示例来源。\nAI 参与说明：文案由 AI 辅助完成。")
        blocked = self.request("W3")
        self.assertEqual("BLOCKED", blocked["status"])
        self.assertEqual("AI_NOTICE_IN_READER_TEXT", blocked["reason"])
        self.delivery("W4", "W14", note="# 隔离验收\n正文。示例来源。\n## 来源\n发布机构")
        blocked = self.request("W4")
        self.assertEqual("BLOCKED", blocked["status"])
        self.assertEqual("SOURCE_HEADING_IN_READER_TEXT", blocked["reason"])

    def test_report_attribution_accepts_named_publisher_evaluation(self):
        evidence = policy.source_evidence(self.root, "W1", None)
        evidence["reporting_publisher"] = "示例来源"
        for title in ("示例来源评测：显卡实测", "示例来源 测评：显卡记录", "示例来源实测：显卡记录"):
            with self.subTest(title=title):
                evidence["title"] = title
                evidence["manifest_data"]["content_variant"]["title"] = title
                evidence["note"] = f"# {title}\n示例来源刊发的评测明确了计数口径。"
                payload, _ = policy.content(evidence, self.current)
                self.assertEqual(title, payload["title"])
        for title, body in (("显卡评测：实测记录", "示例来源刊发了评测。"),
                            ("示例来源评测：显卡实测", "未注明原报道。")):
            with self.subTest(title=title, body=body):
                evidence["title"] = title
                evidence["manifest_data"]["content_variant"]["title"] = title
                evidence["note"] = f"# {title}\n{body}"
                with self.assertRaisesRegex(policy.Block, "REPORT_ATTRIBUTION_REQUIRED"):
                    policy.content(evidence, self.current)

    def test_legacy_file_has_no_submission_authority(self):
        write_json(self.worker / policy.RUNTIME / "approved/xhs-W1.json", {"policy_ref": "made-up"})
        with self.assertRaisesRegex(ValueError, "MANAGED_INTENT_REQUIRED"):
            publisher.submit(self.worker, "xhs-W1", lambda _: self.fail("unexpected browser"))

    def test_mcp_verifies_account_and_never_repeats_uncertain_submit(self):
        self.account["channel"] = policy.MCP_CHANNEL
        self.configure_account()
        self.assertEqual("SCHEDULED", self.request()["status"])
        self.due()

        def baseline(options):
            self.assertEqual("baseline", options["action"])
            return {"status": "BASELINE_READY", "seen": ["2" * 24]}

        def publish(root, payload):
            attempt = publisher.attempt_for(root, "xhs-W1")
            self.assertEqual(policy.ACTIONS, attempt["consumed"])
            self.assertEqual(["2" * 24], read_json(publisher.attempt_path(root, "xhs-W1")
                                                 .with_suffix(".baseline.json"))[0])
            self.assertEqual(["首图.png", "尾图.png"], [Path(path).name for path in payload["images"]])
            self.assertEqual("公开可见", payload["visibility"])
            self.assertTrue(payload["is_ai_generated"])
            self.assertNotIn("AI 参与说明", payload["content"])
            raise policy.Block("MCP_SERVICE_UNAVAILABLE")

        with patch.object(publisher.mcp, "account") as account, patch.object(
                publisher.mcp, "publish", side_effect=publish) as send:
            account.side_effect = policy.Block("MCP_ACCOUNT_MISMATCH")
            blocked = publisher.submit(self.worker, "xhs-W1", baseline)
            self.assertEqual("BLOCKED_BEFORE_SUBMIT", blocked["status"])
            self.assertFalse(publisher.attempt_for(self.worker, "xhs-W1")["consumed"])
            send.assert_not_called()
            account.side_effect = None
            self.assertEqual("UNKNOWN", publisher.submit(self.worker, "xhs-W1", baseline)["status"])
            self.assertEqual("UNKNOWN", publisher.submit(self.worker, "xhs-W1", baseline)["status"])
            send.assert_called_once()
        self.assertEqual([], archive_entries(self.worker))

    def test_disabled_account_after_upload_blocks_submit_without_reusing_upload(self):
        self.assertTrue(self.request()["policy_ref"])
        self.due()

        def browser(options):
            self.consume(options, "media_upload")
            with self.assertRaisesRegex(ValueError, "ALREADY_CONSUMED"):
                self.consume(options, "media_upload")
            self.account["enabled"] = False
            self.configure_account()
            with self.assertRaisesRegex(ValueError, "ACCOUNT_UNAVAILABLE"):
                self.consume(options, "publish_submit")
            return {"status": "BLOCKED_BEFORE_SUBMIT", "reason": "ACCOUNT_UNAVAILABLE"}

        result = publisher.submit(self.worker, "xhs-W1", browser)
        self.assertEqual("BLOCKED_BEFORE_SUBMIT", result["status"])
        self.assertEqual(["media_upload"], publisher.attempt_for(self.worker, "xhs-W1")["consumed"])
        self.account["enabled"] = True
        self.configure_account()
        self.assertEqual(result, publisher.submit(self.worker, "xhs-W1", lambda _: self.fail("double upload")))

    def test_concurrent_submit_loss_only_reconciles_and_public_proof_archives(self):
        self.request()
        self.due()
        entered = threading.Event()
        release = threading.Event()

        def browser(options):
            self.assertEqual(["首图.png", "尾图.png"], [Path(name).name for name in options["files"]])
            self.assertTrue(options["ai"])
            self.assertTrue(options["body"].startswith("正文"))
            self.consume(options, "media_upload")
            Path(options["baseline"]).write_text(json.dumps(["2" * 24]))
            self.consume(options, "publish_submit")
            entered.set()
            self.assertTrue(release.wait(5))
            raise ValueError("transport lost")

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(publisher.submit, self.worker, "xhs-W1", browser)
            self.assertTrue(entered.wait(5))
            second = pool.submit(publisher.submit, self.worker, "xhs-W1", lambda _: self.fail("duplicate submission"))
            release.set()
            self.assertEqual("UNKNOWN", first.result(5)["status"])
            self.assertEqual(first.result(), second.result(5))
        result = publisher.reconcile(self.worker, "xhs-W1", run_browser=lambda _: {"status": "UNKNOWN"})
        self.assertEqual("UNKNOWN", result["status"])
        self.assertEqual([], archive_entries(self.worker))
        # Reset cannot refund an already submitted attempt or prevent its public receipt from being archived.
        reset = self.current.isoformat()
        ProjectGate(self.worker).save("running", lastResetAt=reset)
        account, _, zone = schedule.account_for(self.worker, None)
        occupied = schedule.occupied(self.worker, {"job_id": "new-job", "reset": reset}, account, self.current, plans=True)
        self.assertFalse(schedule.has_capacity(account, zone, self.current, occupied))
        with self.assertRaisesRegex(ValueError, "不匹配"):
            publisher.reconcile(self.worker, "xhs-W1", run_browser=lambda _: {
                "status": "VERIFIED_PUBLIC", "note_id": "2" * 24})
        result = publisher.reconcile(self.worker, "xhs-W1", run_browser=lambda _: {
            "status": "VERIFIED_PUBLIC", "note_id": "3" * 24})
        self.assertEqual("archived", result["archive"]["status"])
        again = publisher.reconcile(self.worker, "xhs-W1", run_browser=lambda _: self.fail("duplicate reconciliation"))
        self.assertEqual("already_archived", again["archive"]["status"])
        self.assertEqual(1, len(archive_entries(self.worker)))

    def test_new_review_pause_reset_and_tampering_stop_before_browser(self):
        self.request()
        self.due()
        fail = lambda _: self.fail("unexpected browser")
        self.add_work("W12", "quality", self.review_title("W1"), 3, "", status="open")
        self.assertEqual("QUALITY_REVIEW_PENDING", publisher.submit(self.worker, "xhs-W1", fail)["reason"])
        self.db.execute("DELETE FROM works WHERE work_ref='W12'")
        self.db.execute("DELETE FROM calls WHERE call_id='W12'")
        self.db.commit()
        tampered = bytearray(FIRST_PNG)
        tampered[20] ^= 1
        (self.worker / "交付/W1/首图.png").write_bytes(bytes(tampered))
        self.assertEqual("PACKAGE_INVALID", publisher.submit(self.worker, "xhs-W1", fail)["reason"])
        gate = ProjectGate(self.worker)
        gate.save("paused")
        self.assertEqual([], publisher.dispatch(self.worker))
        with self.assertRaisesRegex(ValueError, "PROJECT_PAUSED"):
            publisher.submit(self.worker, "xhs-W1", fail)
        gate.save("running", lastResetAt=self.current.isoformat())
        self.assertEqual("PRE_RESET_TASK", publisher.submit(self.worker, "xhs-W1", fail)["reason"])

    def test_rights_expiration(self):
        self.request()
        self.due()
        self.current += timedelta(days=5)
        self.assertEqual("SOURCE_RIGHTS_EXPIRED", publisher.submit(self.worker, "xhs-W1")["reason"])

    def test_immediate_replaces_future_slot_and_keeps_account_quota(self):
        scheduled = self.request()
        self.delivery("W2", "W12")
        immediate = self.request(immediate=True)
        self.assertNotEqual(scheduled["plan_ref"], immediate["plan_ref"])
        self.assertEqual("2026-12-17T13:55:00+08:00", immediate["starts_at"])

        def browser(options):
            for action in policy.ACTIONS:
                self.consume(options, action)
            return {"status": "ACCEPTED"}

        self.assertEqual("ACCEPTED", publisher.submit(self.worker, "xhs-W1", browser)["status"])
        self.assertEqual("ACCOUNT_QUOTA_OR_INTERVAL", self.request("W2", immediate=True)["reason"])

    def test_discarded_work_does_not_occupy_daily_quota(self):
        self.request()
        self.due()

        def browser(options):
            self.consume(options, "media_upload")
            return {"status": "BLOCKED_BEFORE_SUBMIT", "reason": "SET_DECLARATION_UNCONFIRMED", "editor_page": "p1"}

        blocked = publisher.submit(self.worker, "xhs-W1", browser)
        self.assertEqual("BLOCKED_BEFORE_SUBMIT", blocked["status"])
        self.assertEqual(["media_upload"], publisher.attempt_for(self.worker, "xhs-W1")["consumed"])
        account, _, zone = schedule.account_for(self.worker, None)
        probe = {"job_id": "new-job", "reset": None}
        before = schedule.occupied(self.worker, probe, account, self.current, plans=True)
        self.assertFalse(schedule.has_capacity(account, zone, self.current, before))

        (self.worker / "config").mkdir(exist_ok=True)
        write_json(self.worker / "config/graphic-retirements.json", {"discarded_works": ["W1"]})
        after = schedule.occupied(self.worker, probe, account, self.current, plans=True)
        self.assertEqual([], after)
        self.assertTrue(schedule.has_capacity(account, zone, self.current, after))

    def test_resume_draft_records_submit_once_without_reupload(self):
        self.request(immediate=True)

        def upload(options):
            self.consume(options, "media_upload")
            return {"status": "BLOCKED_BEFORE_SUBMIT", "reason": "EDIT_TITLE"}

        first = publisher.submit(self.worker, "xhs-W1", upload)
        self.assertEqual("BLOCKED_BEFORE_SUBMIT", first["status"])

        def resume(options):
            self.assertTrue(options["resumeDraft"])
            attempt = publisher.attempt_for(self.worker, "xhs-W1")
            self.assertEqual(["media_upload"], attempt["consumed"])
            self.consume(options, "publish_submit")
            return {"status": "ACCEPTED"}

        result = publisher.submit(self.worker, "xhs-W1", resume, resume_draft=True)
        self.assertEqual("ACCEPTED", result["status"])
        self.assertEqual(first["attempted_at"], result["attempted_at"])
        with self.assertRaisesRegex(ValueError, "NO_RESUMABLE_BROWSER_DRAFT"):
            publisher.submit(self.worker, "xhs-W1", resume, resume_draft=True)

    def test_progress_and_verification_blocker_are_kept_without_another_submit(self):
        self.request(immediate=True)

        def browser(options):
            token = options["gate"]["token"]
            with self.assertRaisesRegex(ValueError, "POLICY_ATTEMPT_NOT_ACTIVE"):
                publisher.record_progress(self.worker, options["jobId"], "UPLOAD_MEDIA", "wrong-token")
            publisher.record_progress(self.worker, options["jobId"], "UPLOAD_MEDIA", token)
            self.consume(options, "media_upload")
            publisher.record_progress(self.worker, options["jobId"], "MEDIA_READY", token)
            Path(options["baseline"]).write_text("[]")
            self.consume(options, "publish_submit")
            publisher.record_progress(self.worker, options["jobId"], "USER_ACTION", token)
            return {"status": "UNKNOWN", "reason": "PLATFORM_VERIFICATION_REQUIRED", "editor_page": "p2"}

        result = publisher.submit(self.worker, "xhs-W1", browser)
        self.assertEqual("USER_ACTION", result["phase"])
        self.assertEqual("p2", result["editor_page"])
        attempt = publisher.attempt_for(self.worker, "xhs-W1")
        self.assertEqual(["UPLOAD_MEDIA", "MEDIA_READY", "USER_ACTION"], [step["step"] for step in attempt["steps"]])
        with patch.object(publisher, "reconcile", side_effect=AssertionError("verification is waiting for the user")):
            self.assertEqual([], publisher.dispatch(self.worker))
        checked = publisher.reconcile(self.worker, "xhs-W1", run_browser=lambda _: {
            "status": "IN_REVIEW", "reason": "CREATOR_REVIEW_PENDING",
        })
        self.assertEqual("IN_REVIEW", checked["status"])
        checked = publisher.reconcile(self.worker, "xhs-W1", run_browser=lambda _: {
            "status": "UNKNOWN", "reason": "MATCHING_MANAGER_RECORD_NOT_FOUND",
        })
        self.assertEqual("IN_REVIEW", checked["status"])
        attempt = publisher.attempt_for(self.worker, "xhs-W1")
        self.assertEqual("PLATFORM_VERIFICATION_REQUIRED", attempt["submission_reason"])
        self.assertEqual("MATCHING_MANAGER_RECORD_NOT_FOUND", attempt["reconcile_reason"])
        self.assertFalse(attempt.get("archived"))

    def accepted_attempt(self):
        self.request(immediate=True)

        def submit(options):
            self.consume(options, "media_upload")
            Path(options["baseline"]).write_text("[]")
            self.consume(options, "publish_submit")
            return {"status": "ACCEPTED"}

        result = publisher.submit(self.worker, "xhs-W1", submit)
        self.assertEqual("ACCEPTED", result["status"])

    def verified_result(self, *, author=True, title=True, body=True, similarity=0.9):
        return {
            "status": "VERIFIED_PUBLIC", "note_id": "3" * 24,
            "match_rule": publisher.MATCH_RULE,
            "author_match": author, "title_match": title,
            "body_match": body, "body_similarity": similarity,
        }

    def test_declaration_retries_once_in_same_draft_and_keeps_window(self):
        self.request()
        self.due()
        def first(options):
            self.consume(options, "media_upload")
            return {"status": "BLOCKED_BEFORE_SUBMIT", "reason": schedule.DRAFT_RETRY_REASON, "editor_page": "p2"}
        publisher.submit(self.worker, "xhs-W1", first)
        intent = schedule.get_intent(self.worker, "W1")
        probe = {"job_id": "xhs-W2", "reset": intent["reset"]}
        attempt = publisher.attempt_for(self.worker, "xhs-W1")
        self.assertIsNone(attempt.get("commit_at"))
        self.assertEqual(1, len(schedule.reservations(
            self.worker, probe, self.account, self.current, plans=True)))
        expiry = publisher.aware_time(intent["plan"]["expires_at"])
        self.assertEqual([], schedule.reservations(self.worker, probe, self.account, expiry, plans=True))

        def resume(options):
            self.assertTrue(options["resumeDraft"])
            self.assertEqual("p2", options["draftPage"])
            self.assertEqual(["media_upload"], publisher.attempt_for(self.worker, "xhs-W1")["consumed"])
            return {"status": "BLOCKED_BEFORE_SUBMIT", "reason": schedule.DRAFT_RETRY_REASON, "editor_page": "p2"}
        with patch.object(publisher, "browser", side_effect=resume) as connector:
            self.assertEqual([], publisher.dispatch(self.worker))
            self.current += timedelta(minutes=1)
            publisher.dispatch(self.worker)
            publisher.dispatch(self.worker)
            connector.assert_called_once()
        self.assertEqual([], schedule.reservations(self.worker, probe, self.account, self.current, plans=True))

    def test_crash_before_publish_checkpoint_never_queries_platform(self):
        self.request()
        self.due()

        def crash(options):
            self.consume(options, "media_upload")
            raise KeyboardInterrupt()

        job = "xhs-W1"
        with self.assertRaises(KeyboardInterrupt):
            publisher.submit(self.worker, job, crash)
        with patch.object(publisher, "browser", side_effect=AssertionError("unexpected platform call")):
            old = publisher.attempt_for(self.worker, job)
            self.assertFalse(publisher.verification_due(old, self.current))
            with self.assertRaisesRegex(ValueError, "未进入提交状态"):
                publisher.reconcile(self.worker, job)
            publisher.dispatch(self.worker)
        attempt = publisher.attempt_for(self.worker, job)
        self.assertEqual("INTERRUPTED_BEFORE_SUBMIT", attempt["reason"])
        self.assertEqual("BLOCKED_BEFORE_SUBMIT", attempt["status"])

    def test_uncertain_submit_only_checks_with_backoff_then_escalates(self):
        self.accepted_attempt()
        job = "xhs-W1"

        def verify(options):
            self.assertEqual("reconcile", options["action"])
            return {"status": "UNKNOWN", "reason": "MATCHING_MANAGER_RECORD_NOT_FOUND"}

        for minutes in (*publisher.VERIFY_BACKOFF, None):
            publisher.reconcile(self.worker, job, run_browser=verify, automatic=True)
            info = publisher.attempt_for(self.worker, job)["verification"]
            if minutes is not None:
                self.assertEqual(self.current + timedelta(minutes=minutes), publisher.aware_time(info["next_at"]))
                self.assertIsNone(publisher.reconcile(self.worker, job, run_browser=verify, automatic=True))
                self.current += timedelta(minutes=minutes)
        self.assertEqual(("exhausted", 6, None), (info["state"], info["count"], info["next_at"]))
        self.assertIsNone(publisher.reconcile(self.worker, job, run_browser=verify, automatic=True))
        result = publisher.submit(self.worker, job, lambda _: self.fail("unexpected duplicate submit"))
        self.assertEqual("ACCEPTED", result["status"])

    def test_invalid_version_releases_slot_and_replacement_keeps_link(self):
        self.request()
        intent = schedule.get_intent(self.worker, "W1")
        intent.update(status="BLOCKED", reason="AI_FOCUS_NOT_CURRENT", daily_selection={"selection_reason": "fallback"})
        schedule.save_intent(self.worker, intent)
        self.due()
        probe = {"job_id": "xhs-W2", "reset": intent["reset"]}
        self.assertEqual([], schedule.reservations(self.worker, probe, self.account, self.current, plans=True))
        self.assertEqual("xhs-W1", publisher.replacement_for(
            self.worker, self.account, intent["plan"]["starts_at"][:10], intent["reset"], self.current))

    def test_archive_retry_reuses_bound_receipt_without_another_platform_read(self):
        self.accepted_attempt()
        job = "xhs-W1"
        with patch.object(publisher, "archive_receipt", side_effect=OSError("temporary archive failure")):
            result = publisher.reconcile(
                self.worker, job, run_browser=lambda _: self.verified_result(), automatic=True)
        self.assertEqual("VERIFICATION_ATTEMPT_ERROR", result["reason"])
        self.current += timedelta(minutes=5)
        result = publisher.reconcile(self.worker, job,
            run_browser=lambda _: self.fail("receipt is already verified"), automatic=True)
        self.assertEqual("VERIFIED_PUBLIC", result["status"])
        self.assertTrue(publisher.attempt_for(self.worker, job)["archived"])

    def test_reconcile_accepts_body_similarity_at_ninety_percent_and_archives(self):
        self.accepted_attempt()
        result = publisher.reconcile(
            self.worker, "xhs-W1",
            run_browser=lambda _: self.verified_result(similarity=0.9),
        )
        self.assertEqual("VERIFIED_PUBLIC", result["status"])
        self.assertEqual(0.9, result["body_similarity"])
        self.assertEqual("archived", result["archive"]["status"])
        receipt = self.worker / result["receipt"]
        self.assertTrue(receipt.is_file())
        self.assertEqual("xhs-xhs-W1.json", receipt.name)
        evidence, _ = read_json(self.worker / publisher.RUNTIME / "evidence" / "xhs-W1.json")
        self.assertEqual(0.9, evidence["body_similarity"])
        self.assertEqual(publisher.MATCH_RULE, evidence["match_rule"])

    def test_reconcile_rejects_below_ninety_or_identity_mismatch(self):
        self.accepted_attempt()
        result = publisher.reconcile(
            self.worker, "xhs-W1",
            run_browser=lambda _: self.verified_result(body=False, similarity=0.8999),
        )
        self.assertEqual("ACCEPTED", result["status"])
        self.assertEqual("PUBLIC_MATCH_RULE_NOT_MET", result["reason"])
        self.assertEqual(0.8999, result["body_similarity"])
        self.assertFalse(list((self.worker / "data" / "publish-receipts").glob("*.json")))

        for mismatch in (
            self.verified_result(author=False, similarity=1),
            self.verified_result(title=False, similarity=1),
        ):
            result = publisher.reconcile(self.worker, "xhs-W1", run_browser=lambda _: mismatch)
            self.assertEqual("PUBLIC_MATCH_RULE_NOT_MET", result["reason"])
            self.assertFalse(list((self.worker / "data" / "publish-receipts").glob("*.json")))
