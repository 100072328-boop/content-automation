const prompt = "北京时间 11:30 小红书保底程序检查受阻。请按《发布Bot运行指令.md》在项目目录运行 python3 -B -m opsloop.xhs_publish daily，并按实际回执报告。";
try {
  const result = await tools["mcp__content-control-preflight__check_control_cycle"]({publication_only: true});
  const receipt = JSON.parse(result.content[0].text);
  if (receipt.wake === false) {
    const status = receipt.checks.publication ?? receipt.checks.project;
    const labels = {
      no_qualified_draft: "暂无符合发布要求的稿件，后续每五分钟复查",
      registered: "已登记，发布后台将按排期执行",
      fallback_satisfied: "当日已有笔记公开",
      fallback_pending: "当日稿件已排期或待平台核验",
      day_reserved_or_used: "当日发布额度已占完",
      publication_busy: "发布处理中，后续每五分钟复查",
      paused: "项目已暂停",
    };
    return {wake: false, summary: labels[status] ?? status};
  }
} catch (error) {
  // Let the control Bot reconcile a failed scheduled check.
}
return prompt;
