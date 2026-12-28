"""Regression checks for automatic graphic delivery and withdrawn work."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from opsloop import graphic_delivery, graphic_design, graphic_handoff, planning_handoff, xhs_visual

NOW = datetime(2026, 12, 16, 4, tzinfo=timezone.utc)
FLOW = "FLOW-20261216-0000000000000001"
OLD_FLOW = "FLOW-20261216-0000000000000002"
BOTS = {"control": "control", "topics": "topics", "planning": "planning", "article": "article"}


class GraphicHandoffTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.home = self.root / "harness"
        self.home.mkdir()
        (self.root / "config").mkdir()
        (self.root / "交付").mkdir()
        self.database = self.home / "coordination.sqlite"
        self.card = {"flow": FLOW, "title": "各地团队可复用的审查流程", "angle_ref": "review@1",
                     "score": 85, "audience": "编辑团队", "angle": "逐项核对", "formats": ["article", "image_note"],
                     "audience_scope": {"status": "cross_region", "basis": "可跨地区复用的审查方法"},
                     "handoff_until": "2026-12-16T22:00:00+00:00",
                     "evidence": [{"claim_ref": "fact@1", "publisher": "项目文档", "claim": "合成事实",
                                   "source_url": "https://example.test/source"}]}
        with closing(sqlite3.connect(self.database)) as db:
            db.executescript("""
                CREATE TABLE works (work_id,bot_id,parent_work_id,workspace_dir,visibility,privacy_scoped,
                                    work_ref,status,title,result_ref,result_summary);
                CREATE TABLE calls (call_id,parent_work_id,child_work_id,caller_bot_id,callee_bot_id,
                                    visible_scope,status,delivery_status,delivered_at,result_summary,created_at,result_ref);
            """)
        for target, attribute, result in (
            (planning_handoff, "live_pool", (9, [])),
            (planning_handoff, "harness_ids", BOTS),
            (planning_handoff, "eligible_cards", [self.card, dict(self.card, flow=OLD_FLOW)]),
        ):
            mock = patch.object(target, attribute, return_value=result)
            mock.start()
            self.addCleanup(mock.stop)

    def add_assignment(self, number, sender, receiver, title, status, result=""):
        parent, child = f"p{number}", f"c{number}"
        work_state, delivery = (("running", "pending") if status == "open" else (status, "delivered"))
        now = int(NOW.timestamp() * 1000)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("INSERT INTO works VALUES (?,?,?,?,?,?,?,?,?,NULL,NULL)",
                       (parent, sender, None, str(self.root), "direct", 0, None, "running", "任务"))
            db.execute("INSERT INTO works VALUES (?,?,?,?,?,?,?,?,?,NULL,NULL)",
                       (child, receiver, parent, str(self.root), "direct", 0, f"W{number}", work_state, title))
            db.execute("INSERT INTO calls VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
                       (number, parent, child, sender, receiver, "direct", status, delivery,
                        now if delivery == "delivered" else None, result, now + number))

    def plan(self, number, flow=FLOW, decision="接单"):
        receipt = {"decision": decision, "title": self.card["title"], "brief": ["受众", "结构", "风险"]}
        self.add_assignment(number, "topics", "planning", f"[{flow} 策划直交]【真实内部策划】", "done",
                            "策划回执 " + json.dumps(receipt, ensure_ascii=False))

    def run_bridge(self, action="batch", flow=None, work=None):
        return graphic_handoff.run(self.root, self.home, NOW, action, flow, work)

    def test_brief_queues_once_and_only_confirmed_assignment_can_open(self):
        self.plan(10)
        self.plan(11, OLD_FLOW, "退回")
        [item] = self.run_bridge()["items"]
        self.assertEqual((item["planning_work"], item["format"], item["request_id"]),
                         ("W10", "image_note", FLOW + "-C03-1"))
        self.assertEqual(self.run_bridge("verify", FLOW, "W12")["status"], "not_assigned")
        self.add_assignment(12, "control", "article", f"[{FLOW} 自动图文制作] 测试", "open")
        self.assertEqual(self.run_bridge()["items"], [])
        self.assertEqual(self.run_bridge("verify", FLOW, "W12")["item"]["brief"], ["受众", "结构", "风险"])

    def test_truncated_brief_requires_a_matching_delivered_result(self):
        focus = {"plan_required": True, "claim_ref": "fact@1"}
        self.card["editorial_focus"] = focus
        receipt = {"decision": "接单", "title": self.card["title"], "focus_claim_ref": "fact@1",
                   "brief": ["受众", "结构", "风险"]}
        line = "策划回执 " + json.dumps(receipt, ensure_ascii=False)
        summary = "校对记录" * 500
        ref = "01234567-89ab-cdef-0123-456789abcdef.txt"
        folder = self.home / "handoff-results"
        folder.mkdir()
        full_result = folder / ref
        self.add_assignment(10, "topics", "planning", f"[{FLOW} 策划直交]【真实内部策划】", "done", summary)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE calls SET result_ref=? WHERE call_id=10", (ref,))
        full_result.write_text(f"{summary}\n{line}", encoding="utf-8")
        self.assertEqual(self.run_bridge()["items"], [])

        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE works SET result_ref=?, result_summary=? WHERE work_ref='W10'", (ref, summary))
        full_result.write_text(f"异{summary}\n{line}", encoding="utf-8")
        self.assertEqual(self.run_bridge()["items"], [])
        full_result.write_text(f"{summary}\n{line}\n{line}", encoding="utf-8")
        self.assertEqual(self.run_bridge()["items"], [])
        full_result.write_text(f"{summary}\n{line}", encoding="utf-8")
        self.assertEqual([item["planning_work"] for item in self.run_bridge()["items"]], ["W10"])

    def test_twenty_daily_places_keep_three_concurrent_and_launch_reservation(self):
        cards = [dict(self.card, flow=f"FLOW-20261216-{i:016d}") for i in range(1, 22)]
        for i, card in enumerate(cards):
            self.plan(100 + i, card["flow"])
        with patch.object(planning_handoff, "eligible_cards", return_value=cards):
            result = self.run_bridge()
            self.assertEqual((result["daily_limit"], result["concurrent_limit"]), (20, 3))
            self.assertEqual(len(result["items"]), 3)
            for i, card in enumerate(cards[:18]):
                self.add_assignment(200 + i, "control", "article",
                                    f"[{card['flow']} 自动图文制作] 测试", "done")
            result = self.run_bridge()
            self.assertEqual(result["started_today"], 18)
            self.assertEqual(len(result["items"]), 1)
        cards[-1]["editorial_priority"] = "major_launch"
        with patch.object(planning_handoff, "eligible_cards", return_value=cards):
            result = self.run_bridge()
            self.assertEqual(len(result["items"]), 2)
            self.assertEqual(result["items"][0]["flow"], cards[-1]["flow"])
            for i, card in enumerate(cards[18:20]):
                self.add_assignment(300 + i, "control", "article",
                                    f"[{card['flow']} 自动图文制作] 测试", "open")
            self.assertEqual(self.run_bridge()["items"], [])

    def test_pre_reset_open_graphics_do_not_occupy_new_production_slots(self):
        self.plan(10)
        for number in (12, 13, 14):
            self.add_assignment(number, "control", "article", f"[{OLD_FLOW} 自动图文制作] 测试", "open")
        reset = NOW - timedelta(seconds=1)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE calls SET created_at=? WHERE call_id IN (12,13,14)",
                       (int((reset - timedelta(seconds=1)).timestamp() * 1000),))
        graphic_handoff.ProjectGate(self.root).save("running", lastResetAt=reset.isoformat())
        result = self.run_bridge()
        self.assertEqual((result["started_today"], result["in_flight"]), (0, 0))
        self.assertEqual([item["flow"] for item in result["items"]], [FLOW])

    def test_verified_launch_is_first_in_graphic_queue_and_keeps_evidence(self):
        self.plan(10)
        self.plan(11, OLD_FLOW)
        proof = {"claim_ref": "fact@1", "locator": "The new model is now available."}
        launch = dict(self.card, flow=OLD_FLOW, editorial_priority="major_launch", major_launch=proof)
        with patch.object(planning_handoff, "eligible_cards", return_value=[self.card, launch]):
            result = self.run_bridge()
        self.assertEqual([item["flow"] for item in result["items"]], [OLD_FLOW, FLOW])
        self.assertEqual(result["items"][0]["editorial_priority"], "major_launch")
        self.assertEqual(result["items"][0]["major_launch"], proof)

    def test_planning_picks_launch_then_earliest_deadline(self):
        standard = dict(self.card, topic_type="hot_event", score=99)
        launch = dict(standard, flow=OLD_FLOW, score=61, editorial_priority="major_launch")
        later = dict(launch, flow="another-launch", handoff_until="2026-12-16T23:00:00+00:00")
        self.assertEqual([card["flow"] for card, _ in planning_handoff.ready_cards([standard, later, launch], {})],
                         [OLD_FLOW, "another-launch", FLOW])

    def test_recoverable_failure_and_withdrawal(self):
        self.plan(10)
        self.add_assignment(12, "control", "article", f"[{FLOW} 自动图文制作] 测试", "failed")
        self.assertEqual(self.run_bridge()["items"][0]["request_id"], FLOW + "-C03-2")
        self.add_assignment(13, "control", "article", f"[{FLOW} 自动图文制作] 测试", "open")
        retired = self.root / graphic_handoff.RETIREMENTS
        retired.write_text(json.dumps({FLOW: {"reason": "仅本地适用"}}))
        self.assertEqual(self.run_bridge("verify", FLOW, "W13")["status"], "withdrawn")
        self.assertEqual(self.run_bridge()["items"], [])

    def test_new_harness_assignments_cannot_deliver_without_content_matching(self):
        self.plan(10)
        self.add_assignment(12, "control", "article", f"[{FLOW} 自动图文制作] 测试", "open")
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE calls SET created_at=? WHERE call_id=12", (xhs_visual.MATCH_REQUIRED_FROM_MS,))
        with self.assertRaisesRegex(ValueError, "文图匹配"):
            graphic_delivery.deliver(self.root, self.home, FLOW, "W12",
                                     {"xhs_visual": {"version": xhs_visual.VERSION}})
        self.assertEqual(list((self.root / "交付").iterdir()), [])

    def test_fresh_topics_require_new_diversity_contract(self):
        self.plan(10)
        self.add_assignment(12, "control", "article", f"[{FLOW} 自动图文制作] 测试", "open")
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE calls SET created_at=? WHERE call_id=12", (xhs_visual.DIVERSITY_REQUIRED_FROM_MS,))
        anchor = "本篇正文中真实存在的内容"
        draft = {"note": anchor, "xhs_visual": {"version": xhs_visual.VERSION, "matching": {
            "method": xhs_visual.LEGACY_MATCH_METHOD, "reader_goal": "看懂关系", "structure": "compare",
            "anchor": anchor, "trials": {}, "decision": "旧契约",
        }}}
        with self.assertRaisesRegex(ValueError, "content-first-v2"):
            graphic_delivery.deliver(self.root, self.home, FLOW, "W12", draft)
        self.assertEqual(list((self.root / "交付").iterdir()), [])
        draft["xhs_visual"]["matching"]["method"] = xhs_visual.MATCH_METHOD
        with self.assertRaisesRegex(ValueError, "xhs-open-v3"):
            graphic_delivery.deliver(self.root, self.home, FLOW, "W12", draft)
        self.assertEqual(list((self.root / "交付").iterdir()), [])

    def test_current_assignments_reject_the_old_cover_contract(self):
        self.plan(10)
        self.add_assignment(12, "control", "article", f"[{FLOW} 自动图文制作] 测试", "open")
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE calls SET created_at=? WHERE call_id=12",
                       (xhs_visual.COVER_MATCH_REQUIRED_FROM_MS,))
        anchor = "本篇正文中真实存在的内容"
        draft = {"note": anchor, "xhs_visual": {"version": xhs_visual.OPEN_VERSION, "matching": {
            "method": xhs_visual.MATCH_METHOD, "reader_goal": "看懂关系", "structure": "compare",
            "anchor": anchor, "trials": {}, "decision": "旧契约",
        }}}
        with self.assertRaisesRegex(ValueError, "content-first-v3"):
            graphic_delivery.deliver(self.root, self.home, FLOW, "W12", draft)
        self.assertEqual(list((self.root / "交付").iterdir()), [])

    def test_discarding_one_work_preserves_other_works_for_the_same_topic(self):
        (self.root / graphic_handoff.RETIREMENTS).write_text(json.dumps({"discarded_works": ["W12"]}))
        self.assertEqual(self.run_bridge("verify", FLOW, "W12")["status"], "withdrawn")
        self.plan(10)
        self.add_assignment(13, "control", "article", f"[{FLOW} 自动图文制作] 测试", "open")
        self.assertEqual(self.run_bridge("verify", FLOW, "W13")["status"], "ready")

    def test_frozen_completed_delivery_requeues_once_with_approved_matching_rework(self):
        self.plan(10)
        self.add_assignment(12, "control", "article", f"[{FLOW} 自动图文制作] 测试", "done")
        relative = Path("交付") / f"W12-{FLOW}" / "成品清单.json"
        manifest = self.root / relative
        manifest.parent.mkdir()
        original_card = sha256(b"old card").hexdigest()
        manifest.write_text(json.dumps({
            "content_variant": {"project_id": planning_handoff.PROJECT, "format": "image_note",
                                "title": "旧成品", "note_file": "正文.md", "card_order": ["card-01.png"]},
            "package_manifest": {"files": [
                {"path": "正文.md", "bytes": 8, "sha256": sha256(b"old note").hexdigest()},
                {"path": "card-01.png", "bytes": 8, "sha256": original_card},
            ]},
        }))
        original_manifest = sha256(manifest.read_bytes()).hexdigest()
        rule = self.root / graphic_handoff.RETIREMENTS
        rule.write_text(json.dumps({"discarded_works": []}))
        register = self.root / graphic_handoff.REWORK_REGISTER
        record = {"flow_ref": FLOW, "work_ref": "W12", "angle_ref": self.card["angle_ref"],
                  "status": "REWORK_REQUIRED", "publish_state": "FROZEN_NOT_SUBMITTED",
                  "order_control": {"new_order_status": "NOT_CREATED"},
                  "evidence": {"manifest": relative.as_posix(), "manifest_sha256": original_manifest},
                  "findings": [{"state": "fail", "detail": "首图缺少适用条件"}]}
        register.write_text(json.dumps({"records": [record]}))
        self.assertEqual(self.run_bridge()["items"], [])
        rule.write_text(json.dumps({"discarded_works": ["W12"]}))
        for field, invalid in (("angle_ref", "stale@1"), ("findings", [{"state": "fail", "detail": " "}])):
            register.write_text(json.dumps({"records": [{**record, field: invalid}]}))
            self.assertEqual(self.run_bridge()["items"], [])
        record["evidence"]["manifest_sha256"] = sha256(b"other version").hexdigest()
        register.write_text(json.dumps({"records": [record]}))
        self.assertEqual(self.run_bridge()["items"], [])
        record["evidence"]["manifest_sha256"] = original_manifest
        register.write_text(json.dumps({"records": [record]}))
        [item] = self.run_bridge()["items"]
        self.assertEqual(item["request_id"], FLOW + "-C03-2")
        self.assertEqual(item["rework"]["findings"], ["首图缺少适用条件"])
        self.add_assignment(13, "control", "article", f"[{FLOW} 自动图文制作] 返工", "open")
        self.assertEqual(self.run_bridge()["items"], [])
        verified = self.run_bridge("verify", FLOW, "W13")["item"]
        rework = verified["rework"]
        self.assertEqual(rework, item["rework"])
        self.assertEqual(rework["source_work"], "W12")
        self.assertEqual(rework["round"], 1)
        self.assertEqual(rework["previous_manifest_sha256"], original_manifest)
        self.assertEqual(rework["previous_card_sha256"], [original_card])
        self.assertEqual(self.run_bridge("verify", FLOW, "W12")["status"], "withdrawn")
        target = self.root / "交付" / f"W13-{FLOW}"
        target.mkdir()
        draft = {"title": "各地团队如何查证工作流程", "note": "明确文件的查证步骤和复核人的职责。" * 12,
                 "cards": [{"title": "先看适用条件", "body": "用相同条件比对流程，明确引用及核实边界。",
                            "claim_refs": ["fact@1"]}]}
        with patch.object(graphic_delivery, "write_image",
                          side_effect=lambda path, *_args: path.write_bytes(b"old card")):
            with self.assertRaisesRegex(ValueError, "返工图卡不得复用"):
                graphic_delivery.write_package(target, planning_handoff.PROJECT, FLOW, "W13",
                                               verified, draft, rework=rework)
        with patch.object(graphic_delivery, "write_image",
                          side_effect=lambda path, *_args: path.write_bytes(b"new card")):
            graphic_delivery.write_package(target, planning_handoff.PROJECT, FLOW, "W13",
                                           verified, draft, rework=rework)
        delivered = json.loads((target / "成品清单.json").read_text())
        self.assertEqual(delivered["production_check"]["formal_rework"],
                         {"round": 1, "from_manifest_sha256": original_manifest})
        manifest.write_text("changed")
        self.assertEqual(self.run_bridge("verify", FLOW, "W13")["status"], "rework_evidence_invalid")

    def test_paused_graphic_work_is_requeued_on_resume_only_without_a_delivery(self):
        self.plan(10)
        self.add_assignment(12, "control", "article", f"[{FLOW} 自动图文制作] 测试", "open")
        settings = self.root / graphic_handoff.PAUSE_FILE
        settings.write_text(json.dumps({"pausedAt": NOW.isoformat(), "heldWorks": ["W12"]}))
        self.assertEqual(self.run_bridge()["items"], [])
        self.assertEqual(self.run_bridge("verify", FLOW, "W12")["status"], "paused")
        with self.assertRaisesRegex(ValueError, "paused"):
            graphic_delivery.deliver(self.root, self.home, FLOW, "W12", {})
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE works SET status='stopped' WHERE work_ref='W12'")
            db.execute("UPDATE calls SET status='stopped' WHERE call_id=12")
        settings.write_text(json.dumps({"pausedAt": None, "heldWorks": ["W12"]}))
        [item] = self.run_bridge()["items"]
        self.assertEqual(item["request_id"], FLOW + "-C03-2")
        folder = self.root / "交付" / f"W12-{FLOW}"
        folder.mkdir()
        (folder / "成品清单.json").touch()
        self.assertEqual(self.run_bridge()["items"], [])

    def test_visual_style_uses_brief_choice_and_falls_back_for_existing_drafts(self):
        self.assertEqual(graphic_design.choose_style("research", {"title": "AI 工具正式发布"}), "research")
        self.assertEqual(graphic_design.choose_style(None, {"title": "AI 工具正式发布"}), "release")
        self.assertEqual(graphic_design.choose_style(None, {"title": "创作大赛开放报名"}), "event")
        self.assertEqual(graphic_design.choose_style(None, {"title": "研究报告发布，样本如何筛选？"}), "research")
        self.assertEqual(graphic_design.choose_style(None, {"title": "一条行业观察"}), "research")
        with self.assertRaisesRegex(ValueError, "visual_style"):
            graphic_design.choose_style("invalid", {})

    def test_graphic_card_count_follows_content(self):
        draft = {"title": "各地团队如何查证工作流程",
                 "note": "明确核对工作流程和复核责任的具体方法。" * 12}
        for format_name in ("article", "image_note"):
            item = dict(self.card, format=format_name)
            for count in (1, 3, 5, 6, 0, 7):
                with self.subTest(format=format_name, count=count):
                    draft["cards"] = [
                        {"title": f"核对工作流程第{index + 1}步",
                         "body": "用相同条件比对流程，明确引用及核实边界。",
                         "claim_refs": ["fact@1"]}
                        for index in range(count)
                    ]
                    if 1 <= count <= 6:
                        self.assertEqual(len(graphic_delivery.content(draft, item)[2]), count)
                    else:
                        with self.assertRaisesRegex(ValueError, "1–6"):
                            graphic_delivery.content(draft, item)

    def test_review_package_contains_decodable_cards(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow 不可用")
        if not graphic_delivery.FONT_BODY.is_file():
            self.skipTest("本机渲染字体不可用")
        item = dict(self.card, planning_work="W10", format="article")
        draft = {"title": "各地团队如何查证工作流程", "note": "核对“谁接单、谁复查、谁记录”的具体分工。" * 12,
                 "cards": [{"title": title, "body": "用相同条件比对流程，明确引用及核实边界。", "claim_refs": ["fact@1"]}
                           for title in ("先看适用条件", "再看审核责任", "最后留好记录")]}
        target = self.root / "交付"
        graphic_delivery.write_package(target, planning_handoff.PROJECT, FLOW, "W12", item, draft)
        manifest = json.loads((target / "成品清单.json").read_text())
        self.assertTrue(manifest["package_manifest"]["internal_only"])
        self.assertEqual(manifest["content_variant"]["visual_style"], "research")
        for name in manifest["content_variant"]["card_order"]:
            with Image.open(target / name) as card:
                card.load()
                self.assertEqual(card.size, (1080, 1440))
        self.assertIn("card-03.png", (target / "预览.html").read_text())

    def test_reference_cards_keep_the_designed_pages_instead_of_applying_a_template(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow 不可用")
        reference = {"url": "https://www.xiaohongshu.com/explore/6adb0d9d000000002403ff6e",
                     "observed": "黑底大幅物件与橙色图注", "applied": "以大幅设备示意为封面主体"}
        draft = {"title": "各地团队如何查证工作流程", "note": "明确文件的查证步骤和复核人的职责。" * 12,
                 "visual_style": "research", "visual_reference": reference, "cards": []}
        for index, color in enumerate(("#141414", "#272a38", "#713e21"), 1):
            name = f"designed-{index}.png"
            Image.new("RGB", graphic_delivery.SIZE, color).save(self.root / name)
            draft["cards"].append({"title": f"核对工作流程第{index}步",
                                   "body": "用相同条件比对流程，明确引用及核实边界。", "claim_refs": ["fact@1"],
                                   "image": name})
        cards = graphic_delivery.custom_cards(draft, self.root / "draft.json")
        item = dict(self.card, planning_work="W10", format="article")
        target = self.root / "交付"
        graphic_delivery.write_package(target, planning_handoff.PROJECT, FLOW, "W12", item, draft, card_images=cards)
        variant = json.loads((target / "成品清单.json").read_text())["content_variant"]
        self.assertEqual(variant["visual_style"], "custom")
        self.assertEqual(variant["visual_reference"], reference)
        for src, name in zip(cards, variant["card_order"]):
            self.assertEqual(src.read_bytes(), (target / name).read_bytes())
