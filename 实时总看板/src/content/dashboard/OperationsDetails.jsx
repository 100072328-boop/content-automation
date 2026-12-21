import React, { useState } from "react";
import { DataComponent } from "../../data-app-public.jsx";
import { GraphicGallery } from "./GraphicGallery.jsx";
import { Badge } from "./AnalyticsDashboard.jsx";
import "./dashboard.css";

const time = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
});
const shortTime = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", hour12: false,
});
const day = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
});
const count = (value) => value == null ? "—" : value.toLocaleString("zh-CN");
const stamp = (value, formatter = time) => value ? formatter.format(new Date(value)) : "—";
const STATES = {
  ok: "正常", idle: "待命", running: "执行中", waiting: "待处理", offline: "离线",
  missing: "未匹配", unknown: "状态未知", unavailable: "读取中断", attention: "需关注",
};
const FILTERS = [["all","全部"],["registered","已匹配"],["running","执行中"],["waiting","Harness 待处理"],["businessWaiting","业务待处理"],["missing","未匹配"]];

function Pill({ state }) {
  return <span className={`ops-pill ${state}`}><i aria-hidden="true" />{STATES[state]}</span>;
}

export function StageDetails({ row, onOpenTopics, topicCount }) {
  return <>
    <dl>
      <div><dt>最近 Harness 状态</dt><dd>{row.harnessStatus || "暂无可见任务记录"}</dd></div>
      <div><dt>Harness 状态时间</dt><dd>{stamp(row.harnessAt, day)}</dd></div>
      <div><dt>业务服务</dt><dd>{row.serviceState ? STATES[row.serviceState] : "未接入回执"}</dd></div>
      <div><dt>运行 / 等待任务</dt><dd>{count(row.running)} / {count(row.pending)}</dd></div>
      {row.businessAt && <div><dt>业务结果时间</dt><dd>{stamp(row.businessAt, day)}</dd></div>}
      {row.lastRun != null && <div><dt>最近采集运行编号</dt><dd>#{row.lastRun}</dd></div>}
      {row.queue != null && <div><dt>采集等待队列</dt><dd>{row.queue}</dd></div>}
      {row.latestBatch && <div><dt>最近分析批次</dt><dd>{row.latestBatch}</dd></div>}
      {row.quotaResetAt && <div><dt>分析额度更新</dt><dd>{stamp(row.quotaResetAt, day)} 北京时间</dd></div>}
      {row.revision != null && <div><dt>当前题池修订</dt><dd>{row.revision}</dd></div>}
    </dl>
    <div className="stage-detail-result"><span>业务结果</span> {row.business}</div>
    {row.flowSteps?.length > 0 && <section className="stage-receipts">
      <h4>本轮交接记录</h4>
      <ol>{row.flowSteps.map(step => <li key={step.work}>
        <strong>{step.from} → {step.to}</strong>
        <span>{step.work} · {step.status} · {stamp(step.at, day)}</span>
      </li>)}</ol>
    </section>}
    {row.planningReceipt && <PlanningReceipt receipt={row.planningReceipt} />}
    {row.graphicReceipt && <GraphicReceipt receipt={row.graphicReceipt} />}
    {row.qualityReceipts?.length > 0 && <QualityReceipts receipts={row.qualityReceipts} />}
    {row.dailySelection && <DailySelection selection={row.dailySelection} />}
    {row.publicationJobs?.length > 0 && <PublicationJobs jobs={row.publicationJobs} />}
    {row.monitor && <MonitorReceipts monitor={row.monitor} />}
    {row.collectionFlow && <CollectionRuns heading={`本轮采集 · ${row.collectionFlow.id}`} runs={row.collectionFlow.runs} />}
    {row.otherCollectionFlows?.map(flow => <CollectionRuns key={flow.id}
      heading={`其他轮次采集 · ${flow.id}`} runs={flow.runs} />)}
    {row.collectionRuns?.length > 0 && <CollectionRuns heading="最近采集结果" runs={row.collectionRuns} />}
    {row.notice && row.notice !== row.business && <p>{row.notice}</p>}
    {row.id === "topics" && <button type="button" className="ops-text-button ops-topic-link" onClick={onOpenTopics}>
      {topicCount == null ? "查看题池明细" : `查看全部 ${topicCount} 题`} <span aria-hidden="true">↑</span>
    </button>}
  </>;
}

export function MonitorReceipts({ monitor }) {
  return <section className="stage-receipts">
    <h4>E01 告警与处置</h4>
    <dl>
      <div><dt>最近成功巡检</dt><dd>{stamp(monitor.scanAt, day)}</dd></div>
      <div><dt>最近处置周期</dt><dd>{stamp(monitor.cycleAt, day)}</dd></div>
      {monitor.lastDispatch && <div><dt>最近一轮通知结果</dt><dd>{monitor.lastDispatch}</dd></div>}
      <div><dt>当前未关闭告警</dt><dd>{count(monitor.activeAlerts)}</dd></div>
      <div><dt>历史已关闭告警</dt><dd>{count(monitor.closedAlerts)}</dd></div>
      <div><dt>待确认处置</dt><dd>{count(monitor.pendingReceipts)}</dd></div>
      <div><dt>处置回执总数</dt><dd>{count(monitor.totalReceipts)}</dd></div>
    </dl>
    {monitor.receiptCounts.length > 0 && <p>{monitor.receiptCounts.map(item => `${item.label} ${count(item.count)} 条`).join(" · ")}</p>}
    <details>
      <summary>近期处置回执（含历史）</summary>
      {monitor.receipts.length > 0 ? <ol>{monitor.receipts.map(receipt => <li key={receipt.id}>
        <strong>{receipt.subject} · {receipt.role} · {receipt.kind}</strong>
        <span>{receipt.status} · {stamp(receipt.at, day)} · 通知尝试 {count(receipt.attempts)} 次</span>
        {receipt.reason && <span>{receipt.reason}</span>}
        {receipt.nextAt && <span>下一检查或尝试 {stamp(receipt.nextAt, day)}</span>}
      </li>)}</ol> : <p>暂无处置回执</p>}
    </details>
  </section>;
}

const PUBLICATION_STATES = {
  SCHEDULED: "已排期", BLOCKED: "待放行", BLOCKED_BEFORE_SUBMIT: "提交前中止",
  SUBMITTING: "发布处理中", ACCEPTED: "平台已受理", IN_REVIEW: "平台审核中",
  UNKNOWN: "等待对账", FAILED: "平台未通过", VERIFIED_PUBLIC: "已验证公开", PRE_RESET_TASK: "重置前工单",
};

const PUBLICATION_PHASES = {
  CHECK_ACCOUNT: "核对账号和已有笔记", CHECK_MEDIA: "核对待上传图卡", OPEN_EDITOR: "打开图文编辑器",
  UPLOAD_MEDIA: "上传图卡", MEDIA_READY: "图卡已就绪", VERIFY_DRAFT: "核对草稿图卡",
  FILL_TITLE: "填写标题", FILL_BODY: "填写正文", SET_DECLARATION: "检查内容声明",
  REVIEW_FORM: "复核成品和可见范围", FORM_READY: "待提交", SUBMIT_ONCE: "点击发布",
  WAIT_RESULT: "等待平台反馈", USER_ACTION: "等候人工验证或登录",
};

const PUBLICATION_REASONS = {
  PLATFORM_AUTHORIZATION_MISSING: "缺少小红书对该自动发布通道的授权",
  PLATFORM_AUTHORIZATION_REVOKED: "平台授权已撤销",
  PLATFORM_AUTHORIZATION_EXPIRED: "平台授权已到期",
  PLATFORM_ACTION_NOT_AUTHORIZED: "平台授权未涵盖上传和提交",
  ACCOUNT_SELECTION_REQUIRED: "请指定发布账号",
  ACCOUNT_UNAVAILABLE: "指定账号未启用",
  ACCOUNT_NOT_CONFIGURED: "尚未配置发布账号",
  ACCOUNT_QUOTA_OR_INTERVAL: "账号配额已满或间隔不足",
  REQUESTED_SLOT_UNAVAILABLE: "指定时间不可用",
  REQUESTED_TIME_PASSED: "指定时间已过",
  NO_SLOT_BEFORE_EXPIRY: "证据有效期内无可用时段",
  QUALITY_REVIEW_PENDING: "等待最新质检回执",
  QUALITY_RECEIPT_MISSING: "缺少正式质检回执",
  QUALITY_RULE_MISMATCH: "质检回执与当前规则版本不匹配",
  QUALITY_REWORK: "质检要求返工",
  QUALITY_BLOCKED: "质检阻断",
  CONTENT_RETIRED: "成品已撤回",
  SOURCE_RIGHTS_EXPIRED: "来源权利证据已到期",
  RULESET_EXPIRED: "发布规则快照已到期",
  PACKAGE_CHANGED: "冻结成品已变更",
  FORMAT_UNSUPPORTED: "当前入口仅支持普通科技图文",
  PRE_RESET_TASK: "工单早于最近一次项目重置",
  BROWSER_RESULT_MISSING: "未收到浏览器回执，等待对账",
  ACCOUNT_LOGIN_REQUIRED: "请在 Ego Lite 登录发布账号",
  BROWSER_CONTROL_REQUIRED: "请把 Ego Lite 的控制权交回给发布 Bot",
  PLATFORM_VERIFICATION_REQUIRED: "请在 Ego Lite 完成小红书验证",
  PLATFORM_PUBLISH_FAILED: "小红书提示发布失败，草稿可检查",
  MEDIA_UPLOAD_FAILED: "小红书提示图片上传失败",
  UPLOAD_MEDIA_UNCONFIRMED: "等待图片上传完成超时",
  FORM_CHANGED_BEFORE_SUBMIT: "编辑器内容发生变化，已停止提交",
  REVIEW_FORM_UNCONFIRMED: "编辑页信息未能全部核对",
  SET_DECLARATION_UNCONFIRMED: "内容声明尚未确认",
  RESUME_DRAFT_NOT_OPEN: "需要在 Ego Lite 打开对应草稿",
  EXISTING_SAME_TITLE: "创作后台已有同标题笔记，已停止提交",
  CREATOR_REVIEW_PENDING: "创作后台显示待审核",
  CREATOR_REJECTED_NOTE: "创作后台显示笔记未通过",
  MATCHING_MANAGER_RECORD_NOT_FOUND: "创作后台尚无匹配的笔记",
  PUBLIC_READER_COULD_NOT_VERIFY: "创作后台已有记录，等待公开页核验",
};

const DAILY_SELECTION_STATES = {
  collecting_until_11: "正在收集候选 · 11:00 后择优",
  waiting_for_window: "等待可用发布窗口",
  registered: "已登记今日排期",
  registration_blocked: "排期登记受阻",
  day_reserved_or_used: "当天发布额度已占用",
  no_qualified_draft: "暂无符合要求的成品",
  ready: "已评估候选",
};

export function DailySelection({ selection, compact = false }) {
  const status = DAILY_SELECTION_STATES[selection.status] || selection.status;
  return <section className="stage-receipts">
    <h4>今日自动精选</h4>
    {compact ? <div className="ws-selection-summary">
      <div className="ws-selection-status"><Badge tone={selection.status === "registration_blocked" ? "warn" : "blue"}>{status}</Badge><span><strong>{count(selection.candidates.length)}</strong> 篇候选</span></div>
      <div className="ws-release-facts">
        <div><span>发布账号</span><strong>{selection.account || "—"}</strong></div>
        <div><span>每日上限</span><strong>{count(selection.daily_limit)} 篇</strong></div>
        <div><span>普通稿最低评分</span><strong>{count(selection.minimum_score)} 分</strong></div>
      </div>
      {selection.checked_at && <small>最近检查 {stamp(selection.checked_at, day)}（北京时间）</small>}
    </div> : <>
      <p>{selection.account} · 每日最多 {selection.daily_limit} 篇 · 普通稿至少 {selection.minimum_score} 分</p>
      <p>{status} · {selection.candidates.length} 篇候选</p>
      {selection.checked_at && <p>最近检查 {stamp(selection.checked_at, day)} 北京时间</p>}
    </>}
    {selection.candidates.length > 0 && <ol>{selection.candidates.map((item, index) => <li key={item.work}>
      <strong>{index === 0 ? "当前首选" : "备选"} · #{item.work} · {item.title}</strong>
      <span>{item.score} 分 · 质检 #{item.quality_ref}{item.editorial_priority === "major_launch" && " · 重要新品"}</span>
      <span>可用窗口 {stamp(item.starts_at, day)} 至 {stamp(item.expires_at, shortTime)} 北京时间</span>
    </li>)}</ol>}
    {selection.registration?.reason && <p>{PUBLICATION_REASONS[selection.registration.reason] || selection.registration.reason}</p>}
  </section>;
}

function publicationReason(job) {
  return job.reason && job.reason !== "CREATOR_CONFIRMED_RECORD" &&
    job.reason !== "PLATFORM_CONFIRMED_SUBMIT" && job.status !== "VERIFIED_PUBLIC"
    ? PUBLICATION_REASONS[job.reason] || job.reason : null;
}

function publicationPhase(job) {
  return PUBLICATION_PHASES[job.phase] && job.status !== "VERIFIED_PUBLIC"
    ? PUBLICATION_PHASES[job.phase] + (job.phase_at ? " · " + stamp(job.phase_at, shortTime) : "") : null;
}

function publicationTone(status) {
  if (status === "VERIFIED_PUBLIC") return "good";
  if (status === "FAILED") return "bad";
  if (["BLOCKED", "BLOCKED_BEFORE_SUBMIT", "UNKNOWN"].includes(status)) return "warn";
  if (["SCHEDULED", "SUBMITTING", "ACCEPTED", "IN_REVIEW"].includes(status)) return "blue";
  return "neutral";
}

export function PublicationJobsTable({ jobs }) {
  return <div className="ws-publication-table">
    <table role="table" aria-label="小红书发布工单">
      <thead role="rowgroup"><tr role="row">
        {["发布工单", "状态", "排期窗口", "质检", "最近尝试", "进度与原因"].map(label =>
          <th role="columnheader" scope="col" key={label}>{label}</th>
        )}
      </tr></thead>
      <tbody role="rowgroup">{jobs.map(job => {
        const phase = publicationPhase(job), reason = publicationReason(job);
        return <tr role="row" key={job.job_id}>
          <td role="cell" data-label="发布工单"><strong>{job.title || "#" + job.work}</strong>{job.title && <small>#{job.work}</small>}</td>
          <td role="cell" data-label="状态"><Badge tone={publicationTone(job.status)}>{PUBLICATION_STATES[job.status] || job.status}</Badge>{(job.account || job.historical) && <small>{[job.account, job.historical && "历史工单"].filter(Boolean).join(" · ")}</small>}</td>
          <td role="cell" data-label="排期窗口">{job.starts_at ? <><time dateTime={job.starts_at}>{stamp(job.starts_at, day)}</time><small>至 {stamp(job.expires_at, shortTime)}</small></> : "—"}</td>
          <td role="cell" data-label="质检">{job.quality_ref ? <>#{job.quality_ref}{job.archived && <small>已归档</small>}</> : "—"}</td>
          <td role="cell" data-label="最近尝试"><time dateTime={job.attempted_at}>{stamp(job.attempted_at, day)}</time></td>
          <td role="cell" data-label="进度与原因" className={phase || reason ? undefined : "ws-empty-publication-detail"}>{phase || reason ? <>{phase && <span>{phase}</span>}{reason && <small className="ws-publication-reason" title={job.reason}>{reason}</small>}</> : "—"}</td>
        </tr>;
      })}</tbody>
    </table>
  </div>;
}

export function PublicationJobs({ jobs }) {
  return <section className="stage-receipts">
    <h4>小红书发布工单</h4>
    <ol>{jobs.map(job => <li key={job.job_id}>
      <strong>#{job.work}{job.title ? ` · ${job.title}` : ""}</strong>
      <span>{PUBLICATION_STATES[job.status] || job.status}
        {job.account && ` · ${job.account}`}{job.historical && " · 历史工单"}</span>
      {job.starts_at && <span>排期 {stamp(job.starts_at, day)} 至 {stamp(job.expires_at, shortTime)} 北京时间</span>}
      {job.quality_ref && <span>质检 #{job.quality_ref}{job.archived && " · 已归档"}</span>}
      {job.attempted_at && <span>尝试 {stamp(job.attempted_at, day)} 北京时间</span>}
      {publicationPhase(job) && <span>{publicationPhase(job)}</span>}
      {publicationReason(job) && <p>{publicationReason(job)}</p>}
    </li>)}</ol>
  </section>;
}

export function QualityReceipts({ receipts }) {
  return <section className="stage-receipts">
    <h4>质检回执</h4>
    <ol>{receipts.map(item => <li key={item.work}>
      <strong>{item.label} · {item.title}</strong>
      <span>成品 #{item.sourceWork} → 质检 #{item.work} · {stamp(item.at, day)} · {item.mode}</span>
      {item.summary && <p>{item.summary}</p>}
      {item.issues?.length > 0 && <ul>{item.issues.map((issue, index) => <li key={index}>
        {issue.location} · {issue.problem}<span>处理方 {issue.owner}</span>
      </li>)}</ul>}
    </li>)}</ol>
  </section>;
}

function CollectionRuns({ heading, runs }) {
  return <section className="stage-receipts">
    <h4>{heading}</h4>
    <ol>{runs.map(run => <li key={run.key || run.id}>
      <strong>{run.label} · {run.summary}</strong>
      <span>{run.id != null ? `#${run.id} · ` : ""}{stamp(run.at, day)}
        {run.nextAt && ` · 最早可尝试 ${stamp(run.nextAt, day)}`}
        {run.status === "success" &&
          ` · 新增 ${run.inserted} · 更新 ${run.updated} · 重复 ${run.duplicates} · 筛掉 ${run.filtered}`}</span>
    </li>)}</ol>
  </section>;
}

function PlanningReceipt({ receipt }) {
  return <section className="stage-receipts">
    <h4>{receipt.prior && "上次"}{receipt.decision === "接单" ? "接单与策划简报" : "策划交接记录"}</h4>
    <div>选题 Bot → 策划 Bot · {receipt.flow} · {receipt.work}
      {receipt.mode && ` · ${receipt.mode}`}
      {receipt.receivedAt && ` · 收到于 ${stamp(receipt.receivedAt, day)}`}
    </div>
    {receipt.title && <strong>{receipt.title}</strong>}
    {receipt.lines && <ul>{receipt.lines.map((line, index) => <li key={index}>{line}</li>)}</ul>}
  </section>;
}

function GraphicReceipt({ receipt }) {
  return <section className="stage-receipts">
    <h4>图文交付记录</h4>
    <div>{receipt.work} · {receipt.flow}{receipt.delivery && ` · ${receipt.delivery}`}</div>
    {receipt.title && <strong>{receipt.title}</strong>}
    {receipt.textHref && <a className="ops-graphic-link" href={receipt.textHref}
      target="_blank" rel="noopener noreferrer">查看正文</a>}
    {receipt.cards?.length > 0 && <details className="ops-graphic-cards">
      <summary>预览 {receipt.cards.length} 张图卡</summary>
      <GraphicGallery cards={receipt.cards} compact />
    </details>}
  </section>;
}

export function StageTable({ rows, hasData, filter, onFilter, selected, onSelect, onOpenTopics, topicCount }) {
  const shown = rows.filter((row) => filter === "all" || (filter === "registered" ? Boolean(row.bot) : filter === "businessWaiting" ? row.serviceState === "waiting" : row.state === filter));
  const controls = <div className="ops-segments" aria-label="工作链路状态筛选">
    {FILTERS.map(([id, label]) => <button key={id} type="button" aria-pressed={filter === id}
      onClick={() => onFilter(id)}>{label}</button>)}
  </div>;
  return <DataComponent id="operations-stage-list" queryId="harness-stages" title="工作链路"
    kind="table" variant="plain" className="ops-panel ops-stages" headerControls={controls}
    sourceRows={shown}>
    <div className="ops-stage-header" aria-hidden="true"><span /><span>环节 / Bot</span><span>Harness 状态</span><span>业务结果</span><span className="stage-time">结果时间</span><span /></div>
    <div className="ops-stage-list" data-filter={filter} data-reviewed-rows>
      {shown.map((row) => {
        const expanded = selected === row.id;
        const childrenId = `ops-stage-${row.id}`;
        const botLabel = row.bot || (row.state === "missing" ? "Harness 名单未匹配" : "等待状态读取");
        return <div key={row.id} className={`ops-stage ${expanded ? "is-expanded" : ""}`} data-state={row.state}>
          <button type="button" className="ops-stage-row" aria-expanded={expanded}
            aria-controls={childrenId} onClick={() => onSelect(expanded ? null : row.id)}>
            <span className="stage-node" aria-hidden="true" />
            <span className="stage-name"><strong>{row.title}</strong><small>{botLabel}</small></span>
            <span className="stage-status"><Pill state={row.state} /></span>
            <span className="stage-business" title={row.business}>
              {row.serviceState && <i className={`business-dot ${row.resultTone || row.serviceState}`} aria-hidden="true" />}
              <span>{row.business}</span>
            </span>
            <span className="stage-time">{stamp(row.businessAt, day)}</span>
            <span className="ops-chevron" aria-hidden="true" />
          </button>
          <div id={childrenId} hidden={!expanded} className="ops-stage-detail">
            {expanded && <StageDetails row={row} onOpenTopics={onOpenTopics} topicCount={topicCount} />}
          </div>
        </div>;
      })}
      {shown.length === 0 && <div className="ops-empty">{hasData ? "当前筛选下没有环节" : "正在读取项目运行状态"}</div>}
    </div>
  </DataComponent>;
}

export function CollectorTrend({ data, total }) {
  const [selectedBucket, setSelectedBucket] = useState(null);
  const selected = data.find((point) => point.at === selectedBucket);
  const largest = Math.max(1, ...data.map((point) => point.success + point.failed + point.other));
  const scale = Math.max(4, Math.ceil(largest / 4) * 4);

  function bucketLabel(point) {
    return `${stamp(point.at, day)}起，成功 ${point.success}，失败 ${point.failed}${point.other ? `，其他 ${point.other}` : ""}`;
  }

  return <DataComponent id="operations-collector-trend" queryId="collection-trend" title="采集运行 · 近 24 小时"
    kind="custom" variant="plain" className="ops-panel ops-chart" sourceRows={data}>
    {data.length ? <div className="ops-chart-body" data-reviewed-rows>
      <div className="ops-chart-summary">
        <span><i className="series-key" />成功 <b>{count(total?.success ?? 0)}</b></span>
        <span><i className="series-key failed" />失败 <b>{count(total?.failed ?? 0)}</b></span>
        {(total?.other ?? 0) > 0 && <span><i className="series-key other" />其他 <b>{count(total.other)}</b></span>}
      </div>
      <div className="ops-plot">
        <div className="ops-axis" aria-hidden="true">{[scale, scale * .75, scale * .5, scale * .25, 0].map(value => <span key={value}>{value}</span>)}</div>
        <div className="ops-chart-columns">
          {data.map((point) => <button className="ops-chart-column" key={point.at} type="button"
            aria-label={bucketLabel(point)} title={bucketLabel(point)} aria-pressed={selectedBucket === point.at}
            onClick={() => setSelectedBucket(selectedBucket === point.at ? null : point.at)}>
            <span className="ops-chart-stack" aria-hidden="true">
              {["success", "failed", "other"].map((state) => <i key={state} className={state}
                style={{ height: `${point[state] * 100 / scale}%` }} />)}
            </span>
          </button>)}
        </div>
      </div>
      <div className="ops-chart-times">{data.filter((_, index) => index % 3 === 0).map(point => <time dateTime={point.at} key={point.at}>{stamp(point.at, shortTime)}</time>)}</div>
      <div className="ops-chart-caption" aria-live="polite">{selected ? bucketLabel(selected) : "每柱 2 小时，按北京时间显示"}</div>
    </div> : <div className="ops-empty">采集运行数据暂不可用</div>}
  </DataComponent>;
}
