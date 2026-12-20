import importlib.util
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from opsloop import publication
from opsloop import wechat_weekly as weekly


ISSUE_ID = "ai-b2b-pilot-wechat-2026-12-14"
AI_DISCLOSURE = "本文使用 AI 辅助研究与写作。"
SOURCE_URL = "https://example.com/source"


def valid_body(extra=""):
    return (
        "<p>正文" + extra + "</p>"
        f'<a href="{SOURCE_URL}">来源</a>'
        f"<p>{AI_DISCLOSURE}</p>"
    )


def write_png(path, color=(20, 100, 140)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 64), color).save(path, format="PNG")


class WeeklyRuleTests(unittest.TestCase):
    def setUp(self):
        self.config = weekly.read(weekly.ROOT / weekly.CONFIG)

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
            (captures / checksum).write_bytes(b"corrupted")
            records, excluded = weekly.eligible_records(root, start, end, cutoff, None)
            self.assertEqual(records, [])
            self.assertEqual(excluded, {"EVIDENCE_OR_RIGHTS": 1})

    def test_rendered_body_html_validation_rejects_dangerous_or_incomplete_markup(self):
        weekly.validate_body_html(valid_body())
        invalid = {
            "标签": valid_body().replace("<p>", "<script>alert(1)</script><p>", 1),
            "事件属性": valid_body().replace("<p>", '<p onclick="alert(1)">', 1),
            "危险样式": valid_body().replace("<p>", '<p style="background:url(https://evil.test/x)">', 1),
            "非安全链接": valid_body().replace(SOURCE_URL, "javascript:alert(1)"),
            "缺少来源链接": f"<p>{AI_DISCLOSURE}</p>",
            "缺少AI说明": f'<a href="{SOURCE_URL}">来源</a><p>正文</p>',
        }
        for label, content in invalid.items():
            with self.subTest(label=label):
                with self.assertRaises(ValueError):
                    weekly.validate_body_html(content)

    def test_body_html_strict_character_and_byte_boundaries(self):
        prefix = "<p>"
        suffix = f'</p><a href="{SOURCE_URL}">来源</a><p>{AI_DISCLOSURE}</p>'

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

    def source_issue(self, root, count=2, with_body=True):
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
            write_png(folder / "封面.png", (10 * index, 80, 120))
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

    def write_package(self, root, count=2):
        issue_dir, snapshot, state, frozen = self.source_issue(root, count=count)
        target = root / weekly.DATA / "handoffs" / ISSUE_ID
        target.parent.mkdir(parents=True, exist_ok=True)
        manifest = weekly._write_handoff(target, issue_dir, state, snapshot, self.config, frozen)
        return target, manifest, issue_dir, snapshot, state, frozen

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
            self.assertIn("本文使用 AI 辅助研究与写作。", page)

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

    def test_issue_tick_stops_at_manual_handoff_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.source_issue(root)
            now = datetime(2026, 12, 21, 10, 10, tzinfo=timezone.utc)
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
