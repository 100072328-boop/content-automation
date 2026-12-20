import copy
import unittest

from opsloop import concrete_structure


class ConcreteStructureReviewTest(unittest.TestCase):
    def setUp(self):
        self.hashes = ["a" * 64, "b" * 64]
        self.pages = [
            {
                "page": 1, "sha256": self.hashes[0], "presence": "present",
                "evidence": "已逐张查看原尺寸与原文件，核对车身和各连接位置",
                "objects": [{
                    "name": "测试车辆", "kind": "vehicle",
                    "checks": {key: "pass" for key in concrete_structure.CHECKS},
                    "evidence": "车轮与轮拱、轴距、车身连接和透视关系一致",
                    "reference": "可靠车型三视图与原始产品材料",
                }],
            },
            {
                "page": 2, "sha256": self.hashes[1], "presence": "none", "objects": [],
                "evidence": "已逐张查看实际图卡，画面仅包含文字和矩形色块",
                "no_object_reason": "没有车辆、人体、建筑、机械设备、产品或动物等具象物体",
            },
        ]

    def test_complete_records_pass_and_blocking_checks_are_hard_failures(self):
        result = concrete_structure.validate_structure_review(self.pages, self.hashes)
        self.assertEqual({"passed": True, "blocking": [], "failed": False, "unknown": False}, result)

        for state in ("fail", "unknown"):
            with self.subTest(state=state):
                pages = copy.deepcopy(self.pages)
                pages[0]["objects"][0]["checks"]["connections"] = state
                result = concrete_structure.validate_structure_review(pages, self.hashes)
                self.assertFalse(result["passed"])
                self.assertEqual(state, result["blocking"][0]["state"])
                self.assertEqual("connections", result["blocking"][0]["check"])
                self.assertEqual(state == "fail", result["failed"])
                self.assertEqual(state == "unknown", result["unknown"])

    def test_missing_pages_duplicate_pages_and_wrong_hashes_are_rejected(self):
        cases = {
            "漏页": self.pages[:1],
            "重复页": [self.pages[0], dict(self.pages[0], sha256=self.hashes[1])],
            "错哈希": [dict(self.pages[0], sha256="c" * 64), self.pages[1]],
        }
        for name, pages in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    concrete_structure.validate_structure_review(pages, self.hashes)

    def test_each_concrete_object_needs_all_four_checks_evidence_and_reference(self):
        mutations = {
            "缺物体": lambda obj: obj.clear(),
            "非法种类": lambda obj: obj.update(kind="unknown-kind"),
            "缺检查项": lambda obj: obj["checks"].pop("perspective"),
            "非法状态": lambda obj: obj["checks"].update(structure="looks-fine"),
            "占位名称": lambda obj: obj.update(name="无"),
            "缺参考": lambda obj: obj.update(reference="无"),
            "控制字符": lambda obj: obj.update(evidence="车辆轮廓\n可辨"),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                pages = copy.deepcopy(self.pages)
                if name == "缺物体":
                    pages[0]["objects"] = []
                else:
                    mutate(pages[0]["objects"][0])
                with self.assertRaises(ValueError):
                    concrete_structure.validate_structure_review(pages, self.hashes)

    def test_no_object_claim_requires_an_explanation_and_no_listed_objects(self):
        pages = copy.deepcopy(self.pages)
        pages[1]["no_object_reason"] = "无"
        with self.assertRaisesRegex(ValueError, "须写明具体内容"):
            concrete_structure.validate_structure_review(pages, self.hashes)
        pages = copy.deepcopy(self.pages)
        pages[1]["objects"] = [copy.deepcopy(self.pages[0]["objects"][0])]
        with self.assertRaisesRegex(ValueError, "objects 必须为空"):
            concrete_structure.validate_structure_review(pages, self.hashes)


if __name__ == "__main__":
    unittest.main()
