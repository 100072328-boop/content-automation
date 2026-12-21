#!/usr/bin/env python3
"""Build a local-only three-article preview for the v5 candidate package."""
from __future__ import annotations
import html
import json
import re
from pathlib import Path

V5 = Path(__file__).resolve().parents[1]
SOURCE = Path.home() / "Library/Application Support/ContentWechatWeekly/data/wechat-weekly/issues/ai-b2b-pilot-wechat-2026-12-14"
ARTICLES = [
    {
        "id": "01", "tag": "头条", "hero": "01-先过闸门再谈分-封面.png",
        "hero_alt": "封面01：米色纸面上，四条彩色质量带冲向红色闸门，文字为“先过闸门／再谈分”。",
        "hero_caption": "封面 01｜原创概念示意：关键错误是闸门，不在质量分之后被平均掉。",
        "inline": "正文配图/01-四层业务验收框架.png",
        "inline_after": 4,
        "inline_alt": "四层业务验收框架：01关键错误一票否决，02基本质量，03核验成本，04资源投入。",
        "inline_caption": "正文配图 01｜四层业务验收框架（原创示意）。关键错误先设闸门；基本质量、核验成本与资源投入需一起权衡。不含数值、权重或模型排名。"
    },
    {
        "id": "02", "tag": "次条", "hero": "02-说话时仍在看-封面.png",
        "hero_alt": "封面02：三个抽象界面帧边缘有青色连续观察线，横贯下方的是没有中断的橙红语音线，文字为“说话时／仍在看”。",
        "hero_caption": "封面 02｜原创机制示意：语音输出与画面观察在同一时间段并行。不是任何产品的界面截图。",
        "inline": "正文配图/02-持续观察与语音时序.png",
        "inline_after": 2,
        "inline_alt": "机制对照：A只依据开口前一帧，后续变化未读入；B说话期间持续观察，画面变化进入感知，但是否及时调整仍需验证。",
        "inline_caption": "正文配图 02｜A/B 为机制对照示意：A表示只依据开口前单帧的假设情形；B表示说话期间仍具备观察能力。依据 Google 与 OpenAI 官方功能描述整理，非实测，不表示时延、准确率或必然纠错；界面为抽象图形。"
    },
    {
        "id": "03", "tag": "次条-2", "hero": "03-过了演示还有四道门-封面.png",
        "hero_alt": "封面03：金线穿过标注操作、适配、可靠的三道门，停在标有交付的红色门前，文字为“过了演示／还有四道门”。",
        "hero_caption": "封面 03｜原创概念示意：从演示到交付仍需依次核验操作、适配、可靠与交付条件。",
        "inline": "正文配图/03-物理AI部署四维评价.png",
        "inline_after": 3,
        "inline_alt": "物理AI部署四维评价：操作方式与自主程度、环境适配、运行可靠性、实际交付条件；每列为待证据的追问。",
        "inline_caption": "正文配图 03｜物理AI部署四维评价（原创示意）。用于逐项追问，不是成熟度评分、产品排名或某公司已达成的结论；不含虚构数据。"
    }
]


def esc(s):
    return html.escape(s, quote=True)


def refs_from_md(md: str):
    refs = []
    for line in md.splitlines():
        m = re.match(r"-\s*(.+?)\s*[·・]\s*(https?://\S+)", line.strip())
        if m:
            refs.append((m.group(1), m.group(2)))
    return refs


body = []
contents = []
for art in ARTICLES:
    d = SOURCE / f"article-{art['id']}-v1"
    data = json.loads((d / "文章.json").read_text(encoding="utf-8"))
    refs = refs_from_md((d / "正文.md").read_text(encoding="utf-8"))
    heading_id = f"article-{art['id']}"
    contents.append(f'<a href="#{heading_id}"><span>{art["id"]}</span>{esc(data["title"])}</a>')
    bits = []
    bits.append(f'<article class="story" id="{heading_id}">')
    bits.append(f'<header class="story-head"><div class="kicker"><b>{art["id"]}</b><span>{esc(art["tag"])}</span><i>v5 候选预览</i></div>')
    bits.append(f'<h1>{esc(data["title"])}</h1><p class="dek">{esc(data["summary"])}</p>')
    bits.append('<div class="byline">远朔科技</div></header>')
    bits.append('<figure class="hero"><img src="' + esc(art["hero"]) + '" alt="' + esc(art["hero_alt"]) + '"><figcaption><span>COVER / v5</span>' + esc(art["hero_caption"]) + '</figcaption></figure>')
    for idx, para in enumerate(data["paragraphs"]):
        bits.append(f'<section><h2>{esc(para["heading"])}</h2><p>{esc(para["text"])}</p></section>')
        if idx == art["inline_after"]:
            bits.append('<figure class="inline-art"><img src="' + esc(art["inline"]) + '" alt="' + esc(art["inline_alt"]) + '" loading="lazy"><figcaption><span>FIGURE / v5</span>' + esc(art["inline_caption"]) + '</figcaption></figure>')
    bits.append('<section class="sources" aria-label="出处"><ol>')
    for name, url in refs:
        bits.append(f'<li><a href="{esc(url)}" target="_blank" rel="noopener noreferrer">{esc(name)}</a></li>')
    bits.append('</ol></section></article>')
    body.append("\n".join(bits))

CSS = r'''
:root{--paper:#f4efe3;--paper2:#fbf8ee;--ink:#1c201d;--muted:#686357;--red:#d94b31;--teal:#155e59;--gold:#c9943c;--rule:rgba(28,32,29,.18)}
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:#e9e3d6;color:var(--ink);font-family:"Noto Sans SC","PingFang SC","Hiragino Sans GB",sans-serif;line-height:1.85}
a{color:inherit;text-decoration-thickness:1px;text-underline-offset:3px}
.topnote{background:#17201c;color:#f1ead9;font-size:13px;letter-spacing:.07em;padding:10px 22px;text-align:center}
.layout{max-width:1080px;margin:30px auto 70px;padding:0 22px;display:grid;grid-template-columns:240px minmax(0,1fr);gap:34px;align-items:start}
.side{position:sticky;top:20px}.brand{border-top:5px solid var(--ink);padding-top:14px;margin-bottom:26px}.brand b{font-size:27px;letter-spacing:.06em}.brand small{display:block;color:var(--muted);margin-top:3px;font-size:12px;letter-spacing:.12em}
.side h2{font-size:13px;letter-spacing:.12em;color:var(--muted);margin:0 0 9px}.toc a{display:block;text-decoration:none;border-top:1px solid var(--rule);padding:12px 0;font-size:14px;line-height:1.55}.toc a span{font-family:Georgia,serif;color:var(--red);margin-right:9px}.side .minor{font-size:12px;line-height:1.7;color:var(--muted);margin-top:28px;border-left:2px solid var(--gold);padding-left:12px}
main{min-width:0}.masthead{background:var(--paper);border-top:6px solid var(--ink);padding:36px 44px 32px;box-shadow:0 12px 30px rgba(45,36,22,.07)}.masthead .overline{font-family:"Courier New",monospace;font-size:12px;letter-spacing:.13em;color:var(--red);font-weight:bold}.masthead h1{font-size:38px;line-height:1.25;margin:10px 0 8px;letter-spacing:-.02em}.masthead p{color:var(--muted);margin:0;max-width:700px;font-size:14px}
.story{background:var(--paper);margin-top:26px;padding:38px 44px 44px;box-shadow:0 12px 30px rgba(45,36,22,.07)}.story-head{border-bottom:1px solid var(--rule);padding-bottom:26px;margin-bottom:28px}.kicker{display:flex;align-items:center;gap:10px;font-size:12px;letter-spacing:.1em;color:var(--muted)}.kicker b{font-family:Georgia,serif;font-size:17px;color:var(--red)}.kicker i{font-style:normal;margin-left:auto;font-family:"Courier New",monospace}.story h1{font-size:36px;line-height:1.3;letter-spacing:-.015em;margin:11px 0 12px}.dek{font-size:17px;line-height:1.75;color:#4d4a41;margin:0}.byline{font-size:12px;color:var(--muted);margin-top:12px}
.hero{margin:0 0 34px}.hero img,.inline-art img{display:block;width:100%;height:auto;border:1px solid rgba(28,32,29,.15);box-shadow:0 8px 18px rgba(40,33,20,.10)}figure{margin-left:0;margin-right:0}figcaption{font-size:12px;line-height:1.7;color:var(--muted);margin-top:10px;padding-left:12px;border-left:2px solid var(--red)}figcaption span{font-family:"Courier New",monospace;font-size:10px;letter-spacing:.1em;color:var(--red);margin-right:8px}
.story section{margin:28px 0}.story h2{font-size:22px;line-height:1.45;margin:0 0 9px;letter-spacing:-.01em}.story p{margin:0;font-size:16px;line-height:1.95;text-align:justify}.inline-art{margin:34px 0 30px}.sources{border-top:1px solid var(--rule);padding-top:8px}.sources h2{font-size:16px!important;color:var(--muted);margin-top:20px!important}.sources ol{margin:0;padding-left:22px;font-size:13px;line-height:1.9;color:var(--muted)}.sources a{word-break:break-word}
.footer{max-width:1080px;margin:0 auto 48px;padding:0 22px;color:#5e5a50;font-size:12px;line-height:1.8}.footer .inner{border-top:1px solid rgba(28,32,29,.25);padding:18px 0 0 274px}
@media(max-width:850px){.layout{display:block;margin-top:18px}.side{position:static;margin-bottom:20px}.brand{margin-bottom:12px}.toc{display:flex;gap:8px;overflow:auto}.toc a{min-width:170px;border:1px solid var(--rule);padding:8px 10px;font-size:12px}.side .minor{display:none}.masthead,.story{padding:26px 22px}.masthead h1{font-size:30px}.story h1{font-size:28px}.footer .inner{padding-left:0}}
@media print{body{background:#fff}.topnote,.side,.footer{display:none}.layout{display:block;max-width:none;padding:0;margin:0}.masthead,.story{box-shadow:none;margin:0;padding:20px 0;break-inside:auto}.story{page-break-before:always}.hero img,.inline-art img{box-shadow:none}}
'''


def main():
    t = []
    t.append('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">')
    t.append('<title>v5 候选正文预览｜ai-b2b-pilot-wechat-2026-12-14</title><style>' + CSS + '</style></head><body>')
    t.append('<div class="topnote">内部审阅预览 · v5 候选 · 未写入正式刊期，未发布 · 配图均为原创抽象示意</div>')
    t.append('<div class="layout"><aside class="side"><div class="brand"><b>远朔科技</b><small>WEEKLY / 2026-12-14</small></div><h2>本期三篇</h2><nav class="toc">' + ''.join(contents) + '</nav><div class="minor">预览仅引用 v5 新文件。封面与正文图是机制或概念示意，不是产品实拍、官方界面、实测结果或公司结论。</div></aside><main>')
    t.append('<section class="masthead"><div class="overline">AI / B2B PILOT · WEEKLY CANDIDATE V5</div><h1>从评分到交付，<br>把验证放回真实任务</h1><p>本期三篇分别讨论：业务验收为何不能只看综合分；实时语音输出为何要与持续视觉感知分开看；物理 AI 从演示、路测到实际交付还需要核验什么。</p></section>')
    t.append(''.join(body))
    t.append('</main></div><div class="footer"><div class="inner">内部审阅候选 · v5 · 文字取自该刊期现有正文，删除了旧稿中面向读者的创作过程声明；参考来源链接保留。该预览不是正式刊期，不是质检结论，也不构成发布稿。</div></div></body></html>')
    out = V5 / "正文预览.html"
    if out.exists():
        raise FileExistsError(out)
    out.write_text("\n".join(t), encoding="utf-8")
    print("wrote", out, out.stat().st_size)


if __name__ == "__main__":
    main()
