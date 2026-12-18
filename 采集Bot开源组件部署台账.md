---
title: 采集 Bot 开源组件部署台账
date: 2026-12-10
tags:
  - 主题/内容运营
  - 类型/组件台账
---

# 采集 Bot 开源组件部署台账

当前生产解析环境为 Python 3.12.13，位于 `~/Library/Application Support/ContentCollector/.venv`。feedparser 处理 RSS/Atom，Trafilatura 处理已取得的 HTML。`python3 -m opsloop.collector components` 可以核对实际版本与冻结版本。

## 依赖与许可

下表来自实际安装包元数据。完整依赖与下载文件哈希冻结于 `requirements-collector.lock`，SHA-256 为 `4754865fa28a2ab0f7090a563fd8b213bd505b78ce3346da29781896db70771e`。安装包的完整许可文件随 `.venv/lib/python3.12/site-packages` 下各分发包保留。lxml 还包含 `LICENSES.txt`，第三方许可义务应按实际发行物查阅。

| 包 | 已安装版本 | 安装包许可声明 |
| --- | --- | --- |
| certifi | 2026.11.20 | MPL-2.0 |
| charset-normalizer | 3.5.3 | MIT |
| courlan | 1.5.0 | Apache-2.0 |
| dateparser | 1.5.1 | BSD-3-Clause |
| feedparser | 6.0.14 | BSD-2-Clause |
| feedparser-sgmllib | 2.1.0 | PSF-2.0 |
| htmldate | 1.11.0 | Apache-2.0 |
| lxml | 6.2.1 | BSD-3-Clause |
| python-dateutil | 4.0.0 | BSD-3-Clause |
| pytz | 2026.6 | MIT |
| regex | 2026.12.8 | Apache-2.0 AND CNRI-Python |
| trafilatura | 2.4.0 | Apache-2.0 |
| tzdata | 2026.6 | Apache-2.0 |
| tzlocal | 5.4.5 | MIT |
| urllib3 | 2.8.0 | MIT |

## 小红书现用组件

现用组件为 chang-zy/xiaohongshu-skill，安装目录声明版本 0.1.1，许可 MIT。精确 Git 提交未知。2026-12-10 本机 Python 源文件及项目元数据指纹为 `0028b4fd1b4df590cf112c6ed9877ff72cf42ea01c3237928e7cbc1a0db6fb56`。指纹计算覆盖 `scripts/**/*.py` 和 `pyproject.toml`，包括相对路径，排除缓存、登录状态与凭据。运行状态输出当前指纹，可与此记录比较。

本地维护记录标记该上游于 2026-11-22 归档。监控通过 `component_maintenance` 提醒维护风险。候选 xpzouying/xiaohongshu-mcp v2.8.0 需要独立登录并核验同账号网页会话互斥、搜索字段、清理与额度计算，本轮未安装或切换。上游依据见同目录《采集Bot开源组件复用评估.md》S07、S08。

## 运行与恢复

统一调度器管理源站访问、重试、冷却、并发与额度。解析组件只接收已获取的字节，不启动下载或内部重试。组件包版本不匹配时返回明确错误，监控记录 `component_unavailable`。MIT RSS 正文的配置版本为 `2026-12-10-oss-v1`。指定原文源 `mit-news-ai-public-article` 按指令运行，每次一篇、日额度两次。

恢复冻结依赖的方法见《采集Bot使用说明.md》。项目代码与运行目录同步部署，调度和监控 LaunchAgent 调用上述虚拟环境。原系统 Python 3.9 调用通过本地桥接使用同一套冻结组件。备份目录为 `~/Library/Application Support/ContentCollector/open-source-backup-20261210-200519`，保留部署前代码、配置、服务文件、Bot 说明和 SQLite 一致性备份。常规回滚恢复代码、来源配置、Bot 说明及服务文件，保留当前业务数据库。数据库备份用于经核对的数据恢复。
