"""Isolated end-to-end tests for the B03 review-to-B04 transition."""

from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from opsloop import analyzer, auto_topic_review, candidate_review, editorial_handoff, publication, selection
from opsloop.project_control import ProjectGate


class CandidateReviewTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.state = self.root / "analysis"
        self.state.mkdir()
        (self.state / "config.json").write_text("{}")
        self.now = datetime.now(timezone.utc)
        self.source_time = (self.now - timedelta(hours=1)).isoformat()
        self.deadline = (self.now + timedelta(days=1)).isoformat()
        self.signal = {
            "id": 50, "version": 1, "event_id": "original-50", "source_id": "internal-rss",
            "title": "合成来源发布可配置复核队列",
            "canonical_url": "https://rss.example.test/release", "content_hash": "a" * 64,
            "source_published_at": self.source_time, "license_status": analyzer.LICENSE,
            "source_config_version": 1,
        }
        topic = {
            "members": [50], "topic": "合成接力选题", "angle": "对照功能范围",
            "publication_precheck": {"policy_version": publication.POLICY_VERSION},
            "screening_findings": [], "facts": [{"signal_id": 50, "status": "attributed", "use_scope": "internal_only"}],
        }
        report = {"run_id": "batch-1", "project_id": selection.PROJECT,
                  "input_refs": [self.signal], "topic_clusters": [topic]}
        with closing(analyzer.open_results(self.state / "analysis.sqlite")) as db, db:
            db.execute("INSERT INTO batches VALUES (?, ?, ?)", ("batch-1", self.source_time, json.dumps(report)))
        catalogue = self.root / "config" / "b03-technical-references.json"
        catalogue.parent.mkdir()
        catalogue.write_text(json.dumps({
            "project_id": selection.PROJECT, "policy_ref": editorial_handoff.REVIEW_POLICY,
            "review_scope": "public_documentation_technical_editorial", "rules_version": publication.POLICY_VERSION,
            "reviewed_at": self.source_time, "expires_at": self.deadline, "topics": [],
        }))
        self.path = self.root / "review.json"
        self.publish_capture = self.root / "publication.txt"
        self.rights_capture = self.root / "rights.txt"
        self.publish_capture.write_text("The project documents support for review queues.\n")
        self.rights_capture.write_text("You may paraphrase the documented facts with credit.\n")
        for obj, field, value in ((selection, "ROOT", self.root), (analyzer, "BASE", self.state)):
            patcher = patch.object(obj, field, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(analyzer, "load_inputs", side_effect=lambda *_: [self.signal])
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_command(self, *args, expected=0):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = editorial_handoff.main(["--state-dir", str(self.state), *args])
        self.assertEqual(result, expected, stderr.getvalue())
        return json.loads((stdout if expected == 0 else stderr).getvalue())

    def review_package(self):
        bundle = self.run_command("review-draft", "--batch", "batch-1", "--signal", "50")
        bundle.update(cluster_id="review-queue-release", angle_id="review-queue", event_at=self.source_time,
                      reviewer="合成复核人", valid_until=self.deadline, audience="流程负责人",
                      business_question="怎样核对审查队列支持范围")
        bundle["audience_scope"] = {
            "status": "cross_region", "basis": "同一套审查队列核对办法可用于不同地区的流程团队。",
        }
        bundle["evidence"] = [{
            "id": "documented-feature", "claim": "合成项目文档列出审查队列功能。", "status": "verified",
            "verification_basis": "官方样本文档明确列出该功能。", "publisher": "合成来源",
            "source_title": "合成文档", "source_url": "https://official.example.test/release",
            "source_locator": "support for review queues", "source_capture": self.publish_capture.name,
            "source_published_at": self.source_time, "valid_until": self.deadline,
            "rights": {"kind": "explicit_permission", "scope": "fact_paraphrase", "basis": "样例许可允许转述",
                       "conditions": "注明出处", "url": "https://official.example.test/rights",
                       "locator": "with credit", "capture": self.rights_capture.name, "valid_until": self.deadline},
        }]
        bundle["judgements"] = {key: {"grade": 5, "basis": "隔离验收"} for key in candidate_review.JUDGEMENTS}
        bundle["checks"] = {key: {"outcome": "clear", "basis_ref": "样例复核通过",
                                  "evidence_ref": ["documented-feature"]} for key in publication.RULES}
        return bundle

    def save(self, bundle):
        self.path.write_text(json.dumps(bundle))
        return str(self.path)

    def test_single_report_can_be_reviewed_as_an_attributed_event(self):
        draft = self.review_package()
        publisher = "合成媒体"
        url = self.signal["canonical_url"]
        evidence = auto_topic_review.Evidence(url, publisher, self.signal["title"],
            datetime.fromisoformat(self.source_time),
            "In our first interview, the Model-X lead described the pending queue implementation.", "media")
        response = {
            "title": f"{publisher}称 Model-X 将调整复核队列", "report_as_event": True,
            "claim": "Model-X 将调整复核队列", "audience": draft["audience"],
            "business_question": draft["business_question"], "angle": draft["angle"],
            "judgements": draft["judgements"], "checks": draft["checks"], "scope": draft["audience_scope"],
            "editorial_focus": {"track": "application", "subject": "Model-X 复核队列",
                                "increment": "团队披露待推出的队列功能",
                                "reader_value": "了解项目团队计划调整的复核流程"},
            "news_value": {"tier": "routine", "basis": "有具体用途的产品工作流计划"},
            "locator": evidence.material,
            "report_increment_locator": evidence.material,
            "report_increment_basis": "本篇首次访谈 Model-X 团队负责人并公开队列计划",
            "event_context": {"entity": "Model-X", "entity_locator": evidence.material,
                              "anchor_url": url, "basis": "本次公开报道的可定位说法"},
        }
        rights = f"测试依据：{auto_topic_review.RIGHTS_LOCATOR}。"
        independent = dict(response, title="Model-X 将调整复核队列", event_context=None)
        file = auto_topic_review.build_review(draft, independent, evidence, rights, self.root.resolve(), {}, self.now)
        bundle = json.loads(file.read_text())
        self.assertEqual(bundle["title"], f"据{publisher}报道，Model-X 将调整复核队列")
        self.assertNotIn("event_context", bundle)
        file = auto_topic_review.build_review(draft, response, evidence, rights, self.root.resolve(), {}, self.now)
        bundle = json.loads(file.read_text())
        self.assertEqual(bundle["reporting_publisher"], publisher)
        self.assertEqual(bundle["event_at"], self.source_time)
        self.assertTrue(bundle["evidence"][0]["claim"].startswith("据合成媒体报道"))
        self.assertIn(response["report_increment_locator"], bundle["evidence"][0]["verification_basis"])
        self.assertNotIn("transfer_basis", bundle["editorial_focus"])
        self.assertTrue(self.run_command("review-submit", str(file))["review"]["in_pool"])

    def test_exact_verified_event_entity_repairs_report_headline(self):
        draft = self.review_package()
        evidence = auto_topic_review.Evidence(self.signal["canonical_url"], "合成媒体", self.signal["title"],
            datetime.fromisoformat(self.source_time),
            "In our first interview, the Model-X lead described the pending queue implementation.", "media")
        response = {"title": "合成媒体报道新复核队列", "report_as_event": True,
            "claim": "Model-X 将调整复核队列", "audience": draft["audience"],
            "business_question": draft["business_question"], "angle": draft["angle"],
            "judgements": draft["judgements"], "checks": draft["checks"], "scope": draft["audience_scope"],
            "locator": evidence.material, "report_increment_locator": evidence.material,
            "report_increment_basis": "本篇首次访谈项目负责人并公开队列计划",
            "event_context": {"entity": "Model-X", "entity_locator": evidence.material,
                              "anchor_url": evidence.url, "basis": "本次公开报道的可定位说法"}}
        rights = f"测试依据：{auto_topic_review.RIGHTS_LOCATOR}。"
        file = auto_topic_review.build_review(draft, response, evidence, rights, self.root.resolve(), {}, self.now)
        bundle = json.loads(file.read_text())
        self.assertEqual(bundle["event_context"]["headline"], "Model-X｜合成媒体报道新复核队列")
        self.assertEqual(bundle["event_context"]["anchor_at"], self.source_time)
        response["event_context"]["entity"] = "Model-Y"
        with self.assertRaisesRegex(auto_topic_review.ModelHold, "主体无法定位"):
            auto_topic_review.build_review(draft, response, evidence, rights, self.root.resolve(), {}, self.now)

    def test_media_cannot_retime_an_external_disclosure_without_an_original_reporting_increment(self):
        source_time = datetime.fromisoformat(self.source_time)
        snippet = "The project published the benchmark results on its own leaderboard several days earlier."
        evidence = auto_topic_review.Evidence(self.signal["canonical_url"], "合成媒体", "评测回顾",
                                              source_time, snippet, "media")
        draft = {"lead_refs": [{"source_published_at": self.source_time}]}
        for locator in (None, "In our interview the project presented previously unpublished results."):
            with self.subTest(locator=locator), self.assertRaisesRegex(auto_topic_review.ModelHold, "本篇独立新增"):
                auto_topic_review.build_review(draft, {"report_as_event": True, "report_increment_locator": locator,
                                                       "report_increment_basis": "声称本篇取得首次披露"}, evidence,
                                               "", self.root, {}, self.now)

    def test_official_release_evidence_requires_matching_current_fresh_snapshot(self):
        source = {"config_version": "v2"}
        body = "Public release notes with verifiable dates, configuration and technical details. " * 3
        row = (body, self.signal["title"], body, None, self.source_time, "v2")
        with patch.object(auto_topic_review, "source_snapshot", return_value=row):
            evidence = auto_topic_review.official_release(self.signal, source, "Issuer", {}, self.now)
            self.assertEqual(evidence.material, body)
            self.assertEqual(evidence.published.isoformat(), self.source_time)
            for signal, config, now in (
                    (self.signal, {"config_version": "v3"}, self.now),
                    (dict(self.signal, source_published_at=self.deadline), source, self.now),
                    (self.signal, source, self.now + timedelta(hours=24))):
                with self.assertRaises(auto_topic_review.WaitingForSource):
                    auto_topic_review.official_release(signal, config, "Issuer", {}, now)

    def test_local_and_unverified_reviews_are_blocked(self):
        bundle = self.review_package()
        bundle["audience_scope"] = {"status": "regional", "basis": "只适用于本市。"}
        self.assertIn("地方专属", self.run_command("review-submit", self.save(bundle), expected=2)["reason"])
        for scope in (None, {"status": "cross_region", "basis": " "}, {"status": "unverified", "basis": "待核"}):
            bundle["audience_scope"] = scope
            self.assertIn("跨地区适用性", self.run_command("review-submit", self.save(bundle), expected=2)["reason"])
        self.assertEqual(self.run_command("review-status")["reviews"], [])

    def test_existing_scope_is_bound_to_the_original_angle_and_evidence(self):
        original = {"angle": {"angle_ref": "rss-angle-review-queue@1"}, "evidence": [{"claim": "原事实"}]}
        supplemental = self.root / "supplement.json"
        scope = {"status": "cross_region", "basis": "各地团队都能使用的流程。"}
        supplemental.write_text(json.dumps({
            original["angle"]["angle_ref"]: {
                "record_digest": candidate_review.digest(original), "audience_scope": scope,
            }
        }))
        matching = candidate_review.add_existing_scopes([original], supplemental)
        self.assertEqual(matching[0]["angle"]["audience_scope"], scope)
        revised = dict(original, evidence=[{"claim": "新事实"}])
        self.assertEqual(candidate_review.add_existing_scopes([revised], supplemental), [revised])
        self.assertNotIn("audience_scope", original["angle"])

    def test_submit_replay_and_revoke(self):
        bundle = self.review_package()
        bundle["checks"]["CN_RIGHTS"]["outcome"] = "restricted"
        self.assertIn("预审尚未通过", self.run_command("review-submit", self.save(bundle), expected=2)["reason"])
        bundle["checks"]["CN_RIGHTS"]["outcome"] = "clear"
        bundle["evidence"][0]["rights"]["locator"] = "missing permission"
        self.assertIn("未匹配", self.run_command("review-submit", self.save(bundle), expected=2)["reason"])
        bundle["evidence"][0]["rights"]["locator"] = "with credit"
        file = self.save(bundle)
        submitted = self.run_command("review-submit", file)
        self.assertTrue(submitted["review"]["in_pool"])
        self.assertEqual(submitted["pool"]["changes"][0]["action"], "ADMITTED")
        self.assertEqual(self.run_command("review-submit", file)["pool"]["result"], "NO_CHANGE")
        store = self.root / "data" / "b03-reviews"
        recorded = candidate_review.load_ledger(store / "reviews.json")["review-queue"][0]["evidence"][0]
        self.assertEqual((store / "evidence" / recorded["source_sha256"]).read_bytes(),
                         self.publish_capture.read_bytes())

        with patch.object(editorial_handoff, "sync_locked", side_effect=sqlite3.OperationalError("故障夹具")):
            failure = self.run_command("review-revoke", "review-queue", "--reason", "样例撤回",
                                       "--reviewer", "合成复核人", expected=2)
            self.assertTrue(failure["review_saved"])
            self.assertEqual(failure["retry_action"], "maintain")
        cutoff = self.root / "data" / "b03-handoff" / f"{selection.PROJECT}.json"
        with self.assertRaisesRegex(ValueError, "复核记录或采集版本已变化"):
            selection.read_snapshot(cutoff, selection.PROJECT, "live", datetime.now(timezone.utc))
        fixed = self.run_command("maintain")
        self.assertEqual(fixed["eligible_angles"], 0)
        self.assertEqual(fixed["pool"]["changes"][0]["action"], "REMOVED")
        self.assertEqual(self.run_command("maintain")["pool"]["result"], "NO_CHANGE")

    def test_version_bound_withdrawal_cannot_revoke_a_newer_review(self):
        file = self.save(self.review_package())
        self.run_command("review-submit", file)
        args = ("review-revoke", "review-queue", "--reason", "核验发现原发超期", "--reviewer", "B03 W1")
        refused = self.run_command(*args, "--expected-version", "2", expected=2)
        self.assertIn("版本已变化", refused["reason"])
        self.assertEqual(self.run_command(*args, "--expected-version", "1")["review"]["status"], "withdrawn")
        self.assertEqual(self.run_command(*args, "--expected-version", "1")["pool"]["result"], "NO_CHANGE")

    def test_changed_source_rejected_at_intake_and_removed_after_approval(self):
        bundle = self.review_package()
        self.signal["version"] = 2
        self.assertIn("版本或来源资格已变化", self.run_command(
            "review-submit", self.save(bundle), expected=2)["reason"])
        self.signal["version"] = 1
        self.assertTrue(self.run_command("review-submit", self.save(bundle))["review"]["in_pool"])
        path = self.root / "data" / "b03-handoff" / f"{selection.PROJECT}.json"
        now = datetime.now(timezone.utc)
        approved, approved_hash = selection.read_snapshot(path, selection.PROJECT, "live", now)
        self.assertEqual(len(approved["angles"]), 1)
        self.signal["version"] = 2
        with self.assertRaisesRegex(ValueError, "复核记录或采集版本已变化"):
            selection.read_snapshot(path, selection.PROJECT, "live", now)
        visible, visible_hash = selection.read_snapshot(
            path, selection.PROJECT, "live", now, omit_stale_approvals=True,
        )
        self.assertEqual(visible["angles"], [])
        self.assertEqual(visible["stale_approval_count"], 1)
        self.assertEqual(visible_hash, approved_hash)
        self.assertEqual(self.run_command("maintain")["pool"]["changes"][0]["action"], "REMOVED")

    def test_auto_review_admits_once_and_keeps_unverified_material_out(self):
        config = self.root / "config"
        (config / "b04-auto-review.json").write_text(json.dumps({
            "project_id": selection.PROJECT, "primary_pages": {}, "discovery_sources": ["internal-rss"],
        }))
        (config / "collector-sources.json").write_text(json.dumps({"sources": [{
            "source_id": "internal-rss", "enabled": True, "license_status": analyzer.LICENSE,
        }]}))
        bundle = self.review_package()
        response = {key: bundle[key] for key in ("title", "audience", "business_question", "angle", "judgements", "checks")}
        locator = "The issuer now documents support for configurable review queues."
        response.update(scope=bundle["audience_scope"], claim="发布者开放了可配置的审查队列。", locator="不存在的原文")
        evidence = auto_topic_review.Evidence("https://issuer.example.test/release", "发行方",
                                             "Review queues", selection.timestamp(self.source_time), locator)
        gate = ProjectGate(self.root)
        status = self.root / "data" / "b04-auto-review.json"
        with patch.object(auto_topic_review, "first_party", return_value=evidence), \
                patch.object(auto_topic_review, "assess", return_value=response) as review, \
                patch.object(auto_topic_review.EvidenceReader, "download", return_value=("", "单纯事实消息")), \
                patch.object(auto_topic_review, "editorial_command", side_effect=lambda _, *args: self.run_command(*args)):
            blocked = auto_topic_review.run_cycle(self.state, gate, status)
            self.assertEqual(blocked["counts"], {"retry": 1})
            self.assertFalse((self.root / "data" / "b03-reviews" / "reviews.json").exists())
            auto_topic_review.run_cycle(self.state, gate, status)
            self.assertEqual(review.call_count, 1)
            response["locator"] = locator
            admitted = auto_topic_review.run_cycle(self.state, gate, status, signal_id=50)
            self.assertEqual(admitted["counts"]["admitted"], 1)
            self.assertEqual(admitted["pool_count"], 1)
            repeat = auto_topic_review.run_cycle(self.state, gate, status)
            self.assertEqual(repeat["pool_revision"], admitted["pool_revision"])
            self.assertEqual(review.call_count, 2)
            gate.save("paused")
            self.assertEqual(auto_topic_review.run_cycle(self.state, gate, status), {"state": "paused"})

    def test_auto_review_gives_limited_model_slot_to_direct_primary_evidence(self):
        config = self.root / "config"
        (config / "b04-auto-review.json").write_text(json.dumps({
            "project_id": selection.PROJECT, "primary_pages": {"issuer.example.test/news/": "发行方"},
            "discovery_sources": [], "model_calls_per_run": 1,
        }))
        (config / "collector-sources.json").write_text(json.dumps({"sources": [
            {"source_id": key, "intelligence": {"role": role}, "enabled": True, "license_status": analyzer.LICENSE}
            for key, role in (("media", "media"), ("issuer", "primary"))
        ]}))
        (config / "b04-trusted-sources.json").write_text(json.dumps({"project_id": selection.PROJECT}))
        original = dict(self.signal, id=51, event_id="original-51", source_id="issuer",
                        title="Configurable review queues", canonical_url="https://issuer.example.test/news/queues")
        media = dict(self.signal, source_id="media", title="Managing model review queues",
                     source_published_at=(self.now - timedelta(minutes=5)).isoformat())
        candidates = [{"title": source["title"], "sources": [source]} for source in (media, original)]

        def review(candidate, config, state_dir, cutoff, registry, policy, reader, gate, ledger, related,
                   slots, *args, **kwargs):
            slots["remaining"] -= 1
            raise auto_topic_review.ModelHold("单轮复核排序样例")

        for count, first in ((1, original), (2, media)):
            attention = {0: {"state": "observed", "recent_publisher_count": count}, 1: {}}
            with self.subTest(recent_publishers=count), \
                    patch.object(analyzer, "internal_candidates", return_value={"candidates": candidates}), \
                    patch.object(auto_topic_review.trusted_topics, "approved_sources", return_value={"media": ({}, "media")}), \
                    patch.object(auto_topic_review, "candidate_observations", return_value=attention), \
                    patch.object(auto_topic_review, "check_candidate", side_effect=review) as check, \
                    patch.object(auto_topic_review, "editorial_command", return_value={}):
                status = self.root / f"data/b04-review-{count}.json"
                result = auto_topic_review.run_cycle(self.state, ProjectGate(self.root), status)
                self.assertEqual(result["counts"], {"retry": 1, "queued": 1})
                check.assert_called_once()
                self.assertEqual(check.call_args.args[0]["sources"], [first])

    def test_model_hold_reconsiders_once_automatically(self):
        config = self.root / "config"
        (config / "b04-auto-review.json").write_text(json.dumps({
            "project_id": selection.PROJECT, "primary_pages": {}, "discovery_sources": ["internal-rss"],
        }))
        (config / "collector-sources.json").write_text(json.dumps({"sources": [{
            "source_id": "internal-rss", "enabled": True, "license_status": analyzer.LICENSE,
        }]}))
        bundle = self.review_package()
        response = {key: bundle[key] for key in ("title", "audience", "business_question", "angle", "judgements", "checks")}
        locator = "The issuer now documents support for configurable review queues."
        response.update(scope=bundle["audience_scope"], claim="发布者说明支持可配置的复核队列。", locator=locator)
        evidence = auto_topic_review.Evidence("https://issuer.example.test/release", "发行方",
                                             "Review queues", selection.timestamp(self.source_time), locator)
        gate = ProjectGate(self.root)
        status = self.root / "data/b04-auto-review.json"
        for accepted in (False, True):
            with self.subTest(accepted=accepted), \
                    patch.object(auto_topic_review, "first_party", return_value=evidence), \
                    patch.object(auto_topic_review, "assess", side_effect=[
                        auto_topic_review.ModelHold("首次认为需要验证功能表现"),
                        response if accepted else auto_topic_review.ModelHold("仍有真实风险"),
                    ]) as review, \
                    patch.object(auto_topic_review.EvidenceReader, "download", return_value=("", "单纯事实消息")), \
                    patch.object(auto_topic_review, "editorial_command", side_effect=lambda _, *args: self.run_command(*args)):
                if status.exists():
                    status.unlink()
                first = auto_topic_review.run_cycle(self.state, gate, status)
                self.assertEqual(first["counts"], {"retry": 1})
                self.assertEqual(review.call_count, 1)
                auto_topic_review.run_cycle(self.state, gate, status)
                self.assertEqual(review.call_count, 1)
                with patch.object(auto_topic_review, "now_utc", return_value=self.now + timedelta(minutes=13)):
                    second = auto_topic_review.run_cycle(self.state, gate, status)
                    self.assertEqual(second["counts"], {"admitted" if accepted else "hold": 1})
                    self.assertEqual(review.call_args.args[-1], "首次认为需要验证功能表现")
                    auto_topic_review.run_cycle(self.state, gate, status)
                    self.assertEqual(review.call_count, 2)
                if accepted:
                    ledger = candidate_review.load_ledger(self.root / "data/b03-reviews/reviews.json")
                    _, related = auto_topic_review.ledger_context(ledger, [rows[-1] for rows in ledger.values()], None)
                    self.assertEqual(related[0]["claim"], response["claim"])
                    self.assertEqual(related[0]["publisher"], evidence.publisher)
                    self.assertEqual(related[0]["published_at"], self.source_time)

    def test_auto_review_uses_original_date_instead_of_reprint_date(self):
        source = {"article_hosts": ["rss.example.test"]}
        old = (self.now - timedelta(hours=26)).isoformat()
        reader = Mock()
        reader.read.side_effect = [
            (self.signal["canonical_url"], auto_topic_review.Page('<a href="https://issuer.example.test/posts/release">来源</a>')),
            ("https://issuer.example.test/posts/release", auto_topic_review.Page(
                f'<meta property="article:published_time" content="{old}"><title>Release</title>'
                '<p>This is the original issuer documentation for a feature open to all users. '
                'The announcement details how users can enable the feature and try it in a shared workspace.</p>'
            )),
        ]
        policy = {"primary_pages": {"issuer.example.test/posts/": "发布者"}, "discovery_sources": ["internal-rss"]}
        with self.assertRaises(auto_topic_review.WaitingForSource):
            auto_topic_review.first_party(reader, self.signal, source, policy, self.now)

    def test_trusted_media_report_can_enter_pool_without_issuer_page(self):
        config = self.root / "config"
        (config / "b04-auto-review.json").write_text(json.dumps({
            "project_id": selection.PROJECT, "primary_pages": {}, "discovery_sources": ["internal-rss"],
        }))
        (config / "b04-trusted-sources.json").write_text(json.dumps({
            "project_id": selection.PROJECT, "official": [], "media": ["internal-rss"], "founders": {},
        }))
        (config / "collector-sources.json").write_text(json.dumps({"sources": [{
            "source_id": "internal-rss", "name": "合成权威媒体", "enabled": True,
            "license_status": analyzer.LICENSE, "allowed_hosts": ["rss.example.test"],
            "intelligence": {"role": "media", "publisher_id": "test-media"},
        }]}))
        locator = "The project officially released the configurable review queue for all users today."
        body = locator + " The reporter interviewed the developer and tested the interface on a personal account."
        page = auto_topic_review.Page(f'<title>Reported release</title><p>{body}</p>')
        bundle = self.review_package()
        response = {key: bundle[key] for key in ("title", "audience", "business_question", "angle", "judgements", "checks")}
        response.update(scope=bundle["audience_scope"], claim="项目宣布开放可配置审查队列。", locator=locator,
                        major_launch_locator=locator, event_at=self.source_time, event_time_locator=locator)
        with patch.object(auto_topic_review.EvidenceReader, "read", return_value=(self.signal["canonical_url"], page)), \
                patch.object(auto_topic_review, "assess", return_value=response), \
                patch.object(auto_topic_review.EvidenceReader, "download", return_value=("", "单纯事实消息")), \
                patch.object(auto_topic_review, "editorial_command", side_effect=lambda _, *args: self.run_command(*args)):
            result = auto_topic_review.run_cycle(self.state, ProjectGate(self.root), self.root / "data/b04-auto-review.json")
        self.assertEqual(result["counts"], {"admitted": 1})
        ledger = candidate_review.load_ledger(self.root / "data/b03-reviews/reviews.json")
        record = next(iter(ledger.values()))[-1]
        self.assertTrue(record["evidence"][0]["claim"].startswith("据合成权威媒体报道"))
        self.assertNotIn("major_launch", record["angle"])

    def test_trusted_media_uses_its_own_report_when_issuer_link_is_available(self):
        config = self.root / "config"
        (config / "b04-auto-review.json").write_text(json.dumps({
            "project_id": selection.PROJECT, "primary_pages": {"issuer.example.test/posts/": "发布者"},
            "discovery_sources": ["internal-rss"],
        }))
        (config / "b04-trusted-sources.json").write_text(json.dumps({
            "project_id": selection.PROJECT, "official": [], "media": ["internal-rss"], "founders": {},
        }))
        (config / "collector-sources.json").write_text(json.dumps({"sources": [{
            "source_id": "internal-rss", "name": "合成权威媒体", "enabled": True,
            "license_status": analyzer.LICENSE, "allowed_hosts": ["rss.example.test"],
            "intelligence": {"role": "media", "publisher_id": "test-media"},
        }]}))
        issuer_url = "https://issuer.example.test/posts/release"
        locator = "The project officially released the configurable review queue for all users today."
        media = auto_topic_review.Page(
            f'<title>Report</title><a href="{issuer_url}">Original</a>'
            f'<p>{locator} The reporter interviewed the developer and tested the interface on a personal account.</p>'
        )
        bundle = self.review_package()
        response = {key: bundle[key] for key in ("title", "audience", "business_question", "angle", "judgements", "checks")}
        response.update(scope=bundle["audience_scope"], claim="项目开放可配置审查队列。", locator=locator,
                        event_at=self.source_time, event_time_locator=locator)
        with patch.object(auto_topic_review.EvidenceReader, "read",
                          return_value=(self.signal["canonical_url"], media)) as read, \
                patch.object(auto_topic_review, "first_party") as first_party, \
                patch.object(auto_topic_review, "assess", return_value=response), \
                patch.object(auto_topic_review.EvidenceReader, "download", return_value=("", "单纯事实消息")), \
                patch.object(auto_topic_review, "editorial_command", side_effect=lambda _, *args: self.run_command(*args)):
            result = auto_topic_review.run_cycle(self.state, ProjectGate(self.root), self.root / "data/b04-auto-review.json")
        self.assertEqual(result["counts"], {"admitted": 1})
        ledger = candidate_review.load_ledger(self.root / "data/b03-reviews/reviews.json")
        evidence = next(iter(ledger.values()))[-1]["evidence"][0]
        self.assertEqual(evidence["source_url"], self.signal["canonical_url"])
        self.assertEqual(evidence["source_published_at"], self.source_time)
        read.assert_called_once()
        first_party.assert_not_called()

    def test_trusted_media_checks_matched_official_source_before_media(self):
        candidate = {"title": self.signal["title"], "sources": [self.signal], "batch_id": "batch-1"}
        config = {"project_id": selection.PROJECT}
        registry = {"internal-rss": {"intelligence": {"role": "media"}}}
        policy = {"primary_pages": {}, "discovery_sources": []}
        matches = [("https://issuer.example.test/posts/release", self.now, 1)]
        with patch.object(candidate_review, "lookup", return_value=({}, [])), \
                patch.object(auto_topic_review, "first_party", side_effect=auto_topic_review.OriginalOutsideWindow(
                    "原始公告超期")) as first_party, \
                patch.object(auto_topic_review, "trusted_article") as media:
            with self.assertRaises(auto_topic_review.OriginalOutsideWindow):
                auto_topic_review.check_candidate(candidate, config, self.state, None, registry, policy,
                    Mock(), Mock(), {}, [], {"remaining": 1}, matches, {"internal-rss": "media"})
        self.assertEqual(first_party.call_args.args[-1], matches)
        media.assert_not_called()

    def test_export_control_legislation_requires_manual_review_before_model(self):
        candidate = {"title": "AI 加速卡供应更新", "sources": [
            dict(self.signal, title="A tougher AI export control bill advances")]}
        with patch.object(candidate_review, "lookup") as lookup:
            with self.assertRaisesRegex(auto_topic_review.Hold, "出口管制立法"):
                auto_topic_review.check_candidate(candidate, {}, self.state, None, {}, {}, Mock(), Mock(),
                                                 {}, [], {"remaining": 1}, [], {})
        lookup.assert_not_called()

    def test_github_release_commit_binds_published_feed_entry_to_readme_changes(self):
        sha = "a" * 40
        repo = "issuer/project"
        url = f"https://github.com/{repo}/commit/{sha}"
        signal = dict(self.signal, canonical_url=url, title="release: add New Model")
        source = {"url": f"https://github.com/{repo}/commits/main.atom", "platform_id": "github",
                  "intelligence": {"role": "primary"}, "allowed_hosts": ["github.com"]}
        policy = {"primary_pages": {f"github.com/{repo}/commit/": "发布者"}}
        line = ("Released New Model weights and the evaluation setup. The guide explains the checkpoint sources, "
                "the merging procedure and the baseline on which the published test results are based.")
        record = {"sha": sha, "html_url": url,
                  "commit": {"message": signal["title"], "committer": {"date": self.source_time}},
                  "files": [{"filename": "README.md", "patch": f"-Previous version\n+{line}"}]}
        reader = Mock()
        reader.github_commit.return_value = record
        evidence = auto_topic_review.first_party(reader, signal, source, policy, self.now)
        self.assertEqual(evidence.published, selection.timestamp(self.source_time))
        self.assertIn(line, evidence.material)
        self.assertNotIn("Previous version", evidence.material)
        record["sha"] = "b" * 40
        with self.assertRaises(auto_topic_review.WaitingForSource):
            auto_topic_review.first_party(reader, signal, source, policy, self.now)

    def test_github_documented_feature_uses_only_new_readme_text_as_evidence(self):
        sha = "a" * 40
        repo = "issuer/project"
        url = f"https://github.com/{repo}/commit/{sha}"
        signal = dict(self.signal, canonical_url=url, title="feat(model): add hybrid attention support")
        source = {"url": f"https://github.com/{repo}/commits/main.atom", "platform_id": "github",
                  "intelligence": {"role": "primary"}}
        policy = {"primary_pages": {f"github.com/{repo}/commit/": "发布者"}}
        line = ("Hybrid model presets now preserve the original attention type per layer while merging weights. "
                "The configuration requires checkpoints that share the same layer layout.")
        record = {"sha": sha, "html_url": url,
                  "commit": {"message": signal["title"], "committer": {"date": self.source_time}},
                  "files": [{"filename": "README.md", "patch": f" unchanged benchmark\n+{line}"},
                            {"filename": "merger/model.py", "additions": 8}]}
        reader = Mock()
        reader.github_commit.return_value = record
        evidence = auto_topic_review.first_party(reader, signal, source, policy, self.now)
        self.assertEqual(evidence.stage, "main_branch_update")
        self.assertEqual(evidence.published, selection.timestamp(self.source_time))
        self.assertEqual(evidence.material, line)

        record["files"][1]["filename"] = "tests/test_model.py"
        with self.assertRaisesRegex(auto_topic_review.WaitingForSource, "实现变更"):
            auto_topic_review.first_party(reader, signal, source, policy, self.now)

        reader.github_commit.reset_mock()
        with self.assertRaises(auto_topic_review.WaitingForSource):
            auto_topic_review.first_party(reader, dict(signal, title="Merge pull request #42"),
                                          source, policy, self.now)
        reader.github_commit.assert_not_called()

    def test_github_fix_requires_actual_code_diff_and_documented_technical_detail(self):
        sha, repo = "a" * 40, "issuer/project"
        url = f"https://github.com/{repo}/commit/{sha}"
        signal = dict(self.signal, canonical_url=url, title="fix(model): preserve attention layout")
        source = {"url": f"https://github.com/{repo}/commits/main.atom", "platform_id": "github",
                  "intelligence": {"role": "primary"}}
        policy = {"primary_pages": {f"github.com/{repo}/commit/": "发布者"}}
        line = ("Hybrid model presets preserve the original attention type per layer when merging weights. "
                "The configuration requires checkpoints that share the same layer layout.")
        patch_text = "-return default_layout\n+return layouts[layer_idx]"
        record = {"sha": sha, "html_url": url,
                  "commit": {"message": signal["title"], "committer": {"date": self.source_time}},
                  "files": [{"filename": "README.md", "patch": f"+{line}"},
                            {"filename": "merger/model.py", "additions": 1, "patch": patch_text}]}
        reader = Mock()
        reader.github_commit.return_value = record
        evidence = auto_topic_review.first_party(reader, signal, source, policy, self.now)
        self.assertEqual(evidence.stage, "main_branch_fix")
        self.assertIn(patch_text, evidence.material)
        self.assertIn(line, evidence.material)
        record["files"][1]["patch"] = None
        with self.assertRaisesRegex(auto_topic_review.WaitingForSource, "实现差异"):
            auto_topic_review.first_party(reader, signal, source, policy, self.now)
        record["files"][1]["filename"] = "tests/test_model.py"
        with self.assertRaisesRegex(auto_topic_review.WaitingForSource, "实现变更"):
            auto_topic_review.first_party(reader, signal, source, policy, self.now)

    def test_github_commit_reader_uses_the_configured_cli_endpoint(self):
        record = {"sha": "a" * 40, "files": []}
        with patch.object(auto_topic_review.subprocess, "run",
                          return_value=Mock(returncode=0, stdout=json.dumps(record).encode())) as run:
            self.assertEqual(auto_topic_review.EvidenceReader().github_commit("issuer/project", record["sha"]), record)
        self.assertEqual(run.call_args.args[0][1:4], ["api", "--hostname", "github.com"])
        self.assertEqual(run.call_args.args[0][-1], "repos/issuer/project/commits/" + record["sha"])
        self.assertNotIn('test("[.]', run.call_args.args[0][5])
        with patch.object(auto_topic_review.subprocess, "run",
                          return_value=Mock(returncode=0, stdout=json.dumps(record).encode())) as run:
            auto_topic_review.EvidenceReader().github_commit("issuer/project", record["sha"],
                                                           include_implementation=True)
        projection = run.call_args.args[0][5]
        self.assertIn("deletions", projection)
        self.assertIn('test("[.]', projection)
        self.assertIn("[:5200]", projection)

    def test_frontier_refresh_preserves_budget_when_coverage_is_sufficient(self):
        context = {"entity": "New Model", "anchor_url": "https://rss.example.test/release",
                   "anchor_at": self.source_time, "headline": "New Model", "basis": "发布依据"}
        angle = {"event_context": context, "angle_ref": "model", "news_value": {"tier": "frontier"},
                 "time_basis": self.source_time}
        with patch.object(selection, "read_snapshot", return_value=(
                {"angles": [angle], "attention": {"model": {"coverage": "sufficient"}}}, None)), \
                patch.object(auto_topic_review.subprocess, "run") as refresh:
            result = auto_topic_review.refresh_hotspot(self.root, self.now, {})
        self.assertEqual(result["status"], "no_event_needs_refresh")
        refresh.assert_not_called()

    def test_recent_media_reprint_requires_original_event_time(self):
        old = self.now - timedelta(hours=30)
        locator = f"The project was originally released at {old.isoformat()}."
        evidence = auto_topic_review.Evidence(self.signal["canonical_url"], "媒体", "报道",
                                              selection.timestamp(self.source_time), locator, "media")
        draft = {"lead_refs": [{"source_published_at": self.source_time}]}
        with self.assertRaisesRegex(auto_topic_review.Hold, "原始事件时间依据"):
            auto_topic_review.build_review(draft, {}, evidence, "", self.root, {}, self.now)
        response = {"event_at": old.isoformat(), "event_time_locator": locator}
        with self.assertRaisesRegex(auto_topic_review.Hold, "事件首发已超出"):
            auto_topic_review.build_review(draft, response, evidence, "", self.root, {}, self.now)

    def test_trusted_article_uses_original_article_date_and_stored_body(self):
        source = {"name": "媒体", "allowed_hosts": ["rss.example.test"]}
        reader = Mock()
        old = (self.now - timedelta(hours=26)).isoformat()
        body = "The reporter tested the configurable review queue. " * 4
        reader.read.return_value = (self.signal["canonical_url"], auto_topic_review.Page(
            f'<meta property="article:published_time" content="{old}"><title>Report</title><p>{body}</p>'))
        with self.assertRaises(auto_topic_review.WaitingForSource):
            auto_topic_review.trusted_article(reader, self.signal, source, "media", {}, self.now)
        db_path = self.root / "collector.db"
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute("CREATE TABLE raw_signals (id INTEGER, project_id TEXT, source_id TEXT, content_version INTEGER, content_hash TEXT, license_status TEXT, source_published_at TEXT, source_config_version INTEGER)")
            db.execute("CREATE TABLE raw_signal_versions (raw_signal_id INTEGER, content_version INTEGER, content_hash TEXT, canonical_url TEXT, body TEXT, title TEXT, summary TEXT, publisher TEXT)")
            db.execute("INSERT INTO raw_signals VALUES (?,?,?,?,?,?,?,?)", (50, selection.PROJECT, "internal-rss", 1, "hash", analyzer.LICENSE, self.source_time, 1))
            db.execute("INSERT INTO raw_signal_versions VALUES (?,?,?,?,?,?,?,?)", (50, 1, "hash", self.signal["canonical_url"], body, self.signal["title"], body, "媒体"))
        reader.reset_mock()
        evidence = auto_topic_review.trusted_article(reader, self.signal, source, "media", {"collector_db": str(db_path)}, self.now)
        self.assertEqual(evidence.material, body.strip())
        reader.read.assert_not_called()

    def test_infoq_uses_the_matching_article_epoch_over_rss_time(self):
        url = "https://www.infoq.cn/article/story123"
        published = self.now.replace(microsecond=0) - timedelta(hours=20)
        rss_time = (published + timedelta(hours=8)).isoformat()
        signal = {**self.signal, "canonical_url": url, "source_published_at": rss_time}
        source = {"name": "InfoQ 中文站", "allowed_hosts": ["www.infoq.cn"]}
        payload = [
            {"uuid": 1, "publish_time": 2}, "unrelated", int((published - timedelta(days=2)).timestamp() * 1000),
            {"uuid": 4, "publish_time": 5}, "story123", int(published.timestamp() * 1000),
        ]
        body = "The reporter tested the configurable review queue. " * 4
        html = f'<title>Report</title><p>{body}</p><script id="__NUXT_DATA__">{json.dumps(payload)}</script>'
        reader = Mock()
        reader.read.return_value = (url, auto_topic_review.Page(html, url=url))
        evidence = auto_topic_review.trusted_article(reader, signal, source, "media", {}, self.now)
        self.assertEqual(published, evidence.published)
        with self.assertRaises(auto_topic_review.WaitingForSource):
            auto_topic_review.trusted_article(reader, signal, source, "media", {}, self.now + timedelta(hours=5))

    def test_review_indexes_resolve_to_exact_source_evidence(self):
        date = selection.timestamp(self.source_time)
        original = "The issuer confirms Dogwood supports configurable review queues."
        evidence = auto_topic_review.Evidence(self.signal["canonical_url"], "发布方", "标题", date, original)
        payload = {"decision": "approve", "locator_id": 1,
                   "event_context": {"entity": "Dogwood", "entity_locator_id": 1},
                   "editorial_focus": {"track": "infrastructure", "subject": "Dogwood 审核队列",
                                       "increment": "新增可配置审核队列", "reader_value": "判断可配置的审核环节"},
                   "news_value": {"tier": "industry", "basis": "引入可配置的技术工作流"}}
        with patch.object(auto_topic_review, "now_utc", return_value=self.now), \
                patch.object(auto_topic_review.subprocess, "run",
                             return_value=Mock(returncode=0, stdout=json.dumps(payload))) as model:
            result = auto_topic_review.assess({"profile_patch": "{}", "role_file": str(self.root / "role.md")},
                                              {"title": "标题", "angle": "角度", "findings": []}, evidence, [])
        self.assertEqual(result["locator"], original)
        self.assertEqual(result["event_context"]["entity_locator"], original)
        prompt = model.call_args.kwargs["input"]
        self.assertIn("正文无需再次写出发布日期", prompt)
        self.assertIn("当前复核时间以程序提供的 review_at 为准", prompt)
        request = json.loads(prompt.rsplit("\n", 1)[1])
        self.assertEqual(request["review_at"], self.now.isoformat(timespec="seconds"))
        self.assertEqual(request["source"]["published_at"], date.isoformat())

    def test_application_case_needs_a_concrete_change_before_approval(self):
        focus = {"track": "application", "subject": "商品搜索", "reader_value": "了解某企业上线动态"}
        payload = {"decision": "approve", "editorial_focus": focus,
                   "news_value": {"tier": "industry", "basis": "企业宣布上线"}}
        evidence = auto_topic_review.Evidence(self.signal["canonical_url"], "发布方", "发布", self.now, "正文")
        with patch.object(auto_topic_review.subprocess, "run",
                          return_value=Mock(returncode=0, stdout=json.dumps(payload))):
            with self.assertRaisesRegex(auto_topic_review.ModelHold, "证据支持的增量"):
                auto_topic_review.assess({"profile_patch": "{}", "role_file": str(self.root / "role.md")},
                                         {"title": "标题", "angle": "角度", "findings": []}, evidence, [])

    def test_long_hold_reason_does_not_turn_into_retry(self):
        evidence = auto_topic_review.Evidence(self.signal["canonical_url"], "媒体", "报道", self.now, "正文", "media")
        candidate = {"title": "报道", "angle": "解读", "findings": []}
        reason = "仍需核验报道中的高风险事实。" * 30
        reply = Mock(returncode=0, stdout=json.dumps({"decision": "hold", "reason": reason}))
        with patch.object(auto_topic_review.subprocess, "run", return_value=reply):
            with self.assertRaises(auto_topic_review.Hold) as held:
                auto_topic_review.assess({"profile_patch": "patch", "role_file": str(self.path)}, candidate, evidence, [])
        self.assertEqual(str(held.exception), reason[:300])

    def test_exact_official_announcement_does_not_trust_similar_paths(self):
        pages = {"issuer.example.test/announcement": "发布者"}
        self.assertEqual(auto_topic_review.publisher_for("https://issuer.example.test/announcement", pages), "发布者")
        self.assertIsNone(auto_topic_review.publisher_for("https://issuer.example.test/announcement-copy", pages))
        self.assertIsNone(auto_topic_review.publisher_for("https://issuer.example.test/announcement/comments", pages))

    def test_official_index_recovers_media_lead_without_a_link(self):
        self.signal["title"] = "谷歌发布 Gemini Live Duplex 1，中文报道未链接原文"
        url = "https://issuer.example.test/posts/gemini-live-duplex-1/"
        official = Path(self.root / "collector.db")
        published = (self.now - timedelta(hours=2)).isoformat()
        policy = {"primary_pages": {"issuer.example.test/posts/": "发布者"}, "discovery_sources": []}
        registry = {"official": {"format": "official_news_index", "intelligence": {"role": "primary"},
                                 "allowed_hosts": ["issuer.example.test"]}}
        config = {"collector_db": str(official)}
        with closing(sqlite3.connect(official)) as db, db:
            db.execute("""CREATE TABLE raw_signals (id INTEGER PRIMARY KEY, project_id TEXT, license_status TEXT,
                source_id TEXT, canonical_url TEXT, title TEXT, source_published_at TEXT, first_discovered_at TEXT,
                content_version INTEGER)""")
            db.executemany("INSERT INTO raw_signals VALUES (?,?,?,?,?,?,?,?,?)", [
                (1, selection.PROJECT, analyzer.LICENSE, "official", url, "Meet Gemini Live Duplex 1",
                 published, self.source_time, 1),
                (2, selection.PROJECT, analyzer.LICENSE, "official", "https://unapproved.example.test/posts/dupe",
                 "Meet Gemini Live Duplex 1", published, self.source_time, 1),
                (3, selection.PROJECT, analyzer.LICENSE, "official", "https://issuer.example.test/posts/last-year",
                 "Meet Gemini Live Duplex 1", (self.now - timedelta(hours=25)).isoformat(), self.source_time, 1),
                (4, selection.PROJECT, analyzer.LICENSE, "official", "https://issuer.example.test/posts/other",
                 "Gemini Decision 2", published, self.source_time, 1),
            ])
        indexed = auto_topic_review.primary_index(config, registry, policy, self.now, None)
        matches = auto_topic_review.related_sources({"sources": [self.signal]}, indexed)
        self.assertEqual([item[0] for item in matches], [url])
        self.assertEqual(auto_topic_review.primary_index(config, registry, policy, self.now, self.now), [])
        reader = Mock()
        reader.read.return_value = (url, auto_topic_review.Page(
            "<title>Meet Gemini Live Duplex 1</title>"
            "<p>The publisher describes the new conversation feature and the options available to users "
            "who are evaluating whether to use it in their own recurring tasks and conversations.</p>"
        ))
        evidence = auto_topic_review.first_party(reader, self.signal, {}, policy, self.now, matches)
        reader.read.assert_called_once_with(url, ["issuer.example.test"])
        self.assertEqual(evidence.published.isoformat(), published)
        reader.read.return_value = ("https://issuer.example.test/posts/unrelated", reader.read.return_value[1])
        with self.assertRaises(auto_topic_review.WaitingForSource):
            auto_topic_review.first_party(reader, self.signal, {}, policy, self.now, matches)

    def test_new_official_evidence_wakes_a_waiting_candidate_on_the_next_cycle(self):
        config = self.root / "config"
        (config / "b04-auto-review.json").write_text(json.dumps({
            "project_id": selection.PROJECT, "primary_pages": {}, "discovery_sources": [],
        }))
        (config / "collector-sources.json").write_text(json.dumps({"sources": [{
            "source_id": "internal-rss", "enabled": True, "license_status": analyzer.LICENSE,
        }]}))
        gate = ProjectGate(self.root)
        status = self.root / "data" / "b04-auto-review.json"
        new_match = ("https://issuer.example.test/posts/release", self.now, 1)
        with patch.object(auto_topic_review, "related_sources", side_effect=[[], [], [new_match]]), \
                patch.object(auto_topic_review, "first_party", side_effect=auto_topic_review.WaitingForSource(
                    "原文待核验")) as find, \
                patch.object(auto_topic_review, "editorial_command", return_value={}):
            auto_topic_review.run_cycle(self.state, gate, status)
            auto_topic_review.run_cycle(self.state, gate, status)
            self.assertEqual(find.call_count, 1)
            auto_topic_review.run_cycle(self.state, gate, status)
            self.assertEqual(find.call_count, 2)
            self.assertEqual(find.call_args.args[-1], [new_match])
