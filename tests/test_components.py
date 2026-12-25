from contextlib import closing
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from opsloop import components
from opsloop.collector import CollectionError, Collector, parse_feed, parse_snapshot, validate_source
from opsloop.scheduler import Scheduler


class ComponentTests(unittest.TestCase):
    def setUp(self):
        self.source = {"source_id": "sample", "name": "Example News", "platform_id": "sample",
                       "enabled": True, "url": "https://example.org/article",
                       "allowed_hosts": ["example.org"], "format": "html_article",
                       "capture_body": True, "poll_enabled": False, "max_items_per_run": 1,
                       "access_basis": "public article for internal analysis",
                       "license_status": "internal_only", "config_version": "v1"}
        paragraphs = "".join("<p>Researchers announced method %s for studying artificial intelligence, "
                             "with extensive experiments and independently evaluated results in the paper.</p>" % i
                             for i in range(4))
        self.html = ("<html><head><title>Example News</title>"
                     '<meta property="article:published_time" content="2026-10-01T08:30:00+08:00">'
                     '<link rel="canonical" href="https://foreign.example/wrong">'
                     "</head><body><nav>Unrelated menu</nav><article><h1>Example News</h1>"
                     + paragraphs + "</article><footer>Privacy footer</footer></body></html>").encode()

    def test_feed_parser_never_downloads_url_input(self):
        # Applies in both the Python 3.9 bridge and the scheduler's Python 3.12 process.
        parsed = components.execute("feed", b"https://example.org/feed")
        self.assertFalse(parsed["version"])
        with self.assertRaises(CollectionError):
            parse_feed(b"https://example.org/feed", self.source)

    def test_invalid_xml_and_wrong_versions_fail_explicitly(self):
        with self.assertRaises(CollectionError):
            parse_feed(b"<rss><channel><item><title>Broken", self.source)
        with patch("opsloop.components.importlib.metadata.version", return_value="unexpected"):
            with self.assertRaises(components.ComponentError):
                components._local("feed", b"<rss/>")
        with self.assertRaises(components.ComponentError):
            components.execute("html", b"x" * (components.MAX_INPUT_BYTES + 1))

    def test_feed_encoding_custom_mapping_and_date_precision(self):
        source = dict(self.source, format="rss", capture_body=False,
                      field_map={"source": ["creator"], "id": ["customid"]})
        payload = ('''<?xml version="1.0" encoding="iso-8859-1"?>
          <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><item>
          <title>Café research</title><customid>stable-42</customid><link>https://example.org/42</link>
          <dc:creator>Auteur</dc:creator><pubDate>Thu, 10 Dec 2026 08:15:00 +0800</pubDate>
          <description>Résumé</description></item></channel></rss>''').encode("iso-8859-1")
        entry, = parse_feed(payload, source)
        self.assertEqual((entry["title"], entry["source_object_id"], entry["publisher"]),
                         ("Café research", "stable-42", "Auteur"))
        self.assertEqual(entry["source_published_at"], "2026-12-10T00:15:00+00:00")
        self.assertIsNone(entry["body"])

    def test_rss_body_extraction_uses_only_explicit_content(self):
        source = dict(self.source, format="rss", body_extractor="trafilatura")
        payload = (b'<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
                   b'<channel><item><title>Example</title><link>https://example.org/article</link>'
                   b'<description>Summary only</description><content:encoded><![CDATA[' + self.html
                   + b']]></content:encoded></item></channel></rss>')
        entry, = parse_feed(payload, source)
        self.assertIn("Researchers", entry["body"])
        self.assertNotIn("Unrelated menu", entry["body"])
        self.assertNotIn("Privacy footer", entry["body"])
        payload = payload.replace(b'<content:encoded><![CDATA[' + self.html + b']]></content:encoded>', b'')
        entry, = parse_feed(payload, source)
        self.assertIsNone(entry["body"])

    def test_article_uses_source_identity_and_keeps_date_precision(self):
        validate_source(self.source, True)
        entry, = parse_snapshot(self.html, self.source)
        self.assertEqual(entry["canonical_url"], self.source["url"])
        self.assertEqual(entry["published_date"], "2026-10-01")
        self.assertIsNone(entry["source_published_at"])
        with self.assertRaises(CollectionError):
            parse_snapshot(b"<html><title>No body</title></html>", self.source)
        with self.assertRaises(CollectionError):
            validate_source(dict(self.source, poll_enabled=True), True)

    def test_article_manual_job_is_idempotent_after_restart(self):
        config = json.loads((Path(__file__).resolve().parents[1] /
                             "harness-config/runtime-configs/collector-sources.json").read_text())
        config.pop("ai_watch", None)
        config = copy.deepcopy(config)
        config["sources"] = [self.source]
        config["scheduler"].pop("coverage_trial", None)
        config["platform_scope"] = [{"platform_id": "sample", "name": "Example"}]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(config))
            db = Path(directory) / "collector.db"
            with patch("opsloop.scheduler.read_snapshot", return_value=(self.html, '"v1"', None)) as reader:
                for hour, key in (("12", "first"), ("13", "second"), ("14", "unchanged")):
                    if key == "unchanged":
                        reader.return_value = (None, None, None)
                    with patch("opsloop.collector.utc_now", return_value="2026-12-10T%s:00:00+00:00" % hour), \
                            closing(Collector(path, db)) as collector:
                        scheduler = Scheduler(collector)
                        self.assertEqual(scheduler.tick()["results"], [])
                        scheduler.enqueue("sample", "manual", key)
                        result = scheduler.tick()["results"][0]
                        if key == "unchanged":
                            self.assertTrue(result["not_modified"])
                        else:
                            self.assertEqual(result["inserted" if key == "first" else "duplicates"], 1)
                        self.assertEqual(reader.call_args.args[2], {} if key == "first" else {"If-None-Match": '"v1"'})
                        self.assertEqual(collector.conn.execute("SELECT COUNT(*) FROM raw_signals").fetchone()[0], 1)
                        self.assertIsNone(collector.conn.execute("SELECT coverage_end FROM dispatch_state").fetchone()[0])
                        self.assertEqual(collector.conn.execute("SELECT COUNT(*) FROM dispatch_gaps").fetchone()[0], 0)
                self.assertEqual(reader.call_count, 3)


if __name__ == "__main__":
    unittest.main()
