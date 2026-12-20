import json
import tempfile
import threading
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path

from opsloop import Loop, LoopError
from opsloop.__main__ import Handler


def iso(days):
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat(timespec="seconds")


class LoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.loop = Loop(Path(self.tmp.name) / "loop.db")
        self.items = [{
            "platform": "xiaohongshu", "url": "https://example.org/source/1", "title": "备餐经验",
            "published_at": iso(-1), "tags": ["低成本备餐"], "audience": "上班族",
            "structure": "问题—步骤—总结", "metrics": {"views": 10000, "likes": 1000,
            "comments": 100, "saves": 100, "shares": 100}
        }]

    def tearDown(self):
        self.loop.close()
        self.tmp.cleanup()

    def test_closed_loop_idempotency_and_feedback(self):
        self.assertEqual(self.loop.ingest(self.items)["inserted"], 1)
        self.assertEqual(self.loop.ingest(self.items)["duplicates"], 1)
        first = self.loop.topics()[0]
        self.assertIn("source_id", first["evidence"][0])
        self.assertGreater(first["score"], 0)
        topic_id = self.loop.list("topics")[0]["id"]
        content = self.loop.produce(topic_id)
        self.assertEqual({c["platform"] for c in content}, {"wechat", "xiaohongshu", "douyin", "channels"})
        self.assertEqual({c["generation_mode"] for c in content}, {"template"})
        self.assertTrue(all(Path(c["media"]["cover_svg"]).is_file() for c in content))
        self.assertTrue(all(not c["media"]["video_rendered"] for c in content))
        with self.assertRaises(LoopError):
            self.loop.schedule(content[0]["id"], iso(1))
        self.loop.approve(content[0]["id"])
        scheduled_at = iso(1)
        scheduled = self.loop.schedule(content[0]["id"], scheduled_at)
        self.assertTrue(scheduled["created"])
        self.assertFalse(self.loop.schedule(content[0]["id"], scheduled_at)["created"])
        self.assertEqual(self.loop.dispatch(), [])
        self.assertEqual(self.loop.dispatch(iso(2))[0]["status"], "simulated")
        self.assertEqual(self.loop.dispatch(iso(2)), [])
        with self.assertRaises(LoopError):
            self.loop.metrics(scheduled["job_id"], {"observed_at": iso(3), "source": "export"})
        self.loop.confirm(scheduled["job_id"], "https://example.org/post/1", "post-1")
        snapshot = {"observed_at": iso(3), "source": "authorized_export", "views": 1000,
                    "likes": 200, "comments": 50, "shares": 50, "saves": 50,
                    "clicks": 100, "conversions": 20}
        self.assertTrue(self.loop.metrics(scheduled["job_id"], snapshot)["inserted"])
        self.assertFalse(self.loop.metrics(scheduled["job_id"], snapshot)["inserted"])
        self.assertEqual(self.loop.snapshots(scheduled["job_id"])[0]["metrics"]["conversions"], 20)
        review = self.loop.review(scheduled["job_id"])
        self.assertGreater(review["score"], 50)
        self.assertEqual(review["features"]["structure"], "步骤清单")
        self.assertTrue(review["features"]["structure_basis"]["source_structures"])
        self.assertEqual(len(self.loop.list("feedback")), 1)
        self.loop.review(scheduled["job_id"])
        self.assertEqual(self.loop.list("feedback")[0]["sample_count"], 1)
        updated = self.loop.topics()[0]
        self.assertGreater(updated["score"], first["score"])
        self.assertEqual(updated["breakdown"]["feedback_samples"], 1)
        self.assertEqual([e["state"] for e in self.loop.events(scheduled["job_id"])],
                         ["scheduled", "simulated", "published"])

    def test_expression_adapts_to_information_type_and_platform(self):
        sources = [
            {"platform": "wechat", "url": "https://example.org/announcement",
             "title": "工具开放批量字段提取", "published_at": iso(-1), "tags": ["产品公告"],
             "audience": "运营负责人", "structure": "公告/事实说明", "text": "只公布开放范围和使用限制",
             "metrics": {"views": 1000, "likes": 30, "comments": 5, "shares": 5, "saves": 10}},
            {"platform": "xiaohongshu", "url": "https://example.org/steps",
             "title": "餐饮门店每日对账步骤", "published_at": iso(-1), "tags": ["门店对账"],
             "audience": "店长", "structure": "清单/步骤型", "text": "按顺序核对账目并标注条件",
             "metrics": {"views": 1200, "likes": 40, "comments": 8, "shares": 6, "saves": 12}},
            {"platform": "douyin", "url": "https://example.org/compare",
             "title": "两类协作工具的区别与取舍", "published_at": iso(-1), "tags": ["协作工具对比"],
             "audience": "采购负责人", "structure": "对比型", "text": "按同一口径比较差异和选择条件",
             "metrics": {"views": 1500, "likes": 50, "comments": 9, "shares": 7, "saves": 14}},
        ]
        self.loop.ingest(sources)
        self.loop.topics()
        topic_ids = {row["keyword"]: row["id"] for row in self.loop.list("topics")}
        plans = {}
        first_lines = {}
        platform_bodies = {keyword: set() for keyword in topic_ids}
        for keyword, topic_id in topic_ids.items():
            content = self.loop.produce(topic_id)
            plans[keyword] = {item["platform"]: item["media"]["expression_plan"] for item in content}
            first_lines[keyword] = {item["platform"]: item["body"].splitlines()[0] for item in content}
            for item in content:
                self.assertNotIn("？", item["body"])
                self.assertNotIn("?", item["body"])
                platform_bodies[keyword].add(item["body"])
        self.assertEqual(plans["产品公告"]["wechat"]["type"], "announcement")
        self.assertEqual(plans["门店对账"]["wechat"]["type"], "procedure")
        self.assertEqual(plans["协作工具对比"]["wechat"]["type"], "comparison")
        self.assertEqual(len({plans[keyword]["wechat"]["label"] for keyword in topic_ids}), 3)
        self.assertEqual(len({first_lines[keyword]["wechat"] for keyword in topic_ids}), 3)
        for keyword in topic_ids:
            self.assertEqual(len(platform_bodies[keyword]), 4)

    def test_auto_analysis_metadata_provenance(self):
        source = dict(self.items[0])
        source.pop("tags")
        source.pop("audience")
        source.pop("structure")
        source["title"] = "上班族备餐步骤 #低成本备餐"
        self.loop.ingest([source])
        entry = self.loop.list("sources")[0]
        self.assertEqual(entry["tags"], ["低成本备餐"])
        self.assertEqual(entry["audience"], "上班族")
        self.assertEqual(entry["structure"], "清单/步骤型")
        self.assertEqual(entry["analysis_method"], "heuristic_low_confidence")
        self.assertEqual(self.loop.topics()[0]["evidence"][0]["analysis_method"], "heuristic_low_confidence")

    def test_http_api(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.db = str(self.loop.db)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:%d" % server.server_port
        try:
            req = urllib.request.Request(base + "/ingest", data=json.dumps({"items": self.items}).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req) as response:
                self.assertEqual(json.load(response)["inserted"], 1)
            req = urllib.request.Request(base + "/topics", data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req) as response:
                self.assertEqual(len(json.load(response)), 1)
            with urllib.request.urlopen(base + "/topics") as response:
                self.assertEqual(json.load(response)[0]["keyword"], "低成本备餐")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_guardrails(self):
        bad = dict(self.items[0], published_at="2026-01-01", url="javascript:alert(1)")
        with self.assertRaises(LoopError):
            self.loop.ingest([bad])
        with self.assertRaises(LoopError):
            self.loop.ingest([dict(self.items[0], metrics={"views": -1})])
        self.assertEqual(self.loop.list("sources"), [])
        self.loop.ingest(self.items)
        self.loop.topics()
        content = self.loop.produce(1)[0]
        with self.assertRaises(LoopError):
            self.loop.produce(1)
        self.loop.approve(content["id"])
        with self.assertRaises(LoopError):
            self.loop.schedule(content["id"], iso(-1))
        job = self.loop.schedule(content["id"], iso(1))
        self.loop.dispatch(iso(2), mode="manual")
        self.assertEqual(self.loop.list("jobs")[0]["status"], "awaiting_connector")
        self.loop.confirm(job["job_id"], "https://example.org/real", "real-1")
        with self.assertRaises(LoopError):
            self.loop.metrics(job["job_id"], {"observed_at": iso(-1), "source": "export"})
        self.loop.metrics(job["job_id"], {"observed_at": iso(2), "source": "export", "views": 20})
        self.assertTrue(self.loop.review(job["job_id"])["features"]["sample_warning"])
        self.assertEqual(self.loop.list("feedback"), [])


if __name__ == "__main__":
    unittest.main()
