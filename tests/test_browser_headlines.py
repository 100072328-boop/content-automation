import json
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from opsloop.browser_headlines import read_headlines, read_profile
from opsloop.collector import CollectionError, TemporarySourceError


class BrowserHeadlinesTests(unittest.TestCase):
    def test_result_is_bounded_and_diagnostics_are_not_stored_as_content(self):
        result = {"schema_version": 1, "page_url": "https://www.toutiao.com/", "items": []}

        def execute(command, **kwargs):
            self.assertEqual(command[-1], "nodejs")
            self.assertNotIn("shell", kwargs)
            self.assertLessEqual(kwargs["timeout"], 30)
            kwargs["stdout"].write(b"diagnostic output\nCONTENT_COLLECTOR_RESULT=" + json.dumps(result).encode() + b"\n")
            return SimpleNamespace(returncode=0)

        with patch("opsloop.browser_headlines.Path.is_file", return_value=True), \
                patch("opsloop.browser_headlines.subprocess.run", side_effect=execute):
            payload, etag, modified = read_headlines({"timeout_seconds":30,"max_feed_bytes":1500000})
        self.assertEqual(json.loads(payload), result)
        self.assertIsNone(etag)
        self.assertIsNone(modified)

    def test_navigation_error_allows_bounded_scheduler_retry(self):
        def execute(command, **kwargs):
            payload = {"error": "browser_read_failed", "phase": "navigation"}
            kwargs["stdout"].write(b"CONTENT_COLLECTOR_RESULT=" + json.dumps(payload).encode() + b"\n")
            return SimpleNamespace(returncode=0)

        with patch("opsloop.browser_headlines.Path.is_file", return_value=True), \
                patch("opsloop.browser_headlines.subprocess.run", side_effect=execute):
            with self.assertRaises(TemporarySourceError):
                read_headlines({"timeout_seconds":30,"max_feed_bytes":1500000})

    def test_timeout_requires_operator_recovery(self):
        with patch("opsloop.browser_headlines.Path.is_file", return_value=True), \
                patch("opsloop.browser_headlines.subprocess.run", side_effect=subprocess.TimeoutExpired("reader", 30)):
            with self.assertRaises(CollectionError):
                read_headlines({"timeout_seconds":30,"max_feed_bytes":1500000})

    def test_profile_only_passes_public_options_into_script(self):
        source = {"platform_id":"douyin", "url":"https://www.douyin.com/user/MS4wLjABAAAApublictest12345", "browser_limit":5,
                  "unrelated_private_config":"must-not-be-passed"}
        result = {"schema_version":1,"items":[]}

        def execute(command, **kwargs):
            self.assertTrue(kwargs["input"].startswith(b"const collectorOptions = "))
            self.assertNotIn(b"must-not-be-passed", kwargs["input"])
            kwargs["stdout"].write(b"CONTENT_COLLECTOR_RESULT=" + json.dumps(result).encode() + b"\n")
            return SimpleNamespace(returncode=0)

        with patch("opsloop.browser_headlines.Path.is_file", return_value=True), \
                patch("opsloop.browser_headlines.subprocess.run", side_effect=execute):
            payload, _, _ = read_profile({"timeout_seconds":30,"max_feed_bytes":1500000}, source)
        self.assertEqual(json.loads(payload), result)

    def test_browser_errors_store_only_fixed_diagnostics(self):
        for error, expected in (("missing_author", "公开页面缺少可见作者信息"),
                                ("untrusted-provider-detail", "公开页面读取暂停，须检查来源状态"),
                                ({"private": "untrusted-provider-detail"}, "公开页面读取暂停，须检查来源状态")):
            def execute(command, **kwargs):
                payload = json.dumps({"error": error}).encode()
                kwargs["stdout"].write(b"CONTENT_COLLECTOR_RESULT=" + payload + b"\n")
                return SimpleNamespace(returncode=0)

            with self.subTest(error=error), \
                    patch("opsloop.browser_headlines.Path.is_file", return_value=True), \
                    patch("opsloop.browser_headlines.subprocess.run", side_effect=execute):
                with self.assertRaisesRegex(CollectionError, expected):
                    read_headlines({"timeout_seconds":30,"max_feed_bytes":1500000})
