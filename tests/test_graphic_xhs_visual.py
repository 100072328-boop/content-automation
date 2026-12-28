import copy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image, ImageDraw

from opsloop import graphic_delivery, xhs_visual, xhs_diversity


class TestXhsVisual(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        library = json.loads((xhs_visual.REFERENCES / "本地参考清单.json").read_text())["styles"]
        self.reference = library["04"]["samples"][0]["path"]
        self.protocol = {
            "version": xhs_visual.VERSION, "selected": "04",
            "candidates": {
                k: {"grades": dict.fromkeys(xhs_visual.MATCH, 5 if k == "04" else 3),
                    "evidence": "根据简报的流程与条件", "limit": "无授权实拍图"}
                for k in xhs_visual.STYLE_IDS
            },
            "reference": {"path": self.reference, "rules": ["蓝墨引导", "红笔批注", "结构分区"],
                          "avoid": "不搬用参考构图与品牌印记"},
        }

    def draft_with_review(self):
        cards = []
        for i in range(1, 6):
            path = self.root / f"card-{i}.png"
            Image.new("RGB", xhs_visual.SIZE, (225, 225, 80 + i)).save(path)
            cards.append({
                "title": f"交付测试占位第{i}页", "body": "这是一段用来核验测试输入与实际图片打包的合成文字。",
                "claim_refs": ["test"], "image": path.name,
                "visual_plan": dict.fromkeys(
                    ("task", "question", "must_read", "relation", "disclosure", "check_360", "style_rule"),
                    "仅供合成测试，不评价设计质量"),
            })
        draft = {"xhs_visual": self.protocol, "cards": cards,
                 "title": "隔离测试五风格交付", "note": "仅测试文档和图片打包。" * 20}
        paths = xhs_visual.image_paths(draft, self.root / "draft.json")
        rendered, thumbs = xhs_visual.inspect(draft, paths)
        self.assertTrue(all(t.size == (360, 480) for t in thumbs))
        self.protocol["review"] = {"chosen": 1, "rounds": [{
            "snapshot": rendered["snapshot"], "reference_path": self.reference,
            "image_sha256": [row["sha256"] for row in rendered["images"]],
            "visual": {k: {"grade": 5, "evidence": "合成评分仅验证程序规则"} for k in xhs_visual.VISUAL},
            "copy": {k: {"result": "pass", "evidence": "合成评分仅验证程序规则"} for k in xhs_visual.COPY},
            "cards": [{"page": i, "result": "pass", "observed": "合成检查"} for i in range(1, 6)],
            "structure_review": [{
                "page": i, "sha256": rendered["images"][i - 1]["sha256"], "presence": "none", "objects": [],
                "evidence": "合成色块图无具象主体，已检查整张原图",
                "no_object_reason": "测试图仅由纯色背景组成，没有车辆、人体、建筑、设备等具象物体",
            } for i in range(1, 6)],
            "blockers": [],
        }]}
        return draft, paths

    def test_no_style_is_forced_and_material_floor_applies(self):
        for row in self.protocol["candidates"].values():
            row["grades"]["assets"] = 2
        with self.assertRaisesRegex(ValueError, "排序不符"):
            xhs_visual.selection(self.protocol)
        self.protocol["selected"] = None
        scores, winner = xhs_visual.selection(self.protocol)
        self.assertEqual(scores["04"], 91)
        self.assertIsNone(winner)

    def test_same_technology_topic_uses_two_real_layout_plans_before_locking(self):
        note = "甲乙都能读取当前画面，但只有乙能在说话期间继续观察。"
        self.protocol["matching"] = {
            "method": xhs_visual.MATCH_METHOD, "reader_goal": "看出两款的共同能力和区别",
            "structure": "compare", "anchor": note,
            "trials": {
                "02": {"cover": "两列型号，共同能力放顶部",
                       "key_card": "同一行对照讲话时能否继续观察", "reader_check": "扫一行就能找出不同"},
                "04": {"cover": "共享画面放左，路径分叉放右",
                       "key_card": "两条时间线分别标注讲话段", "reader_check": "需要来回辨认两路的型号"},
            },
            "decision": "并列两栏直接对齐共同能力和区别，适合读者快速判断。",
        }
        for style, treatment in zip(xhs_visual.STYLE_IDS, (
            "一组屏幕为主体，两型号各用标签", "共同能力横跨两个型号，再横向同项比对",
            "两枚窗口显示更新前后", "两条时间线标说话起点", "先辨型号，再勾共同能力",
        )):
            self.protocol["candidates"][style]["treatment"] = treatment
        self.protocol["candidates"]["02"]["grades"] = dict.fromkeys(xhs_visual.MATCH, 5)
        self.protocol["selected"] = "02"
        library = json.loads((xhs_visual.REFERENCES / "本地参考清单.json").read_text())["styles"]
        self.protocol["reference"]["path"] = library["02"]["samples"][0]["path"]
        draft = {"note": note}
        # No native-structure ceiling: comparison can qualify equally as a blueprint.
        self.assertEqual(xhs_visual.selection(self.protocol, draft=draft)[1], "02")
        self.protocol["selected"] = "04"
        self.protocol["reference"]["path"] = self.reference
        self.assertEqual(xhs_visual.selection(self.protocol, draft=draft)[1], "04")
        stale = {"note": "正文改成只介绍其中一个型号，原对照不再适用。"}
        with self.assertRaisesRegex(ValueError, "最终正文"):
            xhs_visual.selection(self.protocol, draft=stale)
        self.protocol["matching"]["trials"].pop("04")
        with self.assertRaisesRegex(ValueError, "两套版式"):
            xhs_visual.selection(self.protocol, draft=draft)

    def test_open_library_retains_w111_and_early_observations(self):
        base, library = xhs_visual.style_library(xhs_visual.OPEN_VERSION)
        self.assertEqual(set(library), {f"{i:02}" for i in range(1, 14)})
        for style in library.values():
            self.assertTrue((base / style["analysis"]).is_file())
            for sample in style["samples"]:
                self.assertEqual(sha256((base / sample["path"]).read_bytes()).hexdigest(),
                                 sample["sha256"])
        self.assertEqual(len(library["06"]["samples"]), 3)
        self.assertTrue(all(s["kind"] == "approved_style_example" for s in library["06"]["samples"]))
        self.assertEqual(library["09"]["samples"][0]["kind"], "documented_visual_observation")
        # A hardware explainer and an example comparison can choose the approved
        # W111 sample or an earlier documented case, using the same ranking rules.
        for chosen, alternate, structure in (("06", "04", "explain"), ("09", "02", "compare")):
            with self.subTest(chosen=chosen):
                protocol = copy.deepcopy(self.protocol)
                protocol["version"] = xhs_visual.OPEN_VERSION
                protocol["selected"] = chosen
                protocol["candidates"] = {
                    k: {"grades": dict.fromkeys(xhs_visual.MATCH, 5 if k == chosen else 4 if k == alternate else 3),
                        "evidence": "合成正文依据", "limit": "仅作规则测试",
                        "treatment": f"独立版式测试 {k}"}
                    for k in library}
                protocol["reference"]["path"] = library[chosen]["samples"][0]["path"]
                anchor = "解释系统的三个组成部分及不同方案。"
                protocol["matching"] = {
                    "method": xhs_visual.MATCH_METHOD, "structure": structure,
                    "reader_goal": "理清构件和方案", "anchor": anchor,
                    "trials": {chosen: {"cover": "大物件占据右侧", "key_card": "分解模型层次", "reader_check": "沿标注阅读"},
                               alternate: {"cover": "双列分组", "key_card": "横向流程", "reader_check": "逐项比对"}},
                    "decision": "按重要对象位置与信息密度取舍"}
                draft = {"note": anchor}
                self.assertEqual(xhs_visual.selection(protocol, draft=draft)[1], chosen)
                protocol["candidates"].pop("13")
                with self.assertRaisesRegex(ValueError, "候选评分"):
                    xhs_visual.selection(protocol, draft=draft)

    def test_recent_use_changes_the_shortlist_without_relaxing_the_content_floor(self):
        _, library = xhs_visual.style_library(xhs_visual.OPEN_VERSION)
        self.protocol["version"] = xhs_visual.OPEN_VERSION
        self.protocol["selected"] = "06"
        self.protocol["reference"]["path"] = library["06"]["samples"][0]["path"]
        self.protocol["candidates"] = {
            style: {"grades": dict.fromkeys(xhs_visual.MATCH, 4 if style in ("04", "06") else 3),
                    "evidence": "原文设备设计", "limit": "有限的设备素材", "treatment": f"独立版式 {style}"}
            for style in library
        }
        self.protocol["candidates"]["04"]["grades"]["mobile"] = 5
        self.protocol["candidates"]["09"]["grades"] = dict.fromkeys(xhs_visual.MATCH, 5)
        self.protocol["candidates"]["09"]["grades"]["assets"] = 2
        anchor = "原文解释设备的部件和设计。"
        self.protocol["matching"] = {
            "method": xhs_visual.COVER_MATCH_METHOD, "reader_goal": "看懂设备取舍",
            "structure": "explain", "anchor": anchor, "decision": "用剖面显示部件关系",
            "trials": {
                "04": {"cover": "工程图全景", "key_card": "水平标注", "reader_check": "从左到右阅读"},
                "06": {"cover": "实物大比例剖面", "key_card": "垂直连接", "reader_check": "沿部件阅读"},
            },
        }
        draft = {"note": anchor}
        with self.assertRaisesRegex(ValueError, "--flow"):
            xhs_visual.selection(self.protocol, draft=draft)
        history = [{"style": "xhs-open-v3/04"}, {"style": "xhs-five-v2/04"}]
        scores, winner = xhs_visual.selection(self.protocol, draft=draft, history=history)
        self.assertEqual(scores["04"], 83)
        self.assertEqual(scores["09"], 91)
        self.assertEqual(winner, "06")
        self.protocol["selected"] = "04"
        with self.assertRaisesRegex(ValueError, "排序不符"):
            xhs_visual.selection(self.protocol, draft=draft, history=history)

    def test_repeated_cover_look_blocks_even_when_layouts_and_style_ids_differ(self):
        def cover(name, color, bounds, ink="black"):
            path = self.root / f"{name}.png"
            canvas = Image.new("RGB", (180, 240), color)
            ImageDraw.Draw(canvas).rectangle(bounds, fill=ink)
            canvas.save(path)
            return path

        new = cover("new", "#f3efe8", (30, 26, 142, 62))
        old = [
            cover("old1", "#f4f5fa", (22, 148, 148, 176)),
            cover("old2", "#f2ede4", (100, 89, 152, 140)),
            cover("old3", "#e5eff0", (19, 117, 57, 203)),
        ]
        rows = [{"work": f"W{i}", "style": f"xhs-open-v3/0{i}", "manifest_sha256": str(i),
                 "images": [path]} for i, path in enumerate(old, 1)]
        legacy = xhs_diversity.compare([new], rows)
        self.assertEqual(legacy["blockers"], [])
        self.assertNotIn("cover_look", legacy)

        report = xhs_diversity.compare([new], rows, check_cover=True)
        self.assertEqual(report["cover_look"]["matches"], ["W1", "W2", "W3"])
        with self.assertRaisesRegex(ValueError, "3 张浅色"):
            xhs_diversity.validate_review(report, {})

        report = xhs_diversity.compare([new], rows[:2], check_cover=True)
        self.assertFalse(report["cover_look"]["blocked"])
        with self.assertRaisesRegex(ValueError, "style_identity"):
            xhs_diversity.validate_review(report, {})
        xhs_diversity.validate_review(report, {
            "style_identity": {"cover": "浅纸底上的关键词", "key_card": "大字标出关键步骤"}})

        focal = cover("focal", "#f3efe8", (20, 80, 157, 194), "#283948")
        report = xhs_diversity.compare([focal], rows, check_cover=True)
        self.assertEqual(report["cover_look"]["matches"], [])
        self.assertFalse(report["cover_look"]["blocked"])

    def test_recolored_duplicate_layout_is_blocked_but_new_composition_is_allowed(self):
        def cards(folder, fg, bg, vertical):
            folder.mkdir()
            result = []
            for i in range(5):
                path = folder / f"card-{i}.png"
                image = Image.new("RGB", (360, 480), bg)
                d = ImageDraw.Draw(image)
                if vertical:
                    d.rectangle((60, 45, 113, 410 - i), fill=fg)
                    d.rectangle((205, 120 + i, 305, 375), fill=fg)
                else:
                    d.rectangle((24, 96, 334, 145 + i), fill=fg)
                    d.rectangle((24, 253, 334, 287), fill=fg)
                image.save(path)
                result.append(path)
            return result
        old = cards(self.root / "old", "black", "white", True)
        recolored = cards(self.root / "recolored", "navy", "yellow", True)
        distinct = cards(self.root / "distinct", "black", "white", False)
        row = {"work": "W1", "manifest_sha256": "mock", "images": old}
        report = xhs_diversity.compare(recolored, [row])
        self.assertFalse(report["matches"][0]["exact_reuse"])
        self.assertEqual(report["blockers"], ["W1"])
        with self.assertRaisesRegex(ValueError, "构图高度重复"):
            xhs_diversity.validate_review(report, {})
        report = xhs_diversity.compare(distinct, [row])
        self.assertEqual(report["blockers"], [])
        self.assertEqual(report["alerts"], [])
        xhs_diversity.validate_review(report, {})

    def test_history_uses_actual_latest_distinct_topics(self):
        from hashlib import sha256
        import os
        ids = ("FLOW-20261218-0000000000000001", "FLOW-20261218-0000000000000002")
        base = self.root / "交付"
        base.mkdir()
        for work, flow, mtime, count in (("W1", ids[0], 100, 5),
                                         ("W2", ids[0], 200, 5),
                                         ("W3", ids[1], 300, 6),
                                         ("W4", ids[0], 400, 7)):
            folder = base / f"{work}-{flow}"
            folder.mkdir()
            names, files = [], []
            for i in range(count):
                name = f"card-{i}.png"
                p = folder / name
                Image.new("RGB", (20, 20), (i, 0, 0)).save(p)
                names.append(name)
                files.append({"path": name, "sha256": sha256(p.read_bytes()).hexdigest()})
            p = folder / "成品清单.json"
            p.write_text(json.dumps({"content_variant": {"project_id": "test", "format": "image_note",
                                                          "title": work, "card_order": names},
                                     "package_manifest": {"inputs": {"flow_ref": flow, "work_ref": "#" + work},
                                                          "files": files}}))
            os.utime(p, (mtime, mtime))
        self.assertEqual([r["work"] for r in xhs_diversity.recent(self.root, "test", ids[1])], ["W2"])
        rows = xhs_diversity.recent(self.root, "test", "new")
        self.assertEqual([r["work"] for r in rows], ["W3", "W2"])
        self.assertEqual([len(r["images"]) for r in rows], [6, 5])
        contact = self.root / "contact"
        xhs_diversity.contact_sheet(rows, contact)
        with Image.open(contact / "近期成品.png") as image:
            self.assertEqual(image.size, (720, 648))
        report = json.loads((contact / "近期成品.json").read_text())
        self.assertEqual(len(report["notes"]), 2)
        self.assertEqual(report["references"], xhs_diversity.references(rows))
        self.assertEqual([note["work"] for note in report["notes"]], ["W3", "W2"])
        plan = {"recent": xhs_diversity.references(rows), "concept": "原创构图",
                "contrasts": {"W2": "布局差异 A", "W3": "布局差异 B"}}
        xhs_diversity.validate_plan(plan, rows)
        with self.assertRaisesRegex(ValueError, "近期成品版本不符"):
            xhs_diversity.validate_plan(dict(plan, recent=[]), rows)

    def test_review_and_actual_files_travel_together(self):
        draft, paths = self.draft_with_review()
        item = {"format": "image_note", "planning_work": "W1", "angle_ref": "test",
                "evidence": [{"claim_ref": "test", "publisher": "TEST", "source_url": "https://example.test/test"}]}
        out = self.root / "reviewed"
        out.mkdir()
        graphic_delivery.write_package(out, "test", "test", "W2", item, draft, card_images=paths)
        manifest = json.loads((out / "成品清单.json").read_text())
        self.assertEqual(manifest["content_variant"]["visual_style"], "xhs-five-v2/04")
        self.assertIn("出图自审.json", [row["path"] for row in manifest["package_manifest"]["files"]])
        self.assertEqual(manifest["production_check"]["concrete_structure_review"], "pass")
        self.assertEqual((out / "card-01.png").read_bytes(), paths[0].read_bytes())
        note = (out / "正文.md").read_text(encoding="utf-8")
        preview = (out / "预览.html").read_text(encoding="utf-8")
        self.assertNotIn("## 来源", note)
        self.assertNotIn("<h2>来源</h2>", preview)
        for reader_visible in (note, preview):
            self.assertNotIn("https://example.test/test", reader_visible)
            self.assertNotIn("example.test", reader_visible)
            self.assertNotIn("TEST", reader_visible)
            self.assertNotIn("<a", reader_visible)
            self.assertNotIn("href=", reader_visible)
        self.assertEqual("https://example.test/test", manifest["citation_map"]["note"][0]["source_url"])
        altered = copy.deepcopy(draft)
        altered["cards"][0]["body"] += "换稿。"
        with self.assertRaisesRegex(ValueError, "自审快照不符"):
            xhs_visual.approved_review(altered, paths)
        Image.new("RGB", xhs_visual.SIZE, "red").save(paths[0])
        with self.assertRaisesRegex(ValueError, "自审快照不符"):
            xhs_visual.approved_review(draft, paths)

    def test_reader_visible_source_links_and_ai_notices_block_delivery(self):
        draft, paths = self.draft_with_review()
        item = {"format": "image_note", "planning_work": "W1", "angle_ref": "test",
                "evidence": [{"claim_ref": "test", "publisher": "TEST", "source_url": "https://example.test/test"}]}
        mutations = {
            "标题": lambda copy: copy.update(title="隔离测试 https://example.test/test"),
            "正文": lambda copy: copy.update(note=copy["note"] + "\n原文见 https://example.test/test"),
            "图卡标题": lambda copy: copy["cards"][0].update(title="交付测试 www.example.test 第1页"),
            "图卡正文": lambda copy: copy["cards"][0].update(
                body="详情见 https://example.test/test，这是一段用来核验测试输入与实际图片打包的合成文字。"),
            "协议相对链接": lambda copy: copy.update(note=copy["note"] + "\n原文见 //example.test/test"),
            "来源分节": lambda copy: copy.update(note=copy["note"] + "\n## 来源\n发布机构"),
            "AI 参与说明": lambda copy: copy.update(note=copy["note"] + "\n本文使用 AI 辅助撰写。"),
        }
        for label, mutate in mutations.items():
            with self.subTest(label=label):
                altered = copy.deepcopy(draft)
                mutate(altered)
                out = self.root / f"blocked-{len(list(self.root.iterdir()))}"
                out.mkdir()
                with self.assertRaisesRegex(ValueError, "来源链接|来源分节|参考来源分节|AI 参与说明"):
                    graphic_delivery.write_package(out, "test", "test", "W2", item, altered, card_images=paths)

    def test_a_high_score_does_not_override_visual_blocker(self):
        draft, paths = self.draft_with_review()
        self.protocol["review"]["rounds"][0]["blockers"] = ["首图读者看不到主标题"]
        with self.assertRaisesRegex(ValueError, "自审未达线或有阻断"):
            xhs_visual.approved_review(draft, paths)

    def vehicle_record(self, row):
        record = copy.deepcopy(row["structure_review"][0])
        record.update(presence="present", evidence="合成测试：核对第 1 页实图车辆的结构与连接")
        record.pop("no_object_reason", None)
        record["objects"] = [{
            "name": "合成测试车辆", "kind": "vehicle",
            "checks": {key: "pass" for key in ("structure", "proportion", "perspective", "connections")},
            "evidence": "合成测试：轮拱、轴距、车身连接和透视关系一致",
            "reference": "合成测试：可靠车型三视图",
        }]
        return record

    def test_concrete_structure_record_is_required_and_persisted_with_the_package(self):
        draft, paths = self.draft_with_review()
        row = draft["xhs_visual"]["review"]["rounds"][0]
        row["structure_review"][0] = self.vehicle_record(row)
        audit = xhs_visual.approved_review(draft, paths)
        saved = audit["review"]["rounds"][0]["structure_review"][0]
        self.assertEqual("present", saved["presence"])
        self.assertEqual(row["image_sha256"][0], saved["sha256"])
        self.assertEqual({"pass"}, set(saved["objects"][0]["checks"].values()))
        item = {"format": "image_note", "planning_work": "W1", "angle_ref": "test",
                "evidence": [{"claim_ref": "test", "publisher": "TEST", "source_url": "https://example.test/test"}]}
        out = self.root / "concrete-record"
        out.mkdir()
        graphic_delivery.write_package(out, "test", "test", "W2", item, draft, card_images=paths)
        stored = json.loads((out / "出图自审.json").read_text())
        self.assertEqual(saved, stored["review"]["rounds"][0]["structure_review"][0])

    def test_vehicle_failure_and_unknown_block_even_with_full_visual_and_copy_scores(self):
        for state in ("fail", "unknown"):
            with self.subTest(state=state):
                draft, paths = self.draft_with_review()
                row = draft["xhs_visual"]["review"]["rounds"][0]
                record = self.vehicle_record(row)
                record["objects"][0]["checks"]["connections"] = state
                row["structure_review"][0] = record
                visual, copy, failures = xhs_visual.assessment(row, len(paths))
                self.assertEqual(100, visual)
                self.assertEqual(100, copy)
                self.assertGreater(failures, 0)
                with self.assertRaisesRegex(ValueError, "视觉自审未达线或有阻断"):
                    xhs_visual.approved_review(draft, paths)

    def test_a_recognizable_vehicle_note_without_structure_record_cannot_pass(self):
        draft, paths = self.draft_with_review()
        row = draft["xhs_visual"]["review"]["rounds"][0]
        row["cards"][0]["observed"] = "车辆轮廓可辨，整体完成"
        row.pop("structure_review")
        with self.assertRaisesRegex(ValueError, "具象主体结构审查"):
            xhs_visual.assessment(row, len(paths))
