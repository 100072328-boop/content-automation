import copy
import importlib.util
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from PIL import Image

from opsloop import publication
from opsloop import wechat_weekly as weekly
from opsloop import wechat_weekly_versions as weekly_versions


ISSUE_ID = "ai-b2b-pilot-wechat-2026-12-14"
AI_DISCLOSURE = "本文使用 AI 辅助研究与写作。"
SOURCE_URL = "https://example.com/source"


def valid_body(extra=""):
    return (
        "<p>正文" + extra + "</p>"
        "<hr><p>资料归因</p><p>发布机构 · 2026-12-21</p>"
    )


def write_png(path, color=(20, 100, 140), size=(64, 64)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, format="PNG")


def write_visual_pair(root, order, color=None):
    cover = root / f"c03-cover-{order}.png"
    square = root / f"c03-square-{order}.png"
    write_png(cover, color or (37 + 15 * order, 99, 235), size=(900, 383))
    with Image.open(cover) as image:
        image.crop((258, 0, 641, 383)).save(square, format="PNG")
    return cover, square


class WeeklyRuleTests(unittest.TestCase):
    def setUp(self):
        self.config = weekly.read(weekly.ROOT / weekly.CONFIG)

    def test_model_regenerates_invalid_json_once_and_audits_both_replies(self):
        first_reply = '{"candidates":]}'
        for second_reply in ('{"candidates":[]}', '[]'):
            with self.subTest(second_reply=second_reply), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                weekly.write_json(root / weekly.CONFIG, self.config)
                with patch.object(weekly, "ROOT", root), patch.object(
                    weekly.subprocess, "run", side_effect=[
                        CompletedProcess([], 0, stdout=first_reply),
                        CompletedProcess([], 0, stdout=second_reply),
                    ],
                ) as run:
                    if second_reply == '[]':
                        with self.assertRaisesRegex(RuntimeError, "连续两次返回无效 JSON"):
                            weekly.model("C02 策划 Bot", "生成候选", {"evidence": ["fixture"]})
                    else:
                        self.assertEqual(
                            weekly.model("C02 策划 Bot", "生成候选", {"evidence": ["fixture"]}),
                            {"candidates": []},
                        )
                self.assertEqual(run.call_count, 2)
                first, second = (call.kwargs["input"] for call in run.call_args_list)
                self.assertTrue(second.startswith(first))
                self.assertIn("重新生成本步骤的完整结果", second)
                records = sorted(
                    (weekly.read(path) for path in (root / weekly.DATA / "model-audit").glob("*.json")),
                    key=lambda record: record["attempt"],
                )
                self.assertEqual([record["attempt"] for record in records], [1, 2])
                self.assertEqual([record["reply"] for record in records], [first_reply, second_reply])
                self.assertTrue(records[0]["parse_error"])
                self.assertEqual(records[1]["parse_error"], "顶层须为 JSON 对象" if second_reply == '[]' else None)

    def article(self, role="main", words=None, title=None, summary="简洁摘要", author=None):
        if words is None:
            words = 800 if role == "main" else 400
        title = title or ("主文标题" if role == "main" else "副文标题")
        author = author if author is not None else self.config["author"]
        first = max(1, words - 1)
        paragraphs = [
            {"heading": "观察", "text": "甲" * first},
            {"heading": "", "text": "乙"},
        ]
        return {
            "title": title,
            "summary": summary,
            "author": author,
            "role": role,
            "paragraphs": paragraphs,
            "word_count": words,
            "revision": 1,
            "candidate_id": "candidate-" + role,
            "score": 90 if role == "main" else 80,
            "cover_line": "周度观察",
            "refs": ["fixture@1"],
        }

    def test_schedule_uses_beijing_natural_week_and_manual_handoff_window(self):
        now = datetime(2026, 12, 21, 1, tzinfo=timezone.utc)
        period = weekly.schedule(now, self.config)
        self.assertEqual(period["issue_id"], ISSUE_ID)
        self.assertEqual(period["week_start"], "2026-12-14T00:00:00+08:00")
        self.assertEqual(period["week_end"], "2026-12-21T00:00:00+08:00")
        self.assertEqual(period["cutoff"], "2026-12-21T09:00:00+08:00")
        self.assertEqual(period["handoff_at"], "2026-12-21T18:00:00+08:00")
        self.assertEqual(period["deadline"], "2026-12-22T18:00:00+08:00")
        preview = weekly.schedule(now, self.config, preview=True)
        self.assertEqual(preview["week_start"], "2026-12-21T00:00:00+08:00")
        self.assertEqual(preview["handoff_at"], "2026-12-28T18:00:00+08:00")

    def test_reset_preserves_published_weekly_issue_and_handoff(self):
        now = datetime(2026, 12, 21, 11, tzinfo=timezone.utc)
        timing = weekly.schedule(now, self.config)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            gate = weekly.project_gate(root)
            gate.save("running", lastResetAt=now.isoformat())
            state_path = root / weekly.DATA / "issues" / timing["issue_id"] / "状态.json"
            for status in ("MANUALLY_PUBLISHED", "MANUAL_HANDOFF_READY", "VERIFIED_PUBLIC", "READY"):
                with self.subTest(status=status):
                    state = {**timing, "reset": None, "status": status}
                    weekly.write_json(state_path, state)
                    previous = state_path.read_bytes()
                    result = weekly.issue_tick(root, self.config, timing, now)
                    if status == "READY":
                        self.assertEqual(result["status"], "PRE_RESET_TASK")
                    else:
                        self.assertEqual(result["status"], status)
                        self.assertEqual(state_path.read_bytes(), previous)

    def test_title_author_and_summary_boundaries(self):
        accepted = self.article(
            title="题" * weekly.TITLE_LIMIT,
            summary="摘" * weekly.SUMMARY_LIMIT,
        )
        weekly.validate_article(accepted, self.config)

        for field, value in (
            ("title", "题" * (weekly.TITLE_LIMIT + 1)),
            ("summary", "摘" * (weekly.SUMMARY_LIMIT + 1)),
        ):
            with self.subTest(field=field):
                invalid = self.article()
                invalid[field] = value
                with self.assertRaises(ValueError):
                    weekly.validate_article(invalid, self.config)

        config = dict(self.config, author="作" * weekly.AUTHOR_LIMIT)
        exact = self.article(author="作" * weekly.AUTHOR_LIMIT)
        weekly.validate_article(exact, config)
        too_long = self.article(author="作" * (weekly.AUTHOR_LIMIT + 1))
        with self.assertRaises(ValueError):
            weekly.validate_article(too_long, config)

    def test_main_and_secondary_word_limits_are_inclusive(self):
        for role, key in (("main", "main_words"), ("secondary", "secondary_words")):
            low, high = self.config[key]
            for words in (low, high):
                with self.subTest(role=role, words=words):
                    weekly.validate_article(self.article(role, words=words), self.config)
            for words in (low - 1, high + 1):
                with self.subTest(role=role, words=words):
                    with self.assertRaises(ValueError):
                        weekly.validate_article(self.article(role, words=words), self.config)

    def test_historical_evidence_hash_and_pre_reset_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "data/b03-reviews"
            captures = ledger / "evidence"
            captures.mkdir(parents=True)
            raw = b"fixture evidence"
            checksum = weekly.sha256(raw).hexdigest()
            (captures / checksum).write_bytes(raw)
            start = datetime(2026, 12, 13, 16, tzinfo=timezone.utc)
            end = datetime(2026, 12, 20, 16, tzinfo=timezone.utc)
            cutoff = datetime(2026, 12, 21, 1, tzinfo=timezone.utc)
            published = "2026-12-15T01:00:00+00:00"
            evidence = {
                "claim_ref": "fixture@1", "status": "verified",
                "use_scope": "external_reference_allowed", "rights_scope": "fact_paraphrase",
                "source_sha256": checksum, "rights_sha256": checksum,
                "source_published_at": published,
            }
            ref = {
                "id": 1, "version": 1, "content_hash": "fixture",
                "source_config_version": "v1", "license_status": "metadata", "source_id": "fixture",
            }
            angle = {
                "project_id": weekly.PROJECT,
                "time_basis": published,
                "publication_precheck": {
                    "status": publication.PASSED,
                    "rules_version": publication.POLICY_VERSION,
                },
                "audience_scope": {"status": "cross_region", "basis": "经合成验证跨地区适用"},
                "formats": ["article"],
                "required_claim_refs": ["fixture@1"],
            }
            record = {
                "status": "approved", "submission_digest": "fixture", "angle": angle,
                "evidence": [evidence], "inputs": [ref], "reviewed_at": published,
            }
            weekly.write_json(ledger / "reviews.json", {"fixture": [record]})
            with sqlite3.connect(root / "data/collector.db") as db:
                db.execute(
                    "CREATE TABLE raw_signals (id INTEGER, project_id TEXT, content_version INTEGER, "
                    "content_hash TEXT, source_config_version TEXT, license_status TEXT, source_id TEXT)"
                )
                db.execute(
                    "INSERT INTO raw_signals VALUES(?,?,?,?,?,?,?)",
                    (1, weekly.PROJECT, 1, "fixture", "v1", "metadata", "fixture"),
                )
            records, excluded = weekly.eligible_records(root, start, end, cutoff, None)
            self.assertEqual(len(records), 1)
            self.assertEqual(excluded, {})
            records, excluded = weekly.eligible_records(root, start, end, cutoff, end)
            self.assertEqual(records, [])
            self.assertEqual(excluded, {"PRE_RESET": 1})
            with sqlite3.connect(root / "data/collector.db") as db:
                db.execute("UPDATE raw_signals SET content_version=2")
            records, excluded = weekly.eligible_records(root, start, end, cutoff, None, archived_records=[record])
            self.assertEqual(records, [])
            self.assertEqual(excluded, {"SOURCE_CHANGED": 1})
            with sqlite3.connect(root / "data/collector.db") as db:
                db.execute("DELETE FROM raw_signals")
            records, excluded = weekly.eligible_records(root, start, end, cutoff, None, archived_records=[record])
            self.assertEqual(records, [record])
            self.assertEqual(excluded, {})
            records, excluded = weekly.eligible_records(root, start, end, cutoff, None)
            self.assertEqual(records, [])
            self.assertEqual(excluded, {"SOURCE_CHANGED": 1})
            (captures / checksum).write_bytes(b"corrupted")
            records, excluded = weekly.eligible_records(root, start, end, cutoff, None, archived_records=[record])
            self.assertEqual(records, [])
            self.assertEqual(excluded, {"EVIDENCE_OR_RIGHTS": 1})

    def test_rendered_body_html_validation_rejects_dangerous_or_incomplete_markup(self):
        weekly.validate_body_html(valid_body())
        weekly.validate_body_html("<p>正文</p><h2>资料归因</h2><p>发布机构 · 2026-12-21</p>")
        invalid = {
            "标签": valid_body().replace("<p>", "<script>alert(1)</script><p>", 1),
            "事件属性": valid_body().replace("<p>", '<p onclick="alert(1)">', 1),
            "危险样式": valid_body().replace("<p>", '<p style="background:url(https://evil.test/x)">', 1),
            "链接标签": f'<a href="{SOURCE_URL}">来源</a><p>正文</p>',
            "href属性": f'<p href="{SOURCE_URL}">正文</p>',
            "裸链接": f"<p>正文 {SOURCE_URL}</p>",
            "实体编码链接": "<p>正文 https&#58;//example.com/source</p>",
            "协议相对链接": "<p>正文 //example.com/source</p>",
            "来源小标题": "<h2>来源</h2><p>正文</p>",
            "参考来源小标题": "<h2>参考来源：</h2><p>正文</p>",
            "AI参与说明": f"<p>{AI_DISCLOSURE}</p>",
        }
        for label, content in invalid.items():
            with self.subTest(label=label):
                with self.assertRaises(ValueError):
                    weekly.validate_body_html(content)

    def test_body_html_strict_character_and_byte_boundaries(self):
        prefix = "<p>"
        suffix = "</p><p>资料归因</p><p>发布机构 · 2026-12-21</p>"

        def by_chars(total):
            size = total - len(prefix) - len(suffix)
            return prefix + ("x" * size) + suffix

        weekly.validate_body_html(by_chars(weekly.BODY_HTML_CHAR_LIMIT - 1))
        with self.assertRaises(ValueError):
            weekly.validate_body_html(by_chars(weekly.BODY_HTML_CHAR_LIMIT))

        target = weekly.BODY_HTML_BYTE_LIMIT
        wrapper_size = len(prefix.encode()) + len(suffix.encode())

        def by_bytes(total):
            return prefix + ("x" * (total - wrapper_size)) + suffix

        with patch.object(weekly, "BODY_HTML_CHAR_LIMIT", target * 2):
            weekly.validate_body_html(by_bytes(target - 1))
            with self.assertRaises(ValueError):
                weekly.validate_body_html(by_bytes(target))

    def test_cover_formats_decoding_and_ten_megabyte_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for extension, image_format in (("png", "PNG"), ("jpg", "JPEG"), ("gif", "GIF"), ("bmp", "BMP")):
                path = root / f"cover.{extension}"
                Image.new("RGB", (32, 32), (10, 80, 120)).save(path, format=image_format)
                weekly.validate_cover(path)

            unsupported = root / "cover.tiff"
            Image.new("RGB", (32, 32)).save(unsupported, format="TIFF")
            with self.assertRaises(ValueError):
                weekly.validate_cover(unsupported)

            damaged = root / "damaged.png"
            damaged.write_bytes(b"not an image")
            with self.assertRaises(ValueError):
                weekly.validate_cover(damaged)

            empty = root / "empty.png"
            empty.write_bytes(b"")
            with self.assertRaises(ValueError):
                weekly.validate_cover(empty)

            exact = root / "exact.png"
            write_png(exact)
            with exact.open("ab") as output:
                output.write(b"\0" * (weekly.COVER_BYTE_LIMIT - exact.stat().st_size))
            self.assertEqual(exact.stat().st_size, weekly.COVER_BYTE_LIMIT)
            weekly.validate_cover(exact)
            with exact.open("ab") as output:
                output.write(b"x")
            with self.assertRaises(ValueError):
                weekly.validate_cover(exact)

    def test_position_order_has_one_main_and_only_valid_secondary_slots(self):
        self.assertEqual(weekly.position_info(1, 3), ("头条", "头条"))
        self.assertEqual(weekly.position_info(2, 3), ("次条", "次条"))
        self.assertEqual(weekly.position_info(3, 3), ("次条-2", "次条-2"))
        with self.assertRaises(ValueError):
            weekly.position_info(4, 3)

    def evidence_records(self):
        return [
            {
                "claim_ref": "fact@1",
                "claim": "来源A指出模型路由影响调用成本",
                "status": "verified",
                "publisher": "来源A",
                "source_url": "https://example.com/a",
                "source_published_at": "2026-12-15T00:00:00+00:00",
                "source_locator": "第一段",
                "rights_conditions": "fact_paraphrase",
            },
            {
                "claim_ref": "fact@2",
                "claim": "来源B指出回退策略影响单位任务支出",
                "status": "verified",
                "publisher": "来源B",
                "source_url": "https://example.com/b",
                "source_published_at": "2026-12-16T00:00:00+00:00",
                "source_locator": "第二段",
                "rights_conditions": "fact_paraphrase",
            },
        ]

    def snapshot(self):
        return {
            "week_start": "2026-12-14T00:00:00+08:00",
            "week_end": "2026-12-21T00:00:00+08:00",
            "cutoff": "2026-12-21T09:00:00+08:00",
            "partial": False,
            "raw_count": 2,
            "unique_origins": 2,
            "sources_without_success": [],
            "records": [
                {
                    "angle": {
                        "title": "模型路由与AI调用成本",
                        "cluster_ref": "cluster-1",
                        "angle": "从调用成本解释模型路由的作用",
                        "audience": "企业技术负责人",
                        "business_question": "企业如何控制模型调用成本",
                        "required_claim_refs": ["fact@1", "fact@2"],
                    },
                    "evidence": self.evidence_records(),
                }
            ],
        }

    def candidate(self, identifier="candidate-1", role="main", **changes):
        item = {
            "id": identifier,
            "role": role,
            "title": "模型路由决定企业AI调用成本",
            "thesis": "企业需要把模型路由纳入成本治理",
            "structure": "机制解释",
            "structure_basis": "面向企业技术负责人，用机制解释结构讲清模型路由与回退逻辑的运作方式",
            "outline": "成本压力；路由机制；治理动作",
            "refs": ["fact@1", "fact@2"],
            "scores": {"evidence": 23, "reader_value": 22, "insight": 21, "relevance": 14, "expression": 9},
            "score_basis": {key: "有具体依据支撑" for key in weekly.DIMENSIONS},
        }
        item.update(changes)
        return item

    def expression_article(self, **changes):
        article = {
            "title": "模型路由决定企业AI调用成本",
            "summary": "模型路由与回退策略共同影响企业调用成本",
            "author": self.config["author"],
            "cover_line": "模型路由与成本治理",
            "structure": "机制解释",
            "structure_basis": "面向企业技术负责人，用机制解释结构讲清模型路由与回退逻辑的运作方式",
            "paragraphs": [
                {"heading": "调用量增长带来成本压力",
                 "text": "企业开始重新评估每次调用的模型选择与回退路径。", "refs": ["fact@1"]},
                {"heading": "路由机制影响实际支出",
                 "text": "请求分配和回退策略共同决定单位任务的实际成本。", "refs": ["fact@2"]},
            ],
            "refs": ["fact@1", "fact@2"],
        }
        article.update(changes)
        return article

    def test_question_detector_does_not_flag_declarative_or_nominal_phrases(self):
        for value in (
            "如何理解市场变化的方法",
            "企业如何评估供应商的报告",
            "企业需要判断交给哪个模型处理。",
        ):
            with self.subTest(value=value):
                self.assertFalse(weekly.is_question_like(value))
        self.assertTrue(weekly.is_question_like("企业有多个 AI 模型时，怎样判断请求该交给谁处理"))

    def test_declarative_article_passes_expression_review(self):
        result = weekly.expression_review(self.expression_article())
        self.assertTrue(result["pass"], result["issues"])
        self.assertEqual(result["question_heading_count"], 0)
        self.assertEqual(result["question_opening_paragraphs"], [])

    def test_question_packaging_is_blocked_for_titles_headings_and_openings(self):
        both_titles = self.expression_article(
            title="企业为什么开始重新评估模型成本",
            cover_line="为什么模型路由决定成本",
        )
        result = weekly.expression_review(both_titles)
        self.assertFalse(result["pass"])
        self.assertIn("标题和封面短标题同时采用疑问句，整篇形成设问式包装", result["issues"])

        headings = self.expression_article(paragraphs=[
            {"heading": "为什么企业开始重新评估成本", "text": "企业开始重新梳理调用结构。", "refs": ["fact@1"]},
            {"heading": "怎样判断模型路由是否有效", "text": "模型路由需要结合时延与命中率评估。", "refs": ["fact@2"]},
        ])
        result = weekly.expression_review(headings)
        self.assertIn("多数或全部小标题采用疑问句，形成固定设问骨架", result["issues"])

        skipped = self.expression_article(paragraphs=[
            {"heading": "成本压力上升", "text": "企业为什么开始重新评估模型成本？", "refs": ["fact@1"]},
            {"heading": "调用结构变化", "text": "任务类型开始按价值和时延分层。", "refs": ["fact@1"]},
            {"heading": "治理方式调整", "text": "模型路由怎样影响实际支出？", "refs": ["fact@2"]},
            {"heading": "落地路径", "text": "团队需要把调用预算与路由策略绑定。", "refs": ["fact@2"]},
        ])
        result = weekly.expression_review(skipped)
        self.assertIn("多个段落反复以设问开头，形成固定句式骨架", result["issues"])

        consecutive = self.expression_article(paragraphs=[
            {"heading": "成本压力上升", "text": "企业为什么开始重新评估模型成本？", "refs": ["fact@1"]},
            {"heading": "模型路由作用", "text": "什么因素决定单位任务的调用支出？", "refs": ["fact@2"]},
        ])
        result = weekly.expression_review(consecutive)
        self.assertIn("连续段落以疑问句开头，形成设问式推进", result["issues"])

    def test_single_question_requires_evidence_backed_answer_in_next_paragraph(self):
        article = self.expression_article(paragraphs=[
            {"heading": "成本压力来自调用量增长",
             "text": "企业为什么会在调用量增长后重新审视模型成本？", "refs": ["fact@1"]},
            {"heading": "模型路由决定实际支出",
             "text": "原因在于不同任务对模型能力与时延的要求差异很大，路由会把请求分配给更合适的模型。",
             "refs": ["fact@2"]},
        ])
        result = weekly.expression_review(article)
        self.assertTrue(result["pass"], result["issues"])

        trailing = copy.deepcopy(article)
        trailing["paragraphs"] = [
            {"heading": "成本压力上升", "text": "企业开始重新评估调用结构。", "refs": ["fact@1"]},
            {"heading": "待解问题", "text": "企业为什么会在调用量增长后重新审视模型成本？", "refs": ["fact@2"]},
        ]
        self.assertIn("单个设问位于末段，缺少紧随其后的回答段落",
                      weekly.expression_review(trailing)["issues"])

        without_refs = copy.deepcopy(article)
        without_refs["paragraphs"][1]["refs"] = []
        self.assertIn("单个设问后的回答段落缺少证据引用",
                      weekly.expression_review(without_refs)["issues"])

        indirect = copy.deepcopy(article)
        indirect["paragraphs"][1]["text"] = "路由策略涉及请求分配与回退顺序，系统会按业务优先级分层处理。"
        self.assertIn("单个设问未被下一段直接回答，仍属悬空设问",
                      weekly.expression_review(indirect)["issues"])

    def test_model_quality_cannot_override_local_expression_failure(self):
        article = self.expression_article(
            title="企业为什么开始重新评估模型成本",
            cover_line="为什么模型路由决定成本",
        )
        model_pass = {
            "pass": True,
            "checks": {key: True for key in ("facts", "insight", "originality", "rights", "risk", "structure")},
            "issues": [],
            "requires_human": False,
        }
        with patch.object(weekly, "model", return_value=model_pass):
            result = weekly.quality(self.snapshot(), {"id": "c1"}, article)
        self.assertFalse(result["pass"])
        self.assertFalse(result["expression_review"]["pass"])
        self.assertTrue(any("疑问句" in issue for issue in result["issues"]))

    def test_quality_receives_rights_provenance_and_respects_human_review(self):
        snapshot = self.snapshot()
        evidence = snapshot["records"][0]["evidence"][0]
        evidence.update(rights_kind="documented_editorial_basis", rights_scope="fact_paraphrase",
                        rights_basis="项目现行事实转述依据", rights_conditions="另有权利方条款需人工核实")
        review = {
            "pass": False,
            "checks": {key: key != "rights" for key in ("facts", "insight", "originality", "rights", "risk", "structure")},
            "issues": ["权利方条款需人工核实"],
            "requires_human": True,
        }
        with patch.object(weekly, "model", return_value=review) as model:
            result = weekly.quality(snapshot, {"id": "c1"}, self.expression_article(refs=[evidence["claim_ref"]]))

        payload = model.call_args.args[2]
        supplied = payload["evidence"][evidence["claim_ref"]]
        for field in ("rights_kind", "rights_scope", "rights_basis", "rights_conditions", "source_url"):
            self.assertEqual(supplied[field], evidence[field])
        self.assertFalse(result["pass"])
        self.assertTrue(result["requires_human"])

    def test_issue_quality_cannot_override_template_question_packaging(self):
        first = self.expression_article(title="企业为什么开始重新评估模型成本")
        second = self.expression_article(
            title="模型路由怎样决定调用成本",
            cover_line="模型路由与成本治理",
        )
        with patch.object(weekly, "model", return_value={"pass": True, "issues": []}):
            result = weekly.check_issue(self.snapshot(), [{"article": first}, {"article": second}], [])
        self.assertFalse(result["pass"])
        self.assertIn("整期标题全部采用疑问句", result["issues"])

    def test_plan_requires_concrete_structure_and_keeps_legacy_contract_compatible(self):
        result = weekly.validate_plan(self.snapshot(), {"candidates": [self.candidate()]}, self.config)
        self.assertEqual(len(result["candidates"]), 1)
        self.assertNotIn("_legacy_plan", result["candidates"][0])

        missing = self.candidate("missing", structure="", structure_basis="")
        with self.assertRaises(ValueError):
            weekly.validate_plan(self.snapshot(), {"candidates": [missing]}, self.config)

        generic = self.candidate("generic", structure_basis="适合读者，提升价值")
        with self.assertRaisesRegex(ValueError, "缺少具体的内容适配依据"):
            weekly.validate_plan(self.snapshot(), {"candidates": [generic]}, self.config)

        legacy = self.candidate("legacy")
        legacy["reader_question"] = "企业如何控制模型调用成本"
        legacy.pop("structure")
        legacy.pop("structure_basis")
        result = weekly.validate_plan(self.snapshot(), {"candidates": [legacy]}, self.config)
        self.assertEqual(len(result["candidates"]), 1)
        self.assertNotIn("_legacy_plan", result["candidates"][0])

        mixed = [
            self.candidate("new"),
            self.candidate("old", role="secondary", title="企业需要明确模型回退顺序",
                           thesis="回退顺序决定高峰时段的交付稳定性",
                           reader_question="企业如何明确模型回退顺序"),
        ]
        mixed[1].pop("structure")
        mixed[1].pop("structure_basis")
        with self.assertRaisesRegex(ValueError, "混用新旧表达契约"):
            weekly.validate_plan(self.snapshot(), {"candidates": mixed}, self.config)

        questions = [
            self.candidate("q1", title="为什么企业开始重新评估模型成本"),
            self.candidate("q2", role="secondary", title="模型路由怎样决定调用成本",
                           thesis="路由策略影响高峰时段的响应成本 "),
        ]
        with self.assertRaisesRegex(ValueError, "全部文章候选均采用疑问式标题"):
            weekly.validate_plan(self.snapshot(), {"candidates": questions}, self.config)

    def test_issue_expression_review_checks_issue_level_sameness(self):
        first = self.expression_article()
        second = self.expression_article(
            title="企业需要明确模型回退顺序",
            cover_line="模型回退与交付稳定",
            structure="机制解释",
            structure_basis="面向企业技术负责人，用机制解释结构讲清高峰时段回退顺序如何影响交付稳定性",
        )
        self.assertTrue(weekly.issue_expression_review([first, second])["pass"])

        generic = [
            {**first, "structure_basis": "适合读者，提升价值"},
            {**second, "structure_basis": "适合读者，提升价值"},
        ]
        result = weekly.issue_expression_review(generic)
        self.assertIn("整期机械套用同一种表达结构，且没有具体的适配依据", result["issues"])

        both_question = [
            {**first, "title": "为什么企业开始重新评估模型成本"},
            {**second, "title": "如何判断模型路由是否有效"},
        ]
        self.assertIn("整期标题全部采用疑问句", weekly.issue_expression_review(both_question)["issues"])

        both_cover_question = [
            {**first, "cover_line": "为什么模型路由决定成本"},
            {**second, "cover_line": "怎样判断模型路由有效"},
        ]
        self.assertIn("整期封面短标题全部采用疑问句",
                      weekly.issue_expression_review(both_cover_question)["issues"])

    def test_weekly_cover_requires_exact_png_dimensions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good = root / "good.png"
            write_png(good, size=weekly.COVER_SIZE)
            weekly.validate_weekly_cover(good)
            small = root / "small.png"
            write_png(small, size=(900, 382))
            with self.assertRaisesRegex(ValueError, "900×383"):
                weekly.validate_weekly_cover(small)
            jpeg = root / "jpeg.png"
            Image.new("RGB", weekly.COVER_SIZE).save(jpeg, format="JPEG")
            with self.assertRaisesRegex(ValueError, "必须是 PNG"):
                weekly.validate_weekly_cover(jpeg)

    def test_render_records_current_policy_and_exact_weekly_cover(self):
        with tempfile.TemporaryDirectory() as tmp:
            issue_dir = Path(tmp) / ISSUE_ID
            issue_dir.mkdir()
            article = self.expression_article(
                summary="模型路由与回退策略共同影响企业调用成本",
                author="远朔科技",
                role="main",
                word_count=800,
                revision=1,
                candidate_id="c1",
                score=90,
                paragraphs=[
                    {"heading": "调用量增长带来成本压力", "text": "甲" * 799, "refs": ["fact@1"]},
                    {"heading": "", "text": "乙", "refs": ["fact@2"]},
                ],
            )
            with self.assertRaisesRegex(ValueError, "必须由 C03 实际制作"):
                weekly.render(issue_dir, self.snapshot(), article, {"pass": True}, 0)
            cover = Path(tmp) / "c03-cover.png"
            write_png(cover, (37, 99, 235), size=weekly.COVER_SIZE)
            provenance = {"visual_delivery_id": "vdel-0123456789abcdef", "visual_review_id": "vreview-test"}
            manifest = weekly.render(issue_dir, self.snapshot(), article, {"pass": True}, 0,
                                     cover_path=cover, provenance=provenance)
            self.assertEqual(manifest["editorial_policy_version"], weekly.EDITORIAL_POLICY_VERSION)
            self.assertEqual(manifest["cover_policy_version"], weekly.COVER_POLICY_VERSION)
            self.assertEqual(manifest["cover_policy_version"], "C03-C05")
            self.assertEqual(manifest["visual_provenance"], provenance)
            folder = issue_dir / manifest["path"]
            weekly.validate_weekly_cover(folder / "封面.png")
            self.assertEqual((folder / "封面.png").read_bytes(), cover.read_bytes())
            weekly.validate_body_html((folder / "正文.html").read_text(encoding="utf-8"))
            for name in ("正文.html", "正文.md", "预览.html"):
                reader_output = (folder / name).read_text(encoding="utf-8")
                self.assertNotIn(SOURCE_URL, reader_output)
                self.assertNotIn(AI_DISCLOSURE, reader_output)
                self.assertNotIn("## 来源", reader_output)
                self.assertNotIn("## 参考来源", reader_output)
            html_output = (folder / "正文.html").read_text(encoding="utf-8")
            self.assertNotIn("<a", html_output)
            self.assertNotIn("href=", html_output)
            self.assertIn("资料归因", html_output)


class WeeklyVisualGateTests(unittest.TestCase):
    """C03 actual artwork + C05 independent review; no C01 auto abstract cover."""

    def setUp(self):
        self.config = weekly.read(weekly.ROOT / weekly.CONFIG)

    def draft_article(self, order):
        words = 800 if order == 1 else 400
        return {
            "title": ("主文标题" if order == 1 else f"副文{order}标题"),
            "summary": "本期核心判断与说明",
            "author": self.config["author"],
            "role": "main" if order == 1 else "secondary",
            "structure": "机制解释" if order == 1 else "操作拆解",
            "structure_basis": "面向企业负责人说明可执行机制",
            "paragraphs": [
                {"heading": "观察", "text": "甲" * (words - 1)},
                {"heading": "", "text": "乙"},
            ],
            "word_count": words, "revision": 1, "candidate_id": f"candidate-{order}",
            "score": 90 if order == 1 else 80, "cover_line": "周度观察",
            "thesis": "本期判断", "refs": ["fact@1"],
        }

    def waiting_issue(self, root, count=2):
        issue_dir = root / weekly.DATA / "issues" / ISSUE_ID
        issue_dir.mkdir(parents=True, exist_ok=True)
        drafts = []
        for order in range(1, count + 1):
            article = self.draft_article(order)
            relative = f"drafts/{weekly.digest(article['candidate_id'])[:16]}/v1.json"
            path = issue_dir / relative
            weekly.write_json(path, {"article": article, "quality": {"pass": True}})
            drafts.append({
                "stage": "draft", "order": order, "article": article, "quality": {"pass": True},
                "candidate_id": article["candidate_id"], "draft_path": relative,
                "draft_sha256": weekly.sha256(path.read_bytes()).hexdigest(),
                "article_sha256": weekly.digest(article),
            })
        fact = {
            "claim_ref": "fact@1", "claim": "可核验事实", "status": "verified",
            "publisher": "发布机构", "source_url": SOURCE_URL,
            "source_published_at": "2026-12-20T09:00:00+08:00",
            "source_locator": "事实定位", "rights_conditions": "公开事实引用",
        }
        snapshot = {
            "issue_id": ISSUE_ID, "week_start": "2026-12-14T00:00:00+08:00",
            "week_end": "2026-12-21T00:00:00+08:00", "cutoff": "2026-12-21T09:00:00+08:00",
            "partial": False, "reset": None, "raw_count": count, "unique_origins": 1,
            "sources_without_success": [],
            "records": [{
                "angle": {"title": "测试角度", "cluster_ref": "cluster@1", "angle": "测试角度",
                          "audience": "企业负责人", "business_question": "如何落地",
                          "required_claim_refs": ["fact@1"]},
                "evidence": [fact],
            } for _ in range(count)],
        }
        state = {
            "issue_id": ISSUE_ID, "week_start": snapshot["week_start"], "week_end": snapshot["week_end"],
            "cutoff": snapshot["cutoff"], "handoff_at": "2026-12-21T18:00:00+08:00",
            "deadline": "2026-12-22T18:00:00+08:00", "reset": None,
            "status": "WAITING_C03_VISUAL", "articles": drafts,
            "issue_quality": {"pass": True}, "created_at": "2026-12-21T09:00:00+08:00",
        }
        weekly.write_json(issue_dir / "素材快照.json", snapshot)
        weekly.write_json(issue_dir / "状态.json", state)
        weekly.write_json(issue_dir / "整期质检.json", {"pass": True})
        weekly.write_json(issue_dir / "视觉制作任务.json",
                          weekly.visual_brief(issue_dir, state, snapshot, drafts, self.config))
        return issue_dir, snapshot, state

    def covers(self, root, count=2, offset=0):
        pairs = [write_visual_pair(root, order, (37 + 15 * order + offset, 99, 235))
                 for order in range(1, count + 1)]
        return ({order: pair[0] for order, pair in enumerate(pairs, 1)},
                {order: pair[1] for order, pair in enumerate(pairs, 1)})

    def review(self, state, verdict="pass"):
        delivery = state["visual_delivery"]
        images = []
        for row in delivery["articles"]:
            for kind, key in (("cover", "cover_sha256"), ("central_square", "crop_sha256")):
                images.append({"order": row["order"], "kind": kind, "sha256": row[key],
                               "opened": True, "verdict": verdict if verdict != "pass" else "pass"})
        return {
            "schema_version": 1, "reviewer_role": "C05", "reviewer": "跨行业内容质检 Bot",
            "issue_id": ISSUE_ID, "delivery_id": delivery["delivery_id"],
            "delivery_manifest_digest": delivery["manifest_digest"],
            "verdict": verdict, "reviewed_at": "2026-12-21T10:00:00+08:00",
            "images": images,
            "issues": [] if verdict == "pass" else ["实际打开后仍需 C03 调整构图"],
        }

    def test_waiting_issue_never_auto_renders_covers_or_hands_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            issue_dir, snapshot, state = self.waiting_issue(root)
            now = datetime(2026, 12, 21, 2, 10, tzinfo=timezone.utc)
            timing = weekly.schedule(now, self.config)
            with patch.object(weekly, "render", side_effect=AssertionError("不得自动生成封面")), \
                    patch.object(weekly, "build_issue", side_effect=AssertionError("不得重跑写作")), \
                    patch.object(weekly, "prepare_handoff", side_effect=AssertionError("不得未复核交接")):
                result = weekly.issue_tick(root, self.config, timing, now)
            self.assertEqual(result["status"], "WAITING_C03_VISUAL")
            self.assertEqual(weekly.read(issue_dir / "状态.json")["status"], "WAITING_C03_VISUAL")
            self.assertFalse(list(issue_dir.glob("article-*")))
            self.assertFalse((issue_dir / "刊期清单.json").exists())
            self.assertFalse((root / weekly.DATA / "handoffs" / ISSUE_ID).exists())

    def test_c03_delivery_is_validated_and_c05_pass_finalizes_with_bound_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            issue_dir, snapshot, state = self.waiting_issue(root)
            covers, crops = self.covers(root)
            with self.assertRaisesRegex(ValueError, "方裁|像素|规格|缺失"):
                weekly.submit_visual_delivery(root, ISSUE_ID, covers, {1: crops[1], 2: covers[2]},
                                              now=datetime(2026, 12, 21, 2, 10, tzinfo=timezone.utc))
            # Missing article, tampered crop pixels and old-state are all rejected.
            bad_crop = root / "bad-square.png"
            Image.new("RGB", (383, 383), (0, 0, 0)).save(bad_crop, format="PNG")
            with self.assertRaisesRegex(ValueError, "像素不一致"):
                weekly.submit_visual_delivery(root, ISSUE_ID, covers, {1: crops[1], 2: bad_crop})
            with self.assertRaises(ValueError):
                weekly.submit_visual_delivery(root, ISSUE_ID, {1: covers[1]}, {1: crops[1]})
            submitted = weekly.submit_visual_delivery(root, ISSUE_ID, covers, crops, work_ref="W999999",
                                                     now=datetime(2026, 12, 21, 2, 11, tzinfo=timezone.utc))
            self.assertEqual(submitted["status"], "WAITING_C05_REVIEW")
            self.assertFalse((issue_dir / "刊期清单.json").exists())
            delivery = submitted["visual_delivery"]
            delivery_dir = issue_dir / "视觉交付" / delivery["delivery_id"]
            self.assertEqual(len(list(delivery_dir.iterdir())), 5)
            original_hashes = {name: weekly.sha256((delivery_dir / name).read_bytes()).hexdigest()
                               for name in ("cover-01.png", "cover-02.png", "square-01.png", "square-02.png")}

            review = self.review(submitted)
            forged = copy.deepcopy(review)
            forged["reviewer_role"] = "C02"
            with self.assertRaisesRegex(ValueError, "C05"):
                weekly.submit_visual_review(root, ISSUE_ID, forged)
            wrong_sha = copy.deepcopy(review)
            wrong_sha["images"][0]["sha256"] = "0" * 64
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                weekly.submit_visual_review(root, ISSUE_ID, wrong_sha)
            unopened = copy.deepcopy(review)
            unopened["images"][0]["opened"] = False
            with self.assertRaisesRegex(ValueError, "实际打开"):
                weekly.submit_visual_review(root, ISSUE_ID, unopened)
            with self.assertRaisesRegex(ValueError, "未覆盖"):
                incomplete = copy.deepcopy(review)
                incomplete["images"] = incomplete["images"][:-1]
                weekly.submit_visual_review(root, ISSUE_ID, incomplete)
            self.assertEqual(weekly.read(issue_dir / "状态.json")["status"], "WAITING_C05_REVIEW")

            final = weekly.submit_visual_review(root, ISSUE_ID, review,
                                                now=datetime(2026, 12, 21, 2, 12, tzinfo=timezone.utc))
            self.assertEqual(final["status"], "READY")
            frozen = weekly.read(issue_dir / "刊期清单.json")
            self.assertEqual(frozen["cover_policy_version"], "C03-C05")
            self.assertEqual(final["package_hash"], weekly.digest(frozen))
            self.assertEqual(len(frozen["articles"]), 2)
            for index, manifest in enumerate(frozen["articles"], 1):
                self.assertEqual(manifest["cover_policy_version"], "C03-C05")
                proof = manifest["visual_provenance"]
                self.assertEqual(proof["visual_delivery_id"], delivery["delivery_id"])
                self.assertEqual(proof["visual_review_id"], final["visual_review"]["review_id"])
                self.assertEqual(proof["cover_sha256"], delivery["articles"][index - 1]["cover_sha256"])
                self.assertTrue(weekly.verify_manifest(issue_dir, manifest))
                self.assertEqual((issue_dir / manifest["path"] / "封面.png").read_bytes(),
                                 (delivery_dir / f"cover-{index:02d}.png").read_bytes())
                self.assertEqual(original_hashes[f"cover-{index:02d}.png"],
                                 weekly.sha256((issue_dir / manifest["path"] / "封面.png").read_bytes()).hexdigest())
            self.assertTrue(weekly.validate_frozen_issue(issue_dir, final, snapshot, self.config))
            # Duplicate delivery of the identical C05 review is idempotent, not a second render.
            again = weekly.submit_visual_review(root, ISSUE_ID, review)
            self.assertEqual(again["package_hash"], final["package_hash"])
            self.assertEqual(weekly.read(issue_dir / "状态.json")["status"], "READY")

    def test_c05_needs_revision_returns_to_c03_and_keeps_rejected_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            issue_dir, snapshot, state = self.waiting_issue(root)
            covers, crops = self.covers(root)
            submitted = weekly.submit_visual_delivery(root, ISSUE_ID, covers, crops)
            old_delivery = submitted["visual_delivery"]["delivery_id"]
            failed = weekly.submit_visual_review(root, ISSUE_ID, self.review(submitted, verdict="needs_revision"),
                                                 now=datetime(2026, 12, 21, 2, 12, tzinfo=timezone.utc))
            self.assertEqual(failed["status"], "WAITING_C03_VISUAL")
            self.assertFalse((issue_dir / "刊期清单.json").exists())
            self.assertTrue((issue_dir / "视觉交付" / old_delivery / "交付清单.json").is_file())
            self.assertEqual(failed["visual_review"]["verdict"], "needs_revision")

            new_covers, new_crops = self.covers(root / "new", offset=100)
            second = weekly.submit_visual_delivery(root, ISSUE_ID, new_covers, new_crops)
            self.assertEqual(second["status"], "WAITING_C05_REVIEW")
            self.assertNotEqual(second["visual_delivery"]["delivery_id"], old_delivery)
            self.assertTrue((issue_dir / "视觉交付" / old_delivery / "交付清单.json").is_file())
            passed = weekly.submit_visual_review(root, ISSUE_ID, self.review(second))
            self.assertEqual(passed["status"], "READY")
            self.assertNotEqual(passed["visual_review"]["review_id"], failed["visual_review"]["review_id"])
            # The old reviewed delivery cannot be presented as the passed version anymore.
            stale = self.review({"visual_delivery": submitted["visual_delivery"]})
            self.assertEqual(stale["delivery_id"], old_delivery)
            with self.assertRaises(ValueError):
                weekly.submit_visual_review(root, ISSUE_ID, stale)

    def test_prepared_handoff_from_c03_c05_flow_uses_new_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config").mkdir()
            weekly.write_json(root / weekly.CONFIG, self.config)
            issue_dir, snapshot, state = self.waiting_issue(root)
            covers, crops = self.covers(root)
            weekly.submit_visual_delivery(root, ISSUE_ID, covers, crops)
            state = weekly.submit_visual_review(root, ISSUE_ID, self.review(weekly.read(issue_dir / "状态.json")))
            # Tie the snapshot to the records the fixture actually declared.
            now = datetime(2026, 12, 21, 2, 20, tzinfo=timezone.utc)
            with patch.object(weekly, "revalidate", return_value={"evidence": []}):
                prepared = weekly.prepare_handoff(root, self.config, issue_dir, state, snapshot, now=now)
            self.assertEqual(prepared["status"], "MANUAL_HANDOFF_READY")
            handoff = root / weekly.DATA / "handoffs" / ISSUE_ID
            manifest = weekly.validate_handoff(handoff)
            self.assertEqual(manifest["cover_policy_version"], "C03-C05")
            self.assertEqual(manifest["cover_policy_version"], weekly.COVER_POLICY_VERSION)
            self.assertTrue(all(item["role"] == "main" for item in manifest["articles"][:1]))

    def test_resume_requires_verified_complete_snapshot_and_keeps_later_resets_effective(self):
        now = datetime(2026, 12, 21, 3, tzinfo=timezone.utc)
        timing = weekly.schedule(now, self.config)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            issue_dir, snapshot, state = self.waiting_issue(root)
            snapshot.update(timing, captured_at=timing["cutoff"])
            state.update(timing, status="PRE_RESET_TASK",
                         visual_brief_sha256=weekly.digest(weekly.read(issue_dir / "视觉制作任务.json")))
            state_path = issue_dir / "状态.json"
            snapshot_path = issue_dir / "素材快照.json"
            weekly.write_json(state_path, state)
            weekly.write_json(snapshot_path, snapshot)
            gate = weekly.project_gate(root)
            gate.save("running", lastResetAt="2026-12-21T02:00:00+00:00")
            with patch.object(weekly, "revalidate", side_effect=ValueError("证据已撤销")):
                with self.assertRaisesRegex(ValueError, "证据已撤销"):
                    weekly.resume_issue(root, self.config, ISSUE_ID, "明确续做本期", now)
            self.assertEqual(weekly.read(state_path), state)
            with patch.object(weekly, "revalidate", return_value={"evidence": []}) as review:
                resumed = weekly.resume_issue(root, self.config, ISSUE_ID, "明确续做本期", now)
                self.assertEqual(resumed["status"], "WAITING_C03_VISUAL")
                self.assertEqual(weekly.read(snapshot_path), snapshot)
                self.assertEqual(resumed["resumption"]["snapshot_hash"], weekly.digest(snapshot))
                self.assertEqual(resumed["reset"], gate.state()["lastResetAt"])
                self.assertEqual(weekly.resume_issue(root, self.config, ISSUE_ID, "明确续做本期", now), resumed)
                review.assert_called_once_with(root, snapshot, state["articles"], resumed=True)
            gate.save("running", lastResetAt=now.isoformat())
            covers, crops = self.covers(root)
            with self.assertRaisesRegex(ValueError, "项目已重置"):
                weekly.submit_visual_delivery(root, ISSUE_ID, covers, crops)
            self.assertEqual(weekly.issue_tick(root, self.config, timing, now)["status"], "PRE_RESET_TASK")


class HandoffPackageTests(unittest.TestCase):
    def setUp(self):
        self.config = weekly.read(weekly.ROOT / weekly.CONFIG)

    def article(self, role, index=1):
        words = 800 if role == "main" else 400
        return {
            "title": ("主文" if role == "main" else f"副文{index}") + "标题",
            "summary": "本期核心判断与说明",
            "author": self.config["author"],
            "role": role,
            "structure": "机制解释" if role == "main" else "操作拆解",
            "structure_basis": (
                "面向企业技术负责人，用机制解释结构说明模型路由如何影响调用成本"
                if role == "main" else
                f"面向第{index}类业务负责人，用操作拆解结构说明排班与备料如何稳定高峰交付"
            ),
            "paragraphs": [
                {"heading": "观察", "text": "甲" * (words - 1)},
                {"heading": "", "text": "乙"},
            ],
            "word_count": words,
            "revision": 1,
            "candidate_id": f"candidate-{role}-{index}",
            "score": 92 if role == "main" else 80,
            "cover_line": "周度观察",
            "refs": ["fixture@1"],
        }

    def source_issue(self, root, count=2, with_body=True, current=False):
        issue_id = ISSUE_ID
        issue_dir = root / weekly.DATA / "issues" / issue_id
        issue_dir.mkdir(parents=True, exist_ok=True)
        snapshot = {
            "issue_id": issue_id,
            "week_start": "2026-12-14T00:00:00+08:00",
            "week_end": "2026-12-21T00:00:00+08:00",
            "cutoff": "2026-12-21T09:00:00+08:00",
            "partial": False,
            "reset": None,
        }
        roles = ["main"] + ["secondary"] * (count - 1)
        manifests = []
        for index, role in enumerate(roles, 1):
            folder = issue_dir / f"article-{index:02d}-v1"
            folder.mkdir()
            article = self.article(role, index)
            body = valid_body(f"第{index}篇")
            weekly.write_json(folder / "文章.json", article)
            weekly.write_json(folder / "质检.json", {"pass": True})
            weekly.write_json(folder / "标题摘要.json", weekly.title_summary(issue_id, article, index, count))
            if with_body:
                (folder / "正文.html").write_text(body, encoding="utf-8")
            write_png(folder / "封面.png", (10 * index, 80, 120),
                      size=weekly.COVER_SIZE if current else (64, 64))
            files = {
                path.name: weekly.sha256(path.read_bytes()).hexdigest()
                for path in folder.iterdir() if path.is_file()
            }
            manifest = {
                "rules_version": weekly.RULES_VERSION,
                "article": article,
                "quality": {"pass": True},
                "files": files,
                "delivered_at": "2026-12-21T08:00:00+00:00",
                "path": folder.name,
            }
            if current:
                manifest.update(
                    editorial_policy_version=weekly.EDITORIAL_POLICY_VERSION,
                    cover_policy_version=weekly.COVER_POLICY_VERSION,
                )
            weekly.write_json(folder / "清单.json", manifest)
            manifests.append(manifest)
        frozen = {
            "rules_version": weekly.RULES_VERSION,
            "issue_id": issue_id,
            "articles": manifests,
            "snapshot_hash": weekly.digest(snapshot),
            "quality": {"pass": True},
            "frozen_at": "2026-12-21T09:30:00+08:00",
        }
        weekly.write_json(issue_dir / "刊期清单.json", frozen)
        state = {
            "issue_id": issue_id,
            "week_start": snapshot["week_start"],
            "week_end": snapshot["week_end"],
            "cutoff": snapshot["cutoff"],
            "handoff_at": "2026-12-21T18:00:00+08:00",
            "deadline": "2026-12-22T18:00:00+08:00",
            "reset": None,
            "status": "READY",
            "package_hash": weekly.digest(frozen),
            "articles": manifests,
            "created_at": "2026-12-21T09:00:00+08:00",
        }
        weekly.write_json(issue_dir / "素材快照.json", snapshot)
        weekly.write_json(issue_dir / "状态.json", state)
        return issue_dir, snapshot, state, frozen

    def write_package(self, root, count=2, current=False):
        issue_dir, snapshot, state, frozen = self.source_issue(root, count=count, current=current)
        target = root / weekly.DATA / "handoffs" / ISSUE_ID
        target.parent.mkdir(parents=True, exist_ok=True)
        manifest = weekly._write_handoff(target, issue_dir, state, snapshot, self.config, frozen)
        return target, manifest, issue_dir, snapshot, state, frozen

    def rehash_handoff(self, folder, manifest):
        manifest_path = folder / "交接清单.json"
        core = {key: value for key, value in manifest.items() if key not in ("handoff_hash", "files")}
        core["files"] = {
            key: value for key, value in manifest["files"].items() if key != "人工反馈模板.json"
        }
        manifest["handoff_hash"] = weekly.digest(core)
        template_path = folder / "人工反馈模板.json"
        template = weekly.read(template_path)
        template["handoff_hash"] = manifest["handoff_hash"]
        weekly.write_json(template_path, template)
        manifest["files"]["人工反馈模板.json"] = weekly.sha256(template_path.read_bytes()).hexdigest()
        weekly.write_json(manifest_path, manifest)
        return manifest

    def prepared_root(self, root, count=2):
        issue_dir, snapshot, state, frozen = self.source_issue(root, count=count)
        now = datetime(2026, 12, 21, 10, 10, tzinfo=timezone.utc)
        with patch.object(
            weekly,
            "revalidate",
            return_value={
                "checked_at": now.isoformat(),
                "evidence": [],
                "rules_version": weekly.RULES_VERSION,
            },
        ):
            result = weekly.prepare_handoff(root, self.config, issue_dir, state, snapshot, now=now)
        weekly.write_json(issue_dir / "状态.json", result)
        return issue_dir, snapshot, result

    def feedback_payload(self, root, status="MANUALLY_PUBLISHED"):
        folder = root / weekly.DATA / "handoffs" / ISSUE_ID
        payload = weekly.read(folder / "人工反馈模板.json")
        payload["reported_by"] = "值班编辑"
        if status == "MANUALLY_PUBLISHED":
            payload.update(
                status=status,
                published_at="2026-12-21T18:05:00+08:00",
                article_urls=[
                    "https://mp.weixin.qq.com/s/main-fixture",
                    "https://mp.weixin.qq.com/s/secondary-fixture",
                ],
            )
        else:
            payload.update(
                status=status,
                reason="请调整事实表述",
                published_at="",
                article_urls=[],
            )
        return payload

    def test_handoff_preserves_headline_secondary_order_and_manual_steps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder, manifest, *_ = self.write_package(root, count=3)
            self.assertEqual([item["order"] for item in manifest["articles"]], [1, 2, 3])
            self.assertEqual([item["role"] for item in manifest["articles"]], ["main", "secondary", "secondary"])
            self.assertEqual([item["folder"] for item in manifest["articles"]], ["头条", "次条", "次条-2"])
            page = (folder / "发布交接单.html").read_text(encoding="utf-8")
            self.assertIn("系统尚未发布", page)
            self.assertIn("人工发布步骤", page)
            self.assertIn("在公众号后台新建本次图文消息", page)
            positions = [page.index(text) for text in ("01 · 头条 · 主文标题", "02 · 次条 · 副文2标题", "03 · 次条-2 · 副文3标题")]
            self.assertEqual(positions, sorted(positions))
            self.assertNotIn("本文使用 AI 辅助研究与写作。", page)
            self.assertNotIn(SOURCE_URL, page)

    def test_historical_and_current_issue_policies_remain_compatible(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            legacy_root = root / "legacy"
            issue_dir, snapshot, state, _ = self.source_issue(legacy_root)
            self.assertNotIn("editorial_policy_version", state["articles"][0])
            weekly.validate_frozen_issue(issue_dir, state, snapshot, self.config)

            current_root = root / "current"
            issue_dir, snapshot, state, _ = self.source_issue(current_root, current=True)
            self.assertEqual(state["articles"][0]["editorial_policy_version"],
                             weekly.EDITORIAL_POLICY_VERSION)
            self.assertEqual(state["articles"][0]["cover_policy_version"], weekly.COVER_POLICY_VERSION)
            weekly.validate_frozen_issue(issue_dir, state, snapshot, self.config)

    def test_legacy_c01_is_read_only_compatible_but_cannot_be_a_new_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            issue_dir, snapshot, state, frozen = self.source_issue(root, current=True)
            for old in frozen["articles"]:
                old["cover_policy_version"] = weekly.LEGACY_COVER_POLICY_VERSION
                weekly.write_json(issue_dir / old["path"] / "清单.json", old)
            weekly.write_json(issue_dir / "刊期清单.json", frozen)
            state["package_hash"] = weekly.digest(frozen)
            self.assertTrue(weekly.verify_manifest(issue_dir, frozen["articles"][0]))
            weekly.validate_frozen_issue(issue_dir, state, snapshot, self.config)
            with self.assertRaisesRegex(ValueError, "旧 C01"):
                weekly.build_handoff(root, issue_dir, state, snapshot, self.config, frozen)
            self.assertFalse((root / weekly.DATA / "handoffs" / ISSUE_ID).exists())

            folder, manifest, *_ = self.write_package(root / "handoff", current=True)
            manifest["cover_policy_version"] = weekly.LEGACY_COVER_POLICY_VERSION
            self.rehash_handoff(folder, manifest)
            self.assertEqual(weekly.validate_handoff(folder)["cover_policy_version"], "C01")

    def test_current_article_manifest_rejects_policy_and_cover_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            issue_dir, _, _, frozen = self.source_issue(root, current=True)
            original = frozen["articles"][0]

            partial = copy.deepcopy(original)
            partial.pop("cover_policy_version")
            folder = issue_dir / partial["path"]
            weekly.write_json(folder / "清单.json", partial)
            self.assertFalse(weekly.verify_manifest(issue_dir, partial))

            wrong_size = copy.deepcopy(original)
            write_png(folder / "封面.png", size=(900, 382))
            wrong_size["files"]["封面.png"] = weekly.sha256((folder / "封面.png").read_bytes()).hexdigest()
            weekly.write_json(folder / "清单.json", wrong_size)
            self.assertFalse(weekly.verify_manifest(issue_dir, wrong_size))

            wrong_format = copy.deepcopy(original)
            Image.new("RGB", weekly.COVER_SIZE).save(folder / "封面.png", format="JPEG")
            wrong_format["files"]["封面.png"] = weekly.sha256((folder / "封面.png").read_bytes()).hexdigest()
            weekly.write_json(folder / "清单.json", wrong_format)
            self.assertFalse(weekly.verify_manifest(issue_dir, wrong_format))

    def test_issue_rejects_mixed_legacy_and_current_article_policies(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            issue_dir, snapshot, state, frozen = self.source_issue(root, current=True)
            second = copy.deepcopy(frozen["articles"][1])
            second.pop("editorial_policy_version")
            second.pop("cover_policy_version")
            folder = issue_dir / second["path"]
            weekly.write_json(folder / "清单.json", second)
            frozen["articles"][1] = second
            weekly.write_json(issue_dir / "刊期清单.json", frozen)
            state["package_hash"] = weekly.digest(frozen)
            with self.assertRaisesRegex(ValueError, "混用不同公众号策略版本"):
                weekly.validate_frozen_issue(issue_dir, state, snapshot, self.config)

    def test_current_handoff_records_policy_and_rejects_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder, manifest, *_ = self.write_package(root, current=True)
            self.assertEqual(manifest["editorial_policy_version"], weekly.EDITORIAL_POLICY_VERSION)
            self.assertEqual(manifest["cover_policy_version"], weekly.COVER_POLICY_VERSION)
            weekly.validate_handoff(folder)

            manifest_path = folder / "交接清单.json"
            tampered = weekly.read(manifest_path)
            tampered.pop("cover_policy_version")
            weekly.write_json(manifest_path, tampered)
            with self.assertRaisesRegex(ValueError, "策略版本"):
                weekly.validate_handoff(folder)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder, manifest, *_ = self.write_package(root, current=False)
            self.assertNotIn("editorial_policy_version", manifest)
            weekly.validate_handoff(folder)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder, manifest, *_ = self.write_package(root, current=True)
            cover = folder / "头条" / "封面.png"
            write_png(cover, size=(900, 382))
            manifest["files"]["头条/封面.png"] = weekly.sha256(cover.read_bytes()).hexdigest()
            self.rehash_handoff(folder, manifest)
            with self.assertRaisesRegex(ValueError, "900×383"):
                weekly.validate_handoff(folder)

    def test_handoff_rejects_missing_extra_nested_and_symlink_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base, *_ = self.write_package(root)
            mutations = []

            missing = root / "missing"
            shutil.copytree(base, missing)
            (missing / "次条" / "正文.html").unlink()
            mutations.append(("缺失文件", missing))

            extra = root / "extra"
            shutil.copytree(base, extra)
            (extra / "未登记.txt").write_text("x", encoding="utf-8")
            mutations.append(("额外文件", extra))

            empty_dir = root / "empty-dir"
            shutil.copytree(base, empty_dir)
            (empty_dir / "额外空目录").mkdir()
            mutations.append(("额外空目录", empty_dir))

            nested = root / "nested"
            shutil.copytree(base, nested)
            (nested / "头条" / "多余目录").mkdir()
            (nested / "头条" / "多余目录" / "说明.txt").write_text("x", encoding="utf-8")
            mutations.append(("子目录", nested))

            linked = root / "linked"
            shutil.copytree(base, linked)
            outside = root / "outside.txt"
            outside.write_text("outside", encoding="utf-8")
            body = linked / "次条" / "正文.html"
            body.unlink()
            body.symlink_to(outside)
            mutations.append(("符号链接", linked))

            for label, candidate in mutations:
                with self.subTest(label=label):
                    with self.assertRaises(ValueError):
                        weekly.validate_handoff(candidate)

    def test_handoff_detects_sha256_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder, *_ = self.write_package(root)
            body = folder / "头条" / "正文.html"
            body.write_text(body.read_text(encoding="utf-8") + " ", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "完整性校验失败"):
                weekly.validate_handoff(folder)

    def test_handoff_rejects_role_and_hash_consistent_order_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder, *_ = self.write_package(root)
            manifest_path = folder / "交接清单.json"
            manifest = weekly.read(manifest_path)
            manifest["articles"][0]["role"] = "secondary"
            core = {key: value for key, value in manifest.items() if key not in ("handoff_hash", "files")}
            core["files"] = {
                key: value for key, value in manifest["files"].items() if key != "人工反馈模板.json"
            }
            manifest["handoff_hash"] = weekly.digest(core)
            template_path = folder / "人工反馈模板.json"
            template = weekly.read(template_path)
            template["handoff_hash"] = manifest["handoff_hash"]
            weekly.write_json(template_path, template)
            manifest["files"]["人工反馈模板.json"] = weekly.sha256(template_path.read_bytes()).hexdigest()
            weekly.write_json(manifest_path, manifest)
            with self.assertRaisesRegex(ValueError, "主副文顺序无效"):
                weekly.validate_handoff(folder)

    def test_prepare_handoff_ends_at_manual_ready_without_platform_submission(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            issue_dir, _, state = self.prepared_root(root)
            self.assertEqual(state["status"], "MANUAL_HANDOFF_READY")
            self.assertIn("系统尚未实际发布", state["reason"])
            self.assertEqual(state["status"] in weekly.FINAL, True)
            self.assertFalse(any(state.get(key) for key in (
                "platform_media_id", "submission_id", "msg_id", "published_articles"
            )))
            saved_text = "\n".join(
                path.read_text(encoding="utf-8")
                for path in (root / weekly.DATA).rglob("*.json")
            )
            for forbidden in ('"status": "SUBMITTING"', '"status": "ACCEPTED"', '"status": "VERIFIED_PUSH"'):
                self.assertNotIn(forbidden, saved_text)
            self.assertTrue((root / weekly.DATA / "handoffs" / ISSUE_ID / "交接清单.json").is_file())
            self.assertEqual(weekly.read(issue_dir / "状态.json")["status"], "MANUAL_HANDOFF_READY")

    def test_invalid_existing_handoff_is_blocked_preserved_and_staging_is_cleaned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            issue_dir, snapshot, state, _ = self.source_issue(root)
            target = root / weekly.DATA / "handoffs" / ISSUE_ID
            target.mkdir(parents=True)
            original = target / "原目录保留.txt"
            original.write_text("keep", encoding="utf-8")
            now = datetime(2026, 12, 21, 10, 10, tzinfo=timezone.utc)
            with patch.object(weekly, "revalidate", return_value={"evidence": []}):
                blocked = weekly.prepare_handoff(root, self.config, issue_dir, state, snapshot, now=now)
            self.assertEqual(blocked["status"], "BLOCKED")
            self.assertEqual(original.read_text(encoding="utf-8"), "keep")
            self.assertFalse(list(target.parent.glob(f".{ISSUE_ID}.staging-*")))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            issue_dir, snapshot, state, frozen = self.source_issue(root)

            def fail_after_writing(staging, *args, **kwargs):
                staging.mkdir(exist_ok=False)
                (staging / "partial.txt").write_text("partial", encoding="utf-8")
                raise ValueError("模拟打包失败")

            with patch.object(weekly, "_write_handoff", side_effect=fail_after_writing):
                with self.assertRaisesRegex(ValueError, "模拟打包失败"):
                    weekly.build_handoff(root, issue_dir, state, snapshot, self.config, frozen)
            handoff_parent = root / weekly.DATA / "handoffs"
            self.assertFalse(handoff_parent.exists() and list(handoff_parent.glob(f".{ISSUE_ID}.staging-*")))

    def test_manual_feedback_is_idempotent_and_conflicting_feedback_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepared_root(root)
            payload = self.feedback_payload(root)
            now = datetime(2026, 12, 21, 10, 15, tzinfo=timezone.utc)
            first = weekly.record_feedback(root, ISSUE_ID, payload, now=now)
            second = weekly.record_feedback(root, ISSUE_ID, payload, now=now)
            self.assertEqual(first["status"], "MANUALLY_PUBLISHED")
            self.assertEqual(second["status"], "MANUALLY_PUBLISHED")
            self.assertEqual(second["published_at"], "2026-12-21T18:05:00+08:00")
            changed = dict(payload, reported_by="另一位编辑")
            with self.assertRaisesRegex(ValueError, "已记录不同的人工反馈"):
                weekly.record_feedback(root, ISSUE_ID, changed, now=now)

    def test_only_valid_manual_publication_titles_enter_deduplication(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepared_root(root)
            self.assertEqual(weekly.published_titles(root), [])
            returned = self.feedback_payload(root, status="RETURNED_FOR_REVISION")
            now = datetime(2026, 12, 21, 10, 15, tzinfo=timezone.utc)
            weekly.record_feedback(root, ISSUE_ID, returned, now=now)
            self.assertEqual(weekly.published_titles(root), [])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepared_root(root)
            payload = self.feedback_payload(root)
            now = datetime(2026, 12, 21, 10, 15, tzinfo=timezone.utc)
            weekly.record_feedback(root, ISSUE_ID, payload, now=now)
            self.assertEqual(weekly.published_titles(root), ["主文标题", "副文2标题"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepared_root(root)
            feedback_path = root / weekly.DATA / "issues" / ISSUE_ID / "人工反馈.json"
            weekly.write_json(feedback_path, {"status": "MANUALLY_PUBLISHED", "issue_id": ISSUE_ID})
            self.assertEqual(weekly.published_titles(root), [])

    def test_legacy_platform_verified_states_remain_read_only_compatible(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            issue_dir = root / weekly.DATA / "issues" / ISSUE_ID
            issue_dir.mkdir(parents=True)
            weekly.write_json(
                issue_dir / "状态.json",
                {
                    "status": "VERIFIED_PUSH",
                    "articles": [
                        {"article": {"title": "历史头条"}},
                        {"article": {"title": "历史次条"}},
                    ],
                },
            )
            self.assertEqual(weekly.published_titles(root), ["历史头条", "历史次条"])

    def test_returned_issue_is_terminal_for_automation_and_is_not_reworked_or_rehanded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            issue_dir, _, _ = self.prepared_root(root)
            payload = self.feedback_payload(root, status="RETURNED_FOR_REVISION")
            now = datetime(2026, 12, 21, 10, 15, tzinfo=timezone.utc)
            returned = weekly.record_feedback(root, ISSUE_ID, payload, now=now)
            before = (issue_dir / "状态.json").read_bytes()
            timing = weekly.schedule(now, self.config)
            with patch.object(weekly, "build_issue", side_effect=AssertionError("不应重做")), \
                    patch.object(weekly, "prepare_handoff", side_effect=AssertionError("不应重发")):
                result = weekly.issue_tick(root, self.config, timing, now)
            self.assertEqual(result["status"], "RETURNED_FOR_REVISION")
            self.assertEqual(returned["status"], result["status"])
            self.assertEqual((issue_dir / "状态.json").read_bytes(), before)

    def test_issue_tick_prepares_handoff_before_target_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.source_issue(root)
            now = datetime(2026, 12, 21, 2, 10, tzinfo=timezone.utc)
            timing = weekly.schedule(now, self.config)
            with patch.object(
                weekly,
                "revalidate",
                return_value={"checked_at": now.isoformat(), "evidence": [], "rules_version": weekly.RULES_VERSION},
            ):
                result = weekly.issue_tick(root, self.config, timing, now)
            self.assertEqual(result["status"], "MANUAL_HANDOFF_READY")
            self.assertEqual(result["reason"], "已生成人工交接包，待人工提交发布；系统尚未实际发布")

    def test_dashboard_handoff_reader_only_serves_registered_validated_files(self):
        dashboard_dir = weekly.ROOT / "实时总看板"
        sys.path.insert(0, str(dashboard_dir))
        try:
            import server  # noqa: PLC0415
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepared_root(root)
            payload, mime = server.weekly_handoff_file(root, ISSUE_ID, ["发布交接单.html"])
            self.assertIn("系统尚未发布".encode("utf-8"), payload)
            self.assertEqual(mime, "text/html; charset=utf-8")
            with self.assertRaises(ValueError):
                server.weekly_handoff_file(root, ISSUE_ID, [".."])
            with self.assertRaises(ValueError):
                server.weekly_handoff_file(root, ISSUE_ID, ["未登记.txt"])

    def version_fixture(self, root):
        issue_dir, snapshot, state = self.prepared_root(root)
        old_package = root / weekly.DATA / "handoffs" / ISSUE_ID
        old_files = {p.relative_to(old_package).as_posix(): p.read_bytes()
                     for p in old_package.rglob("*") if p.is_file()}
        old_state = (issue_dir / "状态.json").read_bytes()
        source = root / "交付" / "公众号周刊-测试-v9"
        assets = source / "图片"
        articles = []
        pairs = [write_visual_pair(assets, order, (40 + 20 * order, 90, 210))
                 for order in (1, 2)]
        reviewed = []
        for order, (cover, square) in enumerate(pairs, 1):
            body_dir = source / "逐篇"
            body_dir.mkdir(parents=True, exist_ok=True)
            body = body_dir / f"0{order}-正文.html"
            body.write_text(
                f"<!doctype html><html><head><meta charset='utf-8'><title>第{order}篇</title></head>"
                f"<body><h1>版本测试文章{order}</h1><p>正文事实，仅作版本交接界面测试。</p>"
                f"<img src='../图片/{cover.name}' alt='封面' />"
                "<p>发布机构 · 2026-12-21</p></body></html>", encoding="utf-8")
            articles.append({
                "order": order,
                "body_source": body.relative_to(source).as_posix(),
                "cover_source": cover.relative_to(source).as_posix(),
                "crop_source": square.relative_to(source).as_posix(),
            })
            reviewed.extend([
                {"order": order, "kind": "cover", "source": cover.relative_to(source).as_posix()},
                {"order": order, "kind": "central_square", "source": square.relative_to(source).as_posix()},
            ])
        full = source / "整期发布.html"
        full.write_text("<!doctype html><html><head><meta charset='utf-8'></head><body>"
                        "<h1>整期发布稿</h1><p>按头条、次条顺序发布。</p>"
                        "<img src='图片/c03-cover-1.png' alt='封面'></body></html>", encoding="utf-8")
        review_path = root / "交付" / "C05复核.json"
        review = {
            "issue_id": ISSUE_ID,
            "reviewer": "跨行业内容质检 Bot（C05｜独立复核）",
            "verdict": "pass", "blocking_issues": [],
            "reviewed_at": "2026-12-21T17:50:00+08:00",
            "files": [
                {**item, "sha256": weekly.sha256((source / item["source"]).read_bytes()).hexdigest(),
                 "hash_matches_anchor": True}
                for item in reviewed
            ],
            "concrete_structure_gate": {"schema_version": "1.1", "result": "pass",
                                        "structure_review": [{"page": 1, "sha256": weekly.sha256(
                                            (source / reviewed[0]["source"]).read_bytes()).hexdigest()}]},
        }
        weekly.write_json(review_path, review)
        spec = {"articles": articles, "full_issue_source": "整期发布.html", "reviewed_assets": reviewed}
        return {
            "issue_dir": issue_dir, "state": state, "source": source, "review_path": review_path,
            "spec": spec, "old_package": old_package, "old_files": old_files,
            "old_state": old_state, "review": review,
        }

    def test_versioned_handoff_preserves_old_package_and_gates_activation_on_user(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fx = self.version_fixture(root)
            frozen = weekly.dashboard(root, self.config)["issues"][0]
            self.assertEqual(frozen["status"], "LEGACY_HANDOFF_FROZEN")
            self.assertEqual(frozen["handoff_ready"], False)
            self.assertIsNone(frozen["handoff_href"])
            self.assertEqual(frozen["handoff_legacy"]["status"], "frozen_legacy")
            self.assertEqual(frozen["handoff_legacy"]["handoff_hash"], fx["state"]["handoff_hash"])
            registered = weekly_versions.register_handoff_version(
                root, ISSUE_ID, "v9", fx["source"], fx["spec"], fx["review_path"],
                work_ref="W999999", now=datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc))
            self.assertEqual(registered["version"]["status"], "candidate")
            self.assertIsNone(registered["index"]["active_version"])
            # Original old package and state are byte-for-byte retained.
            self.assertEqual(
                {p.relative_to(fx["old_package"]).as_posix(): p.read_bytes()
                 for p in fx["old_package"].rglob("*") if p.is_file()},
                fx["old_files"])
            self.assertEqual((fx["issue_dir"] / "状态.json").read_bytes(), fx["old_state"])
            self.assertEqual(weekly_versions.read_index(root, ISSUE_ID)["active_version"], None)
            # C05 pass but no user approval: candidate is visible for review, not ready for publishing.
            projected = weekly.dashboard(root, self.config)["issues"][0]
            self.assertEqual(projected["status"], "VERSION_APPROVAL_PENDING")
            self.assertEqual(projected["handoff_ready"], False)
            self.assertIsNone(projected["handoff_href"])
            self.assertEqual(projected["handoff_legacy"]["status"], "superseded_legacy")
            candidate = projected["handoff_versions"][0]
            self.assertEqual(candidate["status"], "candidate")
            self.assertTrue(candidate["valid"])
            self.assertIn("/wechat-weekly/handoff-version/", candidate["handoff_href"])
            self.assertEqual(projected["record_status"], "MANUAL_HANDOFF_READY")

            with self.assertRaisesRegex(ValueError, "用户明确认可"):
                weekly_versions.activate_handoff_version(root, ISSUE_ID, "v9", "")
            activated = weekly_versions.activate_handoff_version(
                root, ISSUE_ID, "v9", "用户 2026-12-21 18:05 确认认可 v9 供人工发布", now=datetime(2026, 12, 21, 18, 5, tzinfo=timezone.utc))
            self.assertEqual(activated["active_version"], "v9")
            self.assertEqual((fx["issue_dir"] / "状态.json").read_bytes(), fx["old_state"])
            self.assertEqual(
                {p.relative_to(fx["old_package"]).as_posix(): p.read_bytes()
                 for p in fx["old_package"].rglob("*") if p.is_file()},
                fx["old_files"])
            dashboard = weekly.dashboard(root, self.config)["issues"][0]
            self.assertEqual(dashboard["handoff_active_version"], "v9")
            self.assertTrue(dashboard["handoff_ready"])
            self.assertEqual(dashboard["handoff_href"], candidate["handoff_href"])
            self.assertEqual(dashboard["handoff_versions"][0]["status"], "active")
            self.assertEqual(dashboard["handoff_legacy"]["status"], "superseded_legacy")

            # Dashboard route serves only registered version files and can mark downloads.
            sys.path.insert(0, str(weekly.ROOT / "实时总看板"))
            try:
                import server  # noqa: PLC0415
            finally:
                sys.path.pop(0)
            payload, mime = server.weekly_handoff_version_file(
                root, ISSUE_ID, "v9", ["交付原件", "图片", "c03-cover-1.png"])
            self.assertEqual(mime, "image/png")
            self.assertEqual(payload, (fx["source"] / "图片" / "c03-cover-1.png").read_bytes())
            with self.assertRaises(ValueError):
                server.weekly_handoff_version_file(root, ISSUE_ID, "v9", [".."])
            with self.assertRaises(ValueError):
                server.weekly_handoff_version_file(root, ISSUE_ID, "v9", ["未登记.txt"])

            # Manual feedback binds the active version hash, not the superseded legacy hash.
            folder = root / registered["version"]["handoff_path"]
            template = weekly.read(folder / "人工反馈模板.json")
            template.update(status="MANUALLY_PUBLISHED", reported_by="值班编辑",
                            published_at="2026-12-21T18:10:00+08:00",
                            article_urls=["https://mp.weixin.qq.com/s/version-main",
                                          "https://mp.weixin.qq.com/s/version-secondary"])
            now = datetime(2026, 12, 21, 10, 15, tzinfo=timezone.utc)
            with self.assertRaises(ValueError):
                old_payload = dict(template, handoff_hash=self.feedback_payload(root)["handoff_hash"])
                weekly.record_feedback(root, ISSUE_ID, old_payload, now=now)
            recorded = weekly.record_feedback(root, ISSUE_ID, template, now=now)
            self.assertEqual(recorded["status"], "MANUALLY_PUBLISHED")
            self.assertEqual(weekly.published_titles(root), ["主文标题", "副文2标题"])
            replay = weekly.record_feedback(root, ISSUE_ID, template, now=now)
            self.assertEqual(replay["status"], "MANUALLY_PUBLISHED")

    def test_reset_keeps_approved_version_accessible_as_read_only_history(self):
        sys.path.insert(0, str(weekly.ROOT / "实时总看板"))
        try:
            import server
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fx = self.version_fixture(root)
            for version in ("v9", "v10"):
                weekly_versions.register_handoff_version(
                    root, ISSUE_ID, version, fx["source"], fx["spec"], fx["review_path"])
            weekly_versions.activate_handoff_version(root, ISSUE_ID, "v9", "用户确认 v9")
            landing = [weekly_versions.LANDING]
            original, _ = server.weekly_handoff_version_file(root, ISSUE_ID, "v9", landing)
            index_file = weekly_versions.index_path(root, ISSUE_ID)
            approved_index = index_file.read_bytes()

            weekly.project_gate(root).save("running", lastResetAt="2026-12-28T05:58:25+00:00")
            issue = weekly.dashboard(root, self.config)["issues"][0]
            self.assertEqual(issue["status"], "HISTORICAL_HANDOFF")
            self.assertFalse(issue["handoff_ready"])
            self.assertIsNone(issue["handoff_active_version"])
            self.assertIn("/v9/", issue["handoff_href"])
            self.assertIsNone(issue["handoff_versions"][1]["handoff_href"])

            payload, mime = server.weekly_handoff_version_file(root, ISSUE_ID, "v9", landing)
            self.assertEqual(mime, "text/html; charset=utf-8")
            self.assertIn("重置前的历史交接单".encode(), payload)
            self.assertNotIn("人工发布步骤".encode(), payload)
            self.assertEqual(server.weekly_handoff_version_file(root, ISSUE_ID, "v9", landing, download=True)[0], original)
            self.assertEqual((fx["issue_dir"] / "状态.json").read_bytes(), fx["old_state"])
            self.assertEqual(index_file.read_bytes(), approved_index)
            with self.assertRaises(ValueError):
                server.weekly_handoff_version_file(root, ISSUE_ID, "v10", landing)

            approved_file = weekly_versions.version_folder(root, ISSUE_ID, "v9") / landing[0]
            approved_file.write_bytes(original + b"changed")
            with self.assertRaises(ValueError):
                server.weekly_handoff_version_file(root, ISSUE_ID, "v9", landing)
            self.assertIsNone(weekly.dashboard(root, self.config)["issues"][0]["handoff_href"])

    def test_versioned_handoff_download_embeds_registered_images(self):
        from base64 import b64encode

        sys.path.insert(0, str(weekly.ROOT / "实时总看板"))
        try:
            import server
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fx = self.version_fixture(root)
            version = weekly_versions.register_handoff_version(
                root, ISSUE_ID, "v9", fx["source"], fx["spec"], fx["review_path"])
            manifest = version["manifest"]
            folder = root / version["version"]["handoff_path"]
            article = manifest["articles"][0]
            data_url = b"data:image/png;base64," + b64encode((folder / article["cover_path"]).read_bytes())
            for rel in (manifest["full_issue_html_path"], article["body_path"]):
                with self.subTest(path=rel):
                    body, mime = server.weekly_handoff_version_file(root, ISSUE_ID, "v9", rel.split("/"), download=True)
                    self.assertEqual(mime, "text/html; charset=utf-8")
                    self.assertIn(b'src="' + data_url + b'"', body)
                    original, _ = server.weekly_handoff_version_file(
                        root, ISSUE_ID, "v9", rel.split("/"), download=True, original=True)
                    self.assertEqual(weekly.sha256(original).hexdigest(), manifest["files"][rel])
                    self.assertNotIn(data_url, original)

    def test_version_registration_requires_valid_c05_and_rejects_tampered_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fx = self.version_fixture(root)
            bad_review = copy.deepcopy(fx["review"])
            bad_review["verdict"] = "needs_revision"
            bad_path = root / "交付" / "C05复核-未通过.json"
            weekly.write_json(bad_path, bad_review)
            with self.assertRaisesRegex(ValueError, "不是 pass"):
                weekly_versions.register_handoff_version(root, ISSUE_ID, "v9", fx["source"], fx["spec"], bad_path)
            self.assertFalse((root / weekly.DATA / "handoff-versions" / ISSUE_ID / "v9").exists())
            # Concrete subjects require a full 1.1 pass gate.
            no_gate = copy.deepcopy(fx["review"])
            no_gate["concrete_structure_gate"] = {"schema_version": "1.0", "result": "pass"}
            p = root / "交付" / "C05复核-旧门禁.json"
            weekly.write_json(p, no_gate)
            with self.assertRaisesRegex(ValueError, "1\\.1"):
                weekly_versions.register_handoff_version(
                    root, ISSUE_ID, "v9c", fx["source"], fx["spec"], p,
                    require_concrete_structure=True)
            registered = weekly_versions.register_handoff_version(
                root, ISSUE_ID, "v9", fx["source"], fx["spec"], fx["review_path"])
            folder = root / registered["version"]["handoff_path"]
            victim = folder / "交付原件" / "图片" / "c03-cover-1.png"
            write_png(victim, (0, 0, 0), size=weekly.COVER_SIZE)
            with self.assertRaisesRegex(ValueError, "完整性校验失败"):
                weekly_versions.validate_handoff_version(folder, issue_id=ISSUE_ID, version_id="v9")
            with self.assertRaises(ValueError):
                weekly_versions.activate_handoff_version(root, ISSUE_ID, "v9", "用户认可")
            dashboard = weekly.dashboard(root, self.config)["issues"][0]
            self.assertEqual(dashboard["handoff_ready"], False)
            self.assertEqual(dashboard["status"], "BLOCKED")

    def test_no_wechat_auto_publish_module_or_credentials_are_configured(self):
        self.assertIsNone(importlib.util.find_spec("opsloop.wechat_mass_api"))
        self.assertFalse((weekly.ROOT / "opsloop/wechat_mass_api.py").exists())
        self.assertEqual(self.config["publish_mode"], "manual_handoff")
        text = json.dumps(self.config, ensure_ascii=False).lower()
        for forbidden in ("appid", "appsecret", "access_token", "api_secret", "password"):
            self.assertNotIn(forbidden, text)

    def test_frozen_article_manifest_detects_changed_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "article-01-v1"
            folder.mkdir()
            body = folder / "正文.html"
            body.write_text("原文", encoding="utf-8")
            manifest = {
                "path": folder.name,
                "quality": {"pass": True},
                "files": {body.name: weekly.sha256(body.read_bytes()).hexdigest()},
            }
            weekly.write_json(folder / "清单.json", manifest)
            self.assertTrue(weekly.verify_manifest(folder.parent, manifest))
            body.write_text("篡改", encoding="utf-8")
            self.assertFalse(weekly.verify_manifest(folder.parent, manifest))


if __name__ == "__main__":
    unittest.main()
