from contextlib import closing
import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from opsloop.collector import CollectionError, Collector, parse_snapshot, validate_source
from opsloop.scheduler import Scheduler, stamp


class BrowserArticleTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads((Path(__file__).resolve().parents[1] /
                                  "harness-config/runtime-configs/collector-sources.json").read_text())
        self.config.pop("ai_watch", None)
        self.source = copy.deepcopy(self.config["sources"][0])
        self.source.update(platform_id="zhihu", format="browser_article", capture_body=True,
                           url="https://zhuanlan.zhihu.com/p/123456",
                           allowed_hosts=["zhuanlan.zhihu.com"], article_hosts=["zhuanlan.zhihu.com"],
                           request_scope="ego-browser-public-collector", poll_enabled=False,
                           max_requests_per_day=4)
        self.item = {"url": self.source["url"], "title": "公开文章", "source": "公开作者",
                     "summary": "", "body": "可见的原文段落", "published_at": None, "published_date": None}

    def payload(self, item=None, source=None):
        source = source or self.source
        return json.dumps({"schema_version": 1, "page_url": source["url"],
                           "platform_id": source["platform_id"], "items": [item or self.item]}).encode()

    def test_all_verified_platform_article_routes_preserve_missing_fields(self):
        routes = {
            "wechat-channels": "https://weixin.qq.com/sph/PublicExample123",
            "zhihu": "https://zhuanlan.zhihu.com/p/123456",
            "wechat-official": "https://mp.weixin.qq.com/s/PublicExample123",
            "linkedin": "https://www.linkedin.com/pulse/public-article-example",
            "weibo": "https://weibo.com/1699432410/5348896914017236",
            "x": "https://x.com/OpenBMB/status/2008916790399701335",
        }
        for platform, url in routes.items():
            with self.subTest(platform=platform):
                host = url.split("/")[2]
                source = dict(self.source, platform_id=platform, url=url,
                              allowed_hosts=([host, "channels.weixin.qq.com"] if platform == "wechat-channels" else [host]),
                              article_hosts=[host])
                validate_source(source, True)
                entry = parse_snapshot(self.payload(dict(self.item, url=url), source), source)[0]
                self.assertEqual(entry["body"], self.item["body"])
                self.assertEqual(entry["canonical_url"], url)
                self.assertIsNone(entry["source_published_at"])
                self.assertEqual(entry["evidence_url"], url)

    def test_channels_caption_stays_summary_and_does_not_become_video_body(self):
        source = dict(self.source, platform_id="wechat-channels", url="https://weixin.qq.com/sph/PublicExample123",
                      allowed_hosts=["weixin.qq.com", "channels.weixin.qq.com"], article_hosts=["weixin.qq.com"])
        item = dict(self.item, url=source["url"], body="", summary="作者公开视频说明", published_date="2026-11-10")
        validate_source(source, True)
        entry = parse_snapshot(self.payload(item, source), source)[0]
        self.assertIsNone(entry["body"])
        self.assertEqual(entry["summary"], item["summary"])
        self.assertEqual(entry["published_date"], "2026-11-10")

    def test_invalid_article_identity_dates_and_lengths_fail_closed(self):
        for changes in ({"url": "https://example.com/foreign"}, {"body": ""}, {"source": ""},
                        {"published_at": "2026-12-09T12:00:00"}, {"published_at": "2026-02-30T00:00:00Z"},
                        {"published_date": "2026-02-30"}, {"body": "x" * 100001}):
            with self.subTest(changes=list(changes)), self.assertRaises(CollectionError):
                parse_snapshot(self.payload(dict(self.item, **changes)), self.source)
        for changes in ({"url": "https://zhuanlan.zhihu.com/p/123?token=secret"},
                        {"capture_body": False}, {"credential": {"type": "bearer", "file": "key"}},
                        {"platform_id": "unsupported"}):
            with self.subTest(changes=changes), self.assertRaises(CollectionError):
                validate_source(dict(self.source, **changes), True)

    def test_manual_article_reads_deduplicate_and_keep_updates_across_restarts(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "sources.json"
            database = Path(directory) / "collector.db"
            self.config["sources"] = [self.source]
            self.config["scheduler"].pop("coverage_trial", None)
            self.config["platform_scope"] = [{"platform_id": "zhihu", "name": "知乎"}]
            config_path.write_text(json.dumps(self.config))
            self.item["published_at"] = "2026-10-01T12:30:00+08:00"
            clock = datetime(2026, 12, 10, tzinfo=timezone.utc)
            with patch("opsloop.collector.utc_now", return_value=stamp(clock)), \
                    patch("opsloop.browser_headlines.read_article", return_value=(self.payload(), None, None)) as reader:
                with closing(Collector(config_path, database)) as collector:
                    scheduler = Scheduler(collector)
                    self.assertEqual(scheduler.tick()["results"], [])
                    scheduler.enqueue(self.source["source_id"], "manual", "first")
                    self.assertEqual(scheduler.tick()["results"][0]["inserted"], 1)
                    record = collector.news()["items"][0]
                    self.assertEqual(record["body_status"], "body_available")
                    self.assertEqual(record["published_at"], "2026-10-01T04:30:00+00:00")
                    self.assertEqual(scheduler.db.execute("SELECT COUNT(*) FROM dispatch_gaps").fetchone()[0], 0)
                    self.assertIsNone(scheduler.db.execute("SELECT coverage_end FROM dispatch_state").fetchone()[0])
                    self.assertEqual(scheduler.status()["source_catalog"][0]["request_unit"], "page_navigation")
                    self.assertEqual(scheduler.status()["platform_scope"][0]["state"], "verified")
                clock = clock.replace(hour=1)
                with patch("opsloop.collector.utc_now", return_value=stamp(clock)), closing(Collector(config_path, database)) as collector:
                    scheduler = Scheduler(collector)
                    scheduler.enqueue(self.source["source_id"], "recovery", "second")
                    self.assertEqual(scheduler.tick()["results"][0]["duplicates"], 1)
                    reader.return_value = (self.payload(dict(self.item, body="作者更新的可见正文")), None, None)
                    clock = clock.replace(hour=2)
                    with patch("opsloop.collector.utc_now", return_value=stamp(clock)):
                        scheduler.enqueue(self.source["source_id"], "recovery", "third")
                        self.assertEqual(scheduler.tick()["results"][0]["updated"], 1)
                    updated = collector.news()["items"][0]
                    self.assertEqual(updated["id"], record["id"])
                    self.assertEqual(updated["content_version"], 2)
