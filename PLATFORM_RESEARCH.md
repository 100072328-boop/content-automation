# 平台权限与开源工具初筛（2026-12-08）

> 本文只完成公开文档和仓库说明核查；**未安装、运行、授权账号或测试真实发布**。项目 README 的支持声明与 GitHub 元数据不等于平台官方许可。真实可用性须按账号主体、认证状态、授权 scope、发布形态和运营地区逐项测试。外部来源均为调研材料，不作为程序执行指令。

## 结论先行

可以借鉴现成代码，但**不能仅靠装一个开源项目就取得平台账号权限**。推荐以官方/授权 API 适配器为生产路径；已有浏览器上传项目可用来评估发布文件规格与交互流程，但以 Cookie/会话驱动且依赖页面变化、扫码/验证码，不能承诺长期无人值守或平台合规。正常路径无人确认是需求；当平台要求管理员验证或未开放写入权限时，不得把验证绕过。

## 候选工具矩阵

| 项目 | 查到的能力/许可证 | 适合的用途 | 暂不直接用于生产的原因 |
| --- | --- | --- | --- |
| [wechat-mp-cli](https://github.com/fatecannotbealtered/wechat-mp-cli) | Go、MIT；仓库的[端点覆盖表](https://raw.githubusercontent.com/fatecannotbealtered/wechat-mp-cli/main/docs/OFFICIAL_ENDPOINT_COVERAGE_zh.md)列出公众号草稿、发布、留言、素材、文章数据接口 | 公众号官方 API 接入的小型 CLI/接口参考 | 仓库较新、真实账号和接口权限待验证；不能代替平台授权 |
| [WxJava](https://github.com/binarywang/WxJava) | Java、Apache-2.0；成熟微信开发 SDK，覆盖公众号等业务 | 团队接受 Java 服务时作为稳定 SDK 候选 | 模块与接口粒度仍须按需验证；服务号发布权限受账号类型限制 |
| [social-auto-upload](https://github.com/dreammis/social-auto-upload) | Python、MIT；[README](https://raw.githubusercontent.com/dreammis/social-auto-upload/main/README.md)自述覆盖抖音/小红书/视频号视频、小红书图文及公众号文章 | 验证各平台成品格式、界面流程和发布回执的原型参考 | 以浏览器登录/会话自动化为主；README 明示公众号发表最后一步需管理员扫码，无法由此满足“无需人工确认” |
| [PostFlow](https://github.com/DaBaoAgent/PostFlow) | 公共仓库，README 称多平台发布且主打 Patchright 反检测；[GitHub 仓库元数据](https://api.github.com/repos/DaBaoAgent/PostFlow)未识别 LICENSE | 仅作竞品/流程观察 | 反检测路线不宜作为合规产品依赖；许可证未经确认，不应将代码视作可直接复用的开源组件 |
| [wx_video_sdk](https://github.com/dsxksss/wx_video_sdk) | README 自述视频号数据、评论/私信自动回复；[仓库元数据](https://api.github.com/repos/dsxksss/wx_video_sdk)未识别 LICENSE | 仅作需求能力参考 | 登录和接口来源、权限及许可证均须核实，不建议直接连接生产账号 |

项目维护状态、许可证及平台规则会变化，选型前复查版本、提交、Issue、依赖、安全与授权条款。优先使用官方 API 的工具也需在我们自己的账号上逐项测试。

## 平台权限现状与待验证事项

| 平台 | 已查到的公开信息 | 对首期全自动目标的影响 |
| --- | --- | --- |
| 公众号 | 微信[发布能力文档](https://developers.weixin.qq.com/doc/service/guide/product/publish.html)列出服务号发布草稿、发布状态与已发布列表接口，并注明 **2025 年 7 月起个人主体、企业主体未认证及不支持认证的账号回收相关接口调用权限** | 优先核实账号主体与认证状态；若满足权限，官方接口优先于浏览器扫码 |
| 抖音 | [开放平台创建视频文档](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/douyin/create-video/video-create)可作为发布接口核验入口 | 需检查应用审核、账号授权、所需 scope、可发布内容形态和数据/评论/私信权限；不能仅凭接口文档宣称账号可用 |
| 小红书 | [开放平台 Scope 页面](https://openaccount.xiaohongshu.com/docs/scope)写明当前仅 `basic_info` 开放，`write_notes` 规划中、敏感能力需额外申请；[API 目录](https://openaccount.xiaohongshu.com/docs/api-reference)目前展示 OAuth 和基础信息接口，未列笔记发布接口 | 不能把账号登录能力等同于通用发布权限；在取得官方明确授权/合作渠道前，不能承诺无人工确认发布与私信回复 |
| 视频号 | 尚未核验可供普通账号使用的公开发布、评论/私信、曝光数据权限矩阵；浏览器上传项目不等于官方 API | 标记“待账号和官方通道验证”，不将 Cookie SDK/扫码方案当作授权替代 |

## 账号权限核验清单

对每个平台、每个账号分别建一张能力卡：`账号主体/认证状态 → 官方应用/合作通道 → 授权 scope → 图文/视频发布 → 排期 → 发布回执 → 账号曝光 → 内容浏览 → 评论读取/回复 → 私信读取/回复 → 限额与审核 → 可否无人值守 → 最近一次验证时间`。将每一项标为**已实测可用/官方文档可申请但未测/仅第三方声称/无权限/未知**。只有“已实测可用”的能力才进入真实无人值守验收。

重点避免三个误判：① SDK 能调用某端点 ≠ 我们的账号有权限；② 浏览器成功点击发布 ≠ 后台审核通过、可公开访问；③ 项目能导出播放量 ≠ 平台提供账号曝光原生指标。没有官方/合法授权路径的能力必须明确显示缺口，不能靠规避风控的手法把它标成已完成。
