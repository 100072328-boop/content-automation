# 四平台 AI 内容运营闭环（核心框架）

这是**可本地运行的最小闭环**，不是未经授权的自动抓取/自动发帖程序。它把线索采集、可解释选题、平台内容草稿、排期、发布记录、指标复盘和反馈选题串成一条可追踪的数据链。标准库 Python 3.9+，SQLite 持久化，不需要安装依赖。

> **当前需求与方案**见[功能蓝图 v3.1](<PRODUCT_BLUEPRINT.md>)、[功能模块方案](<FUNCTION_MODULE_PLAN.md>)和[优先级与版本建议](<IMPLEMENTATION_PRIORITIES.md>)。选题池容量可配置为 1–50 个（默认 15），就绪数等于设定值，与发布排期独立；四平台能力先标`待接入`。[功能蓝图 v1.2](<PRODUCT_BLUEPRINT-v1.2.md>)为功能板块参考稿，[需求与功能规格 v2](<docs/需求与功能规格-v2.md>)为历史草案。当前只修订需求，尚未实现新规则。

## 快速体验

在本目录执行：

```bash
python3 -m opsloop init
python3 -m opsloop ingest examples/trends.json
python3 -m opsloop topics
python3 -m opsloop produce 1
# 人工审阅后：
python3 -m opsloop approve 1
python3 -m opsloop schedule 1 2026-12-31T09:00:00+08:00
python3 -m opsloop dispatch --at 2026-12-31T10:00:00+08:00
python3 -m opsloop status
python3 -m opsloop serve --port 8765
```

默认数据库在 `data/opsloop.db`，可用 `OPSLOOP_DB` 指定。封面 SVG 和短视频分镜 JSON 放在 `data/assets/`。示例数据是**合成演示数据**，不代表实时平台热度；本系统默认只做 **dry-run 模拟发布**，`simulated` 绝不等同平台已发布。若要真实运营，使用平台官方许可的导出/API 或合规数据服务接入采集；使用官方发布接口实现适配器（或人工发布后以链接确认）；真实指标须从授权来源导入。

## 模块及数据流

| 模块 | 关键输入 | 核心处理及输出 |
| --- | --- | --- |
| `ingest` 采集归一化 | 授权导出 JSON：平台、原文链接、标题、时间、浏览/互动量；可选标签、受众、内容结构 | 校验、去重，缺失字段从话题标签/标题以低置信度规则初提取并标记方法 → `sources`；由 CLI/外部定时器触发 |
| `topics` 趋势与选题 | `sources` + 历史 `feedback` | 按关键词聚合，结合互动率、时效性和反馈加权 → `topics`；保留原链接、量化依据、受众/结构按浏览量的分布与评分拆解 |
| `produce` 内容生产 | `topic`、平台风格约束、可选 OpenAI 兼容模型 | 公众号/小红书/抖音/视频号四版标题正文、SVG 封面、视频分镜 → `contents`；标明 `template` 或 `llm`，产物均为待审核草稿 |
| `schedule/dispatch` 发布 | 内容 ID、含时区的计划时间、人工审核、可配置的官方连接器 | 按到期时间执行；默认 dry-run → `simulated`，没有官方连接器 → `awaiting_connector`；真实平台结果需确认 → `published`；`publish_events` 审计状态 |
| `metrics/review` 复盘 | 已确认发布的任务 ID、观察时间、浏览/互动/点击/转化指标 | 去重导入指标快照，计算互动率、点击率、转化率和综合分 → `reviews`；只复盘真实 `published` 内容 |
| `feedback/topics` 反馈 | 复盘高/低表现关键词与内容结构 | `feedback` 更新权重，重新运行 `topics` 时加权，保留独立的历史表现证据；低样本只作弱建议 |

**主键关联：** `sources → topics(evidence) → contents → publish_jobs → metric_snapshots → reviews → feedback → topics`。跨平台共同选题，内容和发布任务各自独立。每条发布任务保留执行日志，指标时间点保留快照而不是覆盖。

## 自动化触发与人工关口

1. 外部定时器每天调用 `ingest`（来自授权导出）和 `topics`，人工核实来源真实性、版权、合规、品牌表述及选题。
2. 选题审批后调用 `produce`；可设置 `OPENAI_API_KEY`、`OPENAI_BASE_URL`、`OPENAI_MODEL` 使用 OpenAI 兼容 Chat Completions 生成**标题正文**；否则使用可复现模板，返回 `generation_mode=template`。生成结果和封面/分镜须人工审校；本框架不虚称已合成视频，分镜需连接后续视频渲染器。
3. 审核内容：`python3 -m opsloop approve <content_id>`；`schedule` 只接受审核过的内容和含时区的未来排期。每分钟可由 cron 调用 `dispatch`；重复执行不重复发布，失败记录保留待处理。默认模拟；生产中需要实现官方授权发布连接器并将成功回执持久化。目前可以在**实际人工发布后**调用 `confirm` 记录真实 URL 与平台稿件 ID。
4. 实际发布后定时从授权数据源调用 `metrics`；观察窗例如发布后 24h、72h、7d。调用 `review` 得出评分和建议并更新反馈；下一轮 `topics` 才会使用权重。相同来源、时间点的指标重复导入不会叠加。

## CLI 指令与接口

```bash
python3 -m opsloop --help
python3 -m opsloop approve 1
python3 -m opsloop confirm 1 'https://example.org/real-post' 'external-post-id'
python3 -m opsloop metrics 1 examples/metrics.json
python3 -m opsloop review 1
python3 -m unittest discover -s tests -v
```

`serve` 暴露本机只读 `GET /health /sources /topics /contents /jobs /reviews /feedback /jobs/{id}/events /jobs/{id}/metrics`，以及 `POST /ingest /topics /produce /approve /schedule /dispatch /confirm /metrics /review`，JSON 请求及响应。指标快照也可用 `python3 -m opsloop snapshots <job_id>` 查询。服务默认监听 `127.0.0.1`，**无鉴权，勿直接暴露到公网**。`POST /confirm` 请求格式 `{ "job_id": 1, "url": "https://...", "external_id": "..." }`；其余参数与 CLI 同名（`ingest` 用 `items`，`metrics` 用 `snapshot`）。

## 上线前缺口

- 授权平台连接器：公众号、小红书、抖音、视频号的开放能力、可用权限和人工兜底各不同；**不提供绕过登录/反爬/审核的脚本**。四平台指标与运营数据通过授权 JSON 导入，发布为模拟或人工确认。
- 媒体生产：目前是 SVG 封面和结构化短视频分镜，尚未渲染 MP4/生成实拍素材；需接图片/视频服务并加入版权与人物肖像审核。
- 运维：需要鉴权、密钥托管、任务队列/重试及告警、内容审核工作台、发布连接器真实回执签名校验、数据访问权限和备份。低流量评分会波动，需同赛道/同发布时间分组、转化口径统一和 A/B 实验后再扩大自动反馈权重。

## 采集 Bot 独立入口

B02 采集 Bot 通过公开 RSS/Atom、API、发布方目录及已适配的正常浏览器页面读取资讯，保存统一的新闻字段、可用正文、素材链接和许可。当前 20 个目标平台均有至少一个实际入库的直接入口，逐平台范围见使用说明。定时、手动、补采与恢复任务共用持久化队列。运行 `python3 -m opsloop.collector run` 提交手动检查，通过 `status` 查看心跳和运行结果，通过 `news` 查询已采集资讯。配置与操作见[采集 Bot 使用说明](<采集Bot使用说明.md>)及[需求设计](<采集Bot需求设计.md>)。
