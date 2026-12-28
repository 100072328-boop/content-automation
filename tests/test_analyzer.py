import json
import sqlite3
import subprocess
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from opsloop import analyzer, publication


class AnalyzePublicMetadataTests(unittest.TestCase):
    def setUp(self):
        self.signals = [{"event_id": "one", "id": 1, "version": 1, "title": "Vendor beta release", "summary": "",
                         "source_published_at": analyzer.stamp()}]
        self.reply = deepcopy(analyzer.SCHEMA_EXAMPLE)
        self.reply["clusters"][0]["facts"][0]["quote"] = "beta release"

    def test_internal_license_blocks_external_handoff(self):
        clusters = analyzer.approve_output(self.reply, self.signals)
        self.assertEqual(clusters[0]["handoff_status"], "blocked")
        self.assertEqual(clusters[0]["facts"][0]["use_scope"], "internal_only")

    def test_recovers_duplicated_json_closing_delimiters_without_accepting_a_second_response(self):
        signals = [dict(self.signals[0], source_id="sspai-consumer-rss")]
        with TemporaryDirectory() as directory, patch.object(analyzer.subprocess, "run") as model:
            policy = Path(directory) / "role.md"
            policy.write_text("analysis instructions")
            config = {"role_file": str(policy), "profile_patch": "test"}
            response = model.return_value
            response.returncode = 0
            response.stdout = json.dumps(self.reply) + "]}"
            [cluster] = analyzer.analyze(config, signals)
            self.assertEqual(cluster["facts"][0]["status"], "attributed")
            response.stdout = json.dumps(self.reply) + '\n{"clusters":[]}'
            with self.assertRaises(json.JSONDecodeError):
                analyzer.analyze(config, signals)

    def test_model_cannot_supply_verdict_or_rules_outside_current_cluster(self):
        candidate = self.reply["clusters"][0]
        candidate["publication_precheck"] = {"status": publication.PASSED}
        with self.assertRaisesRegex(ValueError, "主题簇字段"):
            analyzer.approve_output(self.reply, self.signals)
        del candidate["publication_precheck"]
        candidate["screening_findings"][0]["signal_ids"] = [2]
        with self.assertRaisesRegex(ValueError, "未提供"):
            analyzer.approve_output(self.reply, self.signals)

    def test_extracted_quote_must_exist_in_raw_source(self):
        self.reply["clusters"][0]["facts"][0]["quote"] = "100% proven"
        with self.assertRaisesRegex(ValueError, "不能|未能"):
            analyzer.approve_output(self.reply, self.signals)

    def test_unlocated_quote_stays_pending_without_blocking_valid_input(self):
        first = dict(self.signals[0], source_id="sspai-consumer-rss", canonical_url="https://example.org/one")
        second = dict(first, id=2, event_id="two", title="An earlier design was retired", canonical_url="https://example.org/two")
        signals = [first, second]
        bad = deepcopy(self.reply["clusters"][0])
        bad.update(members=[2], origins=[[2]], topic="Unsupported model assertion")
        bad["facts"][0].update(signal_id=2, claim="Made-up measured result", quote="not in the article")
        bad["screening_findings"] = []
        self.reply["clusters"].append(bad)
        clusters = analyzer.approve_output(self.reply, signals, keep_unlocated_pending=True)
        self.assertEqual(clusters[0]["facts"][0]["status"], "attributed")
        self.assertEqual(clusters[1]["facts"][0]["status"], "pending")
        self.assertEqual(clusters[1]["facts"][0]["quote"], second["title"])
        self.assertNotIn("Made-up", json.dumps(clusters))
        report = {"run_id": "batch", "input_refs": signals, "topic_clusters": clusters}
        db = analyzer.open_results(":memory:")
        self.addCleanup(db.close)
        db.execute("INSERT INTO batches VALUES(?,?,?)", ("batch", analyzer.stamp(), json.dumps(report)))
        with patch.object(analyzer, "load_inputs", return_value=signals):
            [candidate] = analyzer.internal_candidates(db, {}, datetime.now(timezone.utc))["candidates"]
        self.assertEqual(candidate["sources"][0]["id"], 1)

    def test_missing_fact_or_duplicate_origin_cannot_commit(self):
        with self.subTest(case="重复出处"):
            self.reply["clusters"][0]["origins"].append([1])
            with self.assertRaisesRegex(ValueError, "出处组"):
                analyzer.approve_output(deepcopy(self.reply), self.signals)
        with self.subTest(case="没有事实"):
            self.reply["clusters"][0]["origins"] = [[1]]
            self.reply["clusters"][0]["facts"] = []
            with self.assertRaisesRegex(ValueError, "没有核验记录"):
                analyzer.approve_output(self.reply, self.signals)

    def test_version_changed_during_model_call_does_not_commit(self):
        database = analyzer.open_results(":memory:")
        self.addCleanup(database.close)
        changed = [dict(self.signals[0], event_id="changed", version=2)]
        with patch.object(analyzer, "analyze", return_value=[]), patch.object(analyzer, "load_inputs", return_value=changed):
            with self.assertRaisesRegex(ValueError, "版本或许可"):
                analyzer.attempt(database, {}, self.signals, 1)
        self.assertEqual(database.execute("SELECT count(*) FROM analyzed").fetchone()[0], 0)
        self.assertEqual(database.execute("SELECT state FROM calls").fetchone()[0], "retry")

    def test_consumption_and_result_commit_together(self):
        database = analyzer.open_results(":memory:")
        self.addCleanup(database.close)
        clusters = analyzer.approve_output(self.reply, self.signals)
        with patch.object(analyzer, "analyze", return_value=clusters), patch.object(analyzer, "load_inputs",
                                                                                   return_value=self.signals):
            report = analyzer.attempt(database, {}, self.signals, 1)
            self.assertEqual(database.execute("SELECT batch_id FROM analyzed").fetchone()[0], report["run_id"])
            self.assertIsNone(report["domestic"]["state"])
            with self.assertRaises(sqlite3.IntegrityError):
                analyzer.attempt(database, {}, self.signals, 1)
        self.assertEqual(database.execute("SELECT count(*) FROM batches").fetchone()[0], 1)
        self.assertEqual(database.execute("SELECT count(*) FROM analyzed").fetchone()[0], 1)

    def test_fresh_attributed_result_can_be_screened_internally_without_public_handoff(self):
        now = datetime.now(timezone.utc)
        signal = dict(self.signals[0], source_id="sspai-consumer-rss",
                      canonical_url="https://example.org/fresh", license_status=analyzer.LICENSE)
        report = {"run_id": "batch", "project_id": analyzer.PROJECT, "input_refs": [signal],
                  "topic_clusters": analyzer.approve_output(self.reply, [signal])}
        database = analyzer.open_results(":memory:")
        self.addCleanup(database.close)
        database.execute("INSERT INTO batches VALUES(?,?,?)", ("batch", analyzer.stamp(), json.dumps(report)))

        with patch.object(analyzer, "load_inputs", return_value=[signal]):
            result = analyzer.internal_candidates(database, {}, now)
            self.assertEqual(result["usage"], "internal_planning_only")
            self.assertEqual(result["candidates"][0]["sources"][0]["source_id"], "sspai-consumer-rss")
            self.assertEqual(publication.handoff_projection(report, {})["angles"], [])
        for current in (dict(signal, event_id="revised"), dict(
                signal, source_published_at=(now - timedelta(hours=25)).isoformat())):
            with patch.object(analyzer, "load_inputs", return_value=[current]):
                self.assertEqual(analyzer.internal_candidates(database, {}, now)["candidates"], [])


class AnalysisSourceTests(unittest.TestCase):
    def test_public_allowlist_respects_latest_source_authorization(self):
        sources = []
        for name, enabled, license_status, source_format in (
                ("sspai-consumer-rss", True, analyzer.LICENSE, "rss"),
                ("ithome-public-article", True, analyzer.LICENSE, "html_article"),
                ("disabled", False, analyzer.LICENSE, "rss"),
                ("unlicensed", True, "pending_authorization", "rss"),
                ("unapproved", True, analyzer.LICENSE, "rss"),
                ("different-scope", True, analyzer.LICENSE, "browser_profile")):
            sources.append({"source_id": name, "enabled": enabled, "license_status": license_status,
                            "format": source_format})
        with TemporaryDirectory() as directory:
            manifest = Path(directory) / "sources.json"
            manifest.write_text(json.dumps({"project": {"project_id": analyzer.PROJECT}, "sources": sources}))
            allowed = [item["source_id"] for item in sources if item["source_id"] != "unapproved"]
            actual = analyzer.analysis_sources({"collector_sources": manifest, "additional_public_sources": allowed})
        self.assertEqual(actual, ("sspai-consumer-rss", "ithome-public-article"))


    def test_allowlisted_public_model_and_discussion_metadata_are_admitted(self):
        common = {"enabled": True, "license_status": analyzer.LICENSE, "format": "json"}
        sources = [
            dict(common, source_id="public-models", platform_id="hugging-face"),
            dict(common, source_id="public-discussion", json_shape="hn_search"),
            dict(common, source_id="private-models", platform_id="hugging-face", credential={"env": "TOKEN"}),
            dict(common, source_id="unauthorized-json", platform_id="other"),
            dict(common, source_id="unlisted-models", platform_id="hugging-face"),
            dict(common, source_id="disabled-models", platform_id="hugging-face", enabled=False),
        ]
        with TemporaryDirectory() as directory:
            manifest = Path(directory) / "sources.json"
            manifest.write_text(json.dumps({"project": {"project_id": analyzer.PROJECT}, "sources": sources}))
            allowed = [source["source_id"] for source in sources if source["source_id"] != "unlisted-models"]
            result = analyzer.analysis_sources({"collector_sources": manifest, "additional_public_sources": allowed})
        self.assertEqual(result, ("public-models", "public-discussion"))


class AnalysisFreshnessTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 15, 4, tzinfo=timezone.utc)

    def signal(self, key, age):
        return {"id": key, "event_id": str(key), "version": 1,
                "source_published_at": (self.now - timedelta(hours=age)).isoformat()}

    def test_likely_launch_moves_up_only_inside_fresh_queue(self):
        signals = [
            dict(self.signal(1, 1), title="Company hires a new executive"),
            dict(self.signal(2, 5), title="Introducing a new AI product"),
            dict(self.signal(3, 2), title="GPT-6.3 reportedly coming soon"),
            dict(self.signal(4, 25), title="New AI model now available"),
            dict(self.signal(5, 37), title="New AI tool now available"),
        ]
        with TemporaryDirectory() as directory:
            db = analyzer.open_results(Path(directory) / "analysis.sqlite")
            try:
                counts, fresh, backup = analyzer.queue_state(db, signals, self.now)
            finally:
                db.close()
        self.assertEqual([item["id"] for item in fresh], [2, 1, 3])
        self.assertEqual([item["id"] for item in backup], [4])
        self.assertEqual(counts["expired_pending"], 1)

    def test_queue_only_counts_unanalyzed_fresh_and_sorts_by_publication_time(self):
        signals = [self.signal(key, age) for key, age in enumerate((24, 2, 36, 37, -1, 12, 1))]
        signals.append(dict(self.signal(7, 1), source_published_at="2026-12-15T03:00:00"))
        with TemporaryDirectory() as directory:
            db = analyzer.open_results(Path(directory) / "analysis.sqlite")
            self.addCleanup(db.close)
            db.execute("INSERT INTO analyzed VALUES('6', 6, 1, 'previous')")
            counts, fresh, backups = analyzer.queue_state(db, signals, self.now)
        self.assertEqual([item["id"] for item in fresh], [1, 5, 0])
        self.assertEqual([item["id"] for item in backups], [2])
        self.assertEqual(counts, {"fresh_pending": 3, "backup_available": 1,
                                  "expired_pending": 1, "unverified_pending": 2})

    def test_backup_and_expired_material_spend_no_calls_in_worker(self):
        signals = [{"id": key, "event_id": str(key), "version": 1, "source_published_at": published}
                   for key, published in enumerate((
                       (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat(),
                       (datetime.now(timezone.utc) - timedelta(hours=37)).isoformat(),
                       None,
                   ))]
        with TemporaryDirectory() as directory, patch.object(analyzer, "load_inputs", return_value=signals), \
                patch.object(analyzer, "analyze") as model:
            self.assertEqual(analyzer.work({}, Path(directory), False, None), 0)
            model.assert_not_called()
            db = analyzer.open_results(Path(directory) / "analysis.sqlite")
            self.addCleanup(db.close)
            self.assertEqual(db.execute("SELECT pending FROM runtime").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM calls").fetchone()[0], 0)

    def test_report_rechecks_each_topic_at_handoff(self):
        signals = [self.signal(key, age) for key, age in enumerate((23, 25, 37, 2))]
        report = {"input_refs": signals, "topic_clusters": [
            {"members": [0]}, {"members": [1]}, {"members": [2]}, {"members": [3]}, {"members": [0, 1]}
        ]}
        current = signals[:3]   # The last input was replaced.
        handoff = analyzer.scope_report(report, current, self.now, include_backup=False)
        self.assertEqual(handoff["topic_clusters"], [{"members": [0]}])
        self.assertEqual(handoff["input_refs"], signals[:1])
        latest = analyzer.scope_report(report, current, self.now, include_backup=True)
        self.assertEqual(latest["topic_clusters"], [
            {"members": [0]}, {"members": [1], "freshness": "backup"}, {"members": [0, 1], "freshness": "backup"}
        ])

    def test_worker_processes_next_fresh_batch_on_next_tick(self):
        published = analyzer.stamp()
        signals = [{"id": key, "event_id": str(key), "version": 1, "source_published_at": published}
                   for key in range(analyzer.BATCH_SIZE + 1)]

        def live_inputs(config, ids=None):
            return [signal for signal in signals if ids is None or signal["id"] in ids]

        with TemporaryDirectory() as directory, patch.object(analyzer, "load_inputs", side_effect=live_inputs), \
                patch.object(analyzer, "analyze", return_value=[]) as model, \
                patch.object(analyzer.time, "time", side_effect=(1000, 1015)), \
                patch.object(analyzer.time, "sleep", side_effect=(None, KeyboardInterrupt)) as sleep:
            with self.assertRaises(KeyboardInterrupt):
                analyzer.work({}, Path(directory), True, None)
            self.assertEqual([len(call.args[1]) for call in model.call_args_list], [analyzer.BATCH_SIZE, 1])
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [15, 15])


class AnalysisAutomationTests(unittest.TestCase):
    def test_continuous_worker_reduces_batch_on_timeout_and_recovers_gradually(self):
        published = analyzer.stamp()
        signals = [{"id": key, "event_id": str(key), "version": 1, "source_published_at": published}
                   for key in range(12)]

        def live_inputs(config, ids=None):
            return [signal for signal in signals if ids is None or signal["id"] in ids]

        with TemporaryDirectory() as directory, patch.object(analyzer, "load_inputs", side_effect=live_inputs), \
                patch.object(analyzer, "analyze", side_effect=(subprocess.TimeoutExpired("harness", 150), [], [])) as model, \
                patch.object(analyzer.time, "time", side_effect=(1000, 1000, 1060, 1075)), \
                patch.object(analyzer.time, "sleep", side_effect=(None, None, KeyboardInterrupt)):
            with self.assertRaises(KeyboardInterrupt):
                analyzer.work({}, Path(directory), True, None)
            self.assertEqual([len(call.args[1]) for call in model.call_args_list], [6, 3, 4])
            with analyzer.open_results(Path(directory) / "analysis.sqlite") as db:
                self.assertEqual(db.execute("SELECT count(*) FROM analyzed").fetchone()[0], 7)
                self.assertEqual(db.execute("SELECT state, count(*) FROM calls GROUP BY state").fetchall(),
                                 [("committed", 2), ("retry", 1)])

    def test_usage_uses_utc_window_and_counts_all_attempts(self):
        db = analyzer.open_results(":memory:")
        self.addCleanup(db.close)
        previous_day = "2026-12-14T23:59:59+00:00"
        first_second = "2026-12-15T00:00:00+00:00"
        db.executemany("INSERT INTO calls VALUES(?,?,?)", [
            ("previous", previous_day, "committed"),
            ("running", first_second, "running"),
            ("failed", first_second, "retry"),
            ("saved", first_second, "committed"),
            ("interrupted", first_second, "interrupted"),
        ])
        before = datetime.fromisoformat(previous_day)
        self.assertEqual(analyzer.usage_status(db, before)["attempts"], 1)
        current = analyzer.usage_status(db, before + timedelta(seconds=1))
        self.assertEqual(current["attempts"], 4)
        self.assertIsNone(current["daily_limit"])
        self.assertEqual(current["window_ends_at"], "2026-12-16T08:00:00+08:00")

    def test_worker_resumes_from_old_daily_limit_and_does_not_repeat_committed_versions(self):
        signal = {"id": 1, "version": 1, "event_id": "one", "source_published_at": analyzer.stamp()}
        with TemporaryDirectory() as directory:
            state = Path(directory)
            db = analyzer.open_results(state / "analysis.sqlite")
            with db:
                db.executemany("INSERT INTO calls VALUES(?,?,?)",
                               [(str(key), analyzer.stamp(), "committed") for key in range(24)])
                tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).timestamp()
                analyzer.mark_runtime(db, "daily_budget_reached", 1, tomorrow)
            db.close()
            snapshot = state / "status.json"
            with patch.object(analyzer, "analyze", return_value=[]) as model, \
                    patch.object(analyzer, "load_inputs", return_value=[signal]), \
                    patch.object(analyzer.time, "time", side_effect=(1000, 1015, 1015)), \
                    patch.object(analyzer.time, "sleep", side_effect=(None, KeyboardInterrupt)):
                with self.assertRaises(KeyboardInterrupt):
                    analyzer.work({"status_snapshot": str(snapshot)}, state, True, None)
            model.assert_called_once()
            status = json.loads(snapshot.read_text())
            self.assertEqual(status["usage"]["attempts"], 25)
            self.assertEqual(status["analyzed_versions"], 1)
            self.assertEqual(status["runtime"]["status"], "waiting_for_input")
            self.assertEqual(status["runtime"]["pending"], 0)

    def test_blocked_worker_heartbeats_during_cooldown_and_probes_after_it(self):
        signal = {"id": 1, "version": 1, "event_id": "one", "source_published_at": analyzer.stamp()}
        with TemporaryDirectory() as directory:
            state = Path(directory)
            db = analyzer.open_results(state / "analysis.sqlite")
            with db:
                analyzer.mark_runtime(db, "blocked", 1, 1015, "连续失败，等待探测")
            db.close()
            snapshot = state / "status.json"
            with patch.object(analyzer, "analyze", return_value=[]) as model, \
                    patch.object(analyzer, "load_inputs", return_value=[signal]), \
                    patch.object(analyzer.time, "time", side_effect=(1000, 1015)), \
                    patch.object(analyzer.time, "sleep", side_effect=(None, KeyboardInterrupt)):
                with self.assertRaises(KeyboardInterrupt):
                    analyzer.work({"status_snapshot": str(snapshot)}, state, True, None)
            model.assert_called_once()
            status = json.loads(snapshot.read_text())
            self.assertTrue(status["heartbeat_online"])
            self.assertEqual(status["runtime"]["status"], "ready")
            self.assertEqual(status["usage"]["attempts_by_state"], {"committed": 1})
            self.assertEqual(snapshot.stat().st_mode & 0o777, 0o600)


class PublicationPrecheckTests(unittest.TestCase):
    def setUp(self):
        self.signals = [{"id": 1, "version": 1, "event_id": "one", "content_hash": "v1",
                         "license_status": "external_reference_allowed", "source_config_version": "1"}]
        self.candidate = {
            "angle": "经核验公开公测范围",
            "members": [1],
            "facts": [{"status": "verified", "use_scope": "external_reference_allowed"}],
            "screening_findings": [],
        }
        self.key = publication.review_digest(analyzer.PROJECT, self.candidate, self.signals, publication.SCENE)
        self.checks = {rule: {"outcome": "clear", "basis_ref": "fixture-rule:1", "evidence_ref": "fixture:1"}
                       for rule in publication.RULES}
        self.reviews = {self.key: {"record_id": "synthetic-1", "checks": self.checks}}

    def assess(self, reviews):
        return publication.apply_gate(analyzer.PROJECT, self.candidate, self.signals, reviews)

    def projection(self, cluster, reviews):
        report = {"project_id": analyzer.PROJECT, "run_id": "test", "input_refs": self.signals,
                  "topic_clusters": [cluster]}
        return publication.handoff_projection(report, reviews)["angles"]

    def test_current_precheck_and_fact_license_are_all_required(self):
        pending = self.assess({})
        self.assertEqual(pending["publication_precheck"]["status"], publication.REVIEW)
        self.assertEqual(pending["handoff_status"], "watch_only")
        self.assertEqual(self.projection(pending, {}), [])

        passed = self.assess(self.reviews)
        self.assertEqual(passed["publication_precheck"]["status"], publication.PASSED)
        self.assertEqual(len(self.projection(passed, self.reviews)), 1)
        self.assertEqual(self.projection(passed, {}), [])

        for field, value, status in (("status", "attributed", "watch_only"),
                                      ("use_scope", "internal_only", "blocked")):
            with self.subTest(field=field):
                candidate = deepcopy(self.candidate)
                candidate["facts"][0][field] = value
                key = publication.review_digest(analyzer.PROJECT, candidate, self.signals, publication.SCENE)
                reviews = {key: self.reviews[self.key]}
                screened = publication.apply_gate(analyzer.PROJECT, candidate, self.signals, reviews)
                self.assertEqual(screened["publication_precheck"]["status"], publication.PASSED)
                self.assertEqual(screened["handoff_status"], status)
                self.assertEqual(self.projection(screened, reviews), [])

    def test_hard_confirmation_overrides_prior_handoff_without_leaking_angle(self):
        passed = self.assess(self.reviews)
        self.checks["CN_CONTENT"]["outcome"] = "prohibited"
        prohibited = self.assess(self.reviews)
        self.assertEqual(prohibited["publication_precheck"]["status"], publication.PROHIBITED)
        self.assertEqual(prohibited["handoff_status"], "blocked")
        self.assertEqual(self.projection(prohibited, self.reviews), [])
        self.assertEqual(self.projection(passed, self.reviews), [])

    def test_restriction_missing_basis_and_old_rule_never_handoff(self):
        passed = self.assess(self.reviews)
        self.checks["CN_PRIVACY"]["outcome"] = "restricted"
        limited = self.assess(self.reviews)
        self.assertEqual(limited["publication_precheck"]["status"], publication.REVIEW)
        self.assertIn("CN_PRIVACY", limited["publication_precheck"]["rules_requiring_review"])
        self.checks["CN_PRIVACY"].update(outcome="prohibited", basis_ref="")
        self.assertEqual(self.assess(self.reviews)["publication_precheck"]["status"], publication.REVIEW)
        with patch.object(publication, "POLICY_VERSION", "test-next"):
            self.assertEqual(self.projection(passed, self.reviews), [])
        self.assertEqual(self.projection(self.candidate, self.reviews), [])

    def test_evidence_and_scope_change_invalidate_review(self):
        passed = self.assess(self.reviews)
        self.signals[0].update(version=2, content_hash="v2")
        self.assertEqual(self.projection(passed, self.reviews), [])
        self.signals[0].update(version=1, content_hash="v1")
        other_scene = dict(publication.SCENE, platform="fixture-other-platform")
        verdict = publication.precheck(analyzer.PROJECT, self.candidate, self.signals, self.reviews, scene=other_scene)
        self.assertEqual(verdict["status"], publication.REVIEW)


if __name__ == "__main__":
    unittest.main()
