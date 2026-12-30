"""Regression coverage for new B04 gates and bounded, comparable learning."""
from contextlib import closing
from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from opsloop import editorial_cadence, planning_handoff, publication, selection
from opsloop import topic_editorial as editorial, topic_editorial_worker as worker, topic_learning
from test_selection import example_angle, NOW, PROJECT, snapshot

ROOT = Path(__file__).resolve().parents[1]
PROFILE = "xiaohongshu:yuanshuo:image_note"


def sample_angle(ref, index=1, fit=4):
    candidate = {key: f"第 {index} 种具体的读者工作情形" for key in editorial.TEXT_FIELDS}
    candidate.update(kind="impact", lifecycle="derivative", path="event", evidence=[ref], profile=PROFILE,
                     needs_test=False, missing=[], unverified=[])
    candidate["ratings"] = {key: {"grade": fit if key == "account_fit" else 5,
                                  "basis": "本版材料解释一项需要判断的条件", "refs": [ref]}
                            for key in editorial.INFERRED}
    return candidate


class EditorialDecisionTest(unittest.TestCase):
    def setUp(self):
        self.policy = editorial.policy(ROOT)
        self.stamp = NOW.isoformat()
        self.event = {"id": "verified-event", "occurred_at": self.stamp, "discovered_at": self.stamp,
                      "first_disclosed_at": self.stamp, "latest_fact_at": self.stamp,
                      "evidence_until": (NOW + timedelta(days=3)).isoformat(), "paths": ["event"]}
        self.strategy = {"version": "initial", "shifts": {}}

    def test_unknown_heat_uses_neutral_score_and_does_not_read_model_heat(self):
        angles = [sample_angle("fact-1@1", index) for index in range(1, 4)]
        angles[0]["ratings"]["heat"] = {"grade": 5, "basis": "猜测热度"}
        parsed, _ = editorial.parse_angles({"decision": "assess", "angles": angles},
                                            [{"claim_ref": "fact-1@1"}], {PROFILE}, 3)
        value = editorial.decision(parsed[0], self.event, {}, self.policy, self.strategy, NOW)
        self.assertEqual(value["breakdown"]["heat"]["grade"], self.policy["unknown_grade"])
        self.assertEqual(value["confidence"], "low")
        self.assertEqual(value["breakdown"]["scarcity"]["grade"], 4)
        self.assertEqual(value["valid_until"], self.event["evidence_until"])

    def test_duplicate_angles_and_unanchored_fact_fail_closed(self):
        angle = sample_angle("missing@1")
        with self.assertRaisesRegex(ValueError, "已复核事实"):
            editorial.parse_angles({"decision": "assess", "angles": [angle] * 3},
                                   [{"claim_ref": "fact-1@1"}], {PROFILE}, 3)
        angle = sample_angle("fact-1@1")
        with self.assertRaisesRegex(ValueError, "重复角度"):
            editorial.parse_angles({"decision": "assess", "angles": [angle] * 3},
                                   [{"claim_ref": "fact-1@1"}], {PROFILE}, 3)

    def test_account_profile_and_learning_change_score_but_keep_threshold(self):
        preferred = sample_angle("fact-1@1", fit=4)
        other = sample_angle("fact-1@1", fit=1)
        other["profile"] = "wechat:another:article"
        learned = {"version": "trial", "shifts": {PROFILE: {"impact": 0.4}}}
        baseline = editorial.decision(preferred, self.event, {}, self.policy, self.strategy, NOW)
        higher = editorial.decision(preferred, self.event, {}, self.policy, learned, NOW)
        different = editorial.decision(other, self.event, {}, self.policy, learned, NOW)
        self.assertGreater(higher["score"], baseline["score"])
        self.assertGreater(baseline["score"], different["score"])
        self.assertEqual(baseline["threshold"], higher["threshold"])
        self.assertEqual(higher["breakdown"]["account_fit"]["learning_version"], "trial")

    def test_new_gate_cannot_be_bypassed_by_important_launch_or_hotspot(self):
        angle = example_angle("major")
        angle["editorial_required"] = True
        data = snapshot([angle])
        self.assertFalse(selection.reconcile_state(data, {}, NOW)["active"])
        card = {"score": 100, "editorial_priority": "major_launch", "editorial_required": True,
                "topic_type": "hot_event", "flow": "flow", "angle_ref": "major-a@1"}
        self.assertFalse(editorial_cadence.qualified(card))
        self.assertFalse(editorial_cadence.allot([card], [], False, 5, 40))
        self.assertFalse(list(planning_handoff.eligible_cards([{"angles": [card]}], NOW, None)))

    def test_longer_lifecycle_still_requires_current_licensed_evidence(self):
        angle = example_angle("editorial")
        angle["publication_precheck"]["reviewed_at"] = self.stamp
        angle["editorial_required"] = True
        value = editorial.decision(sample_angle("fact-1@1"), self.event, {}, self.policy, self.strategy, NOW)
        angle["editorial_decision"] = dict(value, account="example", platform="xiaohongshu", format="image_note")
        data = snapshot([angle])
        data["evidence"][0]["source_published_at"] = self.stamp
        evaluation_at = NOW + timedelta(hours=48)
        state = selection.reconcile_state(data, {}, evaluation_at)
        card, = planning_handoff.eligible_cards(state["active"], evaluation_at, None)
        self.assertEqual(card["handoff_until"], self.event["evidence_until"])
        self.assertEqual(card["score"], value["score"])
        self.assertFalse(selection.reconcile_state(data, state, NOW + timedelta(days=4))["active"])
        data["evidence"][0]["use_scope"] = "reference_forbidden"
        self.assertFalse(selection.reconcile_state(data, {}, evaluation_at)["active"])

    def test_verification_is_independent_and_cache_is_reused(self):
        ref = "fact-1@1"
        event = dict(self.event, parent_ref="parent@1", attention={}, precheck="review@1", title="已核实的功能变化",
                     facts=[{"claim_ref": ref, "claim": "功能支持一项具体任务"}])
        calls = []

        def invoke(root, stage, payload):
            calls.append(stage)
            if stage == "screen":
                return {"decision": "advance", "reason": "可解释实际使用问题"}, {}
            if stage == "deep":
                return {"decision": "assess", "angles": [sample_angle(ref, n) for n in (1, 2, 3)]}, {}
            return {"decision": "pass", "reason": "已核实范围和证据", "checks": {
                name: "本次材料可支持该条件" for name in publication.RULES}}, {}

        with TemporaryDirectory() as temporary, closing(editorial.connect(Path(temporary) / "cache.db")) as db:
            stats, results = worker.evaluate(db, ROOT, [event], self.policy, self.strategy, NOW, invoke=invoke)
            self.assertEqual(calls, ["screen", "deep", "verify"])
            self.assertEqual(stats["angles_assessed"], 3)
            self.assertEqual(sum("independent_review" in d for d in results[0]["decisions"]), 1)
            calls.clear()
            worker.evaluate(db, ROOT, [event], self.policy, self.strategy, NOW, invoke=invoke, case_limit=0)
            self.assertFalse(calls)

    def test_live_projection_requires_source_version_and_independent_review(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / editorial.CONFIG).parent.mkdir()
            config = dict(self.policy, mode="active")
            (root / editorial.CONFIG).write_text(json.dumps(config))
            angle = example_angle("editorial")
            data = snapshot([angle])
            ref = angle["angle_ref"]
            with closing(editorial.connect(root / editorial.DATABASE)) as db, db:
                strategy = topic_learning.current_strategy(db, config)
                value = editorial.decision(sample_angle("fact-1@1"), self.event, {}, config, strategy, NOW)
                value.update(generation="generation", original_precheck="wrong@1",
                             independent_review={"decision": "pass"})
                row = ("id", "event", ref, PROFILE, strategy["version"], self.stamp, editorial.encoded(value))
                db.execute("INSERT INTO angle_decisions VALUES (?,?,?,?,?,?,?)", row)
            self.assertNotIn("editorial_decision", editorial.attach_active(data, root, NOW)["angles"][0])
            with closing(editorial.connect(root / editorial.DATABASE)) as db, db:
                value["original_precheck"] = angle["publication_precheck"]["review_ref"]
                db.execute("UPDATE angle_decisions SET payload=?", (editorial.encoded(value),))
            self.assertIn("editorial_decision", editorial.attach_active(data, root, NOW)["angles"][0])

    def test_qualified_feedback_is_minimized_and_old_revision_cannot_return(self):
        with TemporaryDirectory() as temporary:
            runtime = Path(temporary)
            snapshot = {key: "value" for key in (
                "snapshot_ref", "project_id", "account_id", "platform", "platform_content_id",
                "receipt_ref", "anchor_at", "target_window", "window_rule_version", "captured_at",
                "organic_paid_scope", "synthetic")}
            snapshot.update(metrics=[{"metric_key": "save_rate", "native_field_id": "saves",
                                      "definition_version": "definition@1", "availability_status": "AVAILABLE",
                                      "metric_value": 0.2}], file_path="local export path")
            with patch.object(topic_learning, "TOPIC_RUNTIME", runtime):
                topic_learning.record_import("business", 1, {"production_eligible": True}, snapshot)
                with closing(editorial.connect(runtime / editorial.DATABASE, readonly=True)) as db:
                    payload = json.loads(db.execute("SELECT payload FROM publication_feedback").fetchone()[0])
                self.assertNotIn("file_path", payload)
                self.assertEqual(payload["metrics"][0]["metric_value"], 0.2)
                topic_learning.record_import("business", 2, {"production_eligible": False}, None)
                topic_learning.record_import("business", 1, {"production_eligible": True}, snapshot)
                with closing(editorial.connect(runtime / editorial.DATABASE, readonly=True)) as db:
                    self.assertEqual(db.execute("SELECT version,payload FROM publication_feedback").fetchone(),
                                     (2, None))

    def test_trial_rolls_back_atomically_after_validation_window(self):
        config = deepcopy(self.policy)
        samples = [({"profile": PROFILE, "receipt": str(index), "comparison": {"kind": "impact"}}, 0.65)
                   for index in range(8)]
        with TemporaryDirectory() as temporary, closing(editorial.connect(Path(temporary) / "learning.db")) as db:
            strategy = topic_learning.current_strategy(db, config)
            result = topic_learning.review_strategy(db, strategy, samples, config, NOW)
            self.assertEqual(result["action"], "trial_started")
            trial = topic_learning.current_strategy(db, config)
            self.assertGreater(trial["shifts"][PROFILE]["impact"], 0)
            result = topic_learning.review_strategy(db, trial, [],
                config, NOW + timedelta(days=config["learning"]["validation_days"]))
            self.assertEqual(result["action"], "rolled_back")
            self.assertEqual(result["reason"], "insufficient_samples_at_deadline")
            self.assertIsNone(result["median_change"])
            self.assertEqual(topic_learning.current_strategy(db, config), strategy)
