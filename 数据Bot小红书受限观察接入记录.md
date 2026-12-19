---
title: "跨行业 AI 内容运营系统｜数据 Bot 小红书受限观察接入记录"
created: 2026-12-19
updated: 2026-12-19
version: "1.0"
status: 受限观察证据已接入，官方授权指标链未接入
tags:
  - 类型/报告
  - 主题/内容运营
  - 主题/人工智能与效率
  - 状态/现行
  - 来源/自动归档
  - 工具/codex
up: "[[00_知识库导航]]"
---

# 跨行业 AI 内容运营系统｜数据 Bot 小红书受限观察接入记录

## 结论

2026-12-19 已把小红书创作者后台首页当前账号可见的周期概览接入数据 Bot，作为**受限观察证据**：2 条记录（近7日、近30日）写入专用观察库 `data/metric-observation/observation.db`。

本次接入**不是**官方授权指标接口接入，**不是**授权导出，**不是**生产快照，不进入 M3 验收或 D03 正式复盘。官方数据权限尚未取得，生产链路仍全部阻塞。

## 来源与范围

| 项目 | 实际值 |
| --- | --- |
| 来源 | 小红书创作者后台首页账号概览的页面可见内容 |
| 来源类型 | `XHS_CREATOR_PAGE_OBSERVATION` |
| 页面范围 | `creator_platform_home_account_overview` |
| 项目 | `ai-b2b-pilot` |
| 平台 | `xiaohongshu` |
| 账号 | `account_id=YoSoAi`（调用方提供，昵称“远朔”，昵称不作为账号标识） |
| 账号绑定状态 | `CALLER_SUPPLIED_UNVERIFIED`（未验证） |
| 证据版本 | `xhs-creator-observation@1`，`schema_version=1.0` |
| 采集时间 | `captured_at=2026-12-19T06:11:57.081896+00:00`（北京时间 14:11:57） |
| 入库时间 | `imported_at=2026-12-19T06:11:57.085671+00:00` |

## 已入库的两周期证据

| 项目 | 周期一 | 周期二 |
| --- | --- | --- |
| 周期标签 | 近7日 | 近30日 |
| 日期窗口（按页面 MM-DD 推断年份） | 2026-12-12 至 2026-12-18 | 2026-11-19 至 2026-12-18 |
| 页面显示 | 12-12 至 12-18 | 11-19 至 12-18 |
| period_days / 实际含天数 | 7 / 7 | 30 / 30 |
| evidence_id | `xhs_f463f08e57944df73dec59669378d85b86ff82a0eba02abb48094db5476dbb79` | `xhs_bde289e5104c61effec1f28b8d91ce3edce00618cdda27709f2e5a192b935a21` |
| evidence_sha256 | `513545211df608608998b7a808093e351230614b380ab95bda8a82a2cf39a6f9` | `ec792226f57b9a5d0394a7bfd92b1bd1290247b371bab2ee9f725f7caa6e039c` |

十二个原生字段均按页面原值保存，`mapping_status=UNMAPPED_REQUIRES_M0`、`mapped_metric_key=null`，`numeric_hint` 与后缀仅作展示辅助：

| 原生字段 | 近7日原值 | 近30日原值 |
| --- | --- | --- |
| 曝光数 | 1,527 | 4,459 |
| 观看数 | 149 | 457 |
| 封面点击率 | 9.8% | 10.4% |
| 视频完播率 | 0% | 0% |
| 点赞数 | 11 | 27 |
| 评论数 | 6 | 34 |
| 收藏数 | 9 | 13 |
| 分享数 | 1 | 1 |
| 净涨粉 | 3 | 14 |
| 新增关注 | 3 | 14 |
| 取消关注 | 0 | 0 |
| 主页访客 | 21 | 75 |

原始值里的逗号、百分号和 0% 均按页面文本原样保留，不换算、不修正，也不据此判断内容表现。

## 受限标记与解释边界

- `task_status=RESTRICTED_OBSERVATION`、`window_status=UNVERIFIED`、`window_match=UNVERIFIED`、`comparability=NOT_COMPARABLE`；
- `production_eligible=false`、`authorized_export=false`、`organic_paid_scope=UNKNOWN`、`restricted_observation=true`、`sensitive_content_excluded=true`；
- `timezone_status`、`statistical_boundary_status`、`impression_definition_status` 均为 `UNVERIFIED`；
- `mapped_to_standard_snapshot=false`、`standard_metric_snapshot_written=false`；
- 质量标记：`ORGANIC_PAID_SCOPE_UNKNOWN`、`IMPRESSION_DEFINITION_UNVERIFIED`、`TIMEZONE_UNVERIFIED`、`STATISTICAL_BOUNDARY_UNVERIFIED`、`PERIOD_SUMMARY_NOT_SINGLE_CONTENT_WINDOW`、`NATIVE_PAGE_FIELDS_UNMAPPED`。

因此：

1. 页面“曝光数”不得写成 `account_impression`，“观看数”不得写成 `content_view`；“主页访客”不能充当账号曝光或观看数；
2. 页面只显示 MM-DD，年份按 2026-12-19 推断；时区、统计边界、曝光定义和自然/付费范围均未核实；
3. 账号周期概览不是单篇内容观察，不能替代 24h/72h/7d 内容窗口，也不是独立样本。

## 存储、幂等与隔离

| 项目 | 结果 |
| --- | --- |
| 观察库 | `data/metric-observation/observation.db`（文件 0600、目录 0700） |
| 记录数 | `counts.evidence=2`，`counts.quarantine=0`，`by_source_type.XHS_CREATOR_PAGE_OBSERVATION=2` |
| 重复导入相同内容 | 两个周期均 `written=false`、`idempotent=true`、`storage_status=ALREADY_RECORDED`，不新增第二条 |
| 同业务键不同值 | 在隔离区留证，不覆盖原证据；隔离记录同样幂等 |
| 标准指标库 | 未创建 `data/metric-import/metrics.db`，专用通道拒绝写入标准库路径 |

只读查询命令：`python3 -B -m opsloop.xhs_creator_metrics status --json`、`evidence --json`、`quarantine --json`。

## 官方授权接口实测情况

只读核查创作者后台页面及其自身请求，结果为：

| 接口 | 返回 | 可用数据 |
| --- | --- | --- |
| `/api/galaxy/creator/home/personal_info` | 200 | 仅账号基础信息，无指标 |
| `/final/latest_note_data` | 200 | `viewData=[]`、`fansData=[]` |
| `/api/v2/creator/datacenter/account/base` | 406 | 未授权 |
| `/api/v2/creator/datacenter/livedata/overview` | 404 | 不存在 |

结论：官方授权指标接口未接入；页面可见数据不能登记为已授权指标接口。

## 单篇笔记未接入

后台可见的最新笔记 `6b25f456000000001201d72c`（《AI参与科研，怎样衡量人工监督？》，`postTime=1797649495000`）没有可用的单篇指标数据，也没有 D01 的 `VERIFIED_PUBLIC` 公开回执。因此未调用 `observe-note`，未用账号周期概览替代单篇观察，也未虚构笔记指标。

## 专项验证

`python3 -B -m unittest tests.test_xhs_creator_metrics -v`：9 项测试全部通过，均在临时目录执行，未触碰真实观察库。

覆盖：两周期受限导入、账号未绑定记录、非法账号标识先拒后写、重复导入幂等、不同值隔离不覆盖、周期天数与日期不符拒绝、项目停用时零写入、标准指标库路径与越界路径拒绝、命令行导入与查询闭环。

## 运行指令与 Bot 配置

- 《数据Bot运行指令.md》新增“九、小红书受限观察通道（页面可见数据）”，写明来源边界、存储、受限标记、字段未映射、接口实测、单篇未接入与生产阻塞；文件 8103 字符，去掉末尾换行 8102 字符，内容 SHA-256 `2eef2cf3f951ea4cb6b2f60dc47d3fa0f6f3dc5e845dd1f2454788b0385bcb9b`；
- 2026-12-19 15:12（北京时间）已在 DeepSeek Harness 活跃应用内核对并保存「跨行业内容数据 Bot」（D02｜指标证据与观察窗）的新版指令：8102 字符、同一 SHA-256、包含第九节，权限保持 `read-only`；其余 11 个正式 Bot 配置未改动；
- 项目 `harness-config/bots.json` 第 7 项「跨行业内容数据 Bot」的 `instructions` 已与活跃应用一致（8102 字符，同一 SHA-256），其余 11 个 Bot 配置未改动；
- 本次更新同时补上了此前只在本地文件中的“每日一篇运行约定（现行）”段落。

## 仍阻塞的生产条件

`status` 报告的五项阻塞均未解除：`OFFICIAL_DATA_PERMISSION_NOT_GRANTED`、`PRODUCTION_DICTIONARY_NOT_APPROVED`、`ACCOUNT_BINDING_ABSENT`、`VERIFIED_PUBLIC_RECEIPT_MISSING`、`M3_NOT_ACCEPTED`。

取得官方数据权限后，须按 G01–G04、M0 正式字典、D01 公开回执和 M3 验收另行接入官方授权指标，不得用本通道绕过或替代。

## 凭据与相关文件

本通道不保存 Cookie、Token、请求头、密码或任何登录凭据。

- 《数据Bot运行指令.md》：已同步到 Harness 配置副本的完整角色指令；
- 《数据Bot需求设计-v1.1.md》：D02 需求与验收基线；
- `opsloop/xhs_creator_metrics.py`：受限观察导入与只读查询实现；
- `tests/test_xhs_creator_metrics.py`：9 项专项测试。
