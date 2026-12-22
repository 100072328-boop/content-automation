#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""W400 v12 候选组装：保留 v11 已核验 B1/B2、正文图和正式文案，仅重做封面03。

在复制任何文件前，先逐项核对只读 v11 清单、SHA 索引及 W374 报告锚点。
所有写入均使用独占创建；目标目录是全新的 v12，不覆盖 v11 或正式刊期。
"""
from pathlib import Path
from datetime import datetime
import copy
import hashlib
import html
import json
import re
import shutil
import subprocess
import sys
from PIL import Image

D = Path(__file__).resolve().parent.parent
V11 = D.with_name("公众号周刊-2026-12-14-真实渲染返工-v11")
ROOT = D.parent.parent
W374 = D.with_name("公众号周刊-2026-12-14-C05独立复核报告-v11-W374")
EXPECTED_V11_MANIFEST = "889c9ca8d7f0795ef03fc93898c7958a056b521ffcba155049d628309e3b865f"
EXPECTED_V11_SUMS = "234d3a6458077f7418c5c03d1b89177f99bbf0e102f26e50c697b934a0a4d6b6"
EXPECTED_REPORTS = {
    "公众号周刊配图v11-C05独立复核报告.json": "417ac2d4de1007cfc9aa80bf369e31fa19593c36758788063d9d953946736ddc",
    "公众号周刊配图v11-C05独立复核报告.md": "2afb58466d9f19fc2e4a0ae103324da933abd87b894af9a504c123a8e9ac9be1",
}
NEW_WIDE = "封面/03-物理AI交付-原创机制封面-900x383.png"
NEW_CROP = "封面/03-物理AI交付-原创机制中央方裁-383x383.png"
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()


def jread(p):
    return json.loads(p.read_text(encoding="utf8"))


def write_new(rel, text):
    p = D / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("x", encoding="utf8", newline="") as f:
        f.write(text)


def jwrite(rel, obj):
    write_new(rel, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def copy_exact(rel):
    src = V11 / rel
    dest = D / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    assert not dest.exists(), dest
    shutil.copy2(src, dest)
    assert sha(src) == sha(dest) and src.stat().st_size == dest.stat().st_size


def preflight():
    assert D.is_dir() and D.name == "公众号周刊-2026-12-14-真实渲染返工-v12"
    assert V11.is_dir() and W374.is_dir()
    assert sha(V11 / "文件清单.json") == EXPECTED_V11_MANIFEST
    assert sha(V11 / "SHA256SUMS.txt") == EXPECTED_V11_SUMS
    manifest = jread(V11 / "文件清单.json")
    assert manifest["work"] == "W371" and manifest["version"] == "v11"
    assert manifest["file_count_excluding_manifest_and_digest_indexes"] == 94
    assert manifest["file_count_total_including_indexes"] == 97
    for e in manifest["files"]:
        p = V11 / e["file"]
        assert p.is_file() and p.stat().st_size == e["bytes"] and sha(p) == e["sha256"], e["file"]
    lines = (V11 / "SHA256SUMS.txt").read_text(encoding="utf8").splitlines()
    assert len(lines) == 96
    for ln in lines:
        h, rel = ln.split("  ", 1)
        assert sha(V11 / rel) == h, rel
    assert len([p for p in V11.rglob("*") if p.is_file()]) == 97
    for fn, h in EXPECTED_REPORTS.items():
        assert sha(W374 / fn) == h
    # 核对 v11 的第三篇旧图正是 W374 历史锚点。
    assert sha(V11 / "封面/03-物理AI交付-封面-900x383-定稿.png") == "1a45260eaf285c04b98291be62a49cf1faaa569735731888242ae21e901419cb"
    assert sha(V11 / "封面/03-物理AI交付-中央方裁-383x383-定稿.png") == "c230ef0d19b98d544f5064020c74613fe458e8a3fb001c892cc21e0217c1396e"
    for folder in ("原始素材", "许可伴随件"):
        assert not (D / folder).exists()
    for rel in (NEW_WIDE, NEW_CROP, "手机预览/单张-600px/03-封面-600px.png", "手机预览/单张-360px/03-封面-360px.png",
                "手机宽度合览.png", "手机预览/中央方裁原寸合览.png", "整期发布.html", "整期预览.html",
                "版本登记规格.json", "发布顺序与标题摘要.json", "发布顺序与标题摘要.md", "正文配图规划与落位.md"):
        assert not (D / rel).exists(), rel


# ---------- 1. 逐字节继承 B1/B2 与正文、正式文案中与本次改动无关的文件 ----------
INHERIT = [
    # B1/B2 横版封面与中央方裁（4）
    "封面/01-验收标准-封面-900x383.png", "封面/02-持续观察-封面-900x383.png",
    "封面/01-验收标准-中央方裁-383x383.png", "封面/02-持续观察-中央方裁-383x383.png",
    # 三张正文机制图（3）
    "正文配图/01-四层业务验收框架.png", "正文配图/02-说话时仍观察机制.png", "正文配图/03-物理AI部署四维.png",
    # 01/02 正式 HTML 逐字节继承（2）
    "逐篇发布/01-AI越快越强-任务验收标准.html", "逐篇发布/02-实时AI的新变化-说话时仍能观察画面.html",
    # 01/02 封面360预览与三张正文600预览、正文合览（6）
    "手机预览/单张-360px/01-封面-360px.png", "手机预览/单张-360px/02-封面-360px.png",
    "手机预览/01-四层业务验收框架-600px实宽.png", "手机预览/02-说话时仍观察机制-600px实宽.png",
    "手机预览/03-物理AI部署四维-600px实宽.png", "手机预览/正文图600px实宽合览.png",
    # B1/B2 原创场景制作源素材（6）
    "制作素材/01-screen.png", "制作素材/02-screen.png", "制作素材/帧1.png", "制作素材/帧2.png",
    "制作素材/01-业务核验-写实场景-r3.png", "制作素材/02-持续观察-写实场景-r3.png",
    # B1/B2 原创渲染脚本（2；未在本轮重新运行，仅作来源记录）
    "制作脚本/render_scenes_v10-r3.swift", "制作脚本/paint_screen_textures_v10.py",
    # 字体许可、正式文章与证据绑定（2；无旧照片/许可信息）
    "证据/Noto-Sans-CJK-SIL-OFL-1.1.txt", "证据/正式刊期文章与证据绑定.json",
]


def copy_inherited():
    for rel in INHERIT:
        copy_exact(rel)


# ---------- 2. 原创新封面03及派生预览（由独立脚本从零绘制） ----------
def generate_cover():
    assert not (D / NEW_WIDE).exists() and not (D / NEW_CROP).exists()
    r = subprocess.run([sys.executable, "-B", str(D / "制作脚本/generate_original_cover03.py"), "--out-root", str(D)],
                       check=True, text=True, capture_output=True)
    print(r.stdout.strip())
    assert sha(D / NEW_WIDE) != "1a45260eaf285c04b98291be62a49cf1faaa569735731888242ae21e901419cb"
    assert sha(D / NEW_CROP) != "c230ef0d19b98d544f5064020c74613fe458e8a3fb001c892cc21e0217c1396e"


# ---------- 3. 更新第三篇 hero，整期预览只改内部版号 ----------
ALT = "封面：从演示到交付，还有几道门槛。深蓝背景上的原创抽象机制图，一条光路依次穿过四道核验关卡，对应自主程度、环境适配、运行可靠性与交付条件。"
CAPTION = ("封面｜原创抽象机制示意。光路从演示端穿过自主程度、环境适配、运行可靠性、交付条件四道核验关卡，"
           "表达“从演示到交付”仍有多道门槛；四道关卡为并列的核验维度，不是成熟度评分、产品排名或实测数据，"
           "也不表示任何企业已经达到相应阶段。画面不含真实产品、真实场景或实测结果。")
OLD_HERO_RE = re.compile(r'<figure class="hero"><img class="cover" src="(?:\.\./)?封面/03-[^"]+" width="900" height="383" alt="[^"]*"><figcaption>.*?</figcaption></figure>', re.S)
NEW_FIG = ('<figure class="hero"><img class="cover" src="{src}" width="900" height="383" alt="{alt}">'
           '<figcaption>{cap}</figcaption></figure>')


def figure_for(prefix):
    return NEW_FIG.format(src=prefix + NEW_WIDE, alt=html.escape(ALT, quote=True), cap=html.escape(CAPTION, quote=False))


def update_html():
    for rel, prefix in [
        ("逐篇发布/03-从机器人演示到自动驾驶路测-真实交付门槛.html", "../"),
        ("整期发布.html", ""),
        ("整期预览.html", ""),
    ]:
        old = (V11 / rel).read_text(encoding="utf8")
        assert len(OLD_HERO_RE.findall(old)) == 1, rel
        new = OLD_HERO_RE.sub(figure_for(prefix), old, count=1)
        if rel == "整期预览.html":
            assert old.count("v11") == 2
            new = new.replace("v11", "v12")
        # 整期发布与逐篇发布03本身不含内部版号。
        if rel == "整期发布.html":
            assert "v11" not in old and "v12" not in old
        write_new(rel, new)


# ---------- 4. 机器可读规格、发布顺序和落位说明 ----------
def update_metadata():
    spec = copy.deepcopy(jread(V11 / "版本登记规格.json"))
    spec.update(version_id="v12", work="W400", parent_version="v11", status="reference_only_not_registered",
                review_target="W400 v12: cover03 replaced with original third-party-free abstract artwork; pending C05 independent review and user acceptance")
    spec["articles"][2]["cover_source"] = NEW_WIDE
    spec["articles"][2]["crop_source"] = NEW_CROP
    spec["license_distribution"] = {
        "required": False,
        "status": "not_applicable_original_artwork_no_third_party_material",
        "reason": "第三篇封面03及方裁为 C03 本地从零绘制的抽象机制图；无第三方摄影、插画、肖像、品牌标识或产品外观，不携带旧许可与非原创素材，不需要第三方许可伴随文本或 ZIP。",
    }
    jwrite("版本登记规格.json", spec)

    order = copy.deepcopy(jread(V11 / "发布顺序与标题摘要.json"))
    order.update(version="v12", status="C03 v12 local internal candidate pending C05 and user; not registered, activated or published")
    order["articles"][2]["cover"] = NEW_WIDE
    order["articles"][2]["cover_square"] = NEW_CROP
    jwrite("发布顺序与标题摘要.json", order)

    md = (V11 / "发布顺序与标题摘要.md").read_text(encoding="utf8")
    assert "C03 v11 内部候选" in md
    md = md.replace("C03 v11 内部候选", "C03 v12 内部候选")
    md = md.replace("- 状态：本地候选，待 C05 独立复核、用户认可及渠道授权确认；未发布、未改正式刊期。",
                    "- 状态：本地内部候选，待 C05 独立复核及用户认可；未登记、未激活、未发布，未改正式刊期。")
    md = md.replace("封面/03-物理AI交付-封面-900x383-定稿.png", NEW_WIDE)
    md = md.replace("封面/03-物理AI交付-中央方裁-383x383-定稿.png", NEW_CROP)
    assert "v11" not in md and "-定稿.png" not in md
    write_new("发布顺序与标题摘要.md", md)

    place = (V11 / "正文配图规划与落位.md").read_text(encoding="utf8")
    first = "# 正文配图落位｜v11（继承 C05 已通过的 v9 正文图和位置）"
    assert place.startswith(first)
    place = place.replace(first, "# 正文配图落位｜v12（正文图、正文与落位逐字节沿用 v11 已核验内容）", 1)
    write_new("正文配图规划与落位.md", place)


# ---------- 5. 手机合览只替换第三行；正文合览及01/02行保持原字节 ----------
def update_boards():
    p360 = D / "手机预览/单张-360px/03-封面-360px.png"
    new360 = Image.open(p360).convert("RGB")
    old_board = Image.open(V11 / "手机宽度合览.png").convert("RGB")
    board = old_board.copy()
    assert board.size == (392, 595)
    board.paste(new360, (16, 16 + 2 * (153 + 40) + 22))
    dest = D / "手机宽度合览.png"
    assert not dest.exists()
    board.save(dest, format="PNG")
    # 方裁合览第三行
    p_crop = D / NEW_CROP
    new_crop = Image.open(p_crop).convert("RGB")
    old_sq_board = Image.open(V11 / "手机预览/中央方裁原寸合览.png").convert("RGB")
    sq_board = old_sq_board.copy()
    assert sq_board.size == (415, 1285)
    sq_board.paste(new_crop, (16, 16 + 2 * (383 + 40) + 22))
    dest2 = D / "手机预览/中央方裁原寸合览.png"
    assert not dest2.exists()
    sq_board.save(dest2, format="PNG")


def main():
    preflight()
    copy_inherited()
    generate_cover()
    update_html()
    update_metadata()
    update_boards()
    actual = sorted(str(p.relative_to(D)) for p in D.rglob("*") if p.is_file())
    print("v12 assembly complete; files before verification:", len(actual))




if __name__ == "__main__":
    main()
