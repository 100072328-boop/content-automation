import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from opsloop.collector import CollectionError, CredentialError, parse_snapshot, validate_source
from opsloop.xhs_reader import read_search


class XhsReaderTests(unittest.TestCase):
    def setUp(self):
        self.source = dict(platform_id="xiaohongshu", format="xhs_search", search_keyword="AI",
                           url="https://www.xiaohongshu.com/search_result?keyword=AI",
                           allowed_hosts=["www.xiaohongshu.com"], article_hosts=["www.xiaohongshu.com"],
                           search_limit=2, search_sort="最新", request_scope="xhs-bridge-public-collector")
        self.settings = dict(timeout_seconds=30, max_feed_bytes=1500000)
        self.note = {"id": "0123456789abcdef01234567"}

    def test_ego_search_reads_bounded_public_metadata(self):
        payload = {"schema_version": 1, "page_url": self.source["url"],
                   "items": [{"id": self.note["id"], "title": "公开笔记", "source": "公开作者"}]}

        def execute(command, **kwargs):
            script = kwargs["input"].decode()
            self.assertEqual(command[1], "nodejs")
            self.assertIn('"search_limit": 2', script)
            self.assertIn("task.finish({keep: []})", script)
            kwargs["stdout"].write(b"CONTENT_COLLECTOR_RESULT=" + json.dumps(payload).encode() + b"\n")
            return SimpleNamespace(returncode=0)

        validate_source(self.source, True)
        with patch("opsloop.browser_headlines.Path.is_file", return_value=True), \
                patch("opsloop.browser_headlines.subprocess.run", side_effect=execute):
            raw, _, _ = read_search(self.settings, self.source)
        entries = parse_snapshot(raw, self.source)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["publisher"], "公开作者")
        self.assertIsNone(entries[0]["body"])
        self.assertIsNone(entries[0]["source_published_at"])

    def test_browser_gate_blocks_search(self):
        def execute(command, **kwargs):
            kwargs["stdout"].write(b'CONTENT_COLLECTOR_RESULT={"error":"browser_control_required"}\n')
            return SimpleNamespace(returncode=0)

        with patch("opsloop.browser_headlines.Path.is_file", return_value=True), \
                patch("opsloop.browser_headlines.subprocess.run", side_effect=execute), \
                self.assertRaises(CredentialError):
            read_search(self.settings, self.source)

    def test_search_rejects_invalid_identity_and_config(self):
        for change in ({"id": "invalid"}, {"source": ""}, {"xsecToken": "unexpected"}):
            item = dict(id=self.note["id"], title="题名", source="作者", **{})
            item.update(change)
            payload = dict(schema_version=1, page_url=self.source["url"], items=[item])
            with self.subTest(change=change), self.assertRaises(CollectionError):
                parse_snapshot(json.dumps(payload).encode(), self.source)
        for change in ({"search_limit": 11}, {"search_keyword": "different"}, {"capture_body": True}):
            with self.subTest(change=change), self.assertRaises(CollectionError):
                validate_source(dict(self.source, **change), True)
