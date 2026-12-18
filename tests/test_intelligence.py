import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from opsloop.collector import Collector
from opsloop.intelligence import brief, discovered_watches, event, is_ai, request_refresh, resolve_watch


class IntelligenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.now = datetime(2026, 12, 15, 5, tzinfo=timezone.utc)
        self.sources = {
            key: {
                "source_id": key, "name": key, "url": "https://example.org/feed",
                "enabled": True, "allowed_hosts": ["example.org"], "access_basis": "public metadata",
                "license_status": "internal_only", "config_version": "v1",
                "intelligence": {"publisher_id": publisher, "role": role, "region": region},
            }
            for key, publisher, role, region in (
                ("official", "vendor", "primary", "international"),
                ("video", "vendor", "primary", "international"),
                ("tester", "writer", "specialist", "international"),
                ("newsroom", "newspaper", "media", "domestic"),
            )
        }
        config = {
            "project": {"project_id": "test", "status": "active"},
            "settings": {"max_items_per_source": 100, "max_feed_bytes": 100000,
                         "timeout_seconds": 5, "max_attempts": 1, "max_requests_per_day": 10,
                         "minimum_request_interval_seconds": 1, "refresh_interval_seconds": 3600,
                         "lookback_days": 30, "retention_days": 30},
            "sources": list(self.sources.values()),
            "ai_watch": {"version-test": {"name": "GPT‑6.3 Astra", "aliases": ["GPT-6.3", "6.3 Astra"],
                                         "origin": ["vendor"], "refresh_sources": ["tester"]}},
        }
        path = root / "config.json"
        path.write_text(json.dumps(config))
        self.collector = Collector(path, root / "test.db")
        self.addCleanup(self.collector.close)

    def add(self, source, name, title, summary="", age=12):
        self.collector._store_entries(self.sources[source], [{
            "source_object_id": name,
            "canonical_url": "https://example.org/" + name,
            "title": title, "summary": summary, "language": "zh",
            "source_published_at": None if age is None else (self.now - timedelta(hours=age)).isoformat(),
        }], self.now.isoformat())

    def test_event_alias_deduplicates_and_distinguishes_independent_evidence(self):
        self.add("official", "announcement", "Introducing GPT‑6.3 Astra", age=80)
        self.add("video", "announcement?utm_source=video", "Introducing GPT 6.3 Astra", age=79)
        self.add("video", "intro-video", "Launch of GPT 6.3 Astra", age=79)
        self.add("tester", "use-case", "Hands-on with GPT6.3 for video creators")
        self.add("tester", "another-version", "Review of GPT-6.30")
        self.add("newsroom", "roundup", "今日简讯", "本地新闻。OpenAI 发布 GPT-6.3 Astra。")
        self.add("newsroom", "context", "手机体验", "新品或可使用 GPT-6.3。")
        result = event(self.collector, self.now, "GPT6.3", 168, 10)
        self.assertEqual(result["records_matched"], 6)
        self.assertEqual(result["unique_links"], 5)
        self.assertEqual(result["groups"]["primary"]["publisher_count"], 1)
        self.assertEqual(result["groups"]["independent_reporting"]["item_count"], 1)
        self.assertEqual(result["groups"]["hands_on_candidates"]["item_count"], 1)
        self.assertEqual(result["groups"]["application_candidates"]["item_count"], 1)
        self.assertEqual(result["groups"]["domestic_discussion"]["item_count"], 1)
        self.assertEqual(result["gaps"], ["adoption_candidates"])
        self.assertEqual(resolve_watch(self.collector, "GPT 6．3")[0], "version-test")
        self.assertTrue(event(self.collector, self.now, "GPT-6.30", 168, 10)["gaps"])

    def test_hotspots_discover_other_releases_from_primary_headlines(self):
        self.collector.config["sources"][0]["intelligence"]["publisher_id"] = "google"
        self.add("official", "primary", "Introducing Gemini 4.2")
        self.add("official", "third-party", "Announcing the first apps for GPT‑8.2")
        self.add("official", "implementation", "How students use Gemini 4.9")
        self.add("tester", "unofficial", "Introducing Claude 8.2")
        self.add("official", "configured", "Introducing GPT‑6.3 Astra")
        watches = dict(discovered_watches(self.collector, self.now, 168))
        self.assertEqual(set(watches), {"version-test", "auto-gemini4-2"})
        key = "auto-gemini4-2"
        result = event(self.collector, self.now, key, 168, 1, (key, watches[key]))
        self.assertEqual(result["groups"]["primary"]["publisher_count"], 1)
        self.assertIn("domestic_discussion", result["gaps"])

    def test_hotspot_refresh_targets_local_evidence_gaps(self):
        self.collector.config["ai_watch"]["version-test"]["refresh_sources"] = ["tester", "official", "newsroom"]
        with patch("opsloop.scheduler.Scheduler") as factory:
            scheduler = factory.return_value
            scheduler.sources = self.sources
            scheduler.project = self.collector.project["project_id"]
            scheduler.db = self.collector.conn
            scheduler.request_budgets.return_value = [{"limit": 110, "used": 100}]
            scheduler.lane_budgets.return_value = [{"scope": "hotspot", "limit": 6, "used": 0}]
            scheduler.enqueue.return_value = {"status": "queued"}
            result = request_refresh(self.collector, "GPT-6.3", self.now, {"gaps": ["domestic_discussion"]})
            self.assertEqual(result, [{"status": "queued"}])
            self.assertEqual(scheduler.enqueue.call_args.args[:2], ("newsroom", "watch_event"))
            scheduler.enqueue.assert_called_once()
            self.assertEqual(request_refresh(self.collector, "GPT-6.3", self.now, {"gaps": []}),
                             [{"status": "evidence_complete"}])

    def test_brief_filters_by_audience_and_industry_with_publication_window(self):
        self.add("newsroom", "new", "AI手机给消费者新增视频工具", age=9)
        self.add("newsroom", "reserve", "AI手机厂商给消费者带来新视频工具", age=30)
        self.add("newsroom", "old", "AI手机迎来视频功能", age=54)
        self.add("newsroom", "no-time", "AI手机迎来视频功能", age=None)
        self.add("newsroom", "future", "AI手机迎来视频功能", age=-1)
        self.add("newsroom", "unrelated", "手机迎来视频功能", age=3)
        result = brief(self.collector, self.now, 36, 10, {
            "audiences": "consumer", "sectors": "media", "region": "domestic", "role": "media",
        })
        self.assertEqual([row["freshness"] for row in result["items"]], ["current", "reserve"])
        self.assertEqual(result["total"], 2)
        self.assertTrue(is_ai({"title": "AI手机来了", "summary": ""}, {}))
        self.assertTrue(is_ai({"title": "马斯克称 Grok 4.8 下周发布", "summary": ""}, {}))
        self.assertTrue(is_ai({"title": "国行 Apple 智能正式发布", "summary": ""}, {}))
        self.assertFalse(is_ai({"title": "航班恢复", "summary": ""}, {}))
