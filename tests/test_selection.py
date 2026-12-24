import copy
from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from opsloop import selection
from opsloop import editorial_handoff, planning_handoff, publication


NOW = datetime(2026, 12, 10, 1, tzinfo=timezone.utc)
PROJECT = "selection-fixture"
DEADLINE = (NOW + timedelta(days=3)).isoformat()


def example_angle(name, value=3, claim="fact-1@1", cluster=None):
    return {"project_id": PROJECT, "cluster_ref": f"{cluster or name}@1", "angle_ref": f"{name}-a@1",
            "handoff_status": "eligible", "title": f"合成选题 {name}", "audience": "企业 AI 应用负责人",
            "audience_scope": {"status": "cross_region", "basis": "核对工具文档的步骤可跨地区复用。"},
            "business_question": "试用条件是否符合内部需求", "angle": "根据功能说明判断可用范围",
            "topic_type": "hot_event", "time_basis": NOW.isoformat(), "formats": ["article"],
            "required_claim_refs": [claim], "publication_precheck": {"status": "precheck_passed",
                "project_id": PROJECT, "region": "CN", "purpose": "external_publication", "review_ref": "rev@1",
                "angle_ref": f"{name}-a@1", "claim_refs": [claim],
                "policy_ref": "policy@1", "scene_ref": "scene@1", "valid_until": DEADLINE},
            "judgements": {name: {"grade": grade, "basis": "合成验收依据"} for name, grade in (
                ("business_value", value), ("evidence_quality", 5), ("differentiation", 3),
                ("production_feasibility", 5))}}


def snapshot(angles, revision=1, limit=15):
    return {"schema_version": "1.0", "project_id": PROJECT, "mode": "fixture",
            "policy_version": selection.POLICY, "revision": revision, "issued_at": NOW.isoformat(),
            "recheck_by": (NOW + timedelta(days=4)).isoformat(), "capacity": limit, "angles": angles,
            "evidence": [{"project_id": PROJECT, "claim_ref": "fact-1@1", "status": "verified",
                          "claim": "合成工具支持测试功能。",
                          "use_scope": "external_reference_allowed", "rights_ref": "rights@1",
                          "source_ref": "source@1", "source_locator": "合成样例第 1 段",
                          "valid_until": DEADLINE}]}


class SelectionTest(unittest.TestCase):
    def test_core_topic_precedes_application_and_brief_must_bind_focus(self):
        model = example_angle("model")
        focus = {"track": "model", "subject": "合成模型", "increment": "新增量化配置",
                 "reader_value": "判断推理配置的兼容性", "claim_ref": "fact-1@1", "plan_required": True}
        model["editorial_focus"] = focus
        case = example_angle("case", value=5)
        case["editorial_focus"] = dict(focus, track="application", transfer_basis="提供可复核的跨场景推理对照")
        selected = selection.reconcile_state(snapshot([case, model], limit=1), {}, NOW)
        card = selected["active"][0]["angles"][0]
        self.assertEqual(card["cluster_ref"], "model@1")
        self.assertTrue(card["editorial_focus"]["plan_required"])
        brief = {"decision": "接单", "title": card["title"], "brief": ["主线", "证据", "限制"]}
        row = {"status": "done", "work_status": "done", "delivery_status": "delivered"}
        row["result_summary"] = "策划回执 " + json.dumps(brief)
        self.assertIsNone(planning_handoff.brief_receipt(row, card))
        brief["focus_claim_ref"] = focus["claim_ref"]
        row["result_summary"] = "策划回执 " + json.dumps(brief)
        self.assertEqual(planning_handoff.brief_receipt(row, card), brief["brief"])

    def test_verified_fresh_launch_takes_precedence_in_full_pool(self):
        ordinary = example_angle("ordinary", value=5)
        previous = selection.reconcile_state(snapshot([ordinary], limit=1), {}, NOW)
        launch = example_angle("product-launch", claim="launch-fact@1")
        launch["major_launch"] = {"claim_ref": "launch-fact@1",
                                  "locator": "We released our new synthetic model today."}
        data = snapshot([ordinary, launch], revision=2, limit=1)
        fact = dict(data["evidence"][0], claim_ref="launch-fact@1", source_published_at=NOW.isoformat())
        data["evidence"].append(fact)
        active = selection.reconcile_state(data, previous, NOW)["active"]
        self.assertEqual(active[0]["cluster_id"], "product-launch")
        self.assertEqual(active[0]["angles"][0]["editorial_priority"], "major_launch")

        for changes in ({"locator": "We will release the model soon."}, {"claim_ref": "other@1"}):
            with self.subTest(changes=changes):
                invalid = copy.deepcopy(data)
                invalid["angles"][1]["major_launch"].update(changes)
                active = selection.reconcile_state(invalid, previous, NOW)["active"]
                self.assertEqual(active[0]["cluster_id"], "ordinary")
        fact["source_published_at"] = (NOW - timedelta(hours=25)).isoformat()
        active = selection.reconcile_state(data, previous, NOW)["active"]
        self.assertEqual(active[0]["cluster_id"], "ordinary")

    def test_frontier_precedes_routine_and_brand_only_is_excluded(self):
        routine = example_angle("routine", value=5)
        routine["news_value"] = {"tier": "routine", "basis": "普通应用更新"}
        frontier = example_angle("frontier", value=3)
        frontier["news_value"] = {"tier": "frontier", "basis": "研究推进 AI 能力边界"}
        brand = example_angle("brand", value=5)
        brand["news_value"] = {"tier": "brand_only", "basis": "仅商品预约与配置"}
        data = snapshot([routine, frontier, brand], limit=3)
        result = selection.reconcile_state(data, {}, NOW)
        self.assertEqual([slot["cluster_id"] for slot in result["active"]], ["frontier", "routine"])
        self.assertEqual(result["diagnostics"]["BRAND_ONLY_NO_INDEPENDENT_AI_VALUE"], 1)
        initial = selection.reconcile_state(snapshot([routine], limit=1), {}, NOW)
        later = NOW + selection.COOLDOWN + timedelta(seconds=1)
        result = selection.reconcile_state(snapshot([frontier, routine], limit=1), initial, later)
        self.assertEqual(result["active"][0]["cluster_id"], "frontier")
        self.assertEqual(result["changes"][0]["reason"], "NEWS_PRIORITY_REPLACEMENT")

    def test_dated_hotspot_leaves_formal_seat_at_24_hours_and_backup_at_36(self):
        old = example_angle("old", value=5)
        old["time_basis"] = (NOW + timedelta(hours=2)).isoformat()
        fresh = example_angle("fresh", claim="new-fact@1")
        fresh["time_basis"] = (NOW + timedelta(hours=23)).isoformat()
        initial_data = snapshot([old], limit=1)
        initial_data["evidence"][0]["source_published_at"] = NOW.isoformat()
        boundary = NOW + timedelta(hours=24)
        initial = selection.reconcile_state(initial_data, {}, boundary)
        self.assertEqual([slot["cluster_id"] for slot in initial["active"]], ["old"])

        data = copy.deepcopy(initial_data)
        data["angles"].append(fresh)
        data["evidence"].append(dict(initial_data["evidence"][0], claim_ref="new-fact@1",
                                     source_published_at=fresh["time_basis"]))
        after = boundary + timedelta(seconds=1)
        view = selection.current_slots(initial, data, after)
        self.assertEqual(view["active"], [])
        self.assertEqual([slot["cluster_id"] for slot in view["backups"]], ["old"])
        replacement = selection.reconcile_state(data, initial, after)
        self.assertEqual([slot["cluster_id"] for slot in replacement["active"]], ["fresh"])
        self.assertEqual([slot["cluster_id"] for slot in replacement["backups"]], ["old"])
        self.assertIn(selection.HOT_EVENT_BACKUP, [change["reason"] for change in replacement["changes"]])

        expiry = NOW + timedelta(hours=36)
        self.assertEqual(len(selection.current_slots(replacement, data, expiry)["backups"]), 1)
        expired = selection.reconcile_state(data, replacement, expiry + timedelta(seconds=1))
        self.assertEqual(expired["backups"], [])
        self.assertEqual(expired["diagnostics"][selection.HOT_EVENT_EXPIRED], 1)

    def test_cold_history_shape_and_invalid_handoff_status(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(selection, "ROOT", Path(directory)):
            def invoke(action):
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(selection.main([action, "--project", PROJECT]), 0)
                return json.loads(output.getvalue())

            self.assertEqual(invoke("history"), {"project_id": PROJECT, "history": []})
            self.assertEqual(invoke("status")["source_status"], "B03_VERSIONED_HANDOFF_MISSING")
            source = Path(directory) / "data" / "b03-handoff" / (PROJECT + ".json")
            source.parent.mkdir(parents=True)
            source.write_text("{}")
            self.assertEqual(invoke("status")["source_status"], "B03_VERSIONED_HANDOFF_INVALID")
            self.assertFalse((Path(directory) / "data" / "selection").exists())

    def test_status_rechecks_a_new_handoff_during_commit(self):
        incoming = dict(snapshot([example_angle("new")], 2), mode="live")
        empty = {"project_id": PROJECT, "mode": "live"}
        fresh_state = dict(selection.reconcile_state(incoming, {}, NOW), **empty)
        previous = (1, 1, "old", None, empty)
        current = (2, 2, "new", None, fresh_state)
        with patch.object(selection, "latest", side_effect=[previous, current]), \
                patch.object(selection, "read_snapshot", return_value=(incoming, "new")), \
                patch.object(selection.time, "sleep") as delay:
            result = selection.committed_status(None, None, PROJECT, NOW, empty)
        self.assertEqual((result["pool_revision"], result["active_count"], result["result"]), (2, 1, "CURRENT"))
        delay.assert_called_once()
        with patch.object(selection, "latest", return_value=previous), \
                patch.object(selection, "read_snapshot", return_value=(incoming, "new")), \
                patch.object(selection.time, "sleep") as delay:
            result = selection.committed_status(None, None, PROJECT, NOW, empty)
        self.assertEqual((result["active_count"], result["readiness"]), (0, "UNKNOWN"))
        self.assertEqual(delay.call_count, 2)

    def test_capacity_and_source_modes(self):
        for value in [1, 15, 30, 50]:
            self.assertEqual(selection.capacity(value), value)
        for value in [0, 51, None, True, "15", 1.0]:
            with self.assertRaises(ValueError):
                selection.capacity(value)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "fixture.json"
            source.write_text(selection.encode(snapshot([])))
            with self.assertRaises(ValueError):
                selection.read_snapshot(source, PROJECT, "live", NOW)

    def test_deduplication_and_hard_gates(self):
        pending = example_angle("pending")
        pending["publication_precheck"]["status"] = "review_required"
        cross = example_angle("cross")
        cross["project_id"] = "other-project"
        missing = example_angle("missing", claim="unknown@1")
        mismatch = example_angle("wrong-review")
        mismatch["publication_precheck"]["claim_refs"] = ["fact-1@2"]
        data = snapshot([example_angle("one"), example_angle("alt", cluster="one"), pending, cross, missing, mismatch])
        result = selection.reconcile_state(data, {}, NOW)
        self.assertEqual(len(result["active"]), 1)
        self.assertEqual(len(result["active"][0]["angles"]), 2)
        self.assertEqual(result["active"][0]["angles"][0]["score"], 78)
        self.assertEqual(result["diagnostics"], {"QUALIFIED": 2, "PRECHECK_INVALID": 2,
                                                 "PROJECT_FORBIDDEN": 1, "EVIDENCE_REFERENCE_INVALID": 1})
        internal = copy.deepcopy(data)
        internal["evidence"][0]["use_scope"] = "internal_only"
        revised = selection.reconcile_state(internal, result, NOW)
        self.assertEqual(revised["active"], [])
        self.assertEqual(revised["changes"][0]["action"], "REMOVED")

    def test_scope_filters_new_angles_and_previously_admitted_seats(self):
        regional = example_angle("local")
        unknown = example_angle("unknown")
        national = example_angle("national")
        national.update(title="全国征集 AI 应用案例，广州发布启动公告",
                        audience_scope={"status": "national", "basis": "公告明确启动全国范围征集。"})
        old = selection.reconcile_state(snapshot([regional, unknown, national]), {}, NOW)
        regional["audience_scope"] = {"status": "regional", "basis": "只适用于本市。"}
        del unknown["audience_scope"]
        updated = snapshot([regional, unknown, national])
        committed = selection.reconcile_state(updated, old, NOW)
        current = selection.current_slots(old, updated, NOW)
        for state in (committed, current):
            self.assertEqual([slot["cluster_id"] for slot in state["active"]], ["national"])
        self.assertEqual(committed["waiting"], [])
        self.assertEqual(committed["diagnostics"], {
            selection.SCOPE_REQUIRED: 1, selection.SCOPE_REGIONAL: 1, "QUALIFIED": 1,
        })
        self.assertEqual({item["reason"] for item in committed["changes"]},
                         {selection.SCOPE_REQUIRED, selection.SCOPE_REGIONAL})

    def test_replacement_boundary_and_expiry(self):
        old = example_angle("old")
        new = example_angle("new", value=5)
        initial = selection.reconcile_state(snapshot([old], limit=1), {}, NOW)
        both = snapshot([old, new], limit=1)
        before = selection.reconcile_state(both, initial, NOW + timedelta(minutes=359))
        after = selection.reconcile_state(both, before, NOW + timedelta(hours=6))
        self.assertEqual(before["active"][0]["cluster_id"], "old")
        self.assertEqual(after["active"][0]["cluster_id"], "new")
        self.assertEqual(after["active"][0]["angles"][0]["score"], 88)
        replay = selection.reconcile_state(both, after, NOW + timedelta(hours=6))
        self.assertEqual(replay, dict(after, changes=[]))
        after.update(project_id=PROJECT, mode="fixture")
        self.assertEqual(selection.current_slots(after, both, NOW + timedelta(days=3))["active"], [])
        view = selection.project_result(after, 2, NOW + timedelta(days=3), "CURRENT")
        self.assertEqual((view["active_count"], view["gap"], view["readiness"]), (0, 1, "NOT_READY"))

    def test_gap_recovery_transaction_replay_and_stale_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.json"
            source.write_text(selection.encode(snapshot([example_angle(f"topic-{i}") for i in range(11)])))
            with closing(selection.connect(root / "test.sqlite")) as db:
                first = selection.reconcile(db, source, PROJECT, "fixture", NOW)
                repeat = selection.reconcile(db, source, PROJECT, "fixture", NOW)
                self.assertEqual((first["active_count"], first["gap"], first["readiness"]), (11, 4, "NOT_READY"))
                self.assertEqual((repeat["pool_revision"], repeat["result"]), (1, "NO_CHANGE"))
                older = source.read_text()
                source.write_text(selection.encode(snapshot([example_angle(f"topic-{i}") for i in range(15)], 2)))
                full = selection.reconcile(db, source, PROJECT, "fixture", NOW)
                self.assertEqual((full["active_count"], full["gap"], full["readiness"]), (15, 0, "READY"))
                source.write_text(older)
                with self.assertRaises(ValueError):
                    selection.reconcile(db, source, PROJECT, "fixture", NOW)
                self.assertEqual(selection.latest(db)[0], 2)

    def test_evergreen_limit_keeps_excess_out_of_formal_seats(self):
        old = dict(example_angle("old"), topic_type="evergreen")
        standby = dict(example_angle("standby", value=5), topic_type="evergreen")
        early = snapshot([old, standby], limit=2)
        initial = selection.reconcile_state(early, {}, NOW)
        capped = dict(early, evergreen_limit=1)
        after = selection.reconcile_state(capped, initial, NOW + timedelta(hours=6))
        self.assertEqual([slot["cluster_id"] for slot in after["active"]], ["standby"])
        self.assertEqual(after["changes"][0]["reason"], "EVERGREEN_LIMIT")
        after = selection.reconcile_state(dict(capped, angles=[old, standby, example_angle("hot")]),
                                          after, NOW + timedelta(hours=6))
        view = selection.project_result(dict(after, project_id=PROJECT, mode="fixture"),
                                        2, NOW + timedelta(hours=6), "CURRENT")
        self.assertEqual([slot["cluster_id"] for slot in view["active"]], ["hot", "standby"])
        self.assertEqual((view["capacity"], view["gap"], view["readiness"]), (2, 0, "READY"))
        with self.assertRaises(ValueError):
            selection.reconcile_state(dict(capped, evergreen_limit=3), {}, NOW)

    def test_editorial_handoff_refresh_is_idempotent_and_scope_bound(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            catalogue = root / "reviewed.json"
            topic = example_angle("reference")
            topic.update(id="reference", version=1, publisher="kubernetes",
                         source_url="https://kubernetes.io/docs/example/",
                         source_snapshot_url="https://kubernetes.io/docs/example/",
                         source_sha256="a" * 64, source_locator="synthetic fixture",
                         rights_url=editorial_handoff.DOCUMENTATION["kubernetes"][2],
                         licence="CC-BY-4.0", claim="合成验收事实")
            data = {"project_id": selection.PROJECT, "policy_ref": editorial_handoff.REVIEW_POLICY,
                    "rules_version": publication.POLICY_VERSION,
                    "review_scope": "public_documentation_technical_editorial", "reviewed_at": NOW.isoformat(),
                    "expires_at": DEADLINE, "topics": [topic]}
            catalogue.write_text(selection.encode(data))
            config = editorial_handoff.load_catalogue(catalogue, NOW)
            target = root / "b03" / "handoff.json"
            original, changed = editorial_handoff.refresh(config, target, NOW)
            self.assertTrue(changed)
            repeated, changed = editorial_handoff.refresh(config, target, NOW + timedelta(minutes=1))
            self.assertFalse(changed)
            self.assertEqual(original, repeated)
            review = original["angles"][0]["publication_precheck"]
            self.assertTrue(review["final_release_review_required"])
            database = root / "selection.sqlite"
            _, changed, committed = editorial_handoff.sync(config, target, database, NOW + timedelta(minutes=2))
            self.assertFalse(changed)
            self.assertEqual((committed["result"], committed["active_count"]), ("COMMITTED", 1))
            _, changed, unchanged = editorial_handoff.sync(config, target, database, NOW + timedelta(minutes=3))
            self.assertFalse(changed)
            self.assertEqual((unchanged["result"], unchanged["pool_revision"]), ("NO_CHANGE", 1))
            self.assertEqual(unchanged["capacity"], 15)
            catalogue.write_text(selection.encode(dict(data, capacity=30)))
            expanded = editorial_handoff.load_catalogue(catalogue, NOW)
            current, changed, committed = editorial_handoff.sync(expanded, target, database, NOW + timedelta(minutes=4))
            self.assertTrue(changed)
            self.assertEqual((current["revision"], current["capacity"]), (2, 30))
            self.assertEqual((committed["result"], committed["pool_revision"], committed["active_count"],
                              committed["capacity"]), ("COMMITTED", 2, 1, 30))
            _, changed, unchanged = editorial_handoff.sync(expanded, target, database, NOW + timedelta(minutes=5))
            self.assertFalse(changed)
            self.assertEqual((unchanged["result"], unchanged["pool_revision"]), ("NO_CHANGE", 2))
            recent = example_angle("recent")
            recent["project_id"] = selection.PROJECT
            recent["publication_precheck"]["project_id"] = selection.PROJECT
            evidence = dict(snapshot([])["evidence"][0], project_id=selection.PROJECT,
                            source_published_at=NOW.isoformat())
            recent_record = {"angle": recent, "evidence": [evidence]}
            disabled = dict(expanded, evergreen_limit=0)
            current, changed, committed = editorial_handoff.sync(
                disabled, target, database, NOW + timedelta(minutes=6), [recent_record])
            self.assertTrue(changed)
            self.assertEqual([angle["topic_type"] for angle in current["angles"]], ["hot_event"])
            self.assertEqual([slot["cluster_id"] for slot in committed["active"]], ["recent"])
            self.assertIn(("theme-reference", "REMOVED"), {
                (change["cluster_id"], change["action"]) for change in committed["changes"]
            })
            _, changed, unchanged = editorial_handoff.sync(
                disabled, target, database, NOW + timedelta(minutes=7), [recent_record])
            self.assertFalse(changed)
            self.assertEqual(unchanged["result"], "NO_CHANGE")
            with self.assertRaises(ValueError):
                editorial_handoff.load_catalogue(catalogue, NOW + timedelta(days=3))
            topic["source_published_at"] = (NOW - timedelta(hours=25)).isoformat()
            catalogue.write_text(selection.encode(data))
            with self.assertRaisesRegex(ValueError, "24 小时"):
                editorial_handoff.load_catalogue(catalogue, NOW)


if __name__ == "__main__":
    unittest.main()
