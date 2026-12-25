import contextlib
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock

from opsloop import project_control, xhs_creator_metrics as xcm
from opsloop.metric_import import MetricError

ROOT = Path(__file__).resolve().parents[1]
NOW = "2026-12-19T12:00:00+08:00"
NOTICE = (
    "页面仅显示MM-DD；年份按2026-12-19推断；"
    "时区、统计边界和曝光口径未验证；"
    "来源为创作者后台页面可见内容，不是官方授权指标接口。"
)

METRICS_7D = {
    "曝光数": "1,527",
    "观看数": "149",
    "封面点击率": "9.8%",
    "视频完播率": "0%",
    "点赞数": "11",
    "评论数": "6",
    "收藏数": "9",
    "分享数": "1",
    "净涨粉": "3",
    "新增关注": "3",
    "取消关注": "0",
    "主页访客": "21",
}
METRICS_30D = {
    "曝光数": "4,459",
    "观看数": "457",
    "封面点击率": "10.4%",
    "视频完播率": "0%",
    "点赞数": "27",
    "评论数": "34",
    "收藏数": "13",
    "分享数": "1",
    "净涨粉": "14",
    "新增关注": "14",
    "取消关注": "0",
    "主页访客": "75",
}


def period_7d(**overrides):
    value = {
        "period_label": "近7日",
        "period_days": 7,
        "window_start": "2026-12-12",
        "window_end": "2026-12-18",
        "window_display": "12-12 至 12-18",
        "metrics": dict(METRICS_7D),
    }
    value.update(overrides)
    return value


def period_30d(**overrides):
    value = {
        "period_label": "近30日",
        "period_days": 30,
        "window_start": "2026-11-19",
        "window_end": "2026-12-18",
        "window_display": "11-19 至 12-18",
        "metrics": dict(METRICS_30D),
    }
    value.update(overrides)
    return value


def page_observation(periods=None):
    return {
        "page_scope": "creator_platform_home_account_overview",
        "page_notice": NOTICE,
        "periods": periods if periods is not None else [period_7d(), period_30d()],
    }


def metric_map(item):
    return {metric["native_name"]: metric for metric in item["metrics"]}


class XhsCreatorPageObservationTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.observation = page_observation()
        self.db_path = self.root / xcm.OBSERVATION_DB
        self.standard_path = self.root / xcm.STANDARD_METRIC_DB

    def test_native_note_export_preserves_notice_and_uses_actual_headers(self):
        from xml.etree import ElementTree as ET
        sheet = ET.fromstring(f"""
            <worksheet xmlns="{xcm.SPREADSHEET_NS}"><sheetData>
              <row r="1"><c r="A1" t="inlineStr"><is><t>最多导出排序后前1000条笔记</t></is></c></row>
              <row r="2">
                <c r="A2" t="inlineStr"><is><t>笔记标题</t></is></c>
                <c r="B2" t="inlineStr"><is><t>首次发布时间</t></is></c>
                <c r="C2" t="inlineStr"><is><t>体裁</t></is></c>
                <c r="D2" t="inlineStr"><is><t>曝光</t></is></c>
              </row>
              <row r="3">
                <c r="A3" t="inlineStr"><is><t>测试笔记</t></is></c>
                <c r="D3" t="n"><v>21</v></c>
              </row>
            </sheetData></worksheet>""")
        result = xcm._parse_sheet(sheet, shared_strings=[], name="Sheet1", sheet_index=1)
        self.assertEqual(result["header_row_index"], 2)
        self.assertEqual(result["headers"], ["笔记标题", "首次发布时间", "体裁", "曝光"])
        self.assertEqual(result["data_row_count"], 1)
        self.assertEqual(result["preamble_rows"][0]["row_index"], 1)
        self.assertEqual(result["rows"][0]["cells"][1]["header"], "曝光")

    def test_note_observations_at_distinct_times_remain_independent(self):
        observation = {"content_id": "note123", "title": "测试笔记", "published_at": "2026-12-18T15:00:00+08:00",
                       "captured_at": "2026-12-19T10:00:00+08:00", "target_window": "24h", "metrics": {"曝光": 20}}
        # Simulate evidence imported before capture time became part of the business key.
        legacy = xcm._prepare_note_spec(self.root.resolve(), observation, account_id="YoSoAi",
                                        account_binding_status="CALLER_SUPPLIED_UNVERIFIED", now_dt=xcm._now(NOW))
        key = legacy["legacy_business_key"]
        identity = xcm._evidence_id(legacy["source_type"], key, legacy["evidence_sha256"])
        legacy.update(business_key=key, evidence_id=identity)
        legacy["result"].update(business_key=key, evidence_id=identity)
        first = xcm._store_specs(self.root.resolve(), [legacy], None)[0]
        self.assertEqual(first["window_status"], "NOT_YET_DUE")
        replay = xcm.observe_note(self.root, observation, account_id="YoSoAi", now=NOW)
        self.assertTrue(replay["idempotent"])
        self.assertEqual(replay["evidence_id"], identity)
        later = dict(observation, captured_at="2026-12-19T15:05:00+08:00", metrics={"曝光": 32})
        second = xcm.observe_note(self.root, later, account_id="YoSoAi", now="2026-12-19T15:06:00+08:00")
        self.assertEqual(second["status"], "RECORDED")
        self.assertNotEqual(first["business_key"], second["business_key"])
        self.assertFalse(second["production_eligible"])
        conflict = xcm.observe_note(self.root, dict(later, metrics={"曝光": 33}), account_id="YoSoAi", now="2026-12-19T15:06:00+08:00")
        self.assertEqual(conflict["status"], "QUARANTINED")
        self.assertEqual(xcm.status(self.root)["counts"], {"evidence": 2, "quarantine": 1})

    def test_import_page_records_two_restricted_periods(self):
        result = xcm.import_page(
            self.root, self.observation, account_id="YoSoAi", now=NOW
        )
        self.assertEqual(result["status"], "RECORDED")
        self.assertTrue(result["written"])
        self.assertEqual(result["source_type"], "XHS_CREATOR_PAGE_OBSERVATION")
        self.assertEqual(result["platform"], "xiaohongshu")
        self.assertEqual(result["project_id"], "ai-b2b-pilot")
        self.assertEqual(result["account_id"], "YoSoAi")
        self.assertFalse(result["production_eligible"])
        self.assertFalse(result["authorized_export"])
        self.assertEqual(result["organic_paid_scope"], "UNKNOWN")
        self.assertEqual(result["comparability"], "NOT_COMPARABLE")
        self.assertTrue(result["restricted_observation"])
        self.assertFalse(result["mapped_to_standard_snapshot"])
        self.assertEqual(len(result["items"]), 2)

        expected_windows = [
            ("近7日", 7, "2026-12-12", "2026-12-18", "12-12 至 12-18", METRICS_7D),
            ("近30日", 30, "2026-11-19", "2026-12-18", "11-19 至 12-18", METRICS_30D),
        ]
        required_reasons = {
            "RESTRICTED_CREATOR_OBSERVATION",
            "NOT_AUTHORIZED_EXPORT",
            "NOT_PRODUCTION_ELIGIBLE",
            "ORGANIC_PAID_SCOPE_UNKNOWN",
            "PRODUCTION_DICTIONARY_NOT_APPROVED",
            "M3_NOT_ACCEPTED",
            "NO_STANDARD_METRIC_SNAPSHOT",
            "RESTRICTED_CREATOR_BACKEND_PAGE_OBSERVATION",
            "IMPRESSION_DEFINITION_UNVERIFIED",
            "TIMEZONE_UNVERIFIED",
            "STATISTICAL_BOUNDARY_UNVERIFIED",
            "PERIOD_SUMMARY_NOT_SINGLE_CONTENT_WINDOW",
        }
        required_quality = {
            "ORGANIC_PAID_SCOPE_UNKNOWN",
            "IMPRESSION_DEFINITION_UNVERIFIED",
            "TIMEZONE_UNVERIFIED",
            "STATISTICAL_BOUNDARY_UNVERIFIED",
            "PERIOD_SUMMARY_NOT_SINGLE_CONTENT_WINDOW",
            "NATIVE_PAGE_FIELDS_UNMAPPED",
        }
        for item, (label, days, start, end, display, metrics) in zip(
            result["items"], expected_windows
        ):
            self.assertEqual(item["status"], "RECORDED")
            self.assertTrue(item["written"])
            self.assertFalse(item["idempotent"])
            self.assertEqual(item["source_type"], "XHS_CREATOR_PAGE_OBSERVATION")
            self.assertEqual(item["account_id"], "YoSoAi")
            self.assertEqual(item["object_id"], "YoSoAi")
            self.assertEqual(item["object_type"], "ACCOUNT")
            self.assertEqual(item["account_binding_status"], "CALLER_SUPPLIED_UNVERIFIED")
            self.assertEqual(item["task_status"], "RESTRICTED_OBSERVATION")
            self.assertEqual(item["window_status"], "UNVERIFIED")
            self.assertEqual(item["window_match"], "UNVERIFIED")
            self.assertEqual(item["comparability"], "NOT_COMPARABLE")
            self.assertFalse(item["production_eligible"])
            self.assertFalse(item["authorized_export"])
            self.assertEqual(item["organic_paid_scope"], "UNKNOWN")
            self.assertFalse(item["mapped_to_standard_snapshot"])
            self.assertFalse(item["standard_metric_snapshot_written"])
            self.assertTrue(item["sensitive_content_excluded"])
            self.assertEqual(item["timezone_status"], "UNVERIFIED")
            self.assertEqual(item["statistical_boundary_status"], "UNVERIFIED")
            self.assertEqual(item["impression_definition_status"], "UNVERIFIED")
            self.assertEqual(item["period_label"], label)
            self.assertEqual(item["period_days"], days)
            self.assertEqual(item["window_start"], start)
            self.assertEqual(item["window_end"], end)
            self.assertEqual(item["window_display"], display)
            self.assertEqual(item["calculated_inclusive_days"], days)
            self.assertTrue(item["period_days_match_dates"])
            self.assertEqual(item["page_scope"], "creator_platform_home_account_overview")
            self.assertEqual(item["page_notice"], NOTICE)
            self.assertEqual(item["captured_at"], NOW)
            self.assertTrue(required_reasons <= set(item["restriction_reasons"]))
            self.assertNotIn("ACCOUNT_BINDING_UNVERIFIED", item["restriction_reasons"])
            self.assertTrue(required_quality <= set(item["quality_flags"]))
            self.assertEqual(len(item["metrics"]), 12)
            self.assertEqual(
                {metric["native_name"] for metric in item["metrics"]}, set(metrics)
            )
            for metric in item["metrics"]:
                self.assertEqual(metric["mapping_status"], "UNMAPPED_REQUIRES_M0")
                self.assertIsNone(metric["mapped_metric_key"])
                self.assertFalse(metric["unavailable"])
                self.assertEqual(
                    metric["raw_display_value"], metrics[metric["native_name"]]
                )
                self.assertEqual(
                    metric["display_text"], metrics[metric["native_name"]]
                )
            by_name = metric_map(item)
            self.assertEqual(by_name["曝光数"]["numeric_hint"], float(metrics["曝光数"].replace(",", "")))
            self.assertIsNone(by_name["曝光数"]["display_suffix"])
            self.assertEqual(by_name["封面点击率"]["display_suffix"], "%")
            self.assertAlmostEqual(by_name["封面点击率"]["numeric_hint"], float(metrics["封面点击率"].rstrip("%")))
            self.assertEqual(by_name["视频完播率"]["display_suffix"], "%")
            self.assertEqual(by_name["视频完播率"]["numeric_hint"], 0.0)

        self.assertNotEqual(result["items"][0]["evidence_id"], result["items"][1]["evidence_id"])
        self.assertNotEqual(result["items"][0]["business_key"], result["items"][1]["business_key"])
        self.assertTrue(self.db_path.exists())
        self.assertFalse(self.standard_path.exists())
        self.assertFalse((self.root / "data/metric-import").exists())

        status = xcm.status(self.root)
        self.assertTrue(status["database_exists"])
        self.assertTrue(status["schema_ready"])
        self.assertEqual(status["counts"], {"evidence": 2, "quarantine": 0})
        self.assertEqual(status["by_source_type"], {"XHS_CREATOR_PAGE_OBSERVATION": 2})
        self.assertFalse(status["production_ready"])
        self.assertFalse(status["production_eligible"])
        self.assertFalse(status["authorized_export"])
        self.assertTrue(status["restricted_observation_only"])
        self.assertFalse(status["writes_standard_metric_database"])
        self.assertEqual(status["database_path"], "data/metric-observation/observation.db")
        self.assertEqual(status["standard_metric_store"], "data/metric-import/metrics.db")
        self.assertEqual(
            status["blocking_conditions"],
            [
                "OFFICIAL_DATA_PERMISSION_NOT_GRANTED",
                "PRODUCTION_DICTIONARY_NOT_APPROVED",
                "ACCOUNT_BINDING_ABSENT",
                "VERIFIED_PUBLIC_RECEIPT_MISSING",
                "M3_NOT_ACCEPTED",
            ],
        )
        self.assertEqual(status["latest"]["source_type"], "XHS_CREATOR_PAGE_OBSERVATION")
        self.assertEqual(status["latest"]["task_status"], "RESTRICTED_OBSERVATION")
        self.assertEqual(status["latest"]["window_status"], "UNVERIFIED")

        stored = xcm.evidence(self.root)
        self.assertEqual(stored["count"], 2)
        self.assertFalse(stored["production_eligible"])
        self.assertFalse(stored["authorized_export"])
        for item in stored["items"]:
            self.assertEqual(item["storage_status"], "STORED")
            self.assertFalse(item["production_eligible"])
            self.assertFalse(item["authorized_export"])
            self.assertEqual(item["organic_paid_scope"], "UNKNOWN")
            self.assertEqual(item["comparability"], "NOT_COMPARABLE")
            self.assertEqual(item["task_status"], "RESTRICTED_OBSERVATION")
            self.assertEqual(item["window_status"], "UNVERIFIED")
            self.assertEqual(item["account_binding_status"], "CALLER_SUPPLIED_UNVERIFIED")
            self.assertIn("payload", item)
            self.assertEqual(item["payload"]["source_type"], "XHS_CREATOR_PAGE_OBSERVATION")
        first = metric_map(stored["items"][0])
        self.assertEqual(first["曝光数"]["raw_display_value"], "1,527")
        second = metric_map(stored["items"][1])
        self.assertEqual(second["曝光数"]["raw_display_value"], "4,459")

        quarantined = xcm.quarantine(self.root)
        self.assertTrue(quarantined["exists"])
        self.assertEqual(quarantined["count"], 0)
        self.assertEqual(quarantined["items"], [])
        self.assertFalse(quarantined["production_eligible"])
        self.assertFalse(quarantined["authorized_export"])

        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.db_path.stat().st_mode), 0o600)
            self.assertEqual(
                stat.S_IMODE(self.db_path.parent.stat().st_mode), 0o700
            )

    def test_note_with_public_receipt_clears_missing_receipt_only(self):
        receipts = self.root / xcm.RECEIPTS
        receipts.mkdir(parents=True)
        receipt = {
            "schema_version": "1.0", "environment": "production", "project_id": xcm.PROJECT,
            "publication_status": "VERIFIED_PUBLIC", "platform": xcm.PLATFORM, "account_id": "YoSoAi",
            "publish_job_id": "job-test", "receipt_ref": "receipt-test@1", "content_ref": "content-test@1",
            "platform_content_id": "note123", "public_evidence_ref": "evidence-test@1",
            "verified_at": "2026-12-18T16:00:00+08:00", "published_at": None,
            "package_manifest": "交付/W1/成品清单.json", "package_sha256": "a" * 64,
        }
        (receipts / "note.json").write_text(json.dumps(receipt), encoding="utf-8")
        observation = {"content_id": "note123", "title": "测试笔记", "published_at": "2026-12-18T15:00:00+08:00",
                       "captured_at": "2026-12-19T10:00:00+08:00", "target_window": "24h", "metrics": {"曝光": 20}}
        expected = xcm.status(self.root)["blocking_conditions"]
        xcm.observe_note(self.root, observation, account_id="YoSoAi", now=NOW)
        status = xcm.status(self.root)
        self.assertEqual(status["restricted_note_observations"]["matched_public_receipts"], 1)
        self.assertEqual(status["blocking_conditions"],
                         [condition for condition in expected if condition != "VERIFIED_PUBLIC_RECEIPT_MISSING"])
        self.assertFalse(status["production_ready"])
        self.assertFalse(self.standard_path.exists())


    def test_unbound_account_is_recorded_as_unbound(self):
        result = xcm.import_page(
            self.root, page_observation([period_7d()]), now=NOW
        )
        self.assertEqual(result["account_id"], "UNBOUND")
        item = result["items"][0]
        self.assertEqual(item["account_id"], "UNBOUND")
        self.assertEqual(item["object_id"], "UNBOUND")
        self.assertEqual(item["account_binding_status"], "UNBOUND")
        self.assertIn("ACCOUNT_BINDING_UNVERIFIED", item["restriction_reasons"])
        self.assertEqual(item["task_status"], "RESTRICTED_OBSERVATION")
        self.assertEqual(item["window_status"], "UNVERIFIED")
        self.assertFalse(item["production_eligible"])
        self.assertFalse(item["authorized_export"])
        for metric in item["metrics"]:
            self.assertEqual(metric["mapping_status"], "UNMAPPED_REQUIRES_M0")

    def test_invalid_account_id_rejected_before_any_write(self):
        for bad in ("远朔", "Yo SoAi", "../yosai"):
            with self.subTest(account_id=bad):
                with self.assertRaises(MetricError) as caught:
                    xcm.import_page(
                        self.root, self.observation, account_id=bad, now=NOW
                    )
                self.assertEqual(caught.exception.code, "METRIC_ACCOUNT_ID_INVALID")
                self.assertFalse(self.db_path.exists())
                self.assertFalse(self.standard_path.exists())

    def test_repeat_import_is_idempotent(self):
        first = xcm.import_page(
            self.root, page_observation(), account_id="YoSoAi", now=NOW
        )
        second = xcm.import_page(
            self.root, page_observation(), account_id="YoSoAi", now="2026-12-19T13:00:00+08:00"
        )
        self.assertTrue(first["written"])
        self.assertFalse(second["written"])
        self.assertEqual(second["status"], "RECORDED")
        self.assertEqual(len(second["items"]), 2)
        for before, after in zip(first["items"], second["items"]):
            self.assertFalse(after["written"])
            self.assertTrue(after["idempotent"])
            self.assertEqual(after["storage_status"], "ALREADY_RECORDED")
            self.assertEqual(after["evidence_id"], before["evidence_id"])
            self.assertEqual(after["evidence_sha256"], before["evidence_sha256"])
            self.assertEqual(after["task_status"], "RESTRICTED_OBSERVATION")
            self.assertEqual(after["window_status"], "UNVERIFIED")
            self.assertFalse(after["production_eligible"])
            self.assertFalse(after["authorized_export"])
        status = xcm.status(self.root)
        self.assertEqual(status["counts"], {"evidence": 2, "quarantine": 0})
        self.assertEqual(xcm.quarantine(self.root)["count"], 0)

    def test_conflicting_values_are_quarantined_without_overwriting(self):
        original = period_7d()
        first = xcm.import_page(self.root, original, account_id="YoSoAi", now=NOW)
        self.assertEqual(first["status"], "RECORDED")
        self.assertTrue(first["written"])

        changed_metrics = dict(METRICS_7D)
        changed_metrics["曝光数"] = "1,600"
        conflicting = period_7d(metrics=changed_metrics)
        second = xcm.import_page(
            self.root, conflicting, account_id="YoSoAi", now="2026-12-19T14:00:00+08:00"
        )
        self.assertEqual(second["status"], "QUARANTINED")
        self.assertEqual(second["storage_status"], "QUARANTINED")
        self.assertTrue(second["written"])
        self.assertFalse(second["idempotent"])
        self.assertEqual(second["reason"], "METRIC_REVISION_CONFLICT")
        self.assertEqual(second["task_status"], "PENDING_VERIFICATION")
        self.assertEqual(second["window_status"], "PENDING_VERIFICATION")
        self.assertEqual(second["existing_evidence_id"], first["evidence_id"])
        self.assertEqual(second["existing_evidence_sha256"], first["evidence_sha256"])
        self.assertEqual(second["incoming_evidence_sha256"], second["evidence_sha256"])
        self.assertNotEqual(second["evidence_sha256"], first["evidence_sha256"])
        self.assertTrue(second["quarantine_id"].startswith("xhs_q_"))
        self.assertIn("METRIC_REVISION_CONFLICT", second["restriction_reasons"])
        self.assertIn("METRIC_REVISION_CONFLICT", second["quality_flags"])
        self.assertFalse(second["production_eligible"])
        self.assertFalse(second["authorized_export"])

        self.assertEqual(xcm.status(self.root)["counts"], {"evidence": 1, "quarantine": 1})
        stored = xcm.evidence(self.root)
        self.assertEqual(stored["count"], 1)
        self.assertEqual(stored["items"][0]["evidence_id"], first["evidence_id"])
        self.assertEqual(
            metric_map(stored["items"][0])["曝光数"]["raw_display_value"], "1,527"
        )
        quarantined = xcm.quarantine(self.root)
        self.assertEqual(quarantined["count"], 1)
        held = quarantined["items"][0]
        self.assertEqual(held["status"], "QUARANTINED")
        self.assertEqual(held["reason"], "METRIC_REVISION_CONFLICT")
        self.assertEqual(held["existing_evidence_id"], first["evidence_id"])
        self.assertEqual(held["incoming_evidence_sha256"], second["evidence_sha256"])
        self.assertEqual(metric_map(held)["曝光数"]["raw_display_value"], "1,600")

        repeat = xcm.import_page(
            self.root, conflicting, account_id="YoSoAi", now="2026-12-19T15:00:00+08:00"
        )
        self.assertEqual(repeat["status"], "QUARANTINED")
        self.assertFalse(repeat["written"])
        self.assertTrue(repeat["idempotent"])
        self.assertEqual(repeat["storage_status"], "ALREADY_QUARANTINED")
        self.assertEqual(repeat["quarantine_id"], second["quarantine_id"])
        self.assertEqual(xcm.status(self.root)["counts"], {"evidence": 1, "quarantine": 1})

        again = xcm.import_page(self.root, original, account_id="YoSoAi", now=NOW)
        self.assertFalse(again["written"])
        self.assertTrue(again["idempotent"])
        self.assertEqual(again["evidence_id"], first["evidence_id"])
        self.assertEqual(xcm.status(self.root)["counts"], {"evidence": 1, "quarantine": 1})

    def test_period_days_mismatch_rejected(self):
        bad = period_7d(window_start="2026-12-01", window_end="2026-12-18")
        with self.assertRaises(MetricError) as caught:
            xcm.import_page(self.root, page_observation([bad]), now=NOW)
        self.assertEqual(caught.exception.code, "METRIC_PAGE_PERIOD_INVALID")
        self.assertFalse(self.db_path.exists())
        self.assertFalse(self.standard_path.exists())

    def test_paused_project_does_not_write(self):
        gate = project_control.ProjectGate(self.root)
        gate.save("paused")
        paused = xcm.import_page(
            self.root, self.observation, account_id="YoSoAi", now=NOW
        )
        self.assertEqual(paused["status"], "PAUSED")
        self.assertEqual(paused["code"], "METRIC_PROJECT_PAUSED")
        self.assertFalse(paused["written"])
        self.assertFalse(paused["production_eligible"])
        self.assertFalse(paused["authorized_export"])
        self.assertEqual(paused["reasons"], ["METRIC_PROJECT_PAUSED"])
        self.assertFalse(paused["database_exists"])
        self.assertFalse(self.db_path.exists())

        gate.save("running")
        recorded = xcm.import_page(
            self.root, self.observation, account_id="YoSoAi", now=NOW
        )
        self.assertEqual(recorded["status"], "RECORDED")
        self.assertEqual(xcm.status(self.root)["counts"], {"evidence": 2, "quarantine": 0})

        gate.save("paused")
        extra = page_observation(
            [
                period_7d(
                    period_label="近90日",
                    period_days=90,
                    window_start="2026-09-20",
                    window_end="2026-12-18",
                )
            ]
        )
        blocked = xcm.import_page(self.root, extra, account_id="YoSoAi", now=NOW)
        self.assertEqual(blocked["status"], "PAUSED")
        self.assertFalse(blocked["written"])
        self.assertTrue(blocked["database_exists"])
        self.assertEqual(xcm.status(self.root)["counts"], {"evidence": 2, "quarantine": 0})
        self.assertFalse(self.standard_path.exists())

    def test_standard_metric_database_path_forbidden(self):
        with self.assertRaises(MetricError) as caught:
            xcm.import_page(
                self.root,
                page_observation([period_7d()]),
                account_id="YoSoAi",
                now=NOW,
                db_path="data/metric-import/metrics.db",
            )
        self.assertEqual(caught.exception.code, "METRIC_STANDARD_DB_FORBIDDEN")
        self.assertFalse(self.standard_path.exists())
        self.assertFalse((self.root / "data/metric-import").exists())

        with self.assertRaises(MetricError) as escaped:
            xcm.import_page(
                self.root,
                page_observation([period_7d()]),
                account_id="YoSoAi",
                now=NOW,
                db_path="../escape/metrics.db",
            )
        self.assertEqual(escaped.exception.code, "METRIC_DB_PATH_INVALID")
        self.assertFalse((self.root.parent / "escape").exists())

        custom = xcm.import_page(
            self.root,
            page_observation([period_7d()]),
            account_id="YoSoAi",
            now=NOW,
            db_path="data/metric-observation/custom.db",
        )
        self.assertEqual(custom["status"], "RECORDED")
        self.assertTrue((self.root / "data/metric-observation/custom.db").exists())
        self.assertFalse(self.db_path.exists())
        self.assertFalse(self.standard_path.exists())
        self.assertFalse((self.root / "data/metric-import").exists())
        status = xcm.status(self.root, db_path="data/metric-observation/custom.db")
        self.assertEqual(status["counts"], {"evidence": 1, "quarantine": 0})
        self.assertFalse(status["production_eligible"])
        self.assertFalse(status["writes_standard_metric_database"])

    def test_cli_import_and_status_roundtrip(self):
        payload = json.dumps(self.observation, ensure_ascii=False).encode("utf-8")

        class FakeStdin:
            def __init__(self, data):
                self.buffer = io.BytesIO(data)

        stdout = io.StringIO()
        with mock.patch.object(sys, "stdin", FakeStdin(payload)), contextlib.redirect_stdout(stdout):
            code = xcm.main(
                [
                    "import-page",
                    "--root",
                    str(self.root),
                    "--input",
                    "-",
                    "--account-id",
                    "YoSoAi",
                    "--now",
                    NOW,
                    "--json",
                ]
            )
        self.assertEqual(code, 0)
        imported = json.loads(stdout.getvalue())
        self.assertEqual(imported["status"], "RECORDED")
        self.assertEqual(len(imported["items"]), 2)
        self.assertFalse(imported["production_eligible"])
        self.assertFalse(imported["authorized_export"])
        self.assertEqual(imported["comparability"], "NOT_COMPARABLE")

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = xcm.main(["status", "--root", str(self.root), "--json"])
        self.assertEqual(code, 0)
        status = json.loads(stdout.getvalue())
        self.assertEqual(status["counts"], {"evidence": 2, "quarantine": 0})
        self.assertEqual(status["by_source_type"], {"XHS_CREATOR_PAGE_OBSERVATION": 2})
        self.assertFalse(status["production_eligible"])
        self.assertFalse(status["authorized_export"])
        self.assertFalse(self.standard_path.exists())


if __name__ == "__main__":
    unittest.main()
