---
title: "DeepSeek Harness｜选题 Bot 使用说明"
created: 2026-12-10
updated: 2026-12-20
tags:
  - "类型/说明"
  - "主题/内容运营"
  - "状态/现行"
  - "来源/自动归档"
---

# DeepSeek Harness 选题 Bot 使用说明

在 DeepSeek Harness 打开「跨行业内容选题 Bot」，标签为「B04｜证据选题与题池」。它使用 `内容自动化` 工作文件夹，默认项目为 `ai-b2b-pilot`。

在会话中发送「查看题池」可看到当前库存与出处。发送「更新题池」可重评已生成的正式交接。同一交接在评估结果相同时返回 `NO_CHANGE`。

| 对话指令 | 实际操作 |
| --- | --- |
| 查看题池 | 执行 `python3 -m opsloop.selection status --limit 30`，报告有效数、题型构成、缺口、池修订和前三题。需要全清单时列出全部有效题及出处 |
| 查可信热点线索 | 执行 `python3 -m opsloop.selection hotspots --query 关键词`，列出原始出处、最新时效和可用角度。省略关键词可查看当前列表 |
| 看当前题源 | 用 `python3 -m opsloop.editorial_handoff status` 查询正式交接，用 `python3 -m opsloop.analyzer internal-candidates` 查看近期内部候选 |
| 预览选题评估 | 执行 `python3 -m opsloop.selection preview --project 项目ID`，使用该项目的正式 B03 快照预览，返回 `PREVIEW` |
| 更新题池 | 在明确请求更新且正式 B03 快照就绪时，执行 `python3 -m opsloop.selection reconcile --project 项目ID --limit 0`，报告提交结果、修订和缺口。同一版本重复更新返回 `NO_CHANGE` |
| 查看题池历史 | 执行 `python3 -m opsloop.selection history --project 项目ID`，展示最近 30 个池修订及原因 |

没有提供具体项目 ID 时使用试运行项目。请用命令实际返回值报告结果。`NOT_READY` 表示确认的有效数不足，`UNKNOWN` 表示已有库存的依赖快照当前无法确认。`B03_VERSIONED_HANDOFF_MISSING` 表示快照缺失，`B03_VERSIONED_HANDOFF_INVALID` 表示快照无法通过输入校验。

## 选题表达

工作题名应根据主题、目标受众、使用场景及信息类型选择自然的表达。产品发布可以直接陈述关键变化，研究或实测可概括发现及适用边界，工具教程可突出任务或具体操作，选型可呈现核心差异和取舍，观点类可保留归因与判断；这些是可选方式，不是固定模板。先确定题名要传递的核心信息，例如变化本身、具体发现、适用条件、操作任务或可证实的判断，直接写出有意义的事实动作、用途或限制。避免用“A的B与C”“主题与相关领域”等空泛并列结构兜底；如果关联、对比或取舍就是本题核心，才自然采用并列表达。题名不要默认使用疑问句、反问、连续设问，也不要反复套用“从……看……”“……有什么区别”“……为什么……”等结构。也不要把疑问句统一替换为“主体：说明”等冒号结构。能用自然的完整短句或名词短语说明主题时直接表达，主副标题之间确有层次时才使用冒号。只有确有读者需要回答的具体问题、证据能直接回答且问句确实更合适时才使用疑问句。business_question 独立表达读者问题，不能因为它是问题就把 title 写成问句。提交前对照已有同项目题名，若出现连续问句或重复句式，根据本题内容重新组织表达，不设置机械的句式比例，也不为变换表达扩大事实或结论。

## 全国传播价值筛选

正式题池只接收有全国关注价值，或对不同地区的目标读者有明确且可验证用途的选题。先看题目要回答的问题、实际适用对象和证据。只适用于某市、某区或某地单一机构的政策、办事流程、地方活动或单点材料，留在内部观察。只掌握一个地方或企业案例时，先核对是否已经用证据支撑了具体的跨地区问题或可复用方法。可以保留带地名的全国性政策、跨地区产业主题或可复用的方法，正文写清样本、适用条件和范围。

每个正式角度填写 `audience_scope.status` 和 `audience_scope.basis`。用 `national` 标记具有全国性适用范围或能证实的全国关注价值，用 `cross_region` 标记能说明各地同类读者具体可复用什么的内容。说明里写读者、适用范围、可复用内容及事实现有边界，并与所附证据对应。地方专属填 `regional`，范围未核定填 `unverified`，两者都跳过正式交接和入池。能对国内平台发布的预审结果仍按原流程核对；它与选题适用范围分别判断。题池不足时显示空缺，自动交给策划的题同样核对范围。

## 正式输入及存储

正式交接由受控的 B03 交接流程提供 `data/b03-handoff/<项目ID>.json`。该文件为项目完整资格快照，采用递增修订号及原子文件替换。记录 `schema_version=1.0`、`project_id`、`mode=live`、`policy_version=b04-pilot-v1`、`revision`、`issued_at`、`recheck_by`、可选 `capacity` 和 `evergreen_limit`，以及 `angles` 和 `evidence`。审批、证据、许可和项目属性以 B03 及配置主管提供的权威记录为准。对话内容、模拟数据和 B03 报告里的观察材料不得代写该文件。

试运行项目容量为 30 道，常青题最多 5 道。每日精选普通题进入策划的最低分为 70 分；重要新品按严格核验后的优先级保留一个策划及图文名额。查询时优先展示通过正式复核的时效题。时效题到期后退出有效库存。合格供给不足时，题池按实际缺口显示。

- `angles` 包含 `project_id`、`cluster_ref`、`angle_ref`、`handoff_status`、`title`、`audience`、`business_question`、`angle`、`topic_type`、`time_basis`、`formats`、`required_claim_refs`、`publication_precheck`、`audience_scope`、`judgements`。可选 `domestic_observation` 和 `business_deadline`。支持 `article`、`image_note`、`short_video`。
- `publication_precheck` 包含 `status`、`project_id`、`region`、`purpose`、`review_ref`、`policy_ref`、`scene_ref`、`angle_ref`、`claim_refs` 和 `valid_until`。角度须为 `eligible`，预审为 `precheck_passed`，场景为 `CN` / `external_publication`，复核记录须绑定该角度和全部必需陈述版本。
- `evidence` 包含 `claim_ref`、`claim`、`project_id`、`status`、`use_scope`、`rights_ref`、`source_ref`、`source_locator`、`valid_until`。关键事实须至少一条 `verified`，每条关键陈述须可外部引用。对象引用使用 `id@version`。
- `judgements` 提供 `business_value`、`evidence_quality`、`differentiation`、`production_feasibility` 四个维度，每项含 `grade` 和可解释 `basis`。题型时效和国内覆盖由程序计分。当前历史项采用冷启动中性档。
- 题池使用 `data/selection/<项目ID>.sqlite`。读取时校验当前交接快照有效性与指纹，快照过期、改变或消失时暂停返回原有库存，等待新版本重评。

常青题通过受控技术文档目录 `config/b03-technical-references.json` 提供。每条有官方来源、核对位置、内容指纹、许可、证据版本、企业角色及选题阶段复核范围。维护者完成事实和许可复核后，可运行 `python3 -m opsloop.editorial_handoff sync`，生成正式交接并立即更新题池，输出入池、替换和修订结果。也可以先用 `refresh` 生成交接，再分别预览和提交。刷新会保留其他流程维护的交接文件，相同目录内容不重复发行，过期记录须重新复核。带原始发布时间的新线索在发布后 24 小时内走正常入池复核，超过 24 小时的线索只作备选，超过 36 小时舍弃。

当前版本支持题池查询、评估、更新及历史。成品、账号、平台及标识义务在各自发布环节核验。统一任务中心接入、E01 告警及 C01 排期取题接口待系统联调。

内部策划另有一个只读入口 `internal-candidates`。候选提供分析批次、来源链接、版本、原始发布时间、可归因的依据和建议角度。先合并同一事件，再核对证据是否足够、受众是否明确及角度是否有用。选出优质题后，在总控发来的本轮工单内直接交给策划 Bot，并沿用本轮编号。候选的使用范围为内部策划，有外发需要时仍须复核证据与许可。这类候选仅进入内部交接，正式题池沿用已审核的输入。

## 可信来源热点线索

`config/b04-trusted-sources.json` 配置可检索的官方、权威媒体和创始人来源。来源按采集配置里的具体 ID 和发布方绑定，创始人须配置到其本人来源。匹配可信来源的公开 AI 线索在热点查询入口自动更新，供内部策划。这些线索如需入正式题池，须按正式复核流程核对事实和适用范围。

同一事件合并原文链接、等价标题及已配置的事件别名，优先展示官方原始记录与不同发布方。原始发布时间起算，前 24 小时为热点，24–36 小时可按备选查看。后续报道沿用已识别事件的原始发布时间。

## 将 RSS 线索送入正式题池

生产环境每 90 秒检查已分析的线索和题池。正式角度按全球前沿、重要产业进展、普通动态分级排序；品牌商品发布若没有独立 AI 信息增量留内部观察。国内具有全球前沿价值的进展同样优先。具体标准见《选题Bot证据核验规则.md》，经核实的重要 AI 新品首发及现有评分、时效和审核要求照常执行。选题 Bot 会读取登记在册的发布方原文。媒体报道附有官方链接时，可用该链接核实；也会根据产品名和版本匹配本项目已采集的近期官方订阅。匹配只提供待核对的原文，复核须确认发布者、版本和事件一致。此前因缺少原文留待核验的线索，匹配到新官方消息后会回到复核队列。

首发时间取能核实的最早记录。发布后 24 小时内可走正式复核。已入池热点超过 24 小时后转入备选，超过 36 小时退出当前题单。备选可在题池状态的 `backups` 中查看，正式席位留给其他通过筛选的题。事实可定位、题目有全国或跨地区价值、选题预审通过且评分达标后，才写入账本并更新正式题池。待核和暂时失败的题可查询原因，暂停或重置遵循项目开关。成稿、账号和发布走各自审核环节。

正式复核按《选题Bot证据核验规则.md》先核实事件、缩小证据支持的角度、复核实际触发的风险，再依据具体事件身份去重。首次模型拒绝会自动在 12 分钟后重新构题复核一次，证据版本、匹配原文或规则版本变化时重新评估仍有效的候选。已确认禁止和高风险、真实重复、时效、评分及发布审核按现行标准处理。

看板在「有效选题明细」显示最近自动检查和候选状态。「入库于」指最近一次题池版本提交。「选题 Bot 状态」可用 `python3 -B -m opsloop.auto_topic_review status` 查询逐题原因。手工复核继续使用以下入口。

1. 在分析结果中选出值得跟进的线索，用 `python3 -m opsloop.editorial_handoff review-draft --batch 批次ID --signal 线索ID` 生成复核草稿。保存为 `review.json`。草稿绑定首次公开时间、采集版本和分析批次。正式复核须在原始发布时间 24 小时内完成。
2. 为每条关键陈述填写所核实的公开原文发布者或可信报道者、原文地址、原文定位、核实结论、适用范围及有效期。至少一条关键陈述须已核实。独立填写引用依据、依据地址、具体定位、归因和使用限制。把原文与依据留存为和复核包同目录的 UTF-8 文本或 HTML，填入相对路径。程序核对定位与文件一致，并保存两份取证的内容哈希。核验结论、权利范围及预审由执行复核的人负责。
3. 填写规范主题簇和角度 ID、受众、业务问题、题型、可制作形态、全国传播价值判断及四项评分依据。一个事件沿用同一主题簇，改版沿用角度 ID 并递增版本。逐项填写现行八项预审及理由，引用本次证据的 `id`。可提交的引用范围为有依据的事实转述。待核、引用依据不足、原料版本变化的条目留在内部观察。
4. 运行 `python3 -m opsloop.editorial_handoff review-submit review.json`，保存复核账本和取证，并合并生成新的正式交接。命令会立即调用选题重评，返回正式交接版本、题池版本和 `review.in_pool`。通过复核的题继续参加现有评分、候补和满池替换规则。
5. 运行 `python3 -m opsloop.editorial_handoff review-status` 查看复核记录。发现证据失效或引用依据撤回时，运行 `python3 -m opsloop.editorial_handoff review-revoke 角度ID --reason '撤回原因' --reviewer '复核人'`。如果已保存复核但未完成同步，可重放原命令，或执行 `python3 -m opsloop.editorial_handoff maintain`。读题时会核对当前采集版本和复核状态，已过期、已撤回或版本变化的证据停止供题，维护后恢复可用库存。

RSS 复核账本及原始取证位于 `data/b03-reviews/`，与技术文档目录共同生成 `data/b03-handoff/ai-b2b-pilot.json`。Harness 的选题 Bot 通过原有「查看题池」指令读取已经纳入的 RSS 题。

## 隔离验收

在工作文件夹执行 `python3 -m unittest discover -s tests -p test_selection.py -v`。测试使用合成证据和临时 SQLite 账本，覆盖准入拦截、同簇一席、解释性计分、替换冷却、到期、容量、缺口恢复、持久化和重复提交。

回归测试覆盖未建账时返回 `history: []`，以及无效快照返回 `B03_VERSIONED_HANDOFF_INVALID`。合成样例在隔离账本中运行。
