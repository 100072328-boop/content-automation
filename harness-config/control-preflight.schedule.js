const prompt = "项目 ai-b2b-pilot，总控每 5 分钟自动交接。每轮先执行项目状态检查，running 才继续。先在项目目录 /Users/luoxiaorong/Desktop/内容自动化 读取《总控Bot运行指令.md》第八节、《策划简报自动交图文.md》和《正式题池自动交策划.md》。\n按总控运行指令先执行 resilience claim、签收、恢复和时效终止检查，随后依序执行本轮交接。\n1. 自动内部质检：每轮先运行一次 python3 -B -m opsloop.quality_handoff batch。只有返回 ready 才按 items 顺序逐项用 delegate_work 直接派给「跨行业内容质检 Bot」，原样使用该项 request_id 和 goal_title（首行严格用 goal_title），正文附 manifest 和完整 package_sha256，要求质检 Bot 用自己的 #W 编号运行 python3 -B -m opsloop.quality_receipt --work W编号 --expected-sha256 <完整 package_sha256>，ready 后按《质检Bot运行指令.md》执行只读检查，并把结构化「质检回执」单行 JSON 放在完成回执首行。每次派工前核对项目仍为 running；已在办、退回、待核实、失败、回执异常或已通过的同一成品不重复派。派完记下新工单号，继续本轮后续交接，不等回执。\n2. 运行一次 python3 -B -m opsloop.graphic_handoff batch。按返回 items 逐题直接用 delegate_work 派给「跨行业内容图文 Bot」，不合成一张工单。逐项原样使用 request_id，goal 首行严格是 [<flow> 自动图文制作] <title>，正文附原策划工单、选题版本、格式和期限。明确要求图文 Bot 读《策划简报自动交图文.md》的「图文 Bot 执行」，用自己的 #W 号执行 graphic_handoff verify，拿实际简报与证据，并实际用 graphic_delivery 交本地审阅稿。派完再汇总，后台制作期间继续本轮下一步。旧题已退池、暂停、重置、证据失效则跳过，不派旧题。\n3. 继续按《正式题池自动交策划.md》运行一次 python3 -B -m opsloop.planning_handoff batch。只有 ready 才把 items 逐题用原 request_id 发给选题 Bot，再由选题直交策划。保持原来的首行策划回执格式。图文等待或没有简报时也运行本步骤；有新策划简报将于下轮自动进入图文。\n4. 小红书每日择优发布：每轮无论前三步是否有派工，都执行一次 python3 -B -m opsloop.xhs_publish daily（不加 --preview）。账号远朔，合格热点优先，11:30 起检查保底，每日最多 3 篇；由后台按实际登记窗口提交、核实、归档。总控只读取并回报候选数、推荐工单与当前状态，不为每条候选单独登记，也不自行上传或声称已公开。\n三步均只取一次各自的列表，各自独立运行，一方等待不阻塞另外两步。收到回执只核对和汇总。质检、图文只做内部审阅，不上传或发布。";
try {
  const result = await tools["mcp__content-control-preflight__check_control_cycle"]({});
  const receipt = JSON.parse(result.content[0].text);
  if (receipt.wake === false && ["no_action", "project_paused"].includes(receipt.reason)) return null;
} catch (error) {
  // Preflight failure: use the original control cycle.
}
return prompt;
