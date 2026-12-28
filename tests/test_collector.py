import json
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from opsloop.collector import CollectionError, Collector, parse_edgar_submissions, parse_feed, parse_snapshot, validate_source


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.clock = datetime.now(timezone.utc).replace(microsecond=0)
        self.source = {
            "source_id": "official", "name": "Official", "enabled": True,
            "url": "https://example.org/feed", "allowed_hosts": ["example.org"],
            "access_basis": "public RSS metadata", "license_status": "internal_metadata_only",
            "config_version": "v1",
        }
        self.config = {
            "project": {"project_id": "ai", "status": "active"},
            "settings": {"max_items_per_source": 100, "max_feed_bytes": 100000,
                         "timeout_seconds": 5, "max_attempts": 1, "retry_delays_seconds": [],
                         "max_requests_per_day": 10, "minimum_request_interval_seconds": 1,
                         "refresh_interval_seconds": 3600, "lookback_days": 30, "retention_days": 30},
            "sources": [self.source],
        }
        self.config_path = self.root / "config.json"
        self.write_config()
        self.clock_patch = patch("opsloop.collector.utc_now", side_effect=lambda: self.clock.isoformat(timespec="seconds"))
        self.clock_patch.start()
        self.addCleanup(self.clock_patch.stop)

    def write_config(self):
        self.config_path.write_text(json.dumps(self.config))

    def test_rsshub_x_is_bound_to_loopback_account_and_original_post(self):
        source = dict(self.source, url="http://127.0.0.1:18763/twitter/user/TestAI",
                      allowed_hosts=["127.0.0.1"], article_hosts=["x.com", "twitter.com"],
                      rsshub_x_handle="TestAI", platform_id="x", request_scope="rsshub-x-public",
                      field_map={"source": ["creator", "author"]},
                      refresh_interval_seconds=86400)
        validate_source(source, True)
        for url in ("http://127.0.0.1:18764/twitter/user/TestAI",
                    "http://127.0.0.1:18763/twitter/user/Other",
                    "http://127.0.0.1:18763/twitter/user/TestAI?extra=1"):
            with self.assertRaises(CollectionError):
                validate_source(dict(source, url=url), True)
        payload = (b'<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><title>TestAI</title><link>https://x.com/TestAI</link>'
                   b'<item><title>AI update</title><link>https://twitter.com/TestAI/status/123</link>'
                   b'<dc:creator>TestAI</dc:creator><pubDate>Sat, 19 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>')
        entries = parse_feed(payload, source)
        self.assertEqual(entries[0]["canonical_url"], "https://x.com/testai/status/123")
        self.assertEqual(entries[0]["source_object_id"], "123")
        self.assertEqual(entries[0]["source_published_at"], "2026-12-19T10:00:00+00:00")
        self.assertEqual(entries[0]["publisher"], "TestAI")
        with self.assertRaises(CollectionError):
            parse_feed(payload.replace(b"TestAI/status", b"Other/status"), source)
        with self.assertRaises(CollectionError):
            parse_feed(payload.replace(b"<link>https://x.com/TestAI</link>", b"<link>https://x.com/Other</link>"), source)

    def collector(self):
        return Collector(self.config_path, self.root / "collector.db")

    def feed(self, title="A release", count=1):
        date = self.clock.strftime("%a, %d %b %Y %H:%M:%S GMT")
        items = "".join("<item><guid>%s</guid><title>%s</title><link>https://example.org/%s</link>"
                        "<pubDate>%s</pubDate><description>Public summary</description></item>" %
                        (i, title, i, date) for i in range(count))
        return ("<rss><channel>" + items + "</channel></rss>").encode()

    def test_atom_uses_alternate_link_and_does_not_copy_summary_into_body(self):
        body = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
          <id>one</id><title>Independent release</title><link rel="self" href="https://example.org/feed"/>
          <link rel="alternate" href="/release"/><summary>Short abstract</summary>
          <published>2026-12-10T08:15:00+08:00</published>
          <updated>2026-12-10T08:18:00+08:00</updated>
        </entry></feed>"""
        entry, = parse_feed(body, dict(self.source, platform_id="test", capture_body=True))
        self.assertEqual(entry["canonical_url"],"https://example.org/release")
        self.assertEqual(entry["source_published_at"],"2026-12-10T00:15:00+00:00")
        self.assertEqual(entry["summary"],"Short abstract")
        self.assertIsNone(entry["body"])

        updated_only = body.replace(b"<published>2026-12-10T08:15:00+08:00</published>", b"")
        legacy_entry, = parse_feed(updated_only, self.source)
        self.assertIsNone(legacy_entry["source_published_at"])

    def test_github_release_uses_official_publication_time_and_old_atom_identity(self):
        source = dict(self.source, format="json", platform_id="github", json_shape="github_releases",
                      url="https://api.github.com/repos/example/engine/releases?per_page=10",
                      allowed_hosts=["api.github.com"], article_hosts=["github.com"],
                      items_path="", github_repository_id=12345, capture_body=True,
                      field_map={"title": ["name", "tag_name"], "url": ["html_url"],
                                 "summary": ["body"], "body": ["body"], "published_at": ["published_at"]})
        validate_source(source, True)
        with self.assertRaises(CollectionError):
            validate_source(dict(source, field_map={**source["field_map"], "published_at": ["updated_at"]}), True)

        release = {"name": "Engine v1.0", "tag_name": "v1.0", "draft": False, "prerelease": False,
                   "html_url": "https://github.com/example/engine/releases/tag/v1.0",
                   "published_at": "2026-12-10T08:15:00Z", "updated_at": "2026-12-11T04:00:00Z",
                   "body": "A documented change with verifiable technical details. " * 4}
        payload = json.dumps([release, dict(release, draft=True), dict(release, published_at=None),
                              dict(release, body="Release v1.0")]).encode()
        entry, = parse_snapshot(payload, source)
        self.assertEqual(entry["source_published_at"], "2026-12-10T08:15:00+00:00")
        self.assertEqual(entry["source_object_id"], "tag:github.com,2008:Repository/12345/v1.0")
        self.assertEqual(entry["body"], entry["summary"])
        other = dict(release, html_url=release["html_url"].replace("example/", "other/"))
        with self.assertRaises(CollectionError):
            parse_snapshot(json.dumps([other]).encode(), source)

    def test_news_paginates_by_publication_date_not_insertion_order(self):
        collector = self.collector()
        self.addCleanup(collector.close)
        entries = parse_feed(self.feed(count=3), self.source)
        entries[0]["source_published_at"] = None
        entries[1]["source_published_at"] = "2026-12-10T00:00:00+00:00"
        entries[2]["source_published_at"] = "2026-12-09T00:00:00+00:00"
        with collector.conn:
            collector._store_entries(self.source, entries)
        latest = collector.news(limit=1)
        self.assertEqual(latest["items"][0]["source_object_id"], "1")
        remaining = collector.news(before_id=latest["next_before_id"])
        self.assertEqual([row["source_object_id"] for row in remaining["items"]], ["2", "0"])

    def test_news_matches_gpt_version_spelling_without_matching_other_versions(self):
        collector = self.collector()
        self.addCleanup(collector.close)
        entries = parse_feed(self.feed(count=5), self.source)
        entries[0]["title"] = "Introducing GPT‑6.3 Astra"
        entries[1]["summary"] = "Release for gpt 6．3 Astra"
        entries[2]["body"] = "Testing GPT-6.3 Astra"
        entries[3]["title"] = "GPT-6.30 is a different version"
        entries[4]["title"] = "GPT-6.3.1 is a different version"
        with collector.conn:
            collector._store_entries(self.source, entries)
        for query in ("GPT6.3", "GPT-6.3", "GPT 6.3", "gpt‑6.3 Astra"):
            with self.subTest(query=query):
                hits = collector.news(query=query, source_id=self.source["source_id"])["items"]
                self.assertEqual({row["source_object_id"] for row in hits}, {"0", "1", "2"})

    def test_sec_accepts_stylesheet_subdirectory_but_rejects_traversal(self):
        recent = {"accessionNumber": ["0000320193-26-000001"], "primaryDocument": ["xslF345X06/form4.xml"],
                  "form": ["4"], "acceptanceDateTime": ["2026-12-03T23:35:15.000Z"]}
        data = {"cik": "0000320193", "name": "Apple Inc.", "filings": {"recent": recent}}
        item, = parse_edgar_submissions(data)
        self.assertEqual(item["url"], "https://www.sec.gov/Archives/edgar/data/320193/"
                         "000032019326000001/xslF345X06/form4.xml")
        recent["primaryDocument"] = ["xsl/../form4.xml"]
        with self.assertRaises(CollectionError):
            parse_edgar_submissions(data)

    def test_x_empty_search_is_valid_but_error_is_not(self):
        source = {"format": "json", "json_shape": "x_recent_search"}
        self.assertEqual(parse_snapshot(b'{"meta":{"result_count":0}}', source), [])
        with self.assertRaises(CollectionError):
            parse_snapshot(b'{"meta":{"result_count":0},"errors":[{"detail":"Unavailable"}]}', source)

    def test_official_news_index_preserves_day_only_precision_and_source_host(self):
        source = {"format": "official_news_index", "index_layout": "thinkingmachines",
                  "url": "https://thinkingmachines.ai/news/", "name": "Thinking Machines Lab",
                  "allowed_hosts": ["thinkingmachines.ai"], "article_hosts": ["thinkingmachines.ai"]}
        document = b"""<html><body>
         <a href="/news/release/"><h2>New model</h2><time datetime="2026-12-18">Dec 18</time></a>
         <a href="/news/release/"><h2>Duplicate</h2><time datetime="2026-12-18">Dec 18</time></a>
         <a href="https://other.example/news/fake/"><h2>Wrong host</h2><time datetime="2026-12-18">Dec 18</time></a>
        </body></html>"""
        entries = parse_snapshot(document, source)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["canonical_url"], "https://thinkingmachines.ai/news/release/")
        self.assertEqual(entries[0]["published_date"], "2026-12-18")
        self.assertIsNone(entries[0]["source_published_at"])

    def test_shared_official_bulletin_keeps_latest_explicit_date_and_url(self):
        source = {"format": "official_news_index", "index_layout": "ssi-updates",
                  "url": "https://ssi.inc/updates", "name": "Safe Superintelligence",
                  "allowed_hosts": ["ssi.inc"], "article_hosts": ["ssi.inc"]}
        document = """<html><head><meta charset="utf-8"></head><body><div id="maincontent"><div><i>March 2nd, 2026 - Earlier announcement</i></div>
            <div><i>December 18th, 2026 — New research announcement</i><blockquote>Details.</blockquote></div>
            <div><i>Unverified, no date.</i></div></div></body></html>""".encode()
        entry, = parse_snapshot(document, source)
        self.assertEqual(entry["title"], "New research announcement")
        self.assertEqual(entry["canonical_url"], source["url"])
        self.assertEqual(entry["published_date"], "2026-12-18")
        self.assertIsNone(entry["source_published_at"])

    def test_deepseek_sidebar_uses_explicit_publication_day(self):
        source = {"format": "official_news_index", "index_layout": "deepseek-docs",
                  "url": "https://api-docs.deepseek.com/zh-cn/news/news0725/", "name": "DeepSeek",
                  "allowed_hosts": ["api-docs.deepseek.com"], "article_hosts": ["api-docs.deepseek.com"]}
        document = b"""<ul><li class="theme-doc-sidebar-item-link"><a href="/zh-cn/news/news261218/">
          DeepSeek Model Release 2026/12/18</a></li>
          <li><a href="/zh-cn/news/unverified">Undated link</a></li></ul>"""
        entry, = parse_snapshot(document, source)
        self.assertEqual(entry["title"], "DeepSeek Model Release")
        self.assertEqual(entry["canonical_url"], "https://api-docs.deepseek.com/zh-cn/news/news261218/")
        self.assertEqual(entry["published_date"], "2026-12-18")
        self.assertIsNone(entry["source_published_at"])

    def test_kimi_news_deduplicates_cards_and_preserves_displayed_day(self):
        source = {"format": "official_news_index", "index_layout": "kimi-news",
                  "url": "https://www.kimi.com/news/", "name": "Kimi",
                  "allowed_hosts": ["www.kimi.com"], "article_hosts": ["www.kimi.com"]}
        card = b"""<div class="menu-card"><a href="/news/model" aria-label="Model"></a>
          <h2 class="card-title">Model release</h2><p class="card-desc">Details</p>
          <div class="resources-explore-meta-row"><span>2026-12-18</span></div></div>"""
        entry, = parse_snapshot(b"<html><body>" + card + card + b"</body></html>", source)
        self.assertEqual(entry["canonical_url"], "https://www.kimi.com/news/model")
        self.assertEqual(entry["published_date"], "2026-12-18")
        self.assertIsNone(entry["source_published_at"])

    def test_youtube_channel_binding_rejects_mismatched_entry(self):
        channel = "UCbRP3c757lWg9M-U7TyEkXA"
        source = {"url": "https://www.youtube.com/feeds/videos.xml?channel_id=" + channel,
                  "allowed_hosts": ["www.youtube.com"], "youtube_channel_id": channel}
        feed = f"""<feed xmlns="http://www.w3.org/2005/Atom"
          xmlns:yt="http://www.youtube.com/xml/schemas/2015">
          <title>Creator</title><yt:channelId>{channel[2:]}</yt:channelId>
          <entry><title>AI news</title><yt:channelId>{channel}</yt:channelId>
            <link href="https://www.youtube.com/watch?v=123"/>
            <published>2026-12-18T08:00:00Z</published>
          </entry>
        </feed>""".encode()
        self.assertEqual(len(parse_feed(feed, source)), 1)
        mismatch = feed.replace(channel.encode(), b"UCxxxxxxxxxxxxxxxxxxxxxx")
        with self.assertRaises(CollectionError):
            parse_feed(mismatch, source)

    def test_opt_in_rss_http_link_upgrade_is_same_host_only(self):
        source = {"url": "https://example.org/feed", "allowed_hosts": ["example.org"],
                  "article_hosts": ["example.org"], "upgrade_http_article_links": True}
        feed = b"""<rss version="2.0"><channel><title>Example</title>
          <item><title>Own publication</title><link>http://example.org/post</link></item>
          <item><title>Different host</title><link>http://other.org/post</link></item>
          <item><title>Invalid port</title><link>http://example.org:abc/post</link></item>
        </channel></rss>"""
        entries = parse_feed(feed, source)
        self.assertEqual([entry["canonical_url"] for entry in entries],
                         ["https://example.org/post"])
        source["upgrade_http_article_links"] = False
        with self.assertRaises(CollectionError):
            parse_feed(feed, source)

    def test_hn_search_retains_discussion_identity_and_timestamp(self):
        source = {"format": "json", "json_shape": "hn_search", "items_path": "hits",
                  "url": "https://hn.algolia.com/api/v1/search_by_date",
                  "allowed_hosts": ["hn.algolia.com"], "article_hosts": ["news.ycombinator.com"],
                  "field_map": {field: [field] for field in
                                ("id", "title", "url", "published_at", "source", "summary")}}
        hit = {"objectID": "1234", "title": "AI discussion", "created_at": "2026-12-18T08:00:00Z",
               "author": "reader", "url": "https://example.org/article"}
        entry = parse_snapshot(json.dumps({"hits": [hit]}).encode(), source)[0]
        self.assertEqual(entry["canonical_url"], "https://news.ycombinator.com/item?id=1234")
        self.assertEqual(entry["source_published_at"], "2026-12-18T08:00:00+00:00")
        self.assertEqual(entry["publisher"], "reader")
        self.assertEqual(entry["summary"], "https://example.org/article")
        hit["objectID"] = "invalid"
        with self.assertRaises(CollectionError):
            parse_snapshot(json.dumps({"hits": [hit]}).encode(), source)

    def test_restart_deduplication_and_version_event(self):
        original = self.feed()
        with patch("opsloop.collector.fetch_feed", return_value=original):
            collector = self.collector()
            self.assertEqual(collector.run()["source_results"][0]["inserted"], 1)
            collector.close()
            self.clock += timedelta(seconds=2)
            collector = self.collector()
            self.assertEqual(collector.run()["source_results"][0]["duplicates"], 1)
            self.assertEqual(collector.status()["raw_signal_count"], 1)
        self.clock += timedelta(seconds=2)
        with patch("opsloop.collector.fetch_feed", return_value=self.feed("Corrected release")):
            self.assertEqual(collector.run()["source_results"][0]["updated"], 1)
        self.assertEqual(collector.conn.execute("SELECT COUNT(*) FROM raw_signal_versions").fetchone()[0], 2)
        self.assertEqual(collector.conn.execute("SELECT COUNT(*) FROM collection_events").fetchone()[0], 2)
        self.assertEqual(collector.conn.execute("SELECT first_discovered_at FROM raw_signals").fetchone()[0],
                         (self.clock - timedelta(seconds=4)).isoformat(timespec="seconds"))
        collector.close()

    def test_limit_and_project_isolation(self):
        self.config["settings"]["max_items_per_source"] = 2
        self.write_config()
        with patch("opsloop.collector.fetch_feed", return_value=self.feed(count=3)):
            collector = self.collector()
            first = collector.run()["source_results"][0]
            self.assertEqual((first["inserted"], first["pending_changed"]), (2, 1))
            self.clock += timedelta(seconds=2)
            self.assertEqual(collector.run()["source_results"][0]["inserted"], 1)
            collector.close()
            self.config["project"]["project_id"] = "restaurant"
            self.write_config()
            collector = self.collector()
            self.assertEqual(collector.status()["raw_signal_count"], 0)
            self.assertEqual(collector.run()["source_results"][0]["inserted"], 2)
            collector.close()

    def test_request_quota_prevents_network_call(self):
        self.config["settings"]["max_requests_per_day"] = 1
        self.write_config()
        with patch("opsloop.collector.fetch_feed", return_value=self.feed()) as fetch:
            collector = self.collector()
            collector.run()
            self.clock += timedelta(seconds=2)
            result = collector.run()["source_results"][0]
            self.assertEqual(result["status"], "failed")
            self.assertIn("额度", result["error"]["detail"])
            self.assertEqual(fetch.call_count, 1)
            collector.close()

    def test_rate_limit_is_not_immediately_retried(self):
        self.config["settings"]["max_attempts"] = 3
        self.write_config()
        error = urllib.error.HTTPError(self.source["url"], 429, "Too Many Requests", {"Retry-After": "300"}, None)
        with patch("opsloop.collector.fetch_feed", side_effect=error) as fetch:
            collector = self.collector()
            result = collector.run()["source_results"][0]
            self.assertEqual(result["error"]["code"], "source_rate_limited")
            self.assertEqual(fetch.call_count, 1)
            self.assertIsNotNone(collector.conn.execute("SELECT next_allowed_at FROM source_state").fetchone()[0])
            collector.close()

    def test_source_failure_does_not_block_other_source(self):
        self.config["sources"].append(dict(self.source, source_id="backup"))
        self.write_config()
        with patch("opsloop.collector.fetch_feed", side_effect=[b"<rss>", self.feed()]):
            collector = self.collector()
            results = collector.run()["source_results"]
            self.assertEqual([item["status"] for item in results], ["failed", "success"])
            self.assertEqual(collector.status()["raw_signal_count"], 1)
            collector.close()

    def test_suspended_project_and_invalid_feed_are_rejected(self):
        self.config["project"]["status"] = "paused"
        self.write_config()
        collector = self.collector()
        with self.assertRaises(CollectionError):
            collector.run()
        self.assertEqual(collector.status()["raw_signal_count"], 0)
        collector.close()
        with self.assertRaises(CollectionError):
            parse_feed(b"<html><body>login</body></html>", self.source)

    def test_cli_status_entrypoint(self):
        result = subprocess.run([sys.executable, "-m", "opsloop.collector", "--config", str(self.config_path),
                                 "--db", str(self.root / "cli.db"), "status"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["raw_signal_count"], 0)

    def test_expired_worker_cannot_commit_and_partial_write_rolls_back(self):
        collector = self.collector()
        def expire_then_return(source, settings):
            with collector.conn:
                collector.conn.execute("UPDATE source_state SET lease_token='replacement'")
            return self.feed()
        with patch("opsloop.collector.fetch_feed", side_effect=expire_then_return):
            self.assertEqual(collector.run()["source_results"][0]["status"], "failed")
        self.assertEqual(collector.status()["raw_signal_count"], 0)
        with collector.conn:
            collector.conn.execute("UPDATE source_state SET lease_until=NULL")
        self.clock += timedelta(seconds=2)
        original = collector._store_entries
        def write_then_fail(source, entries):
            original(source, entries)
            raise CollectionError("simulated interruption after inserts")
        with patch("opsloop.collector.fetch_feed", return_value=self.feed()), patch.object(collector, "_store_entries", side_effect=write_then_fail):
            self.assertEqual(collector.run()["source_results"][0]["status"], "failed")
        self.assertEqual(collector.status()["raw_signal_count"], 0)
        self.assertEqual(collector.conn.execute("SELECT COUNT(*) FROM collection_events").fetchone()[0], 0)
        self.assertIsNone(collector.conn.execute("SELECT cursor_published_at FROM source_state").fetchone()[0])
        collector.close()


if __name__ == "__main__":
    unittest.main()
