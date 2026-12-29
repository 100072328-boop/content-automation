---
title: "跨行业内容采集 Bot 使用说明"
tags:
  - "类型/说明"
  - "主题/内容运营"
  - "状态/现行"
  - "工具/codex"
updated: 2026-12-15
---

# 跨行业内容采集 Bot 使用说明

DeepSeek Harness 中打开「跨行业内容采集 Bot」，可以说「查看采集状态」「检查一次小红书 AI 智能体搜索」或「查询 LinkedIn 已采集正文」。Bot 读取、提交并追踪同一套本地任务账本。启用轮询的来源到期自动检查，指定作品来源按指令读取。当前项目名称为「AI 公共资讯与行业动态」，项目 ID 沿用 `ai-b2b-pilot`。

2026 年 12 月 10 日，移除快手后的 20 个目标平台均已有至少一个平台页面、公开订阅或 API 实际入库的入口。采集范围按入口区分，具体见本文平台能力表。采集字段仍受源页面提供内容约束。

## AI 公共资讯与热点

在「跨行业内容采集 Bot」里直接问「今天有哪些面向个人用户的 AI 新闻」「查最近的国内 AI 教育消息」「追踪 GPT-6.3，有哪些实测和国内反应」。Bot 从生产采集账本取标题、发布时间、原文链接、摘要、来源身份及许可。个人用户、从业者和企业属于可重叠的标签；缺少明确证据时可不打标签。

```bash
python3 -m opsloop.collector brief --hours 24 --limit 15
python3 -m opsloop.collector brief --hours 36 --audience consumer --region domestic
python3 -m opsloop.collector brief --sector education --topic tools --limit 10
python3 -m opsloop.collector hotspots --query 'GPT6.3' --hours 168 --limit 3
python3 -m opsloop.collector hotspots --query 'GPT-6.3' --refresh
```

| 筛选 | 取值 |
| --- | --- |
| 产业链 `--topic` | `models` 模型、研究与开源，`infrastructure` 算力与基础设施，`tools` 工具与场景，`business` 商业与竞争，`policy_safety` 政策与安全，`user_feedback` 用户与市场反馈 |
| 行业 `--sector` | `manufacturing` 制造，`healthcare` 医疗，`finance` 金融，`education` 教育，`retail` 零售，`media` 内容传媒与创作 |
| 受众 `--audience` | `consumer` 个人用户，`professional` 开发者、研究者及职业用户，`enterprise` 企业 |
| 来源 `--role` | `primary` 首发机构，`media` 媒体，`specialist` 专业作者，`lead` 待核二级线索（包括 arXiv 预印本和其他线索入口，显式选此项才列入简报） |
| 地域 `--region` | `domestic` 国内来源，`international` 海外来源，依据发布方属性 |

- `brief` 默认回看 24 小时并分别展示各维度命中量，支持同时筛选。标签依据标题与摘要，初筛结果需结合原文判断。同一条记录可能命中多个维度。缺少带时区发布时间或时间在未来的记录不进入资讯简报。24 小时内为 `current`，超过 24 至 36 小时为 `reserve`，更久为 `historical`。内部查询可回看；正式分析和交接按对应的 24／36 小时规则执行。
- `hotspots` 默认回看 7 天。未给关键词时，列出已配置追踪事件，以及账本从首发机构标题中识别出的近期型号发布。自动识别当前覆盖 GPT、Claude、Gemini、DeepSeek 和 Qwen，取决于已接入的首发来源。给定关键词时，同时匹配标题、摘要与已有正文，旁提保留为背景。相同原文地址去掉常见推广参数后合并；官方站、官方频道及项目更新按实际发布方归并计数。结果分别列出首发、独立来源报道、实测候选、应用或采用候选、国内报道与证据缺口。独立发布方也可能引用同一首发。
- 常规轮询会持续更新热点使用的本地账本。显式要求检查时，`--refresh` 只检查 `ai_watch` 配置的来源，单次最多排入 3 个已有来源，同一事件按 2 小时归并，最近检查的来源跳过。队列、主机频率、滚动额度与重试规则照常生效。已排队及本次无额度都不是采集成功。新事件可先按任意关键词查库；需要系统识别别名、首发方和定向来源时，在 `ai_watch` 配置事件 ID、`name`、`aliases`、`origin`、`refresh_sources`。
- 来源的 `intelligence` 配置保存 `publisher_id`、`role`、`region`、`dedicated_ai` 和可选 `ai_only_ingestion`。综合源可启用 AI 相关性初筛，留有独立的历史覆盖检查。设 `poll_enabled: false` 保留按需能力，`refresh_interval_seconds` 控制轮询节奏，`poll_priority` 控制积压前后的优先挑选。调度上限、授权、频道可见范围及内容许可由采集账本统一核对。

### 新增公开订阅

| 轮询间隔 | 来源 |
| --- | --- |
| 6 小时 | 量子位、IT之家、The Verge AI |
| 8 小时 | 少数派、TechCrunch AI、Simon Willison |
| 12 小时 | 钛媒体、InfoQ 中文站、WIRED AI、BBC Technology、MIT Technology Review AI、Latent Space、NVIDIA 官方博客 |
| 24 小时 | Interconnects、NIST、Education Week、Retail Dive、Nature Machine Learning |

额外配置了 IT之家公开单篇作为 GPT‑6.3 国内反应的定向核对来源。它只保存标题、可识别日期、摘要与链接。无精确发布时间时不进入新鲜简报。新增公开订阅用于内部线索检索与事实核对，许可审核后才能用于正式外发，原有自动分析仍按其来源和许可清单执行。

## 常用操作

以下命令在「内容自动化」目录执行。状态中的 UTC 时间由 Harness Bot 转为北京时间。

```bash
python3 -m opsloop.collector status
python3 -m opsloop.collector components
python3 -m opsloop.collector run
python3 -m opsloop.collector source google-ai-official-rss
```

后两条提交任务，返回任务 ID。再次运行 `status` 查看任务是否完成、失败、合并或延期。指定任务用操作请求 ID 去重，同一请求重试时沿用原 ID。

```bash
python3 -m opsloop.collector request google-ai-official-rss \
  --request-id google-backfill-20261209 --reason '核对缺口' --mode backfill \
  --start 2026-12-09T00:00:00+08:00 --end 2026-12-10T00:00:00+08:00
python3 -m opsloop.collector retry <任务ID> --request-id retry-01 --reason '确认故障已恢复'
```

普通采集走增量。首次接入建立有界基线，人工重建用 `request --mode baseline` 并填写已确认的时间窗口和原因。RSS、Atom 和 JSON API 均读取来源返回的当前快照，超出可见历史时保留缺口。真实推送需要来源授权并由可信本地通道接入，当前已启用来源均使用轮询。对获得该权限的来源，可启用 `trusted_local_push`，然后用 `notify <来源ID> --event-id <来源事件ID>` 提交变化通知，或追加 `--file <与来源格式一致的本地快照>` 提交事件本身。当前部署没有对公网开放推送接口。

## 调度、额度和恢复

定时采集优先海外。到期拉取优先检查海外官方和原始发布渠道，再检查其他海外来源，国内来源用于补充。已取得的数据优先写入，明确的热点定向核对按专用额度处理。地域依据发布方属性和来源标注，沿用可核实原发时间、授权范围和请求冷却。

- 检查频率按来源配置，单批最多 100 条、单个快照最多 1.5 MB。列表快照成功后记录覆盖位置，指定作品读取只更新该作品及检查时间。来源提供 ETag 或 Last-Modified 时，例行增量检查使用条件请求。
- 每来源滚动 24 小时最多 24 次请求，来源可设置更低上限。保留请求上限按来源额度的四分之一向上取整，用于实时变更、实时重试和恢复探测。项目与实例常规额度各限 260 次，同主机或账号请求至少间隔 5 秒、并发 1，整体并发 2。请求失败及未变化响应同样计次。
- 常规请求按滚动 1 小时最多 11 次分布，重点与热点继续使用各自的额度。若 30 分钟没有采集请求且没有可立即请求的任务，调度器从已登记的连续轮询来源中选择一个当前可请求的来源。启动及长时间中断恢复的首轮也会启动这一检查。最近一次请求遇到临时连接故障时，使用现有重试间隔（当前 5 分钟）进行此检查。各来源额度和冷却按原规则执行。`status` 的 `scheduler.routine_pacing` 可查短窗口已用数和下一次释放时间。
- 没有固定历史窗口的常规订阅轮询，在实际允许请求前会保留待采任务及剩余重试次数。按指定日期读取的归档和指定窗口任务继续按各自时限处理。
- 临时故障最多补试两次，重启后沿用先前尝试和截止时间。429 遵从来源恢复时间，共享访问范围在冷却期暂停请求。401、403、凭证文件不可读或来源内容不可解析时暂停，负责人核对来源配置并提交新配置版本后再恢复。
- 例行检查、手动任务和恢复共享队列。积压时暂停新例行检查，优先处理已接收的内容。快照超出单批条数时把未完成内容留在本地续跑。
- `status` 的 `scheduler.request_budgets` 显示项目与实例滚动 24 小时已用数、上限、是否耗尽与下次释放时间。额度释放仅代表该维度可用，任务仍受来源、共享范围、冷却和并发限制。`status` 显示调度心跳、下次检查、任务详情、告警、覆盖缺口、来源健康和近期线索。独立监控任务每分钟检查一次，心跳超过 180 秒、来源长期失败、积压及额度等情况在本地账本留告警。分析交接事件已落库。现有自动分析试运行使用单独的来源许可清单，新增媒体可通过资讯查询接口供下游接入。
- `scheduler.coverage_trial` 显示覆盖试运行及验收状态。试运行已通过验收。现行滚动 24 小时总上限为 320 次，其中常规与失败恢复 260 次、海外重点来源首次尝试 48 次、热点和指定核对首次尝试 12 次。三个用途单独记账。海外重点额度覆盖 OpenAI、Anthropic、Google DeepMind、NVIDIA 的一手源及既有海外专业来源。国内来源按常规配额或明确的热点定向核对进入调度。热点使用 `hotspots --query <已配置的热点> --refresh`，单次最多检查 3 个来源。指定来源核对使用 `request <来源ID> --request-id <唯一ID> --reason <原因>`。同一来源两小时内已有请求时合并或跳过重复核对。连续失败三次后，来源每天最多通过常规额度探测恢复一次。发生限流的来源暂停额外额度 24 小时，并遵守平台给出的冷却时间。
- 已完成入口预检的新来源可配置到 `scheduler.coverage_trial.first_run_priority_sources`。当前配置版本首次自动采集可以使用重点额度，原有重点来源的到期检查优先；第一次发出请求即消耗该项首跑资格，此后的轮询及失败重试使用原有额度规则。等待常规额度的首跑任务可重新核算最早可请求时间，仍受总额度、来源与主机额度、冷却和并发限制。
- 试运行从北京时间 2026 年 12 月 15 日 15:59:22 至 12 月 18 日 15:59:22。调度器对照试运行前后三个 24 小时窗口，按原始发布时间统计 AI 线索，按原文链接和规范化标题合并重复条目，按发布方统计独立媒体与专业作者。三项同时达标才保留额外额度：重点来源至少 90% 的到期检查在 1 小时内开始且每个重点来源均有样本，日均线索至少多 1 条且增幅至少 10%，日均独立发布方至少多 1 个。状态还列出个人、专业和企业受众及各行业的线索数量。

## 媒体清单与查询

在 Harness 打开「跨行业内容采集 Bot」，可以说「查中新网财经最近采到的 AI 新闻」，也可以用项目命令查询：

```bash
python3 -m opsloop.collector news --source-id chinanews-finance-rss --query AI --limit 10
python3 -m opsloop.collector news --source-id mit-news-ai-rss --limit 5
python3 -m opsloop.collector news --platform-id sec-edgar --limit 5
```

| 平台渠道 | 来源 ID | 检查频率 | 已配置字段 |
| --- | --- | --- | --- |
| OpenAI 官方新闻 | `openai-official-rss` | 4 小时 | 标题、时间、链接、摘要 |
| Google Innovation & AI | `google-ai-official-rss` | 6 小时 | 标题、时间、链接、摘要 |
| 中国新闻网财经 | `chinanews-finance-rss` | 12 小时 | 标题、时间、链接、摘要 |
| MIT News AI | `mit-news-ai-rss` | 12 小时 | 标题、时间、链接、摘要、Feed 正文、图片引用 |
| Ars Technica Biz & IT | `ars-technica-biz-it-rss` | 12 小时 | 标题、时间、链接、摘要 |
| The Guardian Technology Open Platform | `guardian-technology-api` | 待启用 | 已配置 JSON 字段映射，待开通许可与实测 |

20 个目标平台的逐项状态见 `status` 输出中的 `platform_scope`。`verified` 要求当前来源配置有成功直接读取并处理记录的证据。`catalogue_verified` 表示已从发布机构的公开目录或公开文档实际入库作品元数据。`delivery_received` 表示已从当前授权交付来源接收并处理记录。`enabled_unverified` 表示来源已启用，仍待验证或恢复。`pending` 表示待接入或待授权。

`headlines_verified` 表示已从平台公开首页的可见要闻列表实际入库标题和原文链接。当前今日头条的 `toutiao-public-browser-headlines` 支持按需检查首页，单轮最多五条。曾实测读取五条，当前来源状态以账本为准。查询方式为 `news --source-id toutiao-public-browser-headlines`。

普通浏览器来源的额度单位在 `source_catalog.request_unit` 中标为 `page_navigation`。每次页面访问计一次，当前各来源滚动 24 小时最多两次，LinkedIn 指定文章来源为四次。小红书为 `browser_workflow`，一次计费单元包括登录检查、单次搜索与清理。所有来源受项目、实例及共享范围预算约束。浏览器渲染会额外加载脚本、样式和图片，实际网络请求数大于上述记账次数。普通浏览器来源使用专用采集空间，成功后关闭空间。登录失效、人工验证、页面结构不符或控制权转交会暂停来源，负责人检查后更新配置版本恢复。页面导航临时失败走有界重试，超时需检查遗留空间。

今日头条首页要闻未给出逐条作者、发布时间、摘要和正文，对应字段保留缺失。查询中的 `source` 回退为「今日头条公开要闻目录」，代表读取入口，原始记录的 `publisher` 为空。要闻包含综合新闻，行业相关性由后续分析判断。当前入口覆盖首页五条要闻，账号作品列表、搜索和正文仍待单独接入与验证。

查询按源发布时间倒序，缺少时间的记录放在末尾。可用 `--source-id` 筛来源、`--query` 搜索标题、摘要和可用正文，用上一页的 `next_before_id` 作为 `--before-id`。JSON 输出每条包含 `source`、`title`、`published_at`、`link`、`summary`、`body`、`body_status`、`media_urls`，并附项目、源对象、版本与许可。只有目录日期时，以 `published_date` 保留日期，`evidence_url` 保留可核对的发布机构目录。发布时间统一 UTC，缺失为 `null`，摘要缺失为空字符串，正文缺失为 `null`，无素材引用为 `[]`。时间、摘要和正文按来源原始响应区分，标题最多 600 字符、摘要 4,000 字符、正文 100,000 字符、素材引用 20 个。

下游可用只读 SQLite 连接查询 `collector_news`，按 `project_id` 隔离，`media_urls` 在 SQL 视图中为 JSON 数组文本。可继续用既有 `RawSignalCreated`、`RawSignalUpdated` 事件引用 `raw_signal_id` 与版本。采集保留同一来源内的稳定 ID 与 HTTPS 原文链接，ID 或链接相同的线索重复出现时归入同一条，正文、标题、摘要等内容有变化时产生新版本。不同来源同题保留各自出处，供分析环节核验。页面展示按纯文本转义，外发引用及素材使用按许可单独审核。

## 添加或修改数据源

在生产 `config/collector-sources.json` 的 `sources` 中添加或修改条目，变更时提高 `config_version`。新增配置先设为 `enabled: false`，核对访问用途、许可、主机范围、额度与字段映射后启用。

| 配置项 | 含义 |
| --- | --- |
| `source_id`、`platform_id`、`name` | 稳定的来源 ID、平台标识和展示名称 |
| `format`、`url` | `rss` 支持 RSS 与 Atom。`json` 支持已适配 API。`publisher_catalogue`、`publisher_links`、`xinhua_index` 读取已核验目录。`browser_headlines` 读取头条首页，`browser_profile` 读取抖音/B站列表，`browser_article` 读取指定公开作品，`xhs_search` 读取小红书搜索。`html_article` 抽取已配置公开新闻单页 |
| `allowed_hosts`、`article_hosts`、`asset_hosts` | 请求、原文和素材的 HTTPS 主机范围。原文主机默认沿用请求主机。素材需单独配置。HTTP 读取禁止自动重定向，视频号浏览器分享页只接受已校验分享 ID 的固定官方跳转 |
| `refresh_interval_seconds`、`max_requests_per_day`、`max_items_per_run` | 来源轮询间隔、可收紧的滚动日额度和处理批量，受项目、实例与主机额度共同约束 |
| `items_path`、`field_map` | JSON 记录数组路径，例如 `response.results`，根数组填空字符串。字段映射为按顺序回退的路径列表 |
| `body_extractor` | RSS 可设 `trafilatura` 清洗响应已提供的正文字段，需同时启用 `capture_body`。缺失正文保留缺失，短文本无法抽取时保留原有纯文本 |
| `capture_body`、`published_timezone`、`published_epoch` | 显式授权后启用正文字段。对无偏移的本地时间指定 IANA 时区，对 Unix 时间戳指定 `seconds` 或 `milliseconds` |
| `credential` | 无凭证可省略。Bearer 用 `{"type":"bearer","file":"provider-token"}`，查询密钥用 `{"type":"query","parameter":"api-key","file":"provider-key"}`。抖音作品列表使用 `douyin_access_token`，B 站已发布稿件列表使用 `bilibili_signed` |
| `json_shape`、`linkedin_version`、`user_agent` | 专用 JSON 响应适配绑定官方端点。LinkedIn 机构帖子配置 `YYYYMM` API 版本。SEC 来源的请求标识使用实际采集程序名称 |
| `access_basis`、`license_status`、`authorization_expires_at` | 访问依据、用途许可、可选授权到期时间（含时区） |
| `poll_enabled`、`request_scope` | 是否例行轮询及共享限频范围。指定作品当前关闭轮询，经手动或恢复任务读取 |
| `browser_limit` | 抖音/B站当前单页条数，范围 1–20，默认试运行五条 |
| `search_keyword`、`search_sort`、`search_limit` | 小红书搜索词、`最新`/`综合` 排序和 1–10 条结果上限。搜索 URL 的 keyword 必须与搜索词一致 |

映射字段为 `id`、`title`、`url`、`source`、`published_at`、`summary`、`body`、`language`、`media_urls`。RSS/Atom 有默认映射，可用空列表清除；素材例子为 `["media:content.@url", "enclosure.@url"]`。JSON 使用点号读嵌套对象和数组位置，例如 `fields.trailText`、`images.0.url`，也可将 URL 数组直接映射到 `media_urls`。Guardian 样例已放在平台清单。

凭证文件放在实际配置文件同级的 `credentials/` 下，由当前用户持有、权限设为 `0600`。配置只填写文件名，值在发请求时从文件读取。出现凭证错误时核对权限与额度、更新来源版本再恢复。正文和图片引用从当前快照取得。JSON API 每轮读取一页，未提供历史、正文及媒体时保留相应缺口。

授权接入配置已放入平台清单。X 配置指定近期账号搜索条件。抖音需加入获授权账号的 `open_id`。LinkedIn 需填写机构 `author` URN，配置读取权限、管理员授权和平台支持的 API 版本。取得授权后记录到期时间及使用范围，再以单次采集产生的真实记录验收。令牌续期由授权方提供，当前支持更新私有文件中的有效令牌。

| 平台 | 启用需要的信息 | 单轮读取范围 |
| --- | --- | --- |
| 微信公众号 | 目标公众号有效令牌、发布列表接口权限和所需 IP 白名单 | 最近 20 批发布记录，展开多图文。缺少独立的首发时间时留空 |
| 哔哩哔哩 | 应用获批 `ARC_BASE`、目标创作者授权。私有 JSON 凭证文件包含 `client_id`、`app_secret`、`access_token` 三个字符串 | 默认最近 20 条已发布稿件，保留可公开浏览的原创稿件 |
| 微博 | 目标授权账号的 `uid`、应用权限和 OAuth 令牌 | 自有原创时间线最多 5 条。首次采集核验详情链接 |
| 知乎 | 开放平台 Access Secret、站内搜索额度和已配置搜索词 | 最多 10 条搜索结果及摘要，保留作者和原始溯源链接。缺少独立的首发时间时留空 |

## 发布方公开目录与作品索引

新华网四川频道的公开列表由 `xinhua-sichuan-edition-index` 每日检查。索引每轮查看最新五个已发布期次，通过共享队列为尚未检查的期次创建任务。同一期次的页面只由一个任务读取，入库时按已核验的发布方和平台原文地址分发给小红书、微信视频号、微信公众号和微博四条目录来源。`publisher_catalogue` 保留作品题名、署名、原文链接、目录日期与对应期次的 `evidence_url`。

可用 `source xinhua-sichuan-edition-index` 手动提交目录检查。单个期次失败会保留该期次的任务及告警，其余期次独立处理。排除原因后可用 `retry` 重跑失败任务。正常重试、域名冷却及项目请求预算均沿用采集调度规则，索引和期次合计滚动 24 小时最多八次请求。索引窗口之外的旧期次不会自动回补。

`publisher_links` 已配置 X、B 站、抖音、知乎、LinkedIn 和今日头条的作品索引。`url` 指向发布方公开文档，`allowed_hosts` 限制文档来源，`article_hosts` 限制作品主机，`reference_items` 记录已核验的 `url`、`title` 和 `source`。公开 GitHub 议题须填写 `github_issue_author`。Bot 核对议题地址、原帖发布者和原帖正文里的作品链接。`evidence_url` 保留出处。增补作品时核验出处并更新 `reference_items` 与 `config_version`。

配置了 `markdown_index` 的来源按 48–72 小时间隔检查。B 站读取 mli 的已录制作品表，X 读取 ChatDev 项目新闻中的 OpenBMB 帖子链接，知乎读取 ArchAIHarness 专栏文章目录中明确标注已发布到知乎的作品链接。单个来源每轮最多选取五条作品，新增链接自动入库，旧链接只在资料变化时更新。目录有明确日期时保留 `published_date`，精确发布时间仍按平台来源实际提供情况记录。其余固定引用来源每七天复查一次。这些文档索引来源各自的滚动 24 小时请求上限为两次。

LinkedIn 的 `linkedin-ai-era-publisher-index` 每 72 小时检查 GreenPulse Talent 的《AI Era》作者目录，每轮选取最近五篇署名为 Alyssa Christensen 的期刊。记录须同时具备题名、合法日期、相符的期刊标识与 LinkedIn Pulse 原文链接。只收录目录提供的元数据，并以 `published_date` 和 `evidence_url` 保留日期及出处。该来源每个滚动 24 小时最多请求两次，网络失败和重试同样计次。公开目录仅覆盖作者在该页列出的作品，后续目录增长超出快照上限时会暂停并告警。

用 `news --platform-id <平台ID>` 查询，也可用 `--source-id` 定位到某条来源。平台 ID 包括 `douyin`、`zhihu`、`linkedin`、`toutiao`。索引数据供内部检索。标题可采用索引题名，未采得的精确发布时间、摘要、正文和素材按字段缺失保留。平台账号时间线及站内搜索按相应授权通道配置。

## 抖音公开账号作品采集与当前平台范围

当前目标范围为 20 个平台。2026 年 12 月 10 日按用户要求移除快手，两个快手来源均已停用，历史记录可继续查询。当前清单为小红书、抖音、微信公众号、微信视频号、B站、微博、知乎、今日头条、X、YouTube、GitHub Releases、Substack、Bluesky、PR Newswire、SEC EDGAR、EU Press Corner、arXiv、Hugging Face、LinkedIn 和 Product Hunt。

`douyin-dashu-public-profile` 已从“大树AI创业圈｜TTM”的抖音公开主页实际读取五条作品。该账号由实施时根据 AI 科技 B 端试运行主题选定，可通过受控配置修改 `url` 为目标公开账号主页。支持读取公开作品列表中的题名、作者说明、署名和作品链接。`summary` 保存作者在列表显示的作品说明，`evidence_url` 保存账号主页。发布时间、正文和媒体字段保留缺失，查询中的 `body_status` 为 `summary_only`。详情页已人工验证能显示精确发布时间，自动详情补全仍待接入。

来源采用 `format: browser_profile`，`platform_id: douyin`，`browser_limit` 控制单页作品数，范围 1–20。当前按需读取，单页最多五条，滚动 24 小时最多两次页面访问。`request_scope` 固定为 `ego-browser-public-collector`，与头条浏览器来源共享串行范围。页面导航通过既有任务队列执行，重启沿用任务账本、额度和去重状态。

采集仅读取账号作品列表已经呈现的作品，不自动滚动。排除页面标明的置顶作品，减少旧作品占用当前批次。作品链接清除跟踪参数后用于幂等识别，作品说明变化沿用现有内容版本记录。该页面快照不能证明已覆盖全部历史或全部新作品，账号发布量超过窗口时需扩大有界窗口或补充其他已验证入口。缺少发布时间时，按发现时间记录采集证据，时间范围回补无法准确筛选这些记录。

页面登录失效、人工验证、作品结构不匹配、空列表或超时会暂停该来源并留告警。成功时关闭专用空间，错误现场保留待检查。恢复前检查 `ContentCollector:public-douyin-profile` 空间，并更新来源配置版本。浏览器环境已有登录状态仅用于正常页面读取，接口授权仍按对应官方入口另行核验。页面导航次数以外，页面渲染会加载额外网络资源。

```bash
python3 -m opsloop.collector source douyin-dashu-public-profile
python3 -m opsloop.collector news --source-id douyin-dashu-public-profile --limit 5
```

## 20 平台实测能力

| 平台 | 当前可用入口与字段 | 当前触发方式 |
| --- | --- | --- |
| 小红书 | 搜索首屏的题名、作者、笔记 ID 和链接 | 按需检查，需已授权的浏览器连接 |
| 抖音 | 指定公开账号作品列表的题名、署名、作者说明和链接 | 按需检查 |
| B站 | 指定公开投稿列表的题名、作者、链接，页面提供完整日期时保留日期 | 按需检查 |
| 微信公众号 | 指定公开文章的题名、署名、可见发布时间、正文和链接 | 指定作品任务 |
| 微信视频号 | 指定公开分享页的作者说明、署名、日期和链接 | 指定作品任务 |
| 微博 | 指定公开博文的作者、正文和链接，首行用于展示标题 | 指定作品任务 |
| 知乎 | 指定公开专栏文章的题名、作者、正文和链接 | 指定作品任务 |
| X | 指定公开帖子的作者、正文和链接，首行用于展示标题 | 指定作品任务 |
| LinkedIn | 指定公开 Pulse 文章的题名、作者、日期、正文和链接 | 指定作品任务 |
| 今日头条 | 公开首页五条要闻的题名和原文链接 | 按需检查 |
| YouTube | 已配置频道 Atom 的标题、作者、时间、介绍和视频链接 | 每六小时 |
| GitHub Releases | 已配置仓库版本、作者、时间、更新说明和链接 | 每六小时 |
| Substack | 已配置作者 RSS 的标题、作者、时间、源摘要和链接 | 每十二小时 |
| Bluesky | 已配置账号 RSS 的帖子文本、时间及链接 | 每八小时 |
| PR Newswire | 公开新闻稿 RSS 的标题、时间、源摘要和链接 | 每八小时 |
| SEC EDGAR | 已配置公司申报类型、受理时间、标识及申报文件链接 | 每十二小时 |
| EU Press Corner | 公开 RSS 的标题、时间、源摘要和链接 | 每十二小时 |
| arXiv | 学科 RSS 的论文标题、作者、时间、摘要和链接 | 每十二小时 |
| Hugging Face | 已配置发布者模型列表的模型标识、创建时间和链接 | 每八小时 |
| Product Hunt | 公开 Atom 的新品标题、时间和链接 | 每十二小时 |

`verified` 表示表中对应入口有当前配置的直接采集证据。头条保留独立状态 `headlines_verified`。账号列表和搜索每轮只检查一页，窗口之外的新旧内容存在覆盖缺口。发布方目录按原计划独立检查，目前目录新增链接与指定原文读取之间尚未自动联动。

## 小红书搜索与指定作品读取

小红书来源为 `xiaohongshu-ai-agent-public-search`，当前搜索词为「AI 智能体」、排序为「最新」、每轮最多五条。由实施时按 AI 科技项目选定，受控修改配置即可更换搜索词。运行依赖本机已安装工具的浏览器连接及用户登录，结束后清理该工具创建的页面。采集数据仅保留题名、昵称、笔记 ID、标准链接及搜索证据页。缺失的时间、摘要、正文和媒体保留缺失。

```bash
python3 -m opsloop.collector source xiaohongshu-ai-agent-public-search
python3 -m opsloop.collector news --source-id xiaohongshu-ai-agent-public-search --limit 5
```

指定作品采用 `format: browser_article`，支持 `wechat-official`、`wechat-channels`、`weibo`、`zhihu`、`x`、`linkedin`。每条来源绑定一个符合平台路径规则的公开作品 URL，`capture_body: true` 声明内部文本用途，当前均设 `poll_enabled: false`。更换作品需修改受控配置中的 URL、保持主机白名单匹配并提高 `config_version`，随后提交采集任务。页面显示登录或验证门槛时暂停。

指定作品单次读取一条。未填写时间范围的普通任务接受该作品的历史原文。带显式时间窗口的补采继续校验源时间，未提供时间的记录不会被推算到窗口内。读取成功更新作品版本及检查时间，账号动态覆盖位置保持空值。公众号正文可能包含作者在正文容器中保留的推荐和署名，视频号只保存作者说明，文本清洗和媒体理解由后续能力处理。

```bash
python3 -m opsloop.collector source linkedin-ai-era-public-article
python3 -m opsloop.collector news --source-id linkedin-ai-era-public-article --limit 5
python3 -m opsloop.collector news --platform-id wechat-official --limit 5
```

B站来源 `bilibili-mli-public-uploads` 当前选择「跟李沐学AI」作为试运行账号，读取公开投稿首屏五条，按页面提供情况保存完整日期。抖音试运行账号为「大树AI创业圈｜TTM」。两个账号和小红书搜索词均为实施时自主选择的采集样本，可按项目需求配置调整。

本机调度按当前 320 次滚动日总额度运行，到期任务可能因共享预算延期。当前采集提供可追溯线索和可用文本，下载视频、音频、图片文件与全平台搜索、账号全量历史仍有独立接入需求。

## 小红书、微信视频号和今日头条的授权交付

由作品发布方或获授权供给方提供文件。启用前，在相应来源配置记录 `delivery_supplier`、实际交付授权依据和用途许可。确认许可有效后更新 `config_version` 并启用来源。三个入口使用现有队列，只接受本地交付文件。

| 平台 | 来源 ID | 支持的原文地址 |
| --- | --- | --- |
| 小红书 | `xiaohongshu-authorized-delivery` | `www.xiaohongshu.com/explore/<笔记ID>` 或 `/discovery/item/<笔记ID>` |
| 微信视频号 | `wechat-channels-authorized-delivery` | `weixin.qq.com/sph/<分享标识>` |
| 今日头条 | `toutiao-authorized-delivery` | `www.toutiao.com` 下的 `/article/<ID>`、`/video/<ID>` 或 `/w/<ID>` |

每个 UTF-8 JSON 文件包含 1–100 条记录，受现有 1.5 MB 快照上限约束。每条至少包含 `title`、`source` 和完整 HTTPS `url`。可选字段包括含时区的 `published_at`、`summary`，以及许可允许的 `body` 和 `media_urls`。重复使用批次 ID 不创建新任务。相同作品在不同批次出现时按作品标识去重。原文资料需要在首次授权交付中核对实际访问范围。

```json
{
  "schema_version": 1,
  "platform_id": "toutiao",
  "supplier": "已配置的授权供给方",
  "delivery_id": "publisher-20261210-01",
  "items": [
    {"title": "样例标题", "source": "样例作者", "url": "https://www.toutiao.com/article/123456/"}
  ]
}
```

```bash
python3 -m opsloop.collector notify toutiao-authorized-delivery \
  --event-id publisher-20261210-01 --file /已授权交付路径/文件.json
python3 -m opsloop.collector news --platform-id toutiao --limit 5
```

## 本机运行和维护

项目路径下的 `config/collector-sources.json` 和 `data/collector.db` 指向 `~/Library/Application Support/ContentCollector` 中的同一份配置和数据库，Harness 和后台进程共用。运行代码的部署副本也在该目录，修改项目代码后需同步相关模块并重启调度器。当前 macOS 登录代理名称为 `local.contentautomation.collector.scheduler` 和 `local.contentautomation.collector.watch`。

```bash
launchctl print "gui/$(id -u)/local.contentautomation.collector.scheduler"
launchctl print "gui/$(id -u)/local.contentautomation.collector.watch"
python3 -m unittest discover -s tests -v
```

Mac 登录后自动启动采集服务，Harness 可以关闭。调度运行期间保持系统空闲唤醒。合盖睡眠、关机、退出登录或掉线后，恢复至可联网的登录会话时按已有覆盖位置继续轮询，可补读范围由来源实际保留的数据决定。


## 开源解析组件与维护

RSS/Atom 解析使用 feedparser 6.0.14，新闻正文抽取使用 Trafilatura 2.4.0。MIT News RSS 已启用 `body_extractor: trafilatura`，从订阅响应中的正文字段抽取。`mit-news-ai-public-article` 为已配置 MIT News 单篇公开报道的按需任务，`poll_enabled` 为 false，每次最多一篇，滚动 24 小时最多两次。其 URL 来自既有 MIT News 记录，当前配置版本为 `2026-12-10-oss-v1`。

```bash
python3 -m opsloop.collector components
python3 -m opsloop.collector request mit-news-ai-public-article --request-id <唯一请求ID> --reason "读取配置中的新闻正文"
python3 -m opsloop.collector news --source-id mit-news-ai-public-article --limit 1
```

`components` 只读取本机环境，输出版本匹配状态、许可与小红书安装代码指纹。`status` 同时返回 `components` 与每来源 `parser`、`body_extractor`。`component_unavailable` 提示解析环境不可用，`component_maintenance` 提示现用小红书上游停更。小红书本机声明版本为 0.1.1，精确安装提交未知，代码指纹用于识别本机文件变化。

运行环境位于 `~/Library/Application Support/ContentCollector/.venv`，使用 Python 3.12。调度与监控服务均调用该环境。原有 `python3 -m opsloop.collector` 命令在系统 Python 3.9 下仍可通过本地子进程解析桥接运行。解析输入上限 2 MB，桥接超时 20 秒，输出上限 12 MB，实际下载仍受现有 1.5 MB 快照限制。组件只处理内存字节，联网、条件请求、重试、冷却、并发与额度统一由调度器管理。

`html_article` 要求启用正文用途、关闭轮询、使用允许的 HTTPS 主机，并按固定 URL 保留对象标识与证据。HTML 自动抽取的日期按实际精度保存，只有日期时写入 `published_date`。单页读取不推进列表覆盖游标。正文抽取质量需按来源检查，页面未提供可识别标题或正文时任务失败并保留告警。

主依赖见 `requirements-collector.txt`，完整依赖及下载校验哈希见 `requirements-collector.lock`。恢复环境可使用本机 uv 和 Python 3.12 创建上述虚拟环境，再执行 `uv pip install --python "<运行目录>/.venv/bin/python" --require-hashes -r requirements-collector.lock`。更换依赖需重新核对许可证、字段、错误行为及回归结果，并更新冻结版本。

小红书候选 xiaohongshu-mcp 需要独立登录和同账号会话互斥验证，迁移仍待专项验收。RSSHub、WeRSS、yt-dlp 保留为后续路由、订阅与素材阶段的候选组件。部署及实际验证结果见《验收记录/2026-12-10_采集Bot_开源组件优化验收.md》。

## X 公开原帖 RSSHub 轮询（2026-12-20）

现有 57 个指定账号已登记为独立 RSSHub 来源，官方 API 配置另行保留待授权。本机 `local.contentautomation.rsshub` LaunchAgent 仅监听 127.0.0.1:18763，依现有系统网络代理读取公开访客可见原帖。采集统一由现有调度器执行，不直接访问本地动态接口形成额外源站请求。桥接与采集层均核验账号身份、原帖链接及确切发布时间；解析后的数据沿既有增量窗口、去重及 B03 输入流转。

X 公开账号 RSSHub 来源共享滚动 24 小时 30 次请求额度，并计入项目及全局 320 次总额。核心 8 个账号计划每日检查，其他 49 个计划每四天检查，具体执行服从队列和额度；首轮 57 个已纳入 baseline 任务。上游限流或拒绝返回共享冷却信号，连续临时失败触发暂缓。

`python3 -B -m opsloop.industry_coverage` 及 `python3 -B -m opsloop.collector status` 可核对各账号生产状态；未有当前配置成功回执时显示待验收或失败。`curl http://127.0.0.1:18763/health` 仅检查本地服务在线，不触发源站采集。公开访客时间线的范围不包含回复、非公开内容及未展示的历史原帖。
