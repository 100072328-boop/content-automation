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
        self.note = dict(id="0123456789abcdef01234567", displayTitle="公开笔记", modelType="note",
                         user={"nickname": "公开作者"}, xsecToken="private-access-parameter")

    def test_cli_result_discards_access_parameters_and_cleans_up(self):
        calls = []

        def execute(command, **kwargs):
            action = command[2]
            calls.append(action)
            result = {"logged_in": True} if action == "check-login" else (
                {"feeds": [self.note, self.note]} if action == "search-feeds" else {"status": "ok"})
            kwargs["stdout"].write(json.dumps(result).encode())
            return SimpleNamespace(returncode=0)

        validate_source(self.source, True)
        with patch("opsloop.xhs_reader.Path.is_file", return_value=True), \
                patch("opsloop.xhs_reader.subprocess.run", side_effect=execute):
            payload, _, _ = read_search(self.settings, self.source)
        self.assertEqual(calls, ["check-login", "search-feeds", "cleanup"])
        self.assertNotIn(b"private-access-parameter", payload)
        self.assertNotIn(b"xsecToken", payload)
        entries = parse_snapshot(payload, self.source)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["publisher"], "公开作者")
        self.assertIsNone(entries[0]["body"])
        self.assertIsNone(entries[0]["source_published_at"])

    def test_failed_login_still_cleans_and_never_searches(self):
        calls = []

        def execute(command, **kwargs):
            calls.append(command[2])
            kwargs["stdout"].write(b'{"logged_in": false}')
            return SimpleNamespace(returncode=0)

        with patch("opsloop.xhs_reader.Path.is_file", return_value=True), \
                patch("opsloop.xhs_reader.subprocess.run", side_effect=execute), \
                self.assertRaises(CredentialError):
            read_search(self.settings, self.source)
        self.assertEqual(calls, ["check-login", "cleanup"])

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
