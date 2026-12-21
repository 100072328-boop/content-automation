#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build reader-clean per-article and full-issue HTML for the C03 v9 handoff.

The article title, summary, and all body paragraphs are copied verbatim from the
current formal issue JSON. The only new reader text is image captions, the
plain-text attribution line, and the full-issue masthead. No source URLs or
clickable links, no AI-participation statements, no calls to action, no scripts.
"""
from __future__ import annotations

import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WS = ROOT.parents[1]
FORMAL = Path.home() / "Library" / "Application Support" / "ContentWechatWeekly" / "data" / "wechat-weekly" / "issues" / "ai-b2b-pilot-wechat-2026-12-14"

ISSUE_ID = "ai-b2b-pilot-wechat-2026-12-14"
STYLE = """
:root{--bg:#eef3f9;--paper:#fbfcfe;--ink:#172940;--sub:#475569;--muted:#64748b;--line:#d7e2ee;--blue:#2563eb;--teal:#268a82}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font-family:"Noto Sans SC","PingFang SC","Hiragino Sans GB",sans-serif;line-height:1.9}
.page{max-width:820px;margin:0 auto;padding:32px 22px 64px}
.article,.issue-head{background:var(--paper);border:1px solid var(--line);border-radius:18px;padding:42px 52px 44px;box-shadow:0 16px 44px rgba(23,41,64,.055)}
.issue-head{margin-bottom:22px;padding:36px 52px 32px}
.story+.story{margin-top:28px}
.kicker,.issue-kicker{margin:0 0 8px;color:var(--blue);font-size:13px;font-weight:700;letter-spacing:.13em}
.issue-kicker{font-size:15px}
.article h1,.issue-head h1{font-size:36px;line-height:1.42;letter-spacing:-.02em;margin:0 0 14px;font-weight:800}
.issue-head h1{font-size:40px;letter-spacing:-.025em}
.summary{font-size:17px;line-height:1.8;color:var(--sub);margin:0 0 14px}
.byline{font-size:13px;color:var(--muted);margin:0;letter-spacing:.02em}
.issue-meta{font-size:13px;color:var(--muted);margin:-3px 0 22px}
.toc{margin:0;padding-left:1.35em;color:var(--sub);font-size:15px;line-height:1.9}
.toc li{padding-left:3px}
.hero{margin:27px 0 30px}
figure{margin:30px 0}
img{display:block;max-width:100%;height:auto;border-radius:10px}
img.cover{width:100%;aspect-ratio:900/383;object-fit:cover;background:#172940}
img.inline-art{width:100%;background:#f5f7fb}
figcaption{font-size:12.5px;line-height:1.75;color:var(--muted);margin:10px 0 0;padding:0 2px}
.story-body h2{font-size:24px;line-height:1.5;margin:32px 0 10px;letter-spacing:-.01em}
.story-body p{font-size:16.5px;line-height:2;margin:0 0 17px;text-align:justify}
.inline-figure{margin:32px 0 8px;padding-top:2px}
.article-end{margin-top:32px}
.article-end hr{border:0;border-top:1px solid var(--line);margin:0 0 14px}
.attribution{font-size:13px;line-height:1.8;color:var(--muted);margin:0}
.issue-rule{border:0;border-top:1px solid var(--line);margin:16px 0 28px}
.internal-banner{margin:0 0 20px;padding:11px 18px;border-radius:10px;background:#172940;color:#e8f0ff;font-size:13px;line-height:1.7;letter-spacing:.02em}
.internal-banner strong{color:#fff}
@media(max-width:700px){
  .page{padding:14px 10px 34px}
  .article,.issue-head{padding:27px 20px 30px;border-radius:14px}
  .article h1{font-size:28px}
  .issue-head h1{font-size:30px}
  .summary{font-size:16px}
  .story-body h2{font-size:21px;margin-top:27px}
  .story-body p{font-size:16px;line-height:1.95}
  .kicker{font-size:12px}
  figcaption{font-size:12px}
  .attribution{font-size:12px}
}
@media print{
  body{background:#fff}
  .page{max-width:none;padding:0}
  .article,.issue-head{box-shadow:none;border:0;border-radius:0;padding:0;margin:0 0 24px}
  .story{break-inside:auto}
  .internal-banner{display:none}
}
""".strip()

ARTICLES = [
    {
        "slug": "01-AI越快越强-任务验收标准",
        "order": 1, "position": "头条",
        "cover": "封面/01-验收标准-封面-900x383.png",
        "square": "封面/01-验收标准-中央方裁-383x383.png",
        "body_image": "正文配图/01-四层业务验收框架.png",
        "figure_after_section": 5,
        "cover_alt": "封面：AI越快越强，验收越要重做。深海军蓝底上是白色大标题，下方实拍手持笔在报表上核对。",
        "cover_caption": "封面｜AI 越快越强，验收越要重做。编辑配图：真实的手持笔核对报表，作为通用审阅隐喻，不是文章所述模型评测、客户验收或 AI 评判现场。摄影：asawin（CC0 1.0）；已裁切、调色与排版。",
        "body_alt": "四层业务验收框架示意：关键错误是一票否决的闸门，其后依次说明基本质量、核验成本与资源投入，并强调后三者要一起权衡。",
        "body_caption": "图｜四层业务验收框架（原创示意）。关键错误是前置闸门，基本质量、核验成本与资源投入需要一起权衡；图中没有数值、权重、比例、模型排名或额外实验结果。",
        "attribution": "资料归因：IT之家（2026-12-19）；Amazon Web Services（2026-12-17）；Google Research（2026-12-18）；量子位（2026-12-18）。",
    },
    {
        "slug": "02-实时AI的新变化-说话时仍能观察画面",
        "order": 2, "position": "次条",
        "cover": "封面/02-持续观察-封面-900x383.png",
        "square": "封面/02-持续观察-中央方裁-383x383.png",
        "body_image": "正文配图/02-说话时仍观察机制.png",
        "figure_after_section": 3,
        "cover_alt": "封面：说话时，仍在观察。深蓝暗角下是一位佩戴耳麦、侧脸看向左侧屏幕的工作人员，屏幕上显示的只是失焦的普通文档。",
        "cover_caption": "封面｜说话时，仍在观察。编辑配图：真实办公场景中，工作人员佩戴耳麦、看向屏幕，作为实时语音与视觉交互的通用隐喻；人物是 WIC 诊所工作人员，不是 Google 或 OpenAI 产品实测，也不表示其正在使用相关 AI 产品。摄影：USDAgov（Public Domain Mark 1.0）；已裁切、调色与排版。",
        "body_alt": "两种观察的机制对照示意：上方 A 为只在开口前读取一帧的假设，下方 B 为说话期间持续观察，显示语音与画面输入同时进行，并注明感知不等于必然及时纠正。",
        "body_caption": "图｜说话时仍观察的机制对照（原创示意，非实测）。A 是正文中“只依据开口前一帧”的假设；B 对应官方功能描述指向的说话期间持续观察。界面图形为抽象占位，不代表任何真实产品页面，也不表示实测时延、准确率或必然及时纠正。",
        "attribution": "资料归因：Google（2026-12-16）；OpenAI（2026-12-18）。",
    },
    {
        "slug": "03-从机器人演示到自动驾驶路测-真实交付门槛",
        "order": 3, "position": "次条-2",
        "cover": "封面/03-物理AI交付-封面-900x383.png",
        "square": "封面/03-物理AI交付-中央方裁-383x383.png",
        "body_image": "正文配图/03-物理AI部署四维.png",
        "figure_after_section": 4,
        "cover_alt": "封面：从演示到交付，还要过几道门。深蓝展陈式背景上，Tesla Optimus机器人位于左侧展台，Tesla Cybercab汽车位于右侧；两者为实拍抠像合成。",
        "cover_caption": "封面｜从演示到交付，还要过几道门。行业主题视觉：Tesla Optimus 与 Tesla Cybercab 的公开许可实拍经裁切、调色、抠像与合成，仅作机器人及自动驾驶的行业示例，不代表文中企业，也不表示 Tesla 产品的路测、量产、交付或实测结果。摄影：Sikander Iqbal（Optimus）、Lcaa9（Cybercab）｜CC BY-SA 4.0；本改编图以 CC BY-SA 4.0 提供。",
        "body_alt": "物理AI部署四维评价示意：四张白色卡片分别提出操作方式与自主程度、环境适配、运行可靠性、实际交付条件，各列有先问的问题与需要核验的内容。",
        "body_caption": "图｜物理 AI 部署四维评价（原创示意）。操作方式与自主程度、环境适配、运行可靠性、实际交付条件，分别核对证据；四列是四类问题，不是成熟度评分或产品排名，也不表示任何企业已经达到相应阶段。",
        "attribution": "资料归因：TechCrunch（2026-12-15）；IT之家（2026-12-19）；吉利汽车集团公告，经 IT之家（2026-12-15）转载；文远知行公告，经 IT之家（2026-12-19）援引。",
    },
]


def load_formal():
    result = []
    for i, spec in enumerate(ARTICLES, 1):
        d = FORMAL / f"article-0{i}-v1"
        article = json.loads((d / "文章.json").read_text(encoding="utf-8"))
        meta = json.loads((d / "标题摘要.json").read_text(encoding="utf-8"))
        result.append((article, meta))
    return result


def esc(s):
    return html.escape(str(s), quote=True)


def figure_block(src, alt, caption, *, cover=False, root_prefix=""):
    css = "cover" if cover else "inline-art"
    return (f'<figure class="{"hero" if cover else "inline-figure"}">'
            f'<img class="{css}" src="{esc(root_prefix + src)}" width="{900 if cover else 1200}" height="{383 if cover else 760}" alt="{esc(alt)}">'
            f'<figcaption>{esc(caption)}</figcaption></figure>')


def article_body(article, spec, *, root_prefix="", include_heading=True):
    """Return the article as a section suitable for the full issue page."""
    out = []
    out.append(f'<article class="story" data-publish-order="{spec["order"]}">')
    out.append('<header class="article-header">')
    if include_heading:
        out.append(f'<p class="kicker">{esc(spec["position"])}</p>')
    out.append(f'<h1>{esc(article["title"])}</h1>')
    out.append(f'<p class="summary">{esc(article["summary"])}</p>')
    out.append(f'<p class="byline">{esc(article["author"])}</p>')
    out.append('</header>')
    out.append(figure_block(spec["cover"], spec["cover_alt"], spec["cover_caption"], cover=True,
                            root_prefix=root_prefix))
    out.append('<div class="story-body">')
    for idx, para in enumerate(article["paragraphs"], 1):
        out.append(f'<section><h2>{esc(para["heading"])}</h2><p>{esc(para["text"])}</p></section>')
        if idx == spec["figure_after_section"]:
            out.append(figure_block(spec["body_image"], spec["body_alt"], spec["body_caption"],
                                    cover=False, root_prefix=root_prefix))
    out.append('</div>')
    out.append('<footer class="article-end"><hr><p class="attribution">' + esc(spec["attribution"]) + '</p></footer>')
    out.append('</article>')
    return "\n".join(out)


def doc(title, body, *, extra_head="", extra_body=""):
    return ("<!doctype html>\n"
            "<html lang=\"zh-CN\">\n<head>\n<meta charset=\"utf-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
            f"<title>{esc(title)}</title>\n"
            + extra_head +
            "<style>\n" + STYLE + "\n</style>\n</head>\n<body>\n"
            + extra_body +
            '<div class="page">\n' + body + "\n</div>\n</body>\n</html>\n")


def main():
    data = load_formal()
    ARTICLES_DIR = ROOT / "逐篇发布"
    ARTICLES_DIR.mkdir(exist_ok=True)
    # per-article clean publish HTML, relative assets from 逐篇发布 to parent
    for (article, meta), spec in zip(data, ARTICLES):
        body = article_body(article, spec, root_prefix="../", include_heading=False)
        path = ARTICLES_DIR / f'{spec["keyword"] if "keyword" in spec else spec["slug"]}.html'
        path.write_text(doc(article["title"], body), encoding="utf-8")
        print(path, path.stat().st_size)

    # clean full-issue publish HTML
    full_body = []
    full_body.append('<header class="issue-head">')
    full_body.append('<p class="issue-kicker">公众号周刊</p>')
    full_body.append('<h1>AI 怎么改变工作，不只是一张评分表</h1>')
    full_body.append('<p class="summary">从任务验收、实时交互到物理 AI 部署，本期把三件独立的技术进展放在同一张“交付”桌前。</p>')
    full_body.append('<p class="issue-meta">2026-12-14 · 本期共三篇 · 按头条、次条、次条-2 编排</p>')
    full_body.append('<ol class="toc">')
    for article, spec in zip(data, ARTICLES):
        full_body.append(f'<li>{esc(article["title"])}</li>')
    full_body.append('</ol>')
    full_body.append('</header>')
    for (article, meta), spec in zip(data, ARTICLES):
        full_body.append(article_body(article, spec, root_prefix="", include_heading=False))
    full_body_html = "\n".join(full_body)
    (ROOT / "整期发布.html").write_text(doc("公众号周刊｜本期三篇", full_body_html), encoding="utf-8")
    print(ROOT / "整期发布.html", (ROOT / "整期发布.html").stat().st_size)

    # internal preview wrapper: same stories, one slim status banner only
    banner = ('<div class="internal-banner"><strong>C03 v9 内部审阅预览</strong> · 待 C05 独立复核 · 未发布 · 未写入正式刊期；发布时请使用相邻的“整期发布.html”或“逐篇发布”清洁版。</div>\n')
    preview = doc("内部审阅预览｜公众号周刊 v9", full_body_html, extra_body=banner)
    (ROOT / "整期预览.html").write_text(preview, encoding="utf-8")
    print(ROOT / "整期预览.html", (ROOT / "整期预览.html").stat().st_size)

    # structured publication order and title/summary (no source URLs; read-only from formal JSON)
    order = {
        "schema_version": "1.0",
        "version": "v9",
        "issue_id": ISSUE_ID,
        "issue_date": "2026-12-14",
        "publish_mode": "manual_handoff",
        "status": "C03 local candidate pending C05 independent review; not published",
        "issue_html": "整期发布.html",
        "issue_preview_html": "整期预览.html",
        "articles": [],
    }
    for i, ((article, meta), spec) in enumerate(zip(data, ARTICLES), 1):
        order["articles"].append({
            "order": i,
            "position": meta["position"],
            "role": meta["role"],
            "title": article["title"],
            "summary": article["summary"],
            "author": article["author"],
            "cover": spec["cover"],
            "cover_square": spec["square"],
            "inline_figure": spec["body_image"],
            "publish_html": f'逐篇发布/{spec["slug"]}.html',
            "source_position": meta["publish_order"],
            "publish_order": i,
        })
    (ROOT / "发布顺序与标题摘要.json").write_text(
        json.dumps(order, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    # small companion Markdown for quick reading at handoff
    md = ["# 发布顺序与标题摘要（C03 v9 内部候选）", "",
          f"- 刊期：{ISSUE_ID}", "- 状态：本地候选，待 C05 独立复核；未发布、未改正式刊期。", ""]
    for rec in order["articles"]:
        md += [f'## {rec["order"]}｜{rec["position"]}｜{rec["title"]}', "",
               f'作者：{rec["author"]}', "", f'摘要：{rec["summary"]}', "",
               f'- 发布 HTML：`{rec["publish_html"]}`',
               f'- 横版封面：`{rec["cover"]}`',
               f'- 中央方裁：`{rec["cover_square"]}`',
               f'- 正文机制图：`{rec["inline_figure"]}`', ""]
    (ROOT / "发布顺序与标题摘要.md").write_text("\n".join(md), encoding="utf-8")
    print("publish order written")


if __name__ == "__main__":
    main()
