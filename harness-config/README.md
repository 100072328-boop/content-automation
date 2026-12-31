# DeepSeekHarness 项目配置

`bots.json` 保存工作目录指向本项目的正式 Bot 的名称、角色、模型、运行指令及能力配置。

`runtime-configs/` 保存原位于本机应用支持目录的采集来源、选题来源及规则配置副本。原项目在 `config/` 中使用本机符号链接，迁移时可依据这些副本恢复对应的配置文件。配置中引用的凭据文件需在新机器上分别配置授权。

AI 主线规则的仓库配置为 `config/ai-editorial-focus.json`。发布规则时将它复制到 `ContentTopicReview/config/ai-editorial-focus.json`，供本机后台复核运行器读取，并运行 `python3 -B -m opsloop.editorial_handoff maintain` 复核并更新正式题池。

当前普通小红书图文由 C03 调用 `python3 -B -m opsloop.editorial_copy produce --flow <FLOW> --work <W编号>`。写作及独立终审使用 `editorial-sol.patch.yml` 固定现有 GPT‑6.2 Sol 和 Medium，案例在 `config/editorial-examples.json`。同一工单和事实版本可复用已审文字。按日期启用的本机 `data/editorial-copy/enabled.json` 记录毫秒边界，其中的 `assignments_from_ms` 决定新工单必须附有匹配的主编定稿。小红书新稿按《小红书AI设计引擎运行规则.md》由 C03 按内容自主确定页数并传入 `--pages`，常规图文由 C03 自审后出正式包，由 C05 独立验收，无需用户确认首图或整套稿。本机 `data/ai-design-engine/启用.json` 记录新制作工单生效边界。引擎素材、参考清单、品牌原件和试样随本地数据备份，恢复时配置相同目录及本机生图能力。C05 按清单中的引擎版本复核。

本机回滚备份存放在 `备份/20261230-创作质量专项`。需要回退时先备份并移走 `data/editorial-copy/enabled.json`，再从备份恢复相应 Bot 的说明。保留 schema 2 策划回执读取能力，直到已交接的新版工单处理完。已核实的纠错文本由 `python3 -B -m opsloop.editorial_copy learn --file <记录.json>` 登记。记录文件和各工单的审稿结果进入本机 `data/editorial-copy/`。

这些配置副本由本机同步任务定期刷新。运行数据库、账号凭据、临时工作目录以及本机服务状态保留本地。

`runtime-configs/b03-analysis-sources.json` 保存 B03 公开分析来源清单及混合资讯过滤规则，迁移时合并到分析 Bot 的 `config.json` 对应字段。

C02 的项目配置见《策划Bot运行指令.md》和《策划Bot策划方法.md》。短回执读取 `data/editorial-copy/plans/` 中的决策、完整简报和独立复审，文件随运行数据备份。图文和总看板也能读取历史行内回执。恢复旧版角色指令时保留新版回执的读取兼容，便于已接单的工单完成交接。

Codex 本机定时任务每小时检查一次项目；主分支有合格的文件变更时自动提交并推送，并校验远程提交。遇到远程分支冲突或疑似凭据时暂停该次推送，保留本地文件。

## AI 行业采集清单

`config/ai-industry-sources.json` 保留原 73 项稳定 ID，并关联实际采集器来源。每个入口记录实际读取范围、账号或关联机构关系、读取预检及授权缺口。X 官方 API 入口在取得读取授权和身份验证前保持停用。

在本项目目录执行 `python3 -B -m opsloop.industry_coverage` 可逐条查询生产来源配置、最近运行编号和状态、最新入库线索 ID、发布时间及原文链接。关联机构、单仓库、单频道和单作者只算对应范围，源运行成功但无符合时效的入库记录仍显示为待入库证据。

## RSSHub 本地 X 账号桥接

`rsshub/` 保存依赖包和 pnpm 锁定清单。当前生产版本为 RSSHub `2026.12.20-8898.gc87f8c4`（AGPL-3.0）及官方 Node.js `26.13.0`。桥接服务使用 `opsloop/rsshub_bridge.mjs`，仅提供名单内 57 个 X 公开原帖的本地 RSS 转换。 本机代理地址变化时，同步更新 LaunchAgent 的 `PROXY_URI` 并重载，再通过采集调度核对一条官方账号来源。部署目录为 `~/Library/Application Support/ContentCollector/rsshub`，其中 `accounts.json` 为 `config/ai-industry-sources.json` 中 `original_account_rss` 来源对应的账号用户名数组。

迁移时将冻结清单复制到部署目录，使用 `pnpm install --frozen-lockfile --ignore-scripts --config.block-exotic-subdeps=false` 安装固定依赖。上游 `@jocmp/mercury-parser` 的 `difflib` 依赖已锁定到具体 Git 提交。将桥接脚本复制为 `bridge.mjs`，由本地 LaunchAgent `local.contentautomation.rsshub` 调用官方 Node 二进制运行，仅监听 `127.0.0.1:18763`。网络配置沿目标机器现有系统代理，当前不使用登录 Cookie 或 X 官方 API 凭证。

`/health` 只检查本地桥接状态。实际账号读取必须经现有采集调度器，沿 160 次滚动请求上限和 X 共享访问范围额度执行。`opsloop.industry_coverage` 中 `original_account_rss` 逐条记录真实生产验收，原有 `original_account` 路线仍记录官方 API 授权情况。

## 采集优先级

`runtime-configs/collector-sources.json` 的 `scheduler.prefer_international_sources` 启用海外优先。轮询优先取海外一手源、其他海外源，再取国内或地域未标注来源。覆盖试运行保留的 24 次重点额度使用同一配置中的海外白名单。迁移时将配置部署到 `ContentCollector/config/collector-sources.json`，以采集状态的 `scheduler.prefer_international_sources` 和 `coverage_trial.priority_sources` 核对。

GitHub Releases 采集使用运行账号已登录的 `gh api`，仅请求配置中的公开发布列表。首次公开时间使用 `published_at`，发布说明用于内部核验。保留已有 Atom 记录的版本身份。每个仓库每 8 小时检查一次，沿用采集调度的额度、冷却和条件请求。迁移时验证后台进程可从 `PATH` 或 `~/.local/bin/gh` 运行已登录的 CLI。

## 总控五分钟程序预检

总控 Bot 使用 `content-control-preflight` 本地 stdio MCP 常驻能力。命令为 `/usr/bin/python3`，每行一个参数：

```text
-B
-c
import sys; sys.path.insert(0, "/Users/luoxiaorong/Desktop/内容自动化"); from opsloop.control_preflight import main; main()
```

迁移时按实际项目目录调整路径，仅绑定总控 Bot。检查脚本定时任务「正式题池自动交接（程序预检）」每 5 分钟调用 `control-preflight.schedule.js`。项目运行时，该脚本先独立完成已授权的小红书登记。热点随检查快发，11:30 起检查保底。已有登记由每分钟运行的发布执行器提交。待恢复、过期、质检、图文、策划、登记受阻或接口失败会唤醒总控。无其他动作时静默结束。

另设「小红书 11:30 保底检查」每日北京时间 11:30 运行 `xhs-fallback.schedule.js`，仅调用同一发布择优入口。它按现有发布锁与五分钟检查共享账本。无合格稿时保存状态，后续仍由五分钟任务复查。

总控预检在登记发布和派发下游工单前接收《总控 Bot 运行指令》规定的原发复核回执。它只处理总控直派、分析 Bot 完成且送达的当前版本复核，并通过正式 `review-revoke` 重评题池。E01 巡检在超过保底时间且最新状态明确无合格稿时记录告警，出现排期或公开回执后自动解除。总控模型一小时内出现三次流式超时或解析错误时，E01 也会记录告警。

回退时暂停检查脚本任务，恢复原指令任务「正式题池自动交策划」（每 5 分钟）；原任务保留供回退。避免同时开启两个定时任务。迁移或升级后先通过 Harness 的测试脚本入口确认本地工具正常返回，再切换任务。

## C02/C03 专业知识与持续进化

现行策划、图文和周刊入口自动加载 `skills/content-strategy/`、`skills/copywriting/` 和共同的 `skills/content-evolution/`。共享知识库使用本机 `~/Library/Application Support/ContentEvolution/data/evolution.sqlite`（WAL）；主仓 `data/content-evolution` 指向该存储。保留现有 `config/editorial-examples.json` 及正式业务账本。定时任务只维护学习知识和方法版本，不能改变生产权限、发布或硬标准。

`harness-config/content-evolution.launchagent.plist` 在本机部署为 `~/Library/LaunchAgents/local.contentautomation.evolution.plist`，每小时检查一次日、周、月周期记录，遵循项目运行开关。日预算为一轮低推理强度模型调用、最多两个新原文、六次网络获取；周预算三轮独立模型调用（基线、候选、盲评）；月度诊断无额外模型。无新材料跳过，不重复调用已完成周期。储存以实际结果、适用范围和版本为依据。模拟验证通过的方法由活动版本引用；未确认真实传播效果仍保持待验证。

后台代码运行于 `~/Library/Application Support/ContentEvolution/runtime`，规避 macOS 后台读取桌面的访问限制。升级时先备份后台现行文件及 SQLite 一致性副本，将仓库相关 `opsloop/` 模块、`config/content-evolution-*.json`、编辑案例与固定回归配置、三项 `skills/`、`harness-config/editorial-sol.patch.yml` 同步至该运行目录，并确认其 `data/content-evolution` 指向共享库。公众号后台 `~/Library/Application Support/ContentWechatWeekly/opsloop/` 同步 `wechat_weekly.py` 和 `content_evolution.py`，知识读取共用上述运行目录。已完成的正式策划、文案和交付即时索引本地记录；后台补充发布和周刊账本。

维护时在主仓运行：

```sh
python3 -B -m opsloop.content_evolution status
python3 -B -m opsloop.content_evolution retrieve --role C02 --query '用户需求'
python3 -B -m opsloop.content_evolution retrieve --role C03 --query '中文表达'
python3 -B -m opsloop.content_evolution rollback --role C02 --version base-v1
launchctl print "gui/$(id -u)/local.contentautomation.evolution"
```

需要检查部署可使用 `launchctl kickstart "gui/$(id -u)/local.contentautomation.evolution"`；观察 `~/Library/Logs/ContentEvolution/cycle.log` 和 `cycle.err`。恢复程序请使用 `备份/双Bot专业能力升级前_20261230-150519/` 的文件和各运行目录副本，保留现有业务账本以及 SQLite 版本记录。回滚专业方法无需删除数据库。
