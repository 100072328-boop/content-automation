export const ZERO_LABEL = "—";
const timezone = "Asia/Shanghai";
const dayFormat = new Intl.DateTimeFormat("en-CA", { timeZone: timezone, year: "numeric", month: "2-digit", day: "2-digit" });
const moment = new Intl.DateTimeFormat("zh-CN", { timeZone: timezone, month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const clock = new Intl.DateTimeFormat("zh-CN", { timeZone: timezone, hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });

export function dateKey(value) {
  const date = new Date(value || NaN);
  return Number.isNaN(+date) ? "" : dayFormat.format(date);
}

export function stamp(value, full = true) {
  const date = new Date(value || NaN);
  return Number.isNaN(+date) ? ZERO_LABEL : (full ? moment : clock).format(date);
}

export const number = value => value == null ? ZERO_LABEL : value.toLocaleString("zh-CN");
export const workRef = value => /^#?W\d+$/.test(value || "") ? value.replace(/^#/, "") : null;
export const platformName = value => ({ xiaohongshu: "小红书", wechat: "微信公众号", douyin: "抖音", bilibili: "哔哩哔哩" })[value] || value || "平台待核实";
export const publicationState = {
  SCHEDULED: ["已排期", "warn"], BLOCKED: ["待放行", "warn"],
  BLOCKED_BEFORE_SUBMIT: ["提交前中止", "bad"], SUBMITTING: ["正在提交", "accent"],
  ACCEPTED: ["已提交待核验", "warn"], IN_REVIEW: ["平台审核中", "warn"],
  UNKNOWN: ["待对账", "warn"], FAILED: ["发布失败", "bad"],
  VERIFIED_PUBLIC: ["确认公开", "good"], PRE_RESET_TASK: ["重置前工单", "muted"],
};
export const needsVerification = job => ["ACCEPTED", "IN_REVIEW", "UNKNOWN"].includes(job.status);
export const releaseIssue = job => ["BLOCKED", "BLOCKED_BEFORE_SUBMIT", "FAILED"].includes(job.status);

export function runtimeState(row) {
  if (row.state === "idle" && row.workHistory?.[0]?.code === "failed") return "failed";
  return row.state;
}

export function businessState(row) {
  if (row.serviceState === "waiting") return "waiting";
  if (row.serviceState) return row.serviceState;
  return ["video", "metrics", "optimize", "engage"].includes(row.id) ? "unconnected" : "noReceipt";
}

export const runtimeLabels = {
  idle: "正常待命", running: "执行中", waiting: "Harness 待处理", offline: "离线",
  missing: "未匹配", failed: "最近执行失败", unknown: "待核实", unavailable: "读取中断",
};
export const businessLabels = {
  ok: "已回传结果", idle: "暂无当前任务", running: "处理中", waiting: "业务待处理",
  offline: "离线", unavailable: "读取中断", attention: "需关注", unconnected: "未接入",
  noReceipt: "暂无回执",
};
export const tones = { ok: "good", idle: "good", running: "accent", waiting: "warn", offline: "bad", unavailable: "bad", attention: "bad", failed: "bad" };

export const botGroups = [
  ["总控调度", ["control"]],
  ["信息处理", ["collector", "analysis", "topics"]],
  ["内容生产", ["planning", "article", "video", "quality"]],
  ["平台运营", ["publish", "metrics", "optimize", "engage"]],
  ["系统保障", ["monitor"]],
];

const newest = (...values) => values.filter(Boolean).sort((left, right) => Date.parse(left) - Date.parse(right)).at(-1);

export function contentIndex(snapshot, metrics = []) {
  const stage = Object.fromEntries((snapshot?.stages || []).map(row => [row.id, row]));
  const records = new Map();
  const workKeys = new Map();
  const identities = new Map();
  const jobKeys = new Map();
  const metricKeys = new Map();
  const flows = new Map();

  function add(key, field, value) {
    if (!records.has(key)) records.set(key, { id: key, topics: [], plans: [], articles: [], videos: [],
      quality: [], jobs: [], archives: [], metrics: [], handoffs: [], works: [], flows: [] });
    const row = records.get(key);
    if (!row[field].some(item => item === value)) row[field].push(value);
    return row;
  }

  function withFlow(flow, fallback) {
    if (!flow) return fallback;
    if (!flows.has(flow)) flows.set(flow, flow);
    return flows.get(flow);
  }

  function bindWork(key, work) {
    const ref = workRef(work);
    if (!ref) return;
    if (!workKeys.has(ref)) workKeys.set(ref, new Set());
    workKeys.get(ref).add(key);
    add(key, "works", ref);
  }

  function bindFlow(key, flow) {
    if (flow) add(key, "flows", flow);
  }

  function bound(work) {
    const keys = workKeys.get(workRef(work));
    return keys?.size === 1 ? [...keys][0] : null;
  }

  for (const slot of snapshot?.topics?.items || []) {
    for (const [position, angle] of (slot.angles || []).entries()) {
      const key = withFlow(angle.flow, `topic:${angle.id}`);
      add(key, "topics", { ...angle, slotId: slot.id, enteredAt: slot.enteredAt, primary: position === 0 });
      bindFlow(key, angle.flow);
    }
  }

  for (const [field, items] of [
    ["plans", stage.planning?.planningPreviews || []],
    ["articles", stage.article?.graphicPreviews || []],
    ["videos", stage.video?.videoPreviews || []],
    ["quality", stage.quality?.qualityReceipts || []],
  ]) {
    for (const item of items) {
      const key = withFlow(item.flow, `${field}:${item.work}`);
      add(key, field, item);
      bindFlow(key, item.flow);
      bindWork(key, item.work);
      if (field === "quality") bindWork(key, item.sourceWork);
      if (item.identity) identities.set(item.identity, key);
      if (item.structured && item.packageIdentity) identities.set(item.packageIdentity, key);
    }
  }

  for (const archive of snapshot?.publishedArchive || []) {
    if (!archive.flow || (identities.has(archive.id) && identities.get(archive.id) !== archive.flow)) continue;
    const key = withFlow(archive.flow);
    identities.set(archive.id, key);
    add(key, "archives", archive);
    bindFlow(key, archive.flow);
    bindWork(key, archive.sourceWork);
    bindWork(key, archive.planningWork);
  }

  for (const job of stage.publish?.publicationHistory || stage.publish?.publicationJobs || []) {
    const production = bound(job.work);
    const review = bound(job.quality_ref);
    const key = (production && review && production !== review ? null : production || review) || `publish:${job.job_id}`;
    add(key, "jobs", job);
    bindWork(key, job.work);
    bindWork(key, job.quality_ref);
    jobKeys.set(job.job_id, key);
  }
  for (const archive of snapshot?.publishedArchive || []) {
    const byJob = jobKeys.get(archive.work);
    const byIdentity = identities.get(archive.id);
    const key = byIdentity || byJob || `archive:${archive.id}`;
    add(key, "archives", archive);
    if (!byJob || byJob === key) jobKeys.set(archive.work, key);
  }
  for (const step of stage.control?.flowSteps || []) {
    const key = bound(step.work) || flows.get(stage.control.flow);
    if (!key) continue;
    add(key, "handoffs", step);
    bindWork(key, step.work);
  }
  for (const metric of metrics) {
    const key = jobKeys.get(metric.publish_job_id);
    const object = metric.platform_content_id || metric.object_id;
    if (metric.object_type !== "CONTENT" || !key || !object || !metric.receipt_ref) continue;
    const archive = records.get(key)?.archives.find(row => row.work === metric.publish_job_id
      && row.platform === metric.platform && row.account === metric.account_id
      && row.platformObjectId === object && row.receiptRef === metric.receipt_ref);
    if (archive) {
      add(key, "metrics", metric);
      metricKeys.set(metric.snapshot_ref, key);
    }
  }

  const rows = [...records.values()].map(row => {
    const active = [...row.articles, ...row.videos];
    row.qualityCurrent = row.quality.filter(item => {
      const material = active.find(version => workRef(version.work) === workRef(item.sourceWork));
      return !material || (item.structured && item.packageIdentity === material.identity);
    });
    row.passed = active.some(item => item.qualityPassed) || row.qualityCurrent.some(item => item.code === "QUALITY_CLEAR");
    row.rework = row.qualityCurrent.some(item => ["QUALITY_REWORK", "QUALITY_BLOCKED"].includes(item.code) || item.label === "退回返工");
    row.title = row.archives[0]?.title || active[0]?.title || row.plans[0]?.title || row.topics[0]?.title
      || row.quality[0]?.title || row.jobs[0]?.title || "待核实题名";
    row.at = newest(...row.archives.map(x => x.publishedAt || x.verifiedAt),
      ...active.map(x => x.deliveredAt), ...row.plans.map(x => x.receivedAt), ...row.topics.map(x => x.enteredAt),
      ...row.quality.map(x => x.at), ...row.jobs.map(x => x.attempted_at || x.starts_at));
    row.score = row.topics[0]?.score;
    row.stage = row.archives.length ? "确认公开" : row.jobs.length ? publicationState[row.jobs[0].status]?.[0] || "发布待核实"
      : row.rework ? "质检返工" : row.passed ? "质检通过" : active.length ? "成品已回传"
      : row.plans.length ? "策划已回传" : row.topics.length ? "在正式题池" : "阶段待核实";
    return row;
  }).sort((a, b) => (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0));
  return { rows, records, bound, jobKeys, metricKeys,
    archiveKeys: new Map(rows.flatMap(row => row.archives.map(archive => [archive.id, row.id]))) };
}

export function dailyPublished(archive, weekly, today) {
  const records = (archive || []).filter(item => dateKey(item.publishedAt) === today);
  const unknown = (archive || []).filter(item => !item.publishedAt && dateKey(item.verifiedAt) === today);
  const issues = weekly?.issues?.filter(issue => !issue.preview && dateKey(issue.published_at) === today &&
    issue.record_status === "MANUALLY_PUBLISHED") || [];
  return { records, unknown, issues };
}
