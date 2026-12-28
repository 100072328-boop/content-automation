from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from opsloop import selection, trusted_topics
from opsloop.analyzer import LICENSE
from opsloop.auto_topic_review import WaitingForSource, trusted_article


NOW = datetime(2026, 12, 16, 1, tzinfo=timezone.utc)
PROJECT = selection.PROJECT


class TrustedTopicsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "config").mkdir()
        (self.root / "data").mkdir()
        self.sources = {}
        for name, role in (("company", "primary"), ("paper", "media"), ("founder", "specialist"),
                           ("other", "specialist")):
            self.sources[name] = {"source_id": name, "name": name, "enabled": True,
                                  "license_status": LICENSE, "allowed_hosts": [name + ".test"],
                                  "intelligence": {"publisher_id": name, "role": role}}
        self.write_registry()
        self.policy = {
            "project_id": PROJECT, "official": ["company"], "media": ["paper"],
            "founders": {"founder": "founder"},
            "events": {"skydive": {"name": "Skydive", "aliases": ["Skydive", "Sky-Dive"],
                                   "origin": ["company"], "audience": "个人用户", "question": "能操作哪些应用？"}},
        }
        (self.root / "config/b04-trusted-sources.json").write_text(json.dumps(self.policy))
        self.db = self.root / "data/collector.db"
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("""CREATE TABLE raw_signals (id INTEGER PRIMARY KEY,project_id TEXT,source_id TEXT,title TEXT,
                summary TEXT,canonical_url TEXT,source_published_at TEXT,first_discovered_at TEXT,
                content_version INTEGER,license_status TEXT)""")

    def write_registry(self):
        (self.root / "config/collector-sources.json").write_text(json.dumps({
            "project": {"project_id": PROJECT}, "sources": list(self.sources.values())}))

    def add(self, source, title, age=2, url=None, license_status=LICENSE):
        published = (NOW - timedelta(hours=age)).isoformat()
        with closing(sqlite3.connect(self.db)) as db, db:
            index = db.execute("SELECT COUNT(*)+1 FROM raw_signals").fetchone()[0]
            db.execute("INSERT INTO raw_signals VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (index, PROJECT, source, title, "", url or f"https://{source}.test/{index}",
                        published, published, 1, license_status))

    def topics(self, now=NOW, reset=None):
        return trusted_topics.scan(self.root, PROJECT, now, {"mode": "running", "lastResetAt": reset},
                                   selection.timestamp)

    def test_trust_is_bound_to_registry_publisher_and_link(self):
        self.add("company", "AI official announcement")
        self.add("paper", "AI media reporting")
        self.add("founder", "AI founder update")
        self.add("other", "AI post that claims to be from a founder")
        self.add("founder", "AI copied by another account", url="https://other.test/copy")
        self.add("paper", "AI private content", license_status="private")
        cards = [slot["angles"][0] for slot in self.topics()]
        self.assertEqual({card["evidence"][0]["source_category"] for card in cards},
                         {"official", "media", "founder"})
        self.assertEqual(len(cards), 3)
        self.assertTrue(all(card["precheck"]["purpose"] == "internal_planning" for card in cards))
        self.sources["founder"]["intelligence"]["publisher_id"] = "other"
        self.write_registry()
        self.assertEqual(len(self.topics()), 2)

    def test_specialist_trust_requires_explicit_publisher_binding(self):
        self.policy["specialists"] = {"other": "other"}
        (self.root / "config/b04-trusted-sources.json").write_text(json.dumps(self.policy))
        self.add("other", "AI technical analysis")
        [slot] = self.topics()
        self.assertEqual(slot["angles"][0]["evidence"][0]["source_category"], "specialist")
        self.sources["other"]["intelligence"]["publisher_id"] = "different-author"
        self.write_registry()
        self.assertEqual(self.topics(), [])

    def test_rsshub_trusted_post_uses_matching_production_snapshot_without_refetch(self):
        db_path = self.root / "post.db"
        post = "https://x.com/testai/status/123"
        published = (NOW - timedelta(hours=1)).isoformat()
        with closing(sqlite3.connect(db_path)) as db, db:
            db.executescript("""
                CREATE TABLE raw_signals(id INTEGER PRIMARY KEY, project_id TEXT,source_id TEXT,
                    content_version INTEGER, content_hash TEXT,source_published_at TEXT,
                    source_config_version TEXT,license_status TEXT);
                CREATE TABLE raw_signal_versions(raw_signal_id INTEGER,content_version INTEGER,
                    content_hash TEXT,canonical_url TEXT,body TEXT,title TEXT,summary TEXT,publisher TEXT);
            """)
            db.execute("INSERT INTO raw_signals VALUES (1,?,?,1,'hash',?,'v1',?)",
                       (PROJECT, "rsshub-test", published, LICENSE))
            db.execute("INSERT INTO raw_signal_versions VALUES (1,1,'hash',?,NULL,?,?,?)",
                       (post, "Model update", "Model ships next week.", "TestAI"))
        source = dict(name="TestAI", url="http://127.0.0.1:18763/twitter/user/TestAI",
                      rsshub_x_handle="TestAI", platform_id="x", format="rss",
                      allowed_hosts=["127.0.0.1"], article_hosts=["x.com", "twitter.com"],
                      request_scope="rsshub-x-public", config_version="v1")
        signal = dict(id=1, version=1, source_id="rsshub-test", canonical_url=post,
                      title="Model update", source_published_at=published)
        reader = Mock()
        evidence = trusted_article(reader, signal, source, "official", {"collector_db": db_path}, NOW)
        self.assertEqual(evidence.material, "Model ships next week.")
        reader.read.assert_not_called()
        with self.assertRaises(WaitingForSource):
            trusted_article(reader, signal, dict(source, config_version="v2"), "official",
                            {"collector_db": db_path}, NOW)

    def test_truncated_http_response_is_retryable(self):
        from http.client import IncompleteRead
        from opsloop import auto_topic_review

        opener = Mock()
        response = opener.open.return_value
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.geturl.return_value = "https://example.test/post"
        response.read.side_effect = IncompleteRead(b"partial response")
        with patch.object(auto_topic_review, "build_opener", return_value=opener):
            with self.assertRaisesRegex(OSError, "等待重试"):
                auto_topic_review.EvidenceReader().download(
                    "https://example.test/post", ["example.test"], 100)

    def test_evidence_reader_applies_the_larger_limit_only_to_the_registered_publisher(self):
        from opsloop.auto_topic_review import EvidenceReader

        reader = EvidenceReader()
        for host, mb in (("www.qbitai.com", 10), ("example.test", 3)):
            url = f"https://{host}/post"
            robots = (f"https://{host}/robots.txt", "User-agent: *\nAllow: /")
            with patch.object(reader, "download", side_effect=[robots, (url, "<title>Post</title>")]) as fetch:
                self.assertEqual(reader.read(url, [host])[1].title, "Post")
                fetch.assert_called_with(url, [host], mb * 1024 * 1024)

    def test_original_publication_window_and_reset(self):
        self.add("company", "Meet Skydive", age=30)
        self.add("paper", "Hands on with Sky-Dive", age=2)
        [slot] = self.topics()
        [card] = slot["angles"]
        self.assertEqual(card["freshness"], "backup")
        self.assertEqual(card["publisher_count"], 2)
        self.assertEqual(card["evidence"][0]["source_category"], "official")
        self.assertEqual(self.topics(NOW + timedelta(hours=6)), [])
        self.assertEqual(self.topics(reset=NOW.isoformat()), [])

    def test_new_platform_and_distinct_product_do_not_inherit_old_launch_expiry(self):
        self.policy["events"]["skydive-windows"] = {
            "name": "Skydive for Windows", "aliases": ["Skydive for Windows"],
            "origin": ["company"], "audience": "个人用户", "question": "新平台如何使用？"}
        self.policy["events"]["dive-makeup"] = {
            "name": "Dive Makeup", "aliases": ["Dive Makeup"],
            "origin": [], "audience": "开发者", "question": "独立项目有什么功能？"}
        (self.root / "config/b04-trusted-sources.json").write_text(json.dumps(self.policy))
        self.add("company", "Meet Skydive", age=96)
        self.add("paper", "Revisiting Skydive", age=1)
        self.add("paper", "Skydive for Windows now available", age=2)
        self.add("paper", "Open source alternative to Skydive: Dive Makeup", age=1)
        cards = {slot["cluster_id"]: slot["angles"][0] for slot in self.topics()}
        self.assertEqual(set(cards), {"trusted-skydive-windows", "trusted-dive-makeup"})
        self.assertEqual(cards["trusted-skydive-windows"]["evidence"][0]["claim_ref"], "trusted-signal-3@1")
        self.assertTrue(all(card["freshness"] == "fresh" for card in cards.values()))

    def test_hotspots_stay_separate_from_formal_pool_even_with_old_configuration(self):
        self.add("company", "Meet Skydive")
        self.add("paper", "深圳推出 AI 本地试点", age=30)
        self.policy["priority_seats"] = 15
        (self.root / "config/b04-trusted-sources.json").write_text(json.dumps(self.policy))
        with patch.object(selection, "ROOT", self.root), patch("opsloop.selection.datetime", wraps=datetime) as clock:
            clock.now.return_value = NOW
            summaries = []
            for action in ("status", "hotspots"):
                stream = io.StringIO()
                with redirect_stdout(stream):
                    self.assertEqual(selection.main([action]), 0)
                summaries.append(json.loads(stream.getvalue()))
        status, leads = summaries
        self.assertEqual((status["active_count"], leads["count"]), (0, 2))
        self.assertEqual(leads["topics"][0]["cluster_id"], "trusted-skydive")
        self.assertEqual(leads["topics"][1]["angles"][0]["freshness"], "backup")
        self.assertFalse((self.root / "data/selection").exists())
