#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""W400 v12 实际核验、新自审、文档生成与不可变清单封包（仅本地内部候选）。

不登记、不激活、不发布；不修改v11、正式刊期或旧报告。
本脚本在唯一的新目录中运行一次：所有核验对象均为已落盘的 v12 实际文件。
"""
from pathlib import Path
from datetime import datetime
import hashlib
import json
import re
import sys
from PIL import Image, ImageChops
from lxml import html as LH

D = Path(__file__).resolve().parent.parent
ROOT = D.parent.parent
V11 = D.with_name("公众号周刊-2026-12-14-真实渲染返工-v11")
W374 = D.with_name("公众号周刊-2026-12-14-C05独立复核报告-v11-W374")
sys.path.insert(0, str(ROOT))
from opsloop.concrete_structure import validate_structure_review
from opsloop.wechat_weekly_versions import validate_reader_html

EXPECTED_V11_MANIFEST = "889c9ca8d7f0795ef03fc93898c7958a056b521ffcba155049d628309e3b865f"
EXPECTED_V11_SUMS = "234d3a6458077f7418c5c03d1b89177f99bbf0e102f26e50c697b934a0a4d6b6"
EXPECTED_REPORTS = {
    "公众号周刊配图v11-C05独立复核报告.json": "417ac2d4de1007cfc9aa80bf369e31fa19593c36758788063d9d953946736ddc",
    "公众号周刊配图v11-C05独立复核报告.md": "2afb58466d9f19fc2e4a0ae103324da933abd87b894af9a504c123a8e9ac9be1",
}
EXPECTED_V11_COVER = {
    "封面/03-物理AI交付-封面-900x383-定稿.png": "1a45260eaf285c04b98291be62a49cf1faaa569735731888242ae21e901419cb",
    "封面/03-物理AI交付-中央方裁-383x383-定稿.png": "c230ef0d19b98d544f5064020c74613fe458e8a3fb001c892cc21e0217c1396e",
}
NEW_WIDE = "封面/03-物理AI交付-原创机制封面-900x383.png"
NEW_CROP = "封面/03-物理AI交付-原创机制中央方裁-383x383.png"
NEW_RAW2X = "制作素材/03-原创机制封面-2x原稿.png"
NOW = datetime.now().astimezone().isoformat()
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
read = lambda p: json.loads(Path(p).read_text(encoding="utf8"))
written = []


def info(rel, base=D):
    p = base / rel
    o = {"file": rel, "bytes": p.stat().st_size, "sha256": sha(p)}
    if p.suffix.lower() in (".png", ".jpg", ".jpeg"):
        with Image.open(p) as im:
            im.load()
            o.update(width=im.width, height=im.height, mode=im.mode, format=im.format, decode="pass")
    return o


def write_new(rel, text):
    p = D / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    assert not p.exists(), f"refuse overwrite: {rel}"
    with p.open("x", encoding="utf8", newline="") as f:
        f.write(text)
    written.append(rel)


def jwrite(rel, obj):
    write_new(rel, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def im(rel, base=D):
    with Image.open(base / rel) as q:
        q.load()
        return q.copy()


def parent_check():
    assert sha(V11 / "文件清单.json") == EXPECTED_V11_MANIFEST
    assert sha(V11 / "SHA256SUMS.txt") == EXPECTED_V11_SUMS
    vm = read(V11 / "文件清单.json")
    assert vm["work"] == "W371" and vm["version"] == "v11" and vm["parent_version"] == "v10"
    assert vm["file_count_excluding_manifest_and_digest_indexes"] == 94
    assert vm["file_count_total_including_indexes"] == 97
    assert len(vm["files"]) == 94
    for e in vm["files"]:
        p = V11 / e["file"]
        assert p.stat().st_size == e["bytes"] and sha(p) == e["sha256"], e["file"]
    ls = (V11 / "SHA256SUMS.txt").read_text(encoding="utf8").splitlines()
    assert len(ls) == 96
    for line in ls:
        h, rel = line.split("  ", 1)
        assert sha(V11 / rel) == h, rel
    assert len([p for p in V11.rglob("*") if p.is_file()]) == 97
    for fn, h in EXPECTED_REPORTS.items():
        assert sha(W374 / fn) == h
    for rel, h in EXPECTED_V11_COVER.items():
        assert sha(V11 / rel) == h


def check_payload():
    parent_check()
    spec = read(D / "版本登记规格.json")
    order = read(D / "发布顺序与标题摘要.json")
    assert spec["version_id"] == "v12" and spec["work"] == "W400" and spec["parent_version"] == "v11"
    assert spec["status"] == "reference_only_not_registered"
    assert spec["license_distribution"]["required"] is False
    assert "archive" not in json.dumps(spec["license_distribution"], ensure_ascii=False).lower()
    assert order["version"] == "v12"
    covers = [a["cover_source"] for a in spec["articles"]]
    crops = [a["crop_source"] for a in spec["articles"]]
    bodies = [str(p.relative_to(D)) for p in sorted((D / "正文配图").glob("*.png"))]
    names = covers + crops + bodies
    assert covers[2] == NEW_WIDE and crops[2] == NEW_CROP and len(names) == 9
    assert [a["cover"] for a in order["articles"]] == covers
    assert [a["cover_square"] for a in order["articles"]] == crops
    files_info = [info(n) for n in names]
    dims = [(f["width"], f["height"]) for f in files_info]
    assert dims == [(900, 383)] * 3 + [(383, 383)] * 3 + [(1200, 760)] * 3
    assert all(f["format"] == "PNG" and f["mode"] == "RGB" and f["decode"] == "pass" for f in files_info)
    for i in range(3):
        a, b = im(names[i]), im(names[i + 3])
        assert a.size == (900, 383) and b.size == (383, 383)
        assert ImageChops.difference(a.crop((258, 0, 641, 383)), b).getbbox() is None, i + 1

    # 七张继承成品图与 v11 逐字节一致（B1/B2 两套封面/方裁 + 三张正文图）。
    inherited_finals = [names[i] for i in (0, 1, 3, 4, 6, 7, 8)]
    for n in inherited_finals:
        assert sha(D / n) == sha(V11 / n), n
    # 继承全集（组装白名单）均逐字节一致。
    for p in D.rglob("*"):
        if not p.is_file():
            continue
        rel = str(p.relative_to(D))
        if rel.startswith("制作脚本/") or rel.startswith("检查/"):
            continue
        q = V11 / rel
        if q.is_file() and rel not in ("发布顺序与标题摘要.json", "发布顺序与标题摘要.md", "正文配图规划与落位.md",
                                       "版本登记规格.json", "整期发布.html", "整期预览.html",
                                       "逐篇发布/03-从机器人演示到自动驾驶路测-真实交付门槛.html",
                                       "手机预览/单张-360px/03-封面-360px.png", "手机宽度合览.png",
                                       "手机预览/中央方裁原寸合览.png"):
            assert sha(q) == sha(p), f"unexpected inherited mismatch: {rel}"

    # 第三篇新图是独立的新文件；元数据中没有第三方字样，不是旧图改色或改名。
    assert files_info[2]["sha256"] == "adae1b811501b010cee28f1b1930ac97c0bfbbe7d5b703d2d3b14676e1edb8f2"
    assert files_info[5]["sha256"] == "9e86a08e96eb8b232e6f41f6188b92fd3eb7468d1fa87ed2ee77fdc4d8093cd8"
    for n in (NEW_WIDE, NEW_CROP, NEW_RAW2X):
        with Image.open(D / n) as q:
            assert not any("Optimus" in str(v) or "Cybercab" in str(v) or "Tesla" in str(v) or "Sikander" in str(v)
                           or "Lcaa9" in str(v) or "CC BY" in str(v) or "Creative Commons" in str(v)
                           for v in q.info.values()), n
    raw = im(NEW_RAW2X)
    assert raw.size == (1800, 766) and raw.mode == "RGB"
    with Image.open(D / NEW_RAW2X) as q:
        assert q.format == "PNG" and q.mode == "RGB" and q.size == (1800, 766)
    assert ImageChops.difference(raw.resize((900, 383), Image.Resampling.LANCZOS), im(NEW_WIDE)).getbbox() is None
    with Image.open(D / NEW_WIDE) as q:
        assert q.info.get("Author") is None and q.info.get("License") is None and len(q.info) == 0

    # 新预览与合览的像素级关系。
    p360 = "手机预览/单张-360px/03-封面-360px.png"
    p600 = "手机预览/单张-600px/03-封面-600px.png"
    wide = im(NEW_WIDE)
    assert im(p360).size == (360, 153) and ImageChops.difference(wide.resize((360, 153), Image.Resampling.LANCZOS), im(p360)).getbbox() is None
    assert im(p600).size == (600, 255) and ImageChops.difference(wide.resize((600, 255), Image.Resampling.LANCZOS), im(p600)).getbbox() is None
    bnew = im("手机宽度合览.png")
    bold = im("手机宽度合览.png", V11)
    assert bnew.size == (392, 595)
    assert ImageChops.difference(bnew.crop((0, 0, 392, 402)), bold.crop((0, 0, 392, 402))).getbbox() is None
    assert ImageChops.difference(bnew.crop((16, 424, 376, 577)), im(p360)).getbbox() is None
    sb = im("手机预览/中央方裁原寸合览.png")
    sbo = im("手机预览/中央方裁原寸合览.png", V11)
    assert sb.size == (415, 1285)
    assert ImageChops.difference(sb.crop((0, 0, 415, 862)), sbo.crop((0, 0, 415, 862))).getbbox() is None
    assert ImageChops.difference(sb.crop((16, 884, 399, 1267)), im(NEW_CROP)).getbbox() is None
    assert sha(D / p360) != sha(V11 / p360)
    assert sha(D / "手机预览/中央方裁原寸合览.png") != sha(V11 / "手机预览/中央方裁原寸合览.png")
    assert sha(D / "手机宽度合览.png") != sha(V11 / "手机宽度合览.png")
    for rel in ["手机预览/单张-360px/01-封面-360px.png", "手机预览/单张-360px/02-封面-360px.png",
                "手机预览/01-四层业务验收框架-600px实宽.png", "手机预览/02-说话时仍观察机制-600px实宽.png",
                "手机预览/03-物理AI部署四维-600px实宽.png", "手机预览/正文图600px实宽合览.png"]:
        assert sha(D / rel) == sha(V11 / rel)
        with Image.open(D / rel) as q:
            assert q.mode == "RGB" and q.format == "PNG"

    # 三份更新 HTML：实际解码、图片引用、正式文案不变、无旧素材痕迹。
    hero_pat = re.compile(r'<figure class="hero"><img class="cover" src="(?:\.\./)?封面/03-[^"]+"[^>]*>.*?</figure>', re.S)
    def without_hero03(s):
        m = hero_pat.findall(s)
        assert len(m) == 1
        return hero_pat.sub("", s, count=1)
    bad = re.compile(r'https?://|<a\b|<script|<!--|\son[a-z]+\s*=|AI参与说明|AI辅助写作|Optimus|Cybercab|Tesla|Sikander|Lcaa9|Wikimedia|CC[- ]?BY[- ]?SA|Creative Commons|定稿\.png', re.I)
    html_rows = []
    html_files = ["整期发布.html", "整期预览.html"] + [a["body_source"] for a in spec["articles"]]
    for rel in html_files:
        s = (D / rel).read_text(encoding="utf8")
        s0 = (V11 / rel).read_text(encoding="utf8")
        visible = validate_reader_html(s)
        assert not bad.search(s), f"forbidden reader-visible residue in {rel}: {bad.search(s).group(0)}"
        if rel in ("逐篇发布/01-AI越快越强-任务验收标准.html", "逐篇发布/02-实时AI的新变化-说话时仍能观察画面.html"):
            assert s == s0
        elif rel == "整期预览.html":
            assert s.count("v12") == 2 and "v11" not in s
            assert without_hero03(s) == without_hero03(s0).replace("v11", "v12")
        elif rel == "整期发布.html":
            assert "v11" not in s and "v12" not in s
            assert "http://" not in s and "https://" not in s
            assert without_hero03(s) == without_hero03(s0)
        else:
            assert without_hero03(s) == without_hero03(s0)
        refs = LH.fromstring(s).xpath("//img/@src")
        expected_count = 2 if rel.startswith("逐篇发布/") else 6
        assert len(refs) == expected_count, (rel, refs)
        for r in refs:
            p = (D / rel).parent / r
            p = p.resolve()
            assert p.is_relative_to(D) and p.is_file(), (rel, r)
            assert str(p.relative_to(D)) in names, (rel, r)
        if rel in ("整期发布.html", "整期预览.html", "逐篇发布/03-从机器人演示到自动驾驶路测-真实交付门槛.html"):
            assert sum(1 for r in refs if r.endswith("03-物理AI交付-原创机制封面-900x383.png")) == 1
            assert ("原创抽象机制图" in s or "原创抽象机制示意" in s) and "不是成熟度评分" in s
        html_rows.append({"file": rel, "bytes": (D / rel).stat().st_size, "sha256": sha(D / rel),
                          "parent_sha256": sha(V11 / rel), "changed_from_parent": sha(D / rel) != sha(V11 / rel),
                          "image_refs": refs, "validate_reader_html": "pass", "reader_residue_scan": "pass",
                          "body_and_other_html_unchanged": rel.startswith("逐篇发布/") and rel.endswith(("01-AI越快越强-任务验收标准.html", "02-实时AI的新变化-说话时仍能观察画面.html")) or rel not in ("逐篇发布/01-AI越快越强-任务验收标准.html", "逐篇发布/02-实时AI的新变化-说话时仍能观察画面.html")})

    # 资产层面不存在任何旧照片、旧许可或旧衍生件类型。
    dirs = {str(p.relative_to(D)) for p in D.rglob("*") if p.is_dir()}
    assert "原始素材" not in dirs and "许可伴随件" not in dirs and not any("原始素材" in x or "许可伴随件" in x for x in dirs)
    all_actual = [p for p in D.rglob("*") if p.is_file()]
    assert not [p for p in all_actual if p.suffix.lower() in (".jpg", ".jpeg", ".zip")]
    assert not [p for p in all_actual if any(tok in str(p.relative_to(D)).lower() for tok in ("optimus", "cybercab", "tesla", "cc-by", "commons", "sikander", "lcaa9"))]
    # 图标/Preview文件之外，没有任何第三方许可文件名。
    assert not [p for p in all_actual if "许可完整伴随" in p.name or "CC-BY-SA" in p.name]
    return spec, order, covers, crops, bodies, names, files_info, html_rows


# ---------- C03 本轮逐图自审（实际逐张打开 v12 成品后填写） ----------
def build_structure_rows(names, files_info):
    def ob(name, kind, evidence, reference):
        return {"name": name, "kind": kind,
                "checks": {"structure": "pass", "proportion": "pass", "perspective": "pass", "connections": "pass"},
                "evidence": evidence, "reference": reference}
    ref_b1 = "v12继承的原创业务核验场景：制作素材/01-业务核验-写实场景-r3.png、01-screen.png；制作脚本/render_scenes_v10-r3.swift。"
    ref_b2 = "v12继承的原创持续观察场景：制作素材/02-持续观察-写实场景-r3.png、02-screen.png、帧1.png、帧2.png；制作脚本/render_scenes_v10-r3.swift。"
    rows = []
    def row(i, evidence, objects=(), reason=None):
        q = {"page": i, "file": names[i - 1], "sha256": files_info[i - 1]["sha256"],
             "presence": "present" if objects else "none", "evidence": evidence, "objects": list(objects)}
        if not objects:
            q["no_object_reason"] = reason
        rows.append(q)

    row(1, "900×383实际原图：两行白色主标题“AI 越快越强／验收越要重做”与副题完整；左侧AI输出把高风险投诉误入普通队列，右侧原始要求为人工复核，底部红色“关键错误·不予验收”清楚，文字与图示无重叠。", [
        ob("显示器与支架", "equipment", "窄黑边矩形屏面轻微透视但四边平直；银灰立柱从屏底中部下接扁脚座，脚座在键盘后方的台面，前后层次连续、无穿模。", ref_b1),
        ob("键盘", "product", "多排暗色键帽落在银白薄底板上，宽度小于屏，前缘近水平；键盘在屏脚座前下方且共同落于桌面，没有与支座粘连。", ref_b1),
        ob("鼠标", "product", "右下深色弧形小壳鼠标与键盘留出间隔，底缘贴桌面，体积明显小于键盘，与屏及脚座分离。", ref_b1)])
    row(2, "900×383实际原图：浅青短签“实时 AI”、白色主标题“说话时仍在观察”与副题完整；屏内A帧左青柱右蓝块、B帧左蓝块右青柱，下方青绿语音条；屏前左侧为扬声器，台面右前放蓝块与青柱。", [
        ob("持续观察终端与支架", "equipment", "深色屏框四边平直闭合，A/B两窗与青绿语音条都在框内；银灰立柱从屏底接扁脚座并落桌面，左前深青扬声器不是屏支脚。", ref_b2),
        ob("圆柱扬声器", "product", "左前深青圆柱的椭圆顶面、侧壁和底缘连续，顶面青色环清楚，直立落台面，与后方银色屏脚座分离。", ref_b2),
        ob("前景蓝块", "other", "蓝色方块有顶面与两个侧面，棱边方向一致，落在白托板左区，与屏保持前后距离。", ref_b2),
        ob("前景青柱", "other", "青色圆柱有椭圆顶面与竖直侧壁，底接白托板右区，与左侧蓝块留缝，不穿屏或桌面。", ref_b2),
        ob("前景白托板", "other", "白色圆角薄板前缘、右圆角和厚度可见，实际承托蓝块与青柱，位于屏脚座右前方。", ref_b2),
        ob("屏内A帧物组", "other", "A窗浅色托板上左青柱右蓝方块，蓝块棱线与青柱椭圆顶完整，两者底均落在板面内，没有溢出小窗。", "制作素材/帧1.png；本地原创几何物组。"),
        ob("屏内B帧物组", "other", "B窗把蓝方块放左、青圆柱放右，两者以相同透视落在同一浅色板上，未超出B窗。", "制作素材/帧2.png；本地原创几何物组。")])
    row(3, "900×383实际原图：深蓝渐变底上两行白色主标题“从演示到交付／还有几道门槛”和浅色副题“物理AI的四道交付门槛”完整；冰蓝光路自左向右穿过四个等宽圆角门框、菱形节点与小箭头，门框下四组标签“自主程度、环境适配、运行可靠性、交付条件”均完整对齐；画面无车辆、机器人、人物等具象造型，也无旧照片或品牌痕迹。", reason="纯原创抽象机制图：内容仅为标题、副题、圆角矩形关卡、点线光路、箭头、装饰性字样与抽象光晕；不描摹真实产品、设备、人物或场景，不是具象主体。")
    row(4, "383×383实际方裁：两行主标题、副题、屏幕、键盘、鼠标均完整；屏右缘和鼠标留边未被切，红色“关键错误·不予验收”整条完整，支架、键盘、鼠标的前后关系可辨。", [
        ob("显示器与支架", "equipment", "裁区中屏框上、左、右三边完整，屏面依然平直；银立柱从屏底连到横脚座，脚座与键盘前后排列、不越底边。", ref_b1),
        ob("键盘", "product", "多排暗色按键与银白薄底板完整入画，前缘水平，位于脚座前方，左右没有截掉的键帽结构。", ref_b1),
        ob("鼠标", "product", "键盘右后方的深色小弧壳呈完整轮廓，底贴台面，与键盘间隔明确、未粘连。", ref_b1)])
    row(5, "383×383实际方裁：青色小签、白标题“说话时仍在观察”和副题完整；屏幕、A/B两窗、语音条、左前扬声器、右前蓝块、青柱与白托板都在画内，主体两侧及底边均留有余量。", [
        ob("终端与支架", "equipment", "屏的四边、内部A/B窗口和语音条完整，屏下银灰立柱连到扁脚座，位于前景物之后；左前扬声器与脚座分开。", ref_b2),
        ob("圆柱扬声器", "product", "左下深青圆柱的椭圆顶和直立侧壁完整，底接台面，未触底边或右边，且不与屏支脚黏连。", ref_b2),
        ob("前景蓝块", "other", "右前方块显示顶面和侧面，落在白板左区，棱角完整，与右侧青柱分开。", ref_b2),
        ob("前景青圆柱", "other", "右前青色圆柱的椭圆顶与侧壁完整，底落白托板右区，右侧轮廓未被裁掉。", ref_b2),
        ob("前景白托板", "other", "圆形圆角薄板的前缘和右圆角完整，实际承托蓝块与青柱，不悬空、不穿入屏。", ref_b2),
        ob("屏内A帧物组", "other", "左屏A小窗内浅色板承托左青柱、右蓝方块，两物完整留在窗内。", "制作素材/帧1.png；本地原创几何物组。"),
        ob("屏内B帧物组", "other", "右屏B小窗内蓝方块在左、青圆柱在右，底面与白板接合，三面透视协调。", "制作素材/帧2.png；本地原创几何物组。")])
    row(6, "383×383实际方裁：与900×383横版(258,0,641,383)逐像素一致；两行标题、副题、四道圆角门框、01–04编号以及四组标签“自主程度、环境适配、运行可靠性、交付条件”全部入画，左右门框与底边留余量，无切字、叠字或错位，光路在左右边界自然延续。", reason="纯原创抽象机制图：圆角关卡、点线光路、箭头、文字和光晕均为几何/排版元素，无任何具象主体或真实场景。")
    row(7, "1200×760实际原图：标题“四层验收，不只是一个总分”与副题完整；四条色带自上而下为01关键错误（红标“一票否决”）、02基本质量、03核验成本、04资源投入；04带右侧有“成本↔质量收益”，底部“关系”与“纯示意”说明可读，文字未叠、无越界。", reason="纯文字、色带、编号与关系箭头构成的验收框架图，无人物、车辆、设备、建筑等具象物。")
    row(8, "1200×760实际原图：标题“两种观察，差别发生在说话时”完整；上方A灰区“假设：只依据开口前的一帧”配灰帧框和箭头，下方B绿区“说话期间持续观察”的三帧与绿色箭头顺序连接，蓝色语音条与“感知基础≠必然及时纠正”齐全，底部非实测说明可读。", reason="纯界面占位、状态色块、文字、时间箭头组成的机制对照图，不描摹真实产品页面或实体设备。")
    row(9, "1200×760实际原图：标题“能演示≠能交付”与副题“四个维度，分别核对证据”清楚；四张等宽白卡依次为01操作方式／自主程度、02环境适配、03运行可靠性、04实际交付条件，各列“先问／核验什么”文字完整互不遮挡，底注注明非成熟度评分且不含虚构数据。", reason="四列文字问题框架与不等号，不含车辆、机械、人物、建筑或真实场景。")
    return rows


def main():
    spec, order, covers, crops, bodies, names, files_info, html_rows = check_payload()
    inherited_finals = [names[i] for i in (0, 1, 3, 4, 6, 7, 8)]
    now = NOW
    rows = build_structure_rows(names, files_info)
    gate = validate_structure_review(rows, [f["sha256"] for f in files_info])
    assert gate["passed"] and not gate["blocking"], gate
    assert len(rows) == 9 and len({r["sha256"] for r in rows}) == 9

    # 报告 v12 实际逐项结论；不把 v11 的 C05 pass 挪作 v12 结论。
    cover_wide_info = files_info[2]
    cover_crop_info = files_info[5]
    raw_info = info(NEW_RAW2X)
    p360 = info("手机预览/单张-360px/03-封面-360px.png")
    p600 = info("手机预览/单张-600px/03-封面-600px.png")
    board_w = info("手机宽度合览.png")
    board_s = info("手机预览/中央方裁原寸合览.png")
    scene1_outputs = [files_info[0], files_info[3]]
    scene2_outputs = [files_info[1], files_info[4]]
    diag_outputs = [files_info[6], files_info[7], files_info[8]]
    script_r3 = info("制作脚本/render_scenes_v10-r3.swift")
    script_paint = info("制作脚本/paint_screen_textures_v10.py")
    cover_script = info("制作脚本/generate_original_cover03.py")
    font_license = info("证据/Noto-Sans-CJK-SIL-OFL-1.1.txt")

    prior = [
        {"id": "B1", "v11_c05": "pass", "v12_status": "inherited_byte_identical_reopened_by_C03_pending_C05",
         "evidence": "封面01横版与方裁均与v11逐字节一致（C05 W374已判pass）；本版重新实际打开两图及360px/原寸合览，结构与文案未改。"},
        {"id": "B2", "v11_c05": "pass", "v12_status": "inherited_byte_identical_reopened_by_C03_pending_C05",
         "evidence": "封面02横版与方裁均与v11逐字节一致（C05 W374已判pass）；本版重新实际打开两图及360px/原寸合览，持续观察场景未改。"},
        {"id": "B3", "v11_c05": "pass", "v12_status": "superseded_by_original_third_party_free_artwork_pending_C05",
         "evidence": "v12第三篇封面03和方裁改为全新原创抽象机制图，旧照片、旧抠像蒙版及旧结构诊断全部不继承；B3原针对旧照片的结构修复问题不再适用于v12新图。新图具象主体=none，九页schema 1.1自审完整。"},
        {"id": "B4", "v11_c05": "unknown", "v12_status": "not_applicable_removed_pending_C05_confirmation",
         "evidence": "v12第三篇封面不含第三方摄影或旧共享相同方式许可素材；distribution_companions=[], 未携带旧许可文本、告知MD或许可ZIP，规格中license_distribution.required=false。旧照片的署名/同许可分发依赖已从候选载荷移除；实际渠道呈现仍由人工后续确认。"},
        {"id": "B5", "v11_c05": "unknown", "v12_status": "not_applicable_removed_pending_C05_confirmation",
         "evidence": "v12第三篇封面为圆角关卡、光路、箭头、文字与抽象光晕，不含真实车辆、机器人、人物、品牌标识或产品外观；旧照片及其抠像、诊断、许可和旧品牌图注均不在本目录。旧第三方权益依赖已去除，待C05独立确认移除完整性。"},
    ]

    audit = {
        "schema_version": "1.1",
        "work": "W400",
        "issue_id": spec["issue_id"],
        "version": "v12",
        "parent_version": "v11",
        "prior_quality_review": "W374 (v11); historical anchor only, not a v12 verdict",
        "checked_at": now,
        "production_verdict": "internal_candidate_pending_C05_and_user",
        "structure_gate": "pass",
        "structure_review": rows,
        "files": files_info,
        "cover03_design": {
            "title_lines": ["从演示到交付", "还有几道门槛"],
            "subtitle": "物理AI的四道交付门槛",
            "dimensions": ["自主程度", "环境适配", "运行可靠性", "交付条件"],
            "visual_language": "与01/02同组的深海军蓝渐变底、白色粗体双行主标题、浅蓝副题和青蓝冷色光；主视觉改为纯本地原创的抽象机制图。",
            "safe_area": "标题左起x=276，副题与两行主标题全部在中央方裁x=258..641内；四道关卡外框位于x=271..629、y=165..278，下方两行标签至y≈341，中央方裁完整保留标题、四关和全部标签。",
            "non_deceptive_note": "四道关卡等高、等宽、等亮度逻辑，光路宽度不编码数值；不表示成熟度评分、产品排名、实际测试数据或任何企业已达阶段。",
            "tool": "本地 Pillow 2×超采样（1800×766）→LANCZOS至900×383；方裁直接从最终横版取(258,0,641,383)，保证逐像素一致；未调用付费生图或外部服务。",
            "source_script": cover_script,
            "raw_2x": raw_info,
            "wide": cover_wide_info,
            "crop": cover_crop_info,
        },
        "prior_issue_resolution": prior,
        "self_review_rounds": [{
            "round": 1,
            "scope": "C03 v12全套实际PNG（9张）逐张打开，另实际打开新封面360px、600px预览及两张合览。",
            "verdict": "C03内部自审通过，待C05独立复核",
            "blocking": [],
            "notes": "新封面03经过草稿→最终排版检查：修改了背景实现方式（仍为本地Pillow）并复核最终实际文件；本记录是最终v12的完整C03自审。"
        }],
        "visual_scope": "实际逐张打开 v12 的九张最终 PNG（3横版+3方裁+3正文图）、新封面360px与600px单张预览、手机宽度合览及中央方裁原寸合览；同时核对三份更新 HTML 的图片引用、文字和预览。自审逐页绑定 v12 实际文件 SHA-256，不是沿用 v11 自审或 C05 报告。",
        "observed_360px": "手机宽度合览第三行新360px封面：双行主标题、副题、01–04编号、四道门形及“自主／程度、环境／适配、运行／可靠性、交付／条件”大字、光路与小箭头可辨；两侧“演示端／交付端”约6px且很小，作为装饰性辅助，不经由它们承载必要信息；核心内容亦由标题、关卡标签和HTML图注表达。600px预览下所有中文标签清楚。",
        "observed_600px": "600×255实际预览：两行标题、副题、四关编号与四组标签、箭头清楚，装饰英文DEMO/DELIVERY为浅色底字，无拼写或错位。",
        "not_verified": [
            "C05 对 v12 全套及九图的独立复核尚未进行；用户对 v12 最终视觉的认可未确认。",
            "未登记、未激活、未上传、未发布；公众号后台实际压缩、通道显示和平台适配仍需后续人工流程验证。",
            "B1/B2封面、三张正文图及整期正文事实沿用 v11 已核验内容；本轮未重新联网检索事实或重做 C05 的证据归因判决。",
            "字体仅本地栅格化、未随包分发；实际发布字体替代/渲染以渠道为准。",
        ],
        "publication_status": "not_registered_not_activated_not_published",
    }

    # ---------- 来源与许可（全部为 v12 当前记录） ----------
    lic = {
        "schema_version": "1.1", "work": "W400", "issue_id": spec["issue_id"], "version": "v12",
        "parent_version": "v11", "checked_at": now,
        "external_materials": [],
        "legacy_dependency_removed": {
            "scope": "v11 第三篇旧实拍合成封面、旧方裁、抠像/蒙版源、旧许可伴随件与旧图注",
            "in_v12": False,
            "only_retained_in": "只读 v11 历史目录",
            "no_external_photography_or_portrait": True,
            "no_cc_by_sa_or_share_alike_material": True,
            "no_brand_marks_or_product_likeness": True,
            "no_legacy_license_text_notice_or_zip": True,
            "no_legacy_derivative_photo_assets_or_diagnostics": True,
        },
        "original_cover03": {
            "name": "从演示到交付：四道门槛（纯原创抽象机制封面）",
            "kind": "本地原创抽象机制/文字设计，非真实产品实拍、非实测数据图",
            "tool": "Pillow + Python 标准库，本地从零绘制；2×超采样后LANCZOS缩至900×383；无外部图片输入、无付费生图。",
            "description": "深蓝冷色渐变底；主标题“从演示到交付／还有几道门槛”；副题“物理AI的四道交付门槛”；一条点线光路从左向右穿过四个等高、等宽的圆角关卡，依次标注01自主程度、02环境适配、03运行可靠性、04交付条件；两侧仅有装饰性DEMO/DELIVERY浅色字样、细线和光点。",
            "rights": "该项目C03为本次内部制作从零原创的图形与排版；不嵌入、描摹或重组任何第三方摄影、插画、肖像、商标、品牌标识、产品外观或旧许可素材。使用范围为项目内部审阅候选，待C05与用户确认后按项目授权和适用平台规则处理。",
            "source_script": cover_script,
            "raw_2x": raw_info,
            "outputs": [cover_wide_info, cover_crop_info],
            "previews": [p360, p600],
            "no_third_party_material": True,
            "no_model_generated_text_or_image": True,
            "font_files_redistributed": False,
        },
        "original_scenes": [
            {"name": "业务任务核验", "tool": "SceneKit + Metal + Pillow（仅本地，无外部生图）",
             "assets": "通用显示器、支架、键盘、鼠标，自拟业务界面文字与图层；无外部照片、无真实产品UI或品牌。",
             "outputs": scene1_outputs, "source_scripts": ["制作脚本/render_scenes_v10-r3.swift", "制作脚本/paint_screen_textures_v10.py"],
             "inherited_from": "v11 逐字节一致，v12未重渲染或改图"},
            {"name": "说话时持续观察", "tool": "SceneKit + Metal + Pillow（仅本地）",
             "assets": "原创终端、圆柱扬声器、白托板和蓝方块/青圆柱两帧；无真人、品牌或真实产品界面。",
             "outputs": scene2_outputs, "source_scripts": ["制作脚本/render_scenes_v10-r3.swift", "制作脚本/paint_screen_textures_v10.py"],
             "inherited_from": "v11 逐字节一致，v12未重渲染或改图"},
        ],
        "original_diagrams": [
            {"file": f["file"], "kind": "本地原创机制示意", "external_image": False, "output": f, "inherited_from": "v11 逐字节一致"}
            for f in diag_outputs
        ],
        "fonts": [
            {"tool": "Pillow 栅格化文字；字体文件不随候选分发，仅本地读取。",
             "source_path_relative_to_workspace": "work/W128_MetaMuse质检返工/字体/NotoSansCJKsc-Bold.otf",
             "sha256": sha(ROOT / "work/W128_MetaMuse质检返工/字体/NotoSansCJKsc-Bold.otf")},
            {"tool": "Pillow 栅格化文字；字体文件不随候选分发，仅本地读取。",
             "source_path_relative_to_workspace": "work/W128_MetaMuse质检返工/字体/NotoSansCJKsc-Regular.otf",
             "sha256": sha(ROOT / "work/W128_MetaMuse质检返工/字体/NotoSansCJKsc-Regular.otf")},
        ],
        "font_license": font_license,
        "distribution_companions": [],
        "license_distribution": spec["license_distribution"],
        "publication_status": "internal_only_pending_C05_and_user_not_registered_not_activated_not_published",
    }
    assets = {
        "version": "v12", "work": "W400", "parent_version": "v11", "issue_id": spec["issue_id"],
        "external_materials": [], "removed_legacy_materials_count_note": "旧第三篇照片、旧方裁、旧相关衍生/诊断/许可伴随件均只留只读 v11，不进入 v12。",
        "original_cover03": lic["original_cover03"],
        "original_scenes": lic["original_scenes"],
        "original_diagrams": lic["original_diagrams"],
        "font_license": font_license,
        "derivative_assets": [info(str(p.relative_to(D))) for p in sorted((D / "制作素材").glob("*.png"))],
        "final_images": files_info,
        "preview_images": [info(str(p.relative_to(D))) for p in sorted([p for p in (D / "手机预览").rglob("*.png")] + [D / "手机宽度合览.png"])],
        "license_companions": [],
        "retired": ["v11 第三篇旧实拍合成封面、方裁、相关源素材/蒙版/诊断/旧许可伴随件及 v11 的对应自审与清单；均仅作为只读历史留在 v11，不进入 v12。"],
    }

    jwrite("来源与许可.json", lic)
    jwrite("素材清单.json", assets)

    # ---------- 文件继承与只读锚点 ----------
    inherit_identical = []
    same_path_changed = []
    for p in sorted(D.rglob("*")):
        if not p.is_file():
            continue
        rel = str(p.relative_to(D))
        if rel in written or rel == "制作脚本/核验与封包v12.py":
            continue
        q = V11 / rel
        if q.is_file():
            entry = {"file": rel, "parent_sha256": sha(q), "current_sha256": sha(p), "identical": sha(q) == sha(p)}
            if entry["identical"]:
                inherit_identical.append(entry)
            else:
                same_path_changed.append(entry)
    assert len(inherit_identical) == 25, len(inherit_identical)
    inherit = {
        "work": "W400", "version": "v12", "parent_version": "v11", "checked_at": now,
        "parent_manifest_sha256": EXPECTED_V11_MANIFEST, "parent_sha256sums_sha256": EXPECTED_V11_SUMS,
        "parent_actual_files": 97, "parent_manifest_rows_verified": 94, "parent_unchanged": True,
        "inherited_byte_identical_files": inherit_identical,
        "same_path_changed_files_before_new_records": same_path_changed,
        "not_copied_from_v11": ["原始素材/ 整目录", "旧第三篇横版/方裁及其衍生、诊断、局部处理脚本", "许可伴随件/ 整目录（旧许可全文/告知/ZIP）", "旧来源许可、素材清单、v11自审/清单/SHA索引、v11工作记录"],
        "note": "此清单记录核验开始时由 v11 复制的文件；v12 新写的来源/许可/自审/检查/清单等记录不冒充继承。",
    }
    anchor = {
        "work": "W400", "version": "v12", "parent_version": "v11", "checked_at": now,
        "parent_dir": "交付/公众号周刊-2026-12-14-真实渲染返工-v11",
        "parent_manifest_sha256": EXPECTED_V11_MANIFEST, "parent_sha256sums_sha256": EXPECTED_V11_SUMS,
        "parent_actual_files": 97, "parent_manifest_rows": 94, "parent_all_hashes_verified": True,
        "prior_c05_report_work": "W374", "prior_c05_report_hashes": [{"file": str(W374 / fn), "sha256": h} for fn, h in EXPECTED_REPORTS.items()],
        "prior_c05_verdict": "needs_revision", "prior_c05_blocking_count": 2,
        "prior_c05_statuses": {"B1": "pass", "B2": "pass", "B3": "pass", "B4": "unknown", "B5": "unknown"},
        "historical_replaced_v11_targets": [{"file": "v11/" + rel, "sha256": h} for rel, h in EXPECTED_V11_COVER.items()],
        "note": "只读锚点与历史对照；不表示 v12 已获 C05 通过。",
    }

    # ---------- 写入实际证据与说明（随后才生成清单与SHA索引） ----------
    jwrite("检查/v11只读锚点.json", anchor)
    jwrite("检查/继承文件.json", inherit)
    report = {
        "work": "W400", "mode": "internal", "version": "v12", "parent_version": "v11", "checked_at": now,
        "parent_v11_all_97_files_rechecked_unchanged": True, "parent_v11_manifest_sha256": EXPECTED_V11_MANIFEST,
        "parent_v11_sha256sums_sha256": EXPECTED_V11_SUMS,
        "prior_c05_report_hashes_verified": [{"file": str(W374 / fn), "sha256": h} for fn, h in EXPECTED_REPORTS.items()],
        "changes_scope": "仅重做第三篇封面03及其派生件；B1/B2封面/方裁、三张正文图、01/02 HTML及正文事实保持字节不变；三份含第三篇hero的HTML只改第三篇封面图路径/alt/图注（整期预览另改内部v11→v12版号两处）。",
        "inherited_identical_files_verified": len(inherit_identical),
        "html": html_rows,
        "images": files_info,
        "central_crop_pixel_equal": True,
        "central_crop_rule": "crop=(258,0,641,383) of actual final 900x383 wide for each of three covers",
        "inherited_seven_actual_final_images_byte_identical": True,
        "new_cover03": {"wide": cover_wide_info, "crop": cover_crop_info, "raw2x": raw_info, "original_source_script": cover_script,
                        "third_party_photography_present": False, "third_party_brand_or_product_likeness_present": False,
                        "model_generated_image_or_text_present": False, "paid_image_service_called": False},
        "previews": {
            "new_360": p360, "new_600": p600, "phone_width_board": board_w, "square_board": board_s,
            "exact_resize_relations": "pass", "board_rows_1_2_pixel_unchanged_from_v11": True,
            "inherited_body_and_01_02_previews_byte_identical": True,
        },
        "concrete_structure_schema_validation": gate,
        "reader_html_validation": {"validate_reader_html": "pass (all five HTML docs)", "third_hero_updated_in_three_docs": True,
                                   "forbidden_tokens_or_urls_in_reader_html": 0, "image_refs_all_resolve_to_final_nine": True,
                                   "body_text_other_than_third_hero_and_internal_preview_version_unchanged": True},
        "asset_cleanliness": {
            "no_raw_source_folder": True, "no_license_companion_folder": True,
            "no_jpeg_zip_or_legacy_license_files": True, "no_legacy_named_files": True,
            "new_cover_metadata_has_no_license_or_third_party_fields": True,
            "legacy_photo_brand_license_material_in_v12": "none; only in read-only v11",
        },
        "not_performed": ["C05独立复核", "用户最终视觉确认", "登记/激活/上传/发布", "本轮重新联网事实核验"],
        "publication_status": "internal_only_pending_C05_and_user_not_registered_not_activated_not_published",
    }
    jwrite("检查/本地文件与HTML核验.json", report)

    # 中文说明（供C05与总控内部复核，不作为读者正文）
    md = "# v12 W400 来源与许可（仅内部证据）\n\n"
    md += "结论：v12 第三篇封面03及中央方裁已完全改用 C03 本地从零绘制的原创抽象机制图。`external_materials=[]`；不含任何第三方摄影、插画、肖像、品牌标识、产品外观、旧版 CC BY-SA 素材或旧许可伴随文件。全部旧依赖只在只读 v11 历史目录保留。\n\n"
    md += "## 新封面03｜纯原创抽象机制设计\n"
    md += f"- 横版 `{NEW_WIDE}`：{cover_wide_info['width']}×{cover_wide_info['height']}，{cover_wide_info['bytes']} bytes，SHA-256 `{cover_wide_info['sha256']}`。\n"
    md += f"- 方裁 `{NEW_CROP}`：{cover_crop_info['width']}×{cover_crop_info['height']}，{cover_crop_info['bytes']} bytes，SHA-256 `{cover_crop_info['sha256']}`，逐像素等于横版 (258,0,641,383)。\n"
    md += f"- 中间原稿 `{NEW_RAW2X}`：1800×766 RGB PNG，SHA-256 `{raw_info['sha256']}`；由本地 `制作脚本/generate_original_cover03.py` 2×超采样后 LANCZOS 缩为 900×383。\n"
    md += "- 视觉：深海军蓝冷色渐变底；双行白字“从演示到交付／还有几道门槛”及副题“物理AI的四道交付门槛”；一条光路穿过四个等高、等宽圆角关卡，标签为自主程度、环境适配、运行可靠性、交付条件；两侧浅色 DEMO/DELIVERY 与细线光点仅为装饰。\n"
    md += "- 权利：图形、光路、关卡与排版均本项目 C03 用本地 Pillow 从零绘制；无外部输入图像、无生成式模型生图、无付费服务。四道关卡为并列核验概念，不表达分数、排名、真实测试数据或企业成果。字体仅本地栅格化，字体文件未随包分发。\n\n"
    md += "## 继承的本地原创视觉\n"
    md += "- 01 业务任务核验、02 持续观察：SceneKit/Metal/Pillow 从零生成通用几何场景，非实测、无真人、无真实品牌或产品界面；横版与方裁逐字节沿用 v11，SHA-256：" + "；".join(f"`{f['sha256']}`" for f in scene1_outputs + scene2_outputs) + "。\n"
    md += "- 三张正文机制图：纯文字/色带/箭头/抽象界面占位；逐字节沿用 v11，SHA-256：" + "；".join(f"`{f['sha256']}`" for f in diag_outputs) + "。\n"
    md += f"- 原创新封面制作脚本 `制作脚本/generate_original_cover03.py` SHA-256 `{cover_script['sha256']}`；B1/B2 继承源脚本 `制作脚本/render_scenes_v10-r3.swift`、`制作脚本/paint_screen_textures_v10.py` 未含旧素材处理内容。\n"
    md += f"- 字体许可记录 `证据/Noto-Sans-CJK-SIL-OFL-1.1.txt`，SHA-256 `{font_license['sha256']}`；字体文件没有复制进 v12。\n\n"
    md += "## 许可伴随与发布边界\n"
    md += "- `distribution_companions=[]`；`license_distribution.required=false`。本版没有任何旧许可全文、告知、署名条或伴随 ZIP，也没有任何第三方素材需要署名/同许可分发。\n"
    md += "- 新封面并非真实产品、真实场景、真实界面、企业案例或实测结果；该性质已写入 HTML alt/图注/自审。读者可见正文无来源 URL、无来源分节、无 AI 参与说明。\n"
    md += "- 状态：v12 仅本地内部候选，尚未经 C05 独立复核、用户最终认可，未登记、未激活、未上传、未发布。\n"
    write_new("来源与许可.md", md)

    md = "# 素材清单｜W400 v12\n\n外部素材：**无（external_materials=[]）**。旧版第三篇第三方照片、旧抠像、旧许可伴随件及其诊断均不进入 v12；旧版仅保留在只读 v11。\n\n## 实际最终图（9 张，供 README 与 HTML 使用）\n"
    for f in files_info:
        role = "横版封面" if f["file"] in covers else ("中央方裁" if f["file"] in crops else "正文机制图")
        md += f"- [{role}] `{f['file']}`｜{f['width']}×{f['height']} {f['format']} {f['mode']}｜{f['bytes']} bytes｜SHA-256 `{f['sha256']}`\n"
    md += "\n## 实际预览（新图与合览）\n"
    for f in [p360, p600, board_w, board_s]:
        md += f"- `{f['file']}`｜{f['width']}×{f['height']}｜{f['bytes']} bytes｜SHA-256 `{f['sha256']}`\n"
    md += "\n## 制作素材（本地来源记录，非读者分发）\n"
    for f in assets["derivative_assets"]:
        md += f"- `{f['file']}`｜{f['width']}×{f['height']} {f['mode']}｜{f['bytes']} bytes｜SHA-256 `{f['sha256']}`\n"
    md += "\n许可伴随件：无。完整来源/许可边界见 `来源与许可.md` 与 `来源与许可.json`。\n"
    write_new("素材清单.md", md)

    md = "# W400 v12 逐图自审（C03，仅内部候选）\n\n"
    md += "本记录为 v12 本轮新自审：实际逐张打开全部九张最终 PNG，并查看新封面360/600px预览、两张合览和相关HTML；逐页绑定 v12 实际文件 SHA-256。`exact_placeholder`不适用；结构记录完整性校验不等于 C05 独立判决。\n\n"
    md += "## 结论\n\n- 九张实际图：3×900×383 横版 + 3×383×383 方裁 + 3×1200×760 正文图，均 RGB PNG 解码通过。\n"
    md += "- 三组方裁均逐像素等于对应横版 (258,0,641,383)；B1/B2 两套、三张正文图与 v11 逐字节一致。\n"
    md += "- 新封面03与方裁为纯原创抽象机制/文字设计，presence=none；不画车辆、机器人、人物、建筑或真实设备。\n"
    md += "- 结构记录完整性：pass（由 `validate_structure_review` 实际校验；程序只验字段/绑定，不替代人工看图）。\n\n"
    md += "## 逐页\n\n"
    for r in rows:
        md += f"### 第{r['page']}页｜`{r['file']}`\nSHA-256 `{r['sha256']}`\n\n{r['evidence']}\n"
        if r["presence"] == "none":
            md += f"- 无具象主体：{r['no_object_reason']}\n"
        else:
            for o in r["objects"]:
                c = o["checks"]
                md += f"- {o['name']}（{o['kind']}）结构/比例/透视/连接＝{c['structure']}/{c['proportion']}/{c['perspective']}/{c['connections']}：{o['evidence']} 依据：{o['reference']}\n"
        md += "\n"
    md += "## 旧依赖与当前边界\n\n"
    for e in prior:
        md += f"- {e['id']}｜v11 C05：{e['v11_c05']}；v12：{e['v12_status']}。{e['evidence']}\n"
    md += "\n" + audit["observed_360px"] + "\n"
    write_new("逐图自审.md", md)

    # README 在其余资产之后；写入后，再索引与哈希。
    md = "# 公众号周刊 v12｜W400｜第三篇封面03改用原创无第三方素材\n\n"
    md += f"- 刊期：`{spec['issue_id']}`。父版本 v11（W371）和其 C05 报告（W374）及更早版本、正式刊期、旧交接全部只读保留；本版全新目录、未登记未激活未发布。\n"
    md += "- 变更：只重做第三篇封面03及其派生件。旧实拍合成图、旧许可伴随件、旧第三方源图和诊断均未继承；新封面为**深海军蓝同组视觉的纯原创抽象机制/文字设计**，四道关卡为“自主程度、环境适配、运行可靠性、交付条件”。\n"
    md += f"- 新横版 `{NEW_WIDE}`（900×383 RGB PNG，SHA-256 `{cover_wide_info['sha256']}`）；方裁 `{NEW_CROP}`（383×383，SHA-256 `{cover_crop_info['sha256']}`；逐像素等于横版 (258,0,641,383)）。\n"
    md += f"- 新预览：360px 与 600px 单张，SHA-256分别 `{p360['sha256']}`、`{p600['sha256']}`；手机宽度合览和中央方裁原寸合览仅第三行改为新图；正文图600px合览及01/02原预览逐字节继承。\n"
    md += "- 继承：B1/B2两套封面及方裁、三张正文图、01/02正式HTML和三张正文图600px预览逐字节继承；三份含第三篇hero的HTML只更新图路径/alt/图注（整期预览另改两处内部版号）；标题、摘要、作者、正文事实未改；目录无旧照片、旧许可或第三方品牌素材。\n"
    md += "- 自审：v12新填 `出图自审.json`（schema 1.1，9页逐页绑定实图SHA）：三组方裁逐像素一致、九张RGB PNG完整、结构字段校验通过；新封面03/方裁为 presence=none（无具象主体）。C03查看全部最终九图及360/600px预览，360px核心标题与四关标签可辨，辅助小字很小；详见 `逐图自审.md`。\n"
    md += "- 许可以及来源：`external_materials=[]`，无旧版第三方许可伴随件；字体仅本地栅格化不随包分发，新原创封面声明与证据见 `来源与许可.md/json`、`素材清单.md/json`。\n"
    md += "- 状态：仅本地内部候选，**待 C05 独立复核和用户最终认可**；尚未登记、激活、上传、发布。C05 v11报告仅作只读来源锚点，不当作 v12 结论。\n"
    write_new("README.md", md)
    jwrite("出图自审.json", audit)

    # 索引更新记录（不含未来自身生成的清单与摘要索引）。
    idx = {
        "work": "W400", "version": "v12", "parent": "v11", "checked_at": now,
        "reason": "W400用户明确选择改用原创无第三方素材：仅重做第三篇封面03及其派生件，移除旧第三方照片/许可依赖。",
        "new_original_cover03": [cover_wide_info, cover_crop_info, raw_info],
        "new_or_updated_previews": [p360, p600, board_w, board_s],
        "updated_html": [r for r in html_rows if r["changed_from_parent"]],
        "inherited_unchanged_finals": inherited_finals,
        "inherited_identical_files_count_before_new_records": len(inherit_identical),
        "removed_from_candidate": ["旧第三篇封面/方裁、旧第三方照片衍生及诊断", "旧许可伴随件目录全部文件", "旧v11来源/许可/自审/清单/SHA索引（仅留只读 v11）"],
        "new_manifest_policy": "文件清单与SHA256SUMS为v12实际值重算；不继承v11哈希或结论。",
        "publication_status": "not_registered_not_activated_not_published",
    }
    jwrite("检查/索引更新记录.json", idx)

    # ---------- 最终实际清单、SHA索引 ----------
    final_candidates = [
        "发布顺序与标题摘要.json", "发布顺序与标题摘要.md",
        *sorted(covers), *sorted(crops),
        "整期发布.html", "整期预览.html",
        *sorted(bodies), "正文配图规划与落位.md", "版本登记规格.json",
        "逐篇发布/01-AI越快越强-任务验收标准.html",
        "逐篇发布/02-实时AI的新变化-说话时仍能观察画面.html",
        "逐篇发布/03-从机器人演示到自动驾驶路测-真实交付门槛.html",
    ]
    # 先确认最终候选覆盖当前全部实际文件（清单自身尚未写入）。
    actual_now = sorted(p for p in D.rglob("*") if p.is_file())
    actual_rel = [str(p.relative_to(D)) for p in actual_now]
    assert "文件清单.json" not in actual_rel and "文件清单.md" not in actual_rel and "SHA256SUMS.txt" not in actual_rel
    assert set(final_candidates) <= set(actual_rel)
    entries = []
    for p in actual_now:
        rel = str(p.relative_to(D))
        e = info(rel)
        e["use"] = "final_candidate" if rel in final_candidates else "internal_evidence_or_process"
        entries.append(e)
    exclusions = ["文件清单.json", "文件清单.md", "SHA256SUMS.txt"]
    manifest = {
        "schema_version": "1.0", "issue_id": spec["issue_id"], "work": "W400", "version": "v12",
        "parent_version": "v11", "source_review": "W400",
        "checked_at": now, "file_count_excluding_manifest_and_digest_indexes": len(entries),
        "file_count_total_including_indexes": len(entries) + 3,
        "self_reference_exclusions": exclusions, "final_candidate_files": final_candidates,
        "files": entries,
        "publication_status": "internal_only_pending_C05_and_user_not_registered_not_activated_not_published",
        "prior_quality_review": "W374 (v11) is historical only; no v12 C05 review yet",
    }
    jwrite("文件清单.json", manifest)
    md = f"# 文件清单｜W400 v12\n\n全部实际文件 {len(entries) + 3} 个；下列 {len(entries)} 项不含本清单 JSON/MD 及 SHA 索引。v12 只作内部候选，不含任何旧版第三方照片、旧许可伴随件或旧衍生诊断。\n\n"
    for e in entries:
        dim = f"｜{e['width']}×{e['height']} {e['format']} {e['mode']}" if "width" in e else ""
        md += f"- `{e['file']}`｜{e['bytes']} bytes{dim}｜`{e['sha256']}`｜{e['use']}\n"
    write_new("文件清单.md", md)
    # 已实际落在磁盘的全部文件（含清单JSON/MD，不含将写的SHA256SUMS.txt）。
    pre_sums = sorted(p for p in D.rglob("*") if p.is_file())
    assert len(pre_sums) == len(entries) + 2
    sum_text = "".join(f"{sha(p)}  {p.relative_to(D)}\n" for p in pre_sums)
    write_new("SHA256SUMS.txt", sum_text)
    final_actual = sorted(p for p in D.rglob("*") if p.is_file())
    assert len(final_actual) == len(entries) + 3 == manifest["file_count_total_including_indexes"]
    # 最终从磁盘复读重验所有清单条目与SHA索引自身行。
    m2 = read(D / "文件清单.json")
    for e in m2["files"]:
        assert (D / e["file"]).stat().st_size == e["bytes"] and sha(D / e["file"]) == e["sha256"], e["file"]
    lines = (D / "SHA256SUMS.txt").read_text(encoding="utf8").splitlines()
    assert len(lines) == len(entries) + 2
    for line in lines:
        h, rel = line.split("  ", 1)
        assert sha(D / rel) == h, rel
    assert set(str(p.relative_to(D)) for p in final_actual) == set(r["file"] for r in m2["files"]) | set(exclusions)
    parent_check()
    print(json.dumps({
        "result": "v12_verified_candidate_written",
        "dir": str(D),
        "files_total": len(final_actual),
        "manifest_rows": len(entries),
        "manifest_excluding_indexes": len(entries),
        "manifest_sha256": sha(D / "文件清单.json"),
        "sha256sums_sha256": sha(D / "SHA256SUMS.txt"),
        "new_cover_wide": cover_wide_info,
        "new_cover_crop": cover_crop_info,
        "raw_2x": raw_info,
        "self_review_sha256": sha(D / "出图自审.json"),
        "source_license_json_sha256": sha(D / "来源与许可.json"),
        "source_license_md_sha256": sha(D / "来源与许可.md"),
        "structure_gate": gate,
        "parent_v11_unchanged": True,
        "publication_status": "internal_only_pending_C05_and_user_not_registered_not_activated_not_published",
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
