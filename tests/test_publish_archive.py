import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import sys
from unittest.mock import patch

from opsloop import publish_archive
from opsloop.project_control import ProjectGate


MINIMAL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg==")


class PublishArchiveTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.inbox = self.root / publish_archive.RECEIPTS
        self.inbox.mkdir(parents=True)

    def delivery(self, label, media="image_note", *, flow="FLOW-20261216-01"):
        folder = self.root / "交付" / label
        folder.mkdir(parents=True)
        variant = {"project_id": publish_archive.PROJECT, "title": "同名作品", "format": media}
        if media == "video":
            assets = {"成片.mp4": b"fixture video", "字幕.srt": b"fixture subtitles"}
            variant["video_file"] = "成片.mp4"
        else:
            assets = {"正文.md": b"fixture note", "封面.png": MINIMAL_PNG}
            variant.update(note_file="正文.md", card_order=["封面.png"])
        for name, content in assets.items():
            (folder / name).write_bytes(content)
        manifest = folder / "成品清单.json"
        manifest.write_text(json.dumps({
            "content_variant": variant,
            "candidate_result": {"project_id": publish_archive.PROJECT, "mode": "internal",
                                 "production_status": "local_files_created", "delivery_status": "not_submitted"},
            "package_manifest": {
                "internal_only": True,
                "inputs": {"flow_ref": flow, "work_ref": f"#{label}"},
                "files": [{"path": name, "bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}
                          for name, content in assets.items()],
            },
        }), encoding="utf-8")
        return manifest

    def receipt(self, manifest, **overrides):
        path = self.inbox / (manifest.parent.name + ".json")
        receipt = dict(
            schema_version="1.0", environment="production", project_id=publish_archive.PROJECT,
            publication_status="VERIFIED_PUBLIC", platform="fixture", account_id="test-account",
            publish_job_id="job-test", platform_content_id="video-test", content_ref="content-test@1",
            receipt_ref="receipt-test@1", public_evidence_ref="evidence-test@1",
            verified_at="2026-12-16T11:00:00+08:00", published_at=None,
            package_manifest=manifest.relative_to(self.root).as_posix(),
            package_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
        )
        path.write_text(json.dumps({**receipt, **overrides}), encoding="utf-8")
        return path

    def test_graphic_and_video_archive_exact_packages_idempotently(self):
        first = self.delivery("图文")
        modified = self.delivery("同名返工版")
        video = self.delivery("视频", "video")
        receipt = self.receipt(first)
        result = publish_archive.archive_receipt(self.root, receipt)
        self.assertEqual("archived", result["status"])
        self.assertEqual("already_archived", publish_archive.archive_receipt(self.root, receipt)["status"])
        publish_archive.archive_receipt(self.root, self.receipt(video))
        entries = publish_archive.archive_entries(self.root)
        self.assertEqual(len(entries), 2)
        self.assertEqual({row[1]["format"] for row in entries}, {"image_note", "video"})
        self.assertTrue(all(row[0]["receipt"]["published_at"] is None for row in entries))
        self.assertNotIn(modified.relative_to(self.root).as_posix(), {row[0]["packageManifest"] for row in entries})
        for entry, _, files in entries:
            archived = self.root / publish_archive.ARCHIVE / entry["id"] / "成品"
            original = (self.root / entry["packageManifest"]).parent
            for name in files:
                self.assertEqual((archived / name).read_bytes(), (original / name).read_bytes())

    def test_unverified_simulated_wrong_project_and_bad_hash_keep_preview_eligible(self):
        manifest = self.delivery("待验证")
        for override in ({"publication_status": "IN_REVIEW"}, {"environment": "test"},
                         {"project_id": "other-project"}, {"package_sha256": "1" * 64}):
            with self.assertRaises(ValueError):
                publish_archive.archive_receipt(self.root, self.receipt(manifest, **override))
        receipt = self.receipt(manifest)
        (manifest.parent / "正文.md").write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            publish_archive.archive_receipt(self.root, receipt)
        self.assertEqual([], publish_archive.archive_entries(self.root))
        self.assertTrue(manifest.is_file())

    def test_paused_project_preserves_inputs_and_resumes_same_receipt(self):
        manifest = self.delivery("暂停")
        receipt = self.receipt(manifest)
        gate = ProjectGate(self.root)
        gate.save("paused")
        with self.assertRaisesRegex(ValueError, "暂停"):
            publish_archive.archive_receipt(self.root, receipt)
        self.assertEqual([], publish_archive.archive_entries(self.root))
        gate.save("running")
        self.assertEqual("archived", publish_archive.archive_receipt(self.root, receipt)["status"])

    def test_cited_source_correction_creates_one_persistent_task(self):
        from datetime import datetime
        import sqlite3
        from opsloop import publication_corrections

        url = "https://example.test/report"
        manifest = self.delivery("更正关联样例")
        data = json.loads(manifest.read_text())
        data["citation_map"] = {"note": [{"source_url": url}]}
        manifest.write_text(json.dumps(data))
        publish_archive.archive_receipt(self.root, self.receipt(
            manifest, platform="xiaohongshu", public_url="https://example.test/posted"))
        source_db = self.root / "collection.sqlite"
        with sqlite3.connect(source_db) as db:
            db.executescript("""CREATE TABLE raw_signals (id, project_id, canonical_url);
              CREATE TABLE raw_signal_versions (id, raw_signal_id, content_version, canonical_url,
                                               title, summary, body, observed_at);""")
            db.execute("INSERT INTO raw_signals VALUES (1, ?, ?)", (publish_archive.PROJECT, url))
            db.execute("INSERT INTO raw_signal_versions VALUES (1, 1, 1, ?, '原文', '', '', ?)",
                       (url, "2026-12-16T02:00:00+00:00"))
            db.execute("INSERT INTO raw_signal_versions VALUES (2, 1, 2, ?, '原文', '', ?, ?)",
                       (url, "更正：前一版把测试写成了正式发布。", "2026-12-16T03:15:00+00:00"))
        now = datetime.fromisoformat("2026-12-16T03:20:00+00:00")
        [record] = publication_corrections.scan(self.root, source_db, [self.root], now)
        self.assertEqual(record["job"], "job-test")
        self.assertEqual(record["source_url"], url)
        self.assertEqual(publication_corrections.scan(self.root, source_db, [self.root], now), [record])
        publication_corrections.resolve(self.root, record["id"], "corrected", "https://example.test/correction")
        self.assertEqual(publication_corrections.scan(self.root, source_db, [self.root], now), [])

    def test_dashboard_filters_only_the_archived_graphic_and_video_versions(self):
        import runpy
        dashboard = Path(__file__).resolve().parents[1] / "实时总看板"
        sys.path.insert(0, str(dashboard))
        try:
            module = runpy.run_path(str(dashboard / "server.py"))
        finally:
            sys.path.remove(str(dashboard))
        bindings = module["read_harness"].__globals__
        flow = "FLOW-20261216-01"
        other_flow = "FLOW-20261216-02"
        packages = [self.delivery("W1"), self.delivery("W2", flow=other_flow),
                    self.delivery("W3", "video")]
        rows = [{
            "title": f"[{package_flow} 图文或视频]", "work_ref": package.parent.name,
            "status": "done", "work_status": "done", "delivery_status": "delivered",
            "delivered_at": 1, "created_at": 1,
            "result_summary": "图文回执 " + json.dumps({"manifest": str(package)}),
        } for package, package_flow in zip(packages, (flow, other_flow, flow))]
        matches = {name: (name, name, 0) for name in ("article", "video", "control", "quality", "publish")}
        class EmptyDB:
            def execute(self, *args):
                return self

            def fetchall(self):
                return []

        def read(archived, approved=(flow, other_flow), *, topic_states=None, quality=(),
                 now=datetime.fromtimestamp(1, timezone.utc)):
            topics = ({key: "active" for key in approved} if topic_states is None else topic_states)
            with patch.dict(bindings, {
                "project_bots": lambda *args: matches, "harness_host_online": lambda *args: True,
                "database": lambda *args: nullcontext(EmptyDB()), "flow_receipts": lambda *args: {},
                "graphic_works": lambda *args, role="article": rows[:2] if role == "article" else rows[2:],
                "preview_topic_states": lambda *args: topics if topics is not False else None,
            }), patch.object(bindings["quality_receipt"], "receipts", return_value=list(quality)):
                return module["read_harness"](self.root, self.root, now, archived)["stages"]

        initial = read(set())
        self.assertEqual(["#W1", "#W2"], [row["work"] for row in initial["article"]["graphicPreviews"]])
        self.assertEqual(["#W3"], [row["work"] for row in initial["video"]["videoPreviews"]])
        inactive = read(set(), approved=())
        self.assertEqual(["#W1", "#W2"], [row["work"] for row in inactive["article"]["graphicPreviews"]])
        self.assertTrue(all(row["topicCurrent"] is False for row in inactive["article"]["graphicPreviews"]))
        self.assertTrue(all(row["topicCurrent"] is False for row in inactive["video"]["videoPreviews"]))
        self.assertTrue(all(row["topicStatus"] == "已退出题池" for row in inactive["article"]["graphicPreviews"]))
        self.assertTrue(all(row["qualityStatus"] == "待送检" for row in initial["article"]["graphicPreviews"]))
        quality = [{"flow": flow, "sourceWork": "W1", "work": "W4", "at": 500,
                    "code": "QUALITY_CLEAR", "label": "内部质检通过", "structured": True,
                    "packageIdentity": initial["article"]["graphicPreviews"][0]["identity"]}]
        source_end = datetime.fromtimestamp(1, timezone.utc) + timedelta(hours=20)
        with patch.object(bindings["content_expiry"], "flow_deadlines", return_value={flow: source_end}):
            backed = read(set(), topic_states={flow: "backup", other_flow: "backup"}, quality=quality)
        first, second = backed["article"]["graphicPreviews"]
        self.assertEqual("已转备选", first["topicStatus"])
        self.assertEqual("质检通过", first["qualityStatus"])
        self.assertTrue(first["qualityPassed"])
        self.assertEqual(source_end.isoformat(), first["expiresAt"])
        self.assertEqual("待送检", second["qualityStatus"])
        self.assertEqual("已交付成品 2 份 · 质检通过 1 · 待送检 1 · 已转备选 2", backed["article"]["business"])
        self.assertEqual("#W1", backed["article"]["graphicReceipt"]["work"])
        self.assertEqual("已转备选", backed["video"]["videoPreviews"][0]["topicStatus"])
        unknown = read(set(), topic_states=False)
        self.assertTrue(all(row["topicStatus"] == "选题状态待核实" for row in unknown["article"]["graphicPreviews"]))
        expired = read(set(), now=datetime.fromtimestamp(.001, timezone.utc) + timedelta(hours=36, seconds=1))
        self.assertEqual([], expired["article"]["graphicPreviews"])
        self.assertEqual([], expired["video"]["videoPreviews"])
        with patch.object(bindings["content_expiry"], "flow_deadlines",
                          return_value=dict.fromkeys((flow, other_flow), datetime.fromtimestamp(0, timezone.utc))):
            expired_source = read(set())
        self.assertEqual([], expired_source["article"]["graphicPreviews"])
        self.assertEqual([], expired_source["video"]["videoPreviews"])
        self.assertTrue(module["graphic_available"](rows[0], self.root))
        rule_file = self.root / bindings["graphic_handoff"].RETIREMENTS
        rule_file.parent.mkdir(exist_ok=True)
        rule_file.write_text(json.dumps({"discarded_works": ["W1"]}), encoding="utf-8")
        self.assertFalse(module["graphic_available"](rows[0], self.root))
        self.assertEqual(["#W2"], [row["work"] for row in read(set(), approved=())["article"]["graphicPreviews"]])
        rule_file.unlink()
        for manifest in (packages[0], packages[2]):
            publish_archive.archive_receipt(self.root, self.receipt(manifest))
        archives = publish_archive.archive_entries(self.root)
        remaining = read({entry["id"] for entry, _, _ in archives})
        self.assertEqual(["#W2"], [row["work"] for row in remaining["article"]["graphicPreviews"]])
        self.assertEqual([], remaining["video"]["videoPreviews"])
        self.assertEqual({"image_note", "video"},
                         {row["format"] for row in module["published_archive_rows"](archives)})


if __name__ == "__main__":
    unittest.main()
