from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from opsloop import editorial_copy as editorial


class EditorialCopyTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.item = {"format": "image_note", "flow": "FLOW-20261230-1111111111111111",
                     "angle_ref": "angle@1", "planning_work": "W10", "assignment_created_at": 101,
                     "title": "核验主题", "brief": ["简报"], "evidence": [{"claim_ref": "claim@1"}]}
        self.draft = {"title": "关于真凭实据的发布",
                      "note": "让具体信息、必要的限制和完整的事实首先呈现给读者。" * 7,
                      "cards": [{"title": "读者关心的细节", "body": "图卡应帮助读者理解这条已经核对的技术事实。",
                                 "claim_refs": ["claim@1"]}]}

    def test_exact_approved_copy_and_input(self):
        path = self.root / "data/editorial-copy"
        path.mkdir(parents=True)
        (path / "enabled.json").write_text('{"assignments_from_ms":100}')
        with self.assertRaisesRegex(ValueError, "缺少独立主编定稿"):
            editorial.check_delivery(self.root, self.item, "W12", self.draft)
        (path / "W12.json").write_text(json.dumps({"input": editorial.identity(self.item), "final": self.draft}))
        editorial.check_delivery(self.root, self.item, "W12", {**self.draft, "visual_plan": {"caption": "x"}})
        with self.assertRaisesRegex(ValueError, "不一致"):
            editorial.check_delivery(self.root, self.item, "W12", {**self.draft, "note": "擅自改稿"})
        with self.assertRaisesRegex(ValueError, "不一致"):
            editorial.check_delivery(self.root, {**self.item, "angle_ref": "angle@2"}, "W12", self.draft)
        editorial.check_delivery(self.root, {**self.item, "assignment_created_at": 99}, "W11", self.draft)

    def test_excerpt_requires_matching_hash_and_locator(self):
        raw = b"Context\nRecognizable anchor and surrounding evidence\nThe next relevant paragraph"
        key = sha256(raw).hexdigest()
        directory = self.root / "data/b03-reviews/evidence"
        directory.mkdir(parents=True)
        path = directory / key
        path.write_bytes(raw)
        fact = {"source_sha256": key, "source_locator": "Recognizable anchor"}
        self.assertIn("next relevant paragraph", editorial.source_context(self.root, fact, ""))
        self.assertFalse(editorial.source_context(self.root, {**fact, "source_locator": "nonexistent"}, ""))
        path.write_bytes(raw + b" modified")
        self.assertFalse(editorial.source_context(self.root, fact, ""))

    def test_editor_only_sees_manuscript_and_current_facts(self):
        (self.root / "config").mkdir()
        (self.root / editorial.LIBRARY).write_text("[]")
        draft = self.draft
        final = {**draft, "title": "已经改写过的标题"}
        calls = []

        def simulate(root, instruction, payload):
            calls.append(payload)
            if len(calls) == 1:
                self.assertEqual(payload["brief"], self.item["brief"])
                return {"options": [{"title": f"标题{i}", "opening": f"开头{i}"} for i in range(3)],
                        "chosen": 1, "draft": draft}, {}
            self.assertEqual(set(payload), {"material", "draft"})
            self.assertEqual(payload["draft"], draft)
            return {"status": "pass", "final": final, "findings": [
                {"quote": draft["title"], "why": "原标题太抽象", "rewrite": final["title"]}]}, {}

        result = editorial.produce(self.root, self.item, call=simulate)
        self.assertEqual(result["final"], final)
        self.assertEqual(len(calls), 2)

    def test_formal_rework_findings_reach_writer_and_independent_editor(self):
        (self.root / "config").mkdir()
        (self.root / editorial.LIBRARY).write_text("[]")
        findings = ["删去缺少正式证据的范围描述。"]
        item = {**self.item, "rework": {"findings": findings}}
        calls = []

        def simulate(root, instruction, payload):
            calls.append(payload)
            materials = payload if len(calls) == 1 else payload["material"]
            self.assertEqual(materials["rework_findings"], findings)
            self.assertEqual(materials["evidence"], self.item["evidence"])
            self.assertIn("以当前正式证据核实", instruction)
            if len(calls) == 1:
                return {"options": [{"title": f"标题{i}", "opening": f"开头{i}"} for i in range(3)],
                        "chosen": 1, "draft": self.draft}, {}
            return {"status": "pass", "final": self.draft, "findings": []}, {}

        result = editorial.produce(self.root, item, call=simulate)
        self.assertEqual(result["final"], self.draft)
        self.assertEqual(len(calls), 2)

    def test_planning_brief_comes_from_independently_reviewed_record(self):
        from opsloop import planning_handoff as planning

        topic = {**self.item, "title": "原题", "formats": ["image_note"],
                 "editorial_focus": {"plan_required": True, "claim_ref": "claim@1"}}
        (self.root / "config").mkdir()
        (self.root / editorial.LIBRARY).write_text("[]")
        (self.root / editorial.METHOD).write_text("策划方法")
        brief = dict.fromkeys(editorial.BRIEF_FIELDS, "中文简报")
        brief["titles"] = ["开场方向", "变化方向", "判断方向"]
        brief["materials"] = ["claim@1"]
        directions = [dict.fromkeys(("name", "reader", "judgment", "basis", "limit", "tradeoff"), str(n))
                      for n in range(3)]
        requests = []

        def simulate(root, instruction, payload):
            requests.append(payload)
            if len(requests) == 1:
                self.assertNotIn("title", payload)
                return {"decision": "pass", "reason": "可成题", "directions": directions,
                        "chosen": "0", "brief": brief}, {}
            self.assertEqual(payload["brief"], brief)
            self.assertNotIn("directions", payload)
            return {"facts": "pass", "verdict": "pass", "reason": "已逐项复核",
                    "scores": editorial.REVIEW_POINTS}, {}

        result = editorial.prepare_plan(self.root, topic, call=simulate)
        record = {**result, "schema": 2, "input": planning.plan_fingerprint(topic)}
        path = planning.planning_record(self.root, topic["flow"])
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(record))
        receipt = planning.plan_receipt(path, record, topic)
        row = {"result_summary": planning.BRIEF_PREFIX + json.dumps(receipt), "status": "done",
               "work_status": "done", "delivery_status": "delivered"}
        self.assertEqual(planning.brief_receipt(row, topic, root=self.root), result["brief"])
        self.assertIsNone(planning.brief_receipt(row, {**topic, "angle_ref": "angle@2"}, root=self.root))
        self.assertIsNone(planning.brief_receipt(row, {**topic, "platform": "小红书"}, root=self.root))
        path.write_text(path.read_text() + " ")
        self.assertIsNone(planning.brief_receipt(row, topic, root=self.root))

    def test_planning_review_repairs_missing_scoring_basis_without_changing_brief(self):
        material, brief = {"evidence": ["source"]}, {"topic": "待审简报"}
        response = {"facts": "pass", "verdict": "pass", "reason": "已核对", "scores": editorial.REVIEW_POINTS}
        correct = {**response, "score_basis": {key: "原文具体事实与简报相符" for key in editorial.REVIEW_POINTS}}
        calls = []

        def simulate(root, instruction, payload):
            calls.append(instruction)
            self.assertEqual(payload, {"material": material, "brief": brief})
            return (response if len(calls) == 1 else correct), {"session": str(len(calls))}

        with patch.object(editorial.content_evolution, "skill_context", return_value="复审技能"):
            review, runs = editorial.review_plan(self.root, material, brief, simulate)
        self.assertEqual(review, correct)
        self.assertEqual(len(runs), 2)
        self.assertIn("专业评分缺少逐维分值或具体依据", calls[1])
        self.assertIn("validation_error", runs[0])
        self.assertNotIn("validation_error", runs[1])

    def test_invalid_review_is_bounded_and_real_rejection_is_not_retried(self):
        wrong = {"facts": "fail", "verdict": "reject", "reason": "事实不足", "scores": {}}
        calls = []

        def simulate(root, instruction, payload):
            calls.append(instruction)
            return wrong, {}

        with patch.object(editorial.content_evolution, "skill_context", return_value="复审技能"):
            with self.assertRaises(editorial.PlanningValidationError):
                editorial.review_plan(self.root, {}, {}, simulate)
            self.assertEqual(len(calls), 3)
            wrong.update(scores=dict.fromkeys(editorial.REVIEW_POINTS, 0),
                         score_basis=dict.fromkeys(editorial.REVIEW_POINTS, "缺少原文核查无法通过"))
            review, runs = editorial.review_plan(self.root, {}, {}, simulate)
            self.assertEqual(review["verdict"], "reject")
            self.assertEqual(len(runs), 1)

    def test_editorial_rejection_does_not_create_a_brief(self):
        (self.root / "config").mkdir()
        (self.root / editorial.LIBRARY).write_text("[]")
        (self.root / editorial.METHOD).write_text("策划方法")
        result = editorial.prepare_plan(
            self.root, self.item, call=lambda *args: ({"decision": "reject", "reason": "重题"}, {}))
        self.assertEqual(result["decision"], "reject")
        self.assertIsNone(result["brief"])
        self.assertEqual(len(result["runs"]), 1)
