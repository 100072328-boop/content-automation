import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from opsloop import wechat_weekly as weekly, wechat_mass_api
from opsloop.project_control import ProjectGate


class WeeklyTests(unittest.TestCase):
    def setUp(self):
        self.config = weekly.read(weekly.ROOT / weekly.CONFIG)

    def test_natural_week_and_schedule(self):
        now = datetime(2026, 12, 21, 1, tzinfo=timezone.utc)
        period = weekly.schedule(now, self.config)
        self.assertEqual(period["week_start"], "2026-12-14T00:00:00+08:00")
        self.assertEqual(period["week_end"], "2026-12-21T00:00:00+08:00")
        self.assertEqual(period["scheduled_at"], "2026-12-21T18:00:00+08:00")
        self.assertEqual(period["deadline"], "2026-12-22T18:00:00+08:00")
        self.assertEqual(weekly.schedule(now, self.config, preview=True)["week_start"], "2026-12-21T00:00:00+08:00")

    def test_weekly_historical_evidence_survives_realtime_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "data/b03-reviews"
            captures = ledger / "evidence"
            captures.mkdir(parents=True)
            raw = b"fixture evidence"
            checksum = weekly.sha256(raw).hexdigest()
            (captures / checksum).write_bytes(raw)
            start = datetime(2026, 12, 13, 16, tzinfo=timezone.utc)
            end = datetime(2026, 12, 20, 16, tzinfo=timezone.utc)
            cutoff = datetime(2026, 12, 21, 1, tzinfo=timezone.utc)
            published = "2026-12-15T01:00:00+00:00"
            evidence = {"claim_ref": "fixture@1", "status": "verified", "use_scope": "external_reference_allowed",
                        "rights_scope": "fact_paraphrase", "source_sha256": checksum, "rights_sha256": checksum,
                        "source_published_at": published}
            ref = {"id": 1, "version": 1, "content_hash": "fixture", "source_config_version": "v1",
                   "license_status": "metadata", "source_id": "fixture"}
            angle = {"project_id": weekly.PROJECT, "time_basis": published,
                     "publication_precheck": {"status": weekly.publication.PASSED,
                                              "rules_version": weekly.publication.POLICY_VERSION},
                     "audience_scope": {"status": "cross_region", "basis": "经合成验证跨地区适用"},
                     "formats": ["article"], "required_claim_refs": ["fixture@1"]}
            record = {"status": "approved", "submission_digest": "fixture", "angle": angle, "evidence": [evidence],
                      "inputs": [ref], "reviewed_at": published}
            weekly.write_json(ledger / "reviews.json", {"fixture": [record]})
            with sqlite3.connect(root / "data/collector.db") as db:
                db.execute("CREATE TABLE raw_signals (id INTEGER, project_id TEXT, content_version INTEGER, "
                           "content_hash TEXT, source_config_version TEXT, license_status TEXT, source_id TEXT)")
                db.execute("INSERT INTO raw_signals VALUES(?,?,?,?,?,?,?)",
                           (1, weekly.PROJECT, 1, "fixture", "v1", "metadata", "fixture"))
            records, excluded = weekly.eligible_records(root, start, end, cutoff, None)
            self.assertEqual(len(records), 1)
            self.assertEqual(excluded, {})
            records, excluded = weekly.eligible_records(root, start, end, cutoff, end)
            self.assertEqual(records, [])
            self.assertEqual(excluded, {"PRE_RESET": 1})
            (captures / checksum).write_bytes(b"corrupted")
            records, excluded = weekly.eligible_records(root, start, end, cutoff, None)
            self.assertEqual(records, [])
            self.assertEqual(excluded, {"EVIDENCE_OR_RIGHTS": 1})

    def test_unverified_account_never_submits(self):
        self.assertIn("待实际核验", weekly.account_blocker(self.config))
        self.assertFalse(wechat_mass_api.configured_account(self.config))

    def test_body_count_excludes_headings(self):
        self.assertEqual(weekly.body_count([{"heading":"背景", "text":"甲 乙。\n丙"}]), 4)

    def test_frozen_assets_detect_changed_file(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            article = folder / "article-01-v1"
            article.mkdir()
            body = article / "正文.html"
            body.write_text("原文")
            manifest = {"path": article.name, "quality": {"pass": True},
                        "files": {body.name: weekly.sha256(body.read_bytes()).hexdigest()}}
            self.assertTrue(weekly.verify_manifest(folder, manifest))
            body.write_text("篡改")
            self.assertFalse(weekly.verify_manifest(folder, manifest))


class FakeApi:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def thumb(self, file):
        self.calls.append(("thumb", file.name))
        return f"thumb-{len(self.calls)}"

    def news(self, articles):
        self.calls.append(("news", [item["title"] for item in articles]))
        return "batch-1"

    def send(self, media_id, client_id):
        self.calls.append(("send", media_id))
        if self.fail:
            raise RuntimeError("connection lost")
        return {"msg_id": "123", "msg_data_id": "456"}

    def status(self, msg_id):
        return {"msg_status": "SEND_SUCCESS"}

    def article_totals(self, day):
        return [{"msgid": "456_1", "title": "头条"}, {"msgid": "456_2", "title": "次条"}]


class MassSendTests(unittest.TestCase):
    def test_same_issue_never_sends_twice_and_results_match(self):
        self.exercise(False)

    def test_unknown_never_retries(self):
        self.exercise(True)

    def exercise(self, fail):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            manifests = []
            for index, title in enumerate(("头条", "次条"), 1):
                name = f"article-{index:02d}-v1"
                base = folder / name
                base.mkdir()
                (base / "封面.png").write_bytes(b"fixture")
                (base / "正文.html").write_text("正文")
                manifests.append({"path": name, "article": {"title": title, "summary": "摘要"}})
            issue = {"issue_id": "fixture", "articles": manifests}
            state = {"reset": None, "package_hash": "fixture"}
            account = {"account_id": "fixture", "author": "fixture"}
            api = FakeApi(fail)
            gate = ProjectGate(folder)
            result = wechat_mass_api.submit(folder, state, issue, api, account, gate)
            self.assertEqual(result["status"], "UNKNOWN" if fail else "ACCEPTED")
            wechat_mass_api.submit(folder, state, issue, api, account, gate)
            self.assertEqual(sum(item[0] == "send" for item in api.calls), 1)
            self.assertEqual(api.calls[2], ("news", ["头条", "次条"]))
            receipt = wechat_mass_api.reconcile(folder, issue, api)
            self.assertEqual(receipt["status"], "UNKNOWN" if fail else "VERIFIED_PUSH")
            if not fail:
                self.assertEqual([row["title"] for row in receipt["articles"]], ["头条", "次条"])


if __name__ == "__main__":
    unittest.main()
