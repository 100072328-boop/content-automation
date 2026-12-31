from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from opsloop import graphic_delivery, quality_receipt, xhs_design_engine, xhs_visual


class XhsDesignEngineTest(unittest.TestCase):
    def test_seven_card_package_keeps_source_and_review(self):
        with TemporaryDirectory() as work:
            root = Path(work).resolve()
            reference = root / "reference.png"
            reference.write_bytes(b"synthetic reference identity")
            source = root / "layout.html"
            source.write_text("<!doctype html><meta charset=utf-8><p>排版测试</p>")
            library = {"4B": {"analysis": source.name, "samples": [
                {"path": reference.name, "sha256": sha256(reference.read_bytes()).hexdigest()}
            ]}}
            protocol = {
                "version": xhs_design_engine.VERSION, "selected": "4B",
                "design": dict.fromkeys(("purpose", "disclosure", "page_count_reason", "decision"), "合成测试"),
                "candidates": {"4B": {"grades": dict.fromkeys(xhs_design_engine.DIMENSIONS, 4),
                                      "evidence": "合成版式比对"}},
                "reference": {"path": reference.name, "region": "左上", "rules": ["左轴", "三行大字", "单主体"],
                              "avoid": "参考原有品牌"},
            }
            checks = {name: {"result": "pass", "evidence": "合成输入只验证程序完整性"}
                      for name in xhs_design_engine.CHECKS}
            cards, paths = [], []
            for page in range(1, 8):
                path = root / f"fixture-{page}.png"
                Image.new("RGB", xhs_visual.SIZE, (page, 10, 10)).save(path)
                paths.append(path)
                cards.append({
                    "title": f"合成测试第{page}页", "body": "这是校验图卡交付和逐页审查的合成测试文字。",
                    "image": path.name, "claim_refs": ["fixture"],
                    "visual_plan": dict.fromkeys(
                        ("task", "question", "must_read", "relation", "disclosure", "check_360", "style_rule"),
                        "合成测试逐图计划"),
                })
            draft = {
                "title": "逐图交付回归测试", "note": "这段合成正文用于核对离线成品清单及全部图卡。" * 12,
                "cards": cards, "xhs_visual": protocol,
                "render_source": {"path": source.name, "sha256": sha256(source.read_bytes()).hexdigest()},
            }
            item = {"format": "image_note", "planning_work": "W1", "angle_ref": "fixture@1",
                    "evidence": [{"claim_ref": "fixture"}]}
            package = root / "交付" / "W2"
            package.mkdir(parents=True)
            draft_path = root / "fixture.json"
            with patch.object(xhs_visual, "style_library", return_value=(root, library)):
                self.assertEqual(xhs_visual.image_paths(draft, draft_path), paths)
                rendered, _ = xhs_visual.inspect(draft, paths)
                images = [image["sha256"] for image in rendered["images"]]
                page_reviews = [{"page": page, **checks} for page in range(1, 8)]
                protocol["review"] = {"chosen": 1, "rounds": [{
                    "snapshot": rendered["snapshot"], "image_sha256": images, "reference_path": reference.name,
                    "blockers": [], "cards": page_reviews,
                    "structure_review": [
                        {"page": page, "sha256": digest, "presence": "none", "objects": [],
                         "evidence": "这张合成图为纯色背景", "no_object_reason": "纯色图没有实体对象"}
                        for page, digest in enumerate(images, 1)],
                }]}
                with self.assertRaisesRegex(ValueError, "等待"):
                    xhs_visual.approved_review(draft, paths)
                protocol["approvals"] = {
                    "split": {"pages": 7, "user_ref": "fixture-split"},
                    "sample": {"page": 1, "sha256": images[1], "user_ref": "fixture-sample"},
                    "final": {"snapshot": rendered["snapshot"], "image_sha256": images, "user_ref": "fixture-final"},
                }
                with self.assertRaisesRegex(ValueError, "代表样图"):
                    xhs_visual.approved_review(draft, paths)
                protocol["approvals"]["sample"]["sha256"] = images[0]
                draft["note"] += "正文已改。"
                with self.assertRaisesRegex(ValueError, "本版实图"):
                    xhs_visual.approved_review(draft, paths)
                draft["note"] = draft["note"].removesuffix("正文已改。")
                reference.write_bytes(b"changed reference")
                with self.assertRaisesRegex(ValueError, "参考及哈希"):
                    xhs_visual.approved_review(draft, paths)
                reference.write_bytes(b"synthetic reference identity")
                xhs_visual.approved_review(draft, paths)  # Historical split confirmation.

                protocol["design"]["pages"] = 6
                protocol["approvals"].pop("split")
                with self.assertRaisesRegex(ValueError, "交付张数"):
                    xhs_design_engine.check_delivery(draft, rendered)
                protocol["design"]["pages"] = 7
                with self.assertRaisesRegex(ValueError, "三个不同风格"):
                    xhs_visual.inspect(draft, paths, history=[])
                for style in ("2A", "3B"):
                    library[style] = library["4B"]
                    protocol["candidates"][style] = {
                        **protocol["candidates"]["4B"], "treatment": f"{style} 的实际构图和读序"}
                protocol["candidates"]["4B"]["treatment"] = "4B 用斜向主物和底部标题"
                protocol["diversity"] = {"concept": "测试各页不同的版式", "recent": [], "contrasts": {}}
                for index, card in enumerate(cards, 1):
                    card["visual_plan"]["composition"] = f"测试第 {index} 页的独立构图"
                rendered, _ = xhs_visual.inspect(draft, paths, history=[])
                protocol["review"]["rounds"][0]["snapshot"] = rendered["snapshot"]
                # Current drafts run through the full delivery path without user review.
                del protocol["approvals"]
                audit = xhs_visual.approved_review(draft, paths, history=[])
                self.assertNotIn("approvals", audit)
                draft["note"] += "未经自审的修改。"
                with self.assertRaisesRegex(ValueError, "本版实图"):
                    xhs_visual.approved_review(draft, paths, history=[])
                draft["note"] = draft["note"].removesuffix("未经自审的修改。")
                repeated = [{"work": "W9", "manifest_sha256": "fixture", "images": [paths[0]]}]
                protocol["diversity"]["recent"] = [{"work": "W9", "manifest_sha256": "fixture"}]
                protocol["diversity"]["contrasts"] = {"W9": "声称不同但实际用了同一张封面"}
                repeated_render, _ = xhs_visual.inspect(draft, paths, history=repeated)
                protocol["review"]["rounds"][0]["snapshot"] = repeated_render["snapshot"]
                with self.assertRaisesRegex(ValueError, "构图高度重复"):
                    xhs_visual.approved_review(draft, paths, history=repeated)
                protocol["diversity"].update(recent=[], contrasts={})
                protocol["review"]["rounds"][0]["snapshot"] = rendered["snapshot"]
                graphic_delivery.write_package(
                    package, "ai-b2b-pilot", "FLOW-fixture", "W2", item, draft,
                    card_images=paths, draft_path=draft_path, history=[],
                )
            manifest = package / "成品清单.json"
            review = quality_receipt.review_source(root, "W2", {
                "manifest": str(manifest.relative_to(root)), "sha256": sha256(manifest.read_bytes()).hexdigest()})
            self.assertEqual(review["card_sha256"], images)
            self.assertEqual(review["visual_engine"], xhs_design_engine.VERSION)
            self.assertEqual((package / review["render_source_file"]).read_bytes(), source.read_bytes())
            with self.assertRaisesRegex(ValueError, "逐页"):
                xhs_design_engine.check_pages(page_reviews[:-1], len(images))
