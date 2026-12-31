# 小红书 AI 设计引擎 v2

适用于 C03 的新小红书 3:4 图文、封面试样和新派正式返工，C05 用同一套视觉口径验收。视觉、分页与样图流程以 2026 年 12 月 30 日的 AI 设计引擎交接包和本次用户补充为准。公众号按各自契约。继续执行项目的事实、归因、结构准确、素材许可、工单时效与发布权限。

## 读资料，定页数，做一张

1. 从正文、原文和可用素材确定读者需要理解什么，用一句话复述本次目标与边界。按披露关系判断需要几页，封面先交结论，内页按需展开作者主张、机制、验证边界和阅读方法。每页须回答独立问题。C03 按内容自主确定页数，记录张数、理由和各页任务后直接制作代表图。用户明确指定页数时按该要求执行。篇幅随内容，不硬凑、硬压或逐段复述。仅因旧页数确认要求等待的工单，实时资格仍有效时沿原工单续作。
2. 读本地 `data/ai-design-engine/交接包-20261230/` 的接手总览、规则全本、前期风格梳理和参考图命名对照表。从 `data/ai-design-engine/参考清单.json` 的 24 套子风格、42 张实图选择至少三个来自不同风格家族的相关候选。围绕本篇核心信息设计不同封面读序与主视觉结构，逐项打分并说明取舍。按题材选择机制图、步骤图、对照布局、实物图或其他合适的画面表达。用 `python3 -B -m opsloop.xhs_visual recent --flow <FLOW> --out <新目录>` 读取近期实图，再并排查看本批其他待审样图。只换颜色、玻璃物件或拼板卡位算同一构图；发现重复须从信息结构调整文字区、视觉焦点或文字与图的关系。4B 仅在题材适合时采用。打开候选原图，锁定具体子风格、文件名和拼板区域，记下本篇要执行的字体层级、字图比例、对齐、留白、构图、颜色及质感。图文实际设计须体现参考里的主要特征。风格参数跟着子风格走。参考仅用于内部设计对照，新学入库风格须经用户审核。
3. 只制作第一张代表图，通常是封面。需要真实产品、结构或原图时优先使用可核验且许可覆盖本用途的素材。需要原创画面时用本机已配置的 GPT Image（`gpt-image-2.6-flare`，技能入口 `~/.agents/skills/gpt-image/scripts/gpt_image.py`），按当前任务授权及预算调用。用无字图层承载主视觉，用可编辑 HTML 排中文、页码和标志。画面须表达本页内容，体现适中质感，避免代码画框堆字冒充设计、过度渲染、廉价光效和过度简化。玻璃、折射与柔光按锁定参考有目的地使用。
4. 代表图先对照近期成品和本批样图自审，再发给用户等定调。用户看到的是带作品名与样图的普通消息，说明请确认当前图的文案和画面；页数只作制作记录，不发页数按钮或重复弹卡。只要求一张封面时，交一张看样便停。收到样图确认再做其余页，每页按信息任务独立构图且保持同组风格。完整稿逐页自审后用普通消息交用户终审，收到明确回复再交正式包。分阶段等待期间保存本版材料和真实确认上下文，向用户或总控报告待确认项。一次只问当前要确认的点。总控可转达可追溯的用户原回复。模型自评、总控派工和早先的试跑意见不能当作本稿用户确认。

## 中文、远朔和 4B

- 英文参考用于学习视觉关系。换为汉字时重新计算字体、字重、行宽、行距、断句、标题与补充文案比例，并重新安排字区和主体的位置。原尺寸看字形、遮挡与细节，360 px 宽看第一眼读序、主次和小字可读性。
- 远朔署名用 `data/ai-design-engine/远朔标志/` 中对应浅底或深底的原版组合图。按本轮做法以左下角署名替换原「案例解读」等标签。图形在上，`YoSoAi` 字标在下，整组保持原比例、对比度及安全边距。字标须清晰完整，使用原素材排版，禁止单用图形、模型重画或自行拼写字标。
- 选中 4B 时，对照拼板具体卡位。此次冷白及黑底样图的要点是紧凑左轴、三行醒目中文、紫色关键词、简短补充、右下单件有内容含义的立体主体与可控玻璃折射和柔光。冷白或黑底取决于所锁定卡位与内容。其他子风格应用各自规则。本轮参考对照和样图见本机 `data/ai-design-engine/本轮样图/`。

## 源文件、同版自审和机读字段

正式工单先用 `python3 -B -m opsloop.graphic_handoff verify --flow <FLOW> --work <W编号>` 核验资格。C03 确定页数后以 `python3 -B -m opsloop.editorial_copy produce --flow <FLOW> --work <W编号> --pages <张数>` 取得主编定稿。保留 `title`、`note` 与 `cards` 的 `title`、`body`、`claim_refs`。每页填 `image` 和 `visual_plan`，后者含 `task`、`question`、`must_read`、`relation`、`disclosure`、`check_360`、`style_rule`、`composition`。`composition` 描述本页主体、位置、信息层级和读序。使用真实外部素材时按现行素材授权及合成配方字段登记。

- `xhs_visual.version` 为 `xhs-design-engine-v2`。写 `design` 的 `purpose`、`disclosure`、`pages`、`page_count_reason`、`decision`。`pages` 为按内容确定的正整数，与正式交付张数一致。按参考清单编号填 `candidates`，各项含 `grades` 的 `content_type`、`tone`、`density`、`assets`（各 0–5）及 `evidence`、`treatment`，后者写本候选封面的构图和读序。`xhs_visual.diversity` 写 `concept`、从近期查询原样复制的 `recent` 以及按工单记录真实差异的 `contrasts`。写胜出编号 `selected`，以及 `reference.path`（相对参考库根目录）、`region`、至少三条 `rules`、`avoid`。锁定前运行 `python3 -B -m opsloop.xhs_visual select --flow <FLOW> --draft <JSON>`。找不到贴合该题的参考时，先反馈匹配缺口。
- 每张交 1080×1440 的 PNG，并在草稿同目录保存能离线打开的可编辑 HTML。把必要资源内嵌到源文件，使打包改名后仍可独立使用。登记 `render_source.path` 与 `sha256`。用 `python3 -B -m opsloop.xhs_visual preview --flow <FLOW> --draft <JSON> --out <新目录>` 取得 360 px 预检、`snapshot` 和图片哈希。样图可用仅含代表页的草稿预检，须记下它在整套中的实际页号。
- C03 对照参考、原图和 360 px 版逐页审三层。匹配审风格特征、主体与本文目的，版式审中文层级、比例、读序、留白和安全区，视觉审材质、明暗、文字准确、标志和遮挡。将 `snapshot`、有序 `image_sha256`、`reference_path`、`blockers`、`cards` 和 `structure_review` 填入 `xhs_visual.review.rounds`，`chosen` 为选用轮次的 1 起始序号。每页 `cards` 写 `page` 和 `match`/`layout`/`visual`，各检查含 `result` 与具体 `evidence`。过关轮次的 `blockers` 为空列表，三层均为 `pass`。对手机预检给出的构图相似提示，先并排查看，再在本轮 `similarity_observations` 按工单记录实际可见差异；高度重复须重新设计。具象主体另按《图文具象主体结构质量规则.md》记录。
- `xhs_visual.approvals` 写 `sample: {page, sha256, user_ref}` 和 `final: {snapshot, image_sha256, user_ref}`。历史同版稿件仍可读取原 `split: {pages, user_ref}`。每个 `user_ref` 记录该阶段实际用户回复的可定位链接或会话、时间和简短原话。程序校验记录与版次的一致性，实际回复由 C03 核实并由 C05 检查。确认后改动样图要重新确认该图。改动正文、计划、源文件或整套实图时重新预检、自审与终审。
- 用 `python3 -B -m opsloop.graphic_delivery --flow <FLOW> --work <W编号> --draft <JSON>` 交正式包，按旧有回执流程送 C05。C05 打开正式包的锁定原参考、全部 PNG、预览、排版源和自审，独立检查同版匹配、版式、视觉和结构。通过时在 `schema_version="1.1"` 回执除 `structure_review` 外，写 `design_review`，使用同样的逐页 `{page, match, layout, visual}` 结构和具体观察。问题按页码、区域和哈希返工复核。正式包交付与质检按实际张数处理。自动发布执行器对本引擎图文的图数上限为 18 张。超出执行器规格时仍按内容确定的页数交设计及质检，由总控处理发布安排。
