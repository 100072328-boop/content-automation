---
title: "发布 Bot｜小红书开源工具评估"
created: 2026-12-17
tags:
  - "项目/内容自动化"
  - "平台/小红书"
---

# 发布 Bot｜小红书开源工具评估

**首选复用 xpzouying/xiaohongshu-mcp 的发布流程，使用 Ego Lite 适配本项目。** 开源代码能覆盖创作后台的图文和视频编辑、素材上传和提交。自动归档还需要可靠地把本次提交对应到平台笔记 ID，并独立确认已公开。现有项目的无人值守生产发布仍需验证正式账号授权与发布通道。

| 项目 | 可复用能力 | 对接前须解决的问题 |
| --- | --- | --- |
| [xpzouying/xiaohongshu-mcp](https://github.com/xpzouying/xiaohongshu-mcp)（Apache-2.0） | 图文、视频、定时、可见范围、AI 内容标识、笔记详情。提供 MCP 和 HTTP 接口。 | 其图文和视频发布响应未填平台笔记 ID，无法直接把一次提交与一条公开作品关联。详情查询依赖已知笔记 ID 和相应访问参数。 |
| [dreammis/social-auto-upload](https://github.com/dreammis/social-auto-upload)（MIT） | 小红书图文和视频定时发布，多平台命令行入口。 | 小红书源码以成功页跳转判断发布结束。图文和视频在等待跳转超时后会回到点击发布的循环。应保留原任务查证，避免重复提交。 |
| [ROY3795/XiaohongshuSkills](https://github.com/ROY3795/XiaohongshuSkills)（MIT） | 图文、视频，文档提供只填表预览模式，适合参考人工复核流程。 | 直接运行会依赖其 Chrome 控制方式。未核实有可用于归档的审核及公开回执。 |
| [vmxmy/xiaohongshu-mcp](https://github.com/vmxmy/xiaohongshu-mcp) | 图文、视频以及保存草稿的入口。 | 响应结构有可选 `post_id`，已核对的图文、视频成功路径均未赋值。 |

## 适配本项目

1. 首轮通过 Ego Lite 验证账号、表单和已审核的成品字段。锁定图文顺序、视频、封面、话题、内容声明和可见范围。以创作后台内的真实表单状态核对实际填入字段。
2. 受理、审核和公开分开记录。提交前固定原发布任务，结果不明时，按原任务核对笔记管理记录；同标题或仅自己可见的结果不能确认公开。获取真实笔记 ID 后，从非作者视角核对该账号下的同一篇作品。
3. 公开证据齐全时按原项目回执格式写入 `VERIFIED_PUBLIC`，引用原成品清单及其哈希，调用现有归档入口。仅移出本次发布的精确版本。接线后分别用一篇图文、一条视频检查公开及归档，再验证提交超时不会重发。
4. 上述为源码评估与建议验收范围。未在用户账号上安装或运行第三方发布工具，也未进行发布实测。

## 核查依据

- [xpzouying API 定义及图文、视频响应](https://github.com/xpzouying/xiaohongshu-mcp/blob/main/docs/API.md)
- [xpzouying 发布响应实现](https://github.com/xpzouying/xiaohongshu-mcp/blob/main/service.go)
- [social-auto-upload 小红书提交实现](https://github.com/dreammis/social-auto-upload/blob/main/uploader/xiaohongshu_uploader/main.py)
- [vmxmy 发布响应和草稿实现](https://github.com/vmxmy/xiaohongshu-mcp/blob/main/service.go)
- [小红书开放平台授权范围](https://openaccount.xiaohongshu.com/docs/scope)
