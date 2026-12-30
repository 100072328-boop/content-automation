"""Regression checks for read-only operating metrics and period boundaries."""
from datetime import datetime, timedelta
import importlib.util
from pathlib import Path
import unittest

SPEC = importlib.util.spec_from_file_location(
    "operating_insights", Path(__file__).parents[1] / "实时总看板/operating_insights.py",
)
insights = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(insights)


class OperatingInsightsTest(unittest.TestCase):
    NOW = datetime.fromisoformat("2026-12-30T16:00:00+08:00")

    def test_seven_day_comparison_uses_same_local_end_time(self):
        (start, end), (previous, prior_end) = insights.windows(self.NOW, "7d")
        self.assertEqual("2026-12-24T00:00:00+08:00", start.isoformat())
        self.assertEqual(end - timedelta(days=7), prior_end)
        self.assertEqual(start - timedelta(days=7), previous)

    def test_replacement_fulfills_original_plan_and_unknown_publish_is_separate(self):
        stamp = self.NOW - timedelta(hours=1)
        archive = [{"work": "replacement", "publishedAt": stamp.isoformat()}]
        jobs = [
            {"job_id": "blocked", "starts_at": stamp.isoformat(), "status": "BLOCKED"},
            {"job_id": "replacement", "starts_at": stamp.isoformat(), "status": "VERIFIED_PUBLIC", "replaces": "blocked"},
            {"job_id": "older", "starts_at": (stamp - timedelta(days=2)).isoformat(),
             "attempted_at": (stamp - timedelta(days=2)).isoformat(), "status": "UNKNOWN", "submitted": True},
        ]
        snapshot = {"stages": [{"id": "publish", "publicationHistory": jobs}],
                    "sources": [{"id": "publish", "state": "ok"}], "publishedArchive": archive}
        period, _ = insights.windows(self.NOW, "today")
        result = insights.period_results(snapshot, *period, closed=False)
        self.assertIsNone(result["published"])
        self.assertEqual(1, result["knownPublished"])
        self.assertEqual(1, result["unverified"])
        self.assertEqual(1, result["plans"])
        self.assertEqual(100, result["completion"])

    def test_missing_or_unrelated_account_snapshot_is_not_a_comparable_prior(self):
        (start, end), (prior, prior_end) = insights.windows(self.NOW, "today")
        metric = {"metric_key": "account_impression", "metric_value": 12, "definition_version": "a",
                  "native_field_id": "impressions", "availability_status": "AVAILABLE", "unit": "次"}
        current = {"object_type": "ACCOUNT", "platform": "xiaohongshu", "account_id": "account-a",
                   "platform_timezone": "Asia/Shanghai", "organic_paid_scope": "ORGANIC",
                   "window_rule_version": "v1", "window_start": start.isoformat(),
                   "window_end": end.isoformat(), "metrics": [metric], "snapshot_ref": "current"}
        other = dict(current, snapshot_ref="prior", account_id="account-b",
                     window_start=prior.isoformat(), window_end=prior_end.isoformat())
        [row] = insights.comparable_account_metrics([current, other], start, end, (prior, prior_end))
        self.assertIsNone(row["prior"])
        self.assertEqual(12, row["value"])
        other["account_id"] = current["account_id"]
        [row] = insights.comparable_account_metrics([current, other], start, end, (prior, prior_end))
        self.assertEqual(12, row["prior"])
        current["window_end"] = (end - timedelta(hours=1)).isoformat()
        [row] = insights.comparable_account_metrics([current, other], start, end, (prior, prior_end))
        self.assertIsNone(row["prior"])
        other["window_end"] = (prior_end - timedelta(hours=1)).isoformat()
        [row] = insights.comparable_account_metrics([current, other], start, end, (prior, prior_end))
        self.assertEqual(12, row["prior"])
        self.assertEqual(current["window_end"], row["end"])
        self.assertEqual([], insights.comparable_account_metrics(
            [current, other], start, end, (prior, prior_end), closed=True))
