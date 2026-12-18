import json
from pathlib import Path
import shutil
import subprocess
import unittest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MATCH_MODULE = PROJECT_ROOT / "opsloop" / "xhs_publish_match.js"
AUTHOR = "1" * 24


class XiaohongshuPublishMatchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node = shutil.which("node")
        if not cls.node:
            raise RuntimeError("需要 Node.js 才能验证发布内容匹配规则")

    def check(self, expected_body, actual_body, *, title="同一标题", actual_title=None,
              author=AUTHOR, actual_author=AUTHOR):
        expected = {"author": author, "title": title, "body": expected_body}
        actual = {
            "author_id": actual_author,
            "title": title if actual_title is None else actual_title,
            "body": actual_body,
        }
        script = (
            "const {xhsMatchPublishedContent} = require(process.argv[1]);"
            "const data = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
            "process.stdout.write(JSON.stringify(xhsMatchPublishedContent(data.expected, data.actual)));"
        )
        completed = subprocess.run(
            [self.node, "-e", script, str(MATCH_MODULE)],
            input=json.dumps({"expected": expected, "actual": actual}, ensure_ascii=False),
            text=True,
            capture_output=True,
            check=True,
        )
        return json.loads(completed.stdout)

    def test_identical_and_small_manual_edits_pass(self):
        expected = "正文" * 50
        identical = self.check(expected, expected)
        self.assertTrue(identical["passed"])
        self.assertEqual(1, identical["body_similarity"])

        slightly_edited = "正文" * 48 + "微调"
        edited = self.check(expected, slightly_edited)
        self.assertTrue(edited["passed"])
        self.assertEqual(0.96, edited["body_similarity"])

    def test_exactly_ninety_percent_passes_and_below_ninety_fails(self):
        expected = "甲" * 100
        at_threshold = self.check(expected, "乙" * 10 + "甲" * 90)
        self.assertTrue(at_threshold["passed"])
        self.assertEqual(0.9, at_threshold["body_similarity"])

        below_threshold = self.check(expected, "乙" * 11 + "甲" * 89)
        self.assertFalse(below_threshold["passed"])
        self.assertEqual(0.89, below_threshold["body_similarity"])
        self.assertEqual("PUBLIC_BODY_SIMILARITY_BELOW_90", below_threshold["reason"])

    def test_ai_note_sources_and_trailing_topics_do_not_count(self):
        expected = (
            "这是正文主体。\n\n"
            "图中内容为原创示意。\n\n"
            "AI 参与说明：文案由 AI 辅助完成。\n\n"
            "#AI视频 #分镜设计 #视频剪辑\n\n"
            "## 来源\n\n- Meta · https://example.invalid/source"
        )
        actual = "这是正文主体。\n\n图中内容为原创示意。\n\n#AI新手村"
        result = self.check(expected, actual)
        self.assertTrue(result["passed"])
        self.assertEqual(1, result["body_similarity"])

    def test_full_width_spacing_and_case_differences_are_ignored(self):
        expected = "Hello   World，这是正文。"
        actual = "ＨＥＬＬＯ world，这是正文。"
        result = self.check(expected, actual)
        self.assertTrue(result["passed"])
        self.assertEqual(1, result["body_similarity"])

    def test_account_and_title_must_still_match(self):
        body = "正文" * 50
        wrong_author = self.check(body, body, actual_author="2" * 24)
        self.assertFalse(wrong_author["passed"])
        self.assertFalse(wrong_author["author_match"])
        self.assertEqual("PUBLIC_AUTHOR_MISMATCH", wrong_author["reason"])

        changed_title = self.check(body, body, actual_title="另一个标题")
        self.assertFalse(changed_title["passed"])
        self.assertFalse(changed_title["title_match"])
        self.assertEqual("PUBLIC_TITLE_MISMATCH", changed_title["reason"])


if __name__ == "__main__":
    unittest.main()
