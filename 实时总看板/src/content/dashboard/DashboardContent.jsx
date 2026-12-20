import React, { useCallback, useEffect, useRef, useState } from "react";
import { DataComponent } from "../../data-app-public.jsx";
import { Heartbeat, HEARTBEAT_LIMIT, POLL_SECONDS, RuntimeOrb } from "./RuntimeSignals.jsx";
import { ProjectControls } from "./ProjectControls.jsx";
import { TopicPool } from "./TopicPool.jsx";
import { ContentPreviews } from "./ContentPreviews.jsx";
import { GraphicGallery } from "./GraphicGallery.jsx";
import { DataDashboardPage, DATA_ROUTE } from "./DataDashboardPage.jsx";
import yosoaiMark from "./yosoai-approved-mark-reverse.png";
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
const stampPreview = value => stamp(value, day);
const STATES = {
  ok: "正常", idle: "待命", running: "执行中", waiting: "待处理", offline: "离线",
  missing: "未匹配", unknown: "状态未知", unavailable: "读取中断", attention: "需关注",
};
const FILTERS = [
  ["all", "全部"], ["running", "执行中"], ["waiting", "待处理"], ["missing", "未匹配"],
];
const SEVERITY = { critical: "异常", warning: "关注", info: "提示" };
const TOPIC_PANEL = "ops-topic-pool";
const HERO_PARTICLES = Array.from({ length: 112 }, (_, index) => {
  const lane = index % 4;
  const position = (Math.floor(index / 4) + lane * .22) / 27.75;
  const height = 49 + Math.sin(position * Math.PI * 4.2 + lane * .35) * 19 + (lane - 1.5) * 12;
  return {
    "--particle-x": `${(position * 100).toFixed(2)}%`,
    "--particle-y": `${height.toFixed(2)}%`,
    "--particle-size": `${[1.5, 2.5, 2, 1.5][lane]}px`,
    "--particle-delay": `${(-position * 5.2 - lane * .13).toFixed(2)}s`,
  };
});

function useOverview() {
  const [value, setValue] = useState(null);
  const [error, setError] = useState(false);
  const [working, setWorking] = useState(false);
  const [checks, setChecks] = useState([]);
  const ongoing = useRef(null);

  const refresh = useCallback(async () => {
    if (ongoing.current) return;
    const request = new AbortController();
    const started = performance.now();
    ongoing.current = request;
    setWorking(true);
    const timeout = setTimeout(() => request.abort("timeout"), 6500);
    let ok = false;
    try {
      const response = await fetch("/api/dashboard/overview", { cache: "no-store", signal: request.signal });
      if (!response.ok) throw new Error("Overview unavailable");
      const payload = await response.json();
      if (!Array.isArray(payload.stages) || !payload.generatedAt) throw new Error("Invalid overview");
      ok = true;
      if (ongoing.current === request) {
        setValue(payload);
        setError(false);
      }
    } catch {
      if (ongoing.current === request) setError(true);
    } finally {
      clearTimeout(timeout);
      if (ongoing.current === request) {
        const check = { id: started, at: Date.now(), ok, duration: Math.round(performance.now() - started) };
        setChecks(previous => [...previous.slice(-(HEARTBEAT_LIMIT - 1)), check]);
        ongoing.current = null;
        setWorking(false);
      }
    }
  }, []);

  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, POLL_SECONDS * 1000);
    return () => {
      clearInterval(timer);
      const request = ongoing.current;
      ongoing.current = null;
      request?.abort();
    };
  }, [refresh]);

  function applyControl(control) {
    const request = ongoing.current;
    ongoing.current = null;
    request?.abort();
    setValue(previous => previous ? { ...previous, control } : previous);
    refresh();
  }
  return { value, error, working, refresh, checks, applyControl };
}

function readRoute() {
  return typeof window !== "undefined" && window.location.hash === DATA_ROUTE ? "data" : "overview";
}

function useHashRoute() {
  const [route, setRoute] = useState(readRoute);
  useEffect(() => {
    const sync = () => setRoute(readRoute());
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, []);
  return route;
}

function Pill({ state }) {
  return <span className={`ops-pill ${state}`}><i aria-hidden="true" />{STATES[state]}</span>;
}

function Tile({ title, value, suffix, signal, tone, onClick, expanded, tileRef, panelId }) {
  return <button type="button" ref={tileRef} className={`ops-tile ${tone} ops-tile-button`}
    aria-expanded={expanded} aria-controls={panelId} onClick={onClick}>
    <div className="ops-tile-label"><span className="tile-mark" aria-hidden="true" />{title}</div>
    <div className="tile-value">{count(value)}{suffix && <small>{suffix}</small>}</div>
    <div className="tile-signal"><span>{signal}</span><span className="ops-chevron" aria-hidden="true" /></div>
  </button>;
}

function StageDetails({ row, onOpenTopics, topicCount }) {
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

function MonitorReceipts({ monitor }) {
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

function DailySelection({ selection }) {
  return <section className="stage-receipts">
    <h4>今日自动精选</h4>
    <p>{selection.account} · 每日最多 {selection.daily_limit} 篇 · 普通稿至少 {selection.minimum_score} 分</p>
    <p>{DAILY_SELECTION_STATES[selection.status] || selection.status} · {selection.candidates.length} 篇候选</p>
    {selection.checked_at && <p>最近检查 {stamp(selection.checked_at, day)} 北京时间</p>}
    {selection.candidates.length > 0 && <ol>{selection.candidates.map((item, index) => <li key={item.work}>
      <strong>{index === 0 ? "当前首选" : "备选"} · #{item.work} · {item.title}</strong>
      <span>{item.score} 分 · 质检 #{item.quality_ref}{item.editorial_priority === "major_launch" && " · 重要新品"}</span>
      <span>可用窗口 {stamp(item.starts_at, day)} 至 {stamp(item.expires_at, shortTime)} 北京时间</span>
    </li>)}</ol>}
    {selection.registration?.reason && <p>{PUBLICATION_REASONS[selection.registration.reason] || selection.registration.reason}</p>}
  </section>;
}

function PublicationJobs({ jobs }) {
  return <section className="stage-receipts">
    <h4>小红书发布工单</h4>
    <ol>{jobs.map(job => <li key={job.job_id}>
      <strong>#{job.work}{job.title ? ` · ${job.title}` : ""}</strong>
      <span>{PUBLICATION_STATES[job.status] || job.status}
        {job.account && ` · ${job.account}`}{job.historical && " · 历史工单"}</span>
      {job.starts_at && <span>排期 {stamp(job.starts_at, day)} 至 {stamp(job.expires_at, shortTime)} 北京时间</span>}
      {job.quality_ref && <span>质检 #{job.quality_ref}{job.archived && " · 已归档"}</span>}
      {job.attempted_at && <span>尝试 {stamp(job.attempted_at, day)} 北京时间</span>}
      {PUBLICATION_PHASES[job.phase] && job.status !== "VERIFIED_PUBLIC" && <span>
        {PUBLICATION_PHASES[job.phase]}{job.phase_at && ` · ${stamp(job.phase_at, shortTime)}`}
      </span>}
      {job.reason && job.reason !== "CREATOR_CONFIRMED_RECORD" &&
        job.reason !== "PLATFORM_CONFIRMED_SUBMIT" && job.status !== "VERIFIED_PUBLIC" &&
        <p>{PUBLICATION_REASONS[job.reason] || job.reason}</p>}
    </li>)}</ol>
  </section>;
}

function QualityReceipts({ receipts }) {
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

function KpiDetails({ summary, open, panelRef, onClose, onOpenTopics, topicCount }) {
  const { title, tone, panelId, groups } = summary;
  const heading = `${title}明细`;
  const rows = [...new Map(groups.flatMap(group => group.rows).map(row => [row.id, row])).values()];
  return <div id={panelId} className="ops-kpi-details" ref={open ? panelRef : null} tabIndex={-1} hidden={!open}>
    {open && <DataComponent id={`detail-${panelId}`} queryId="harness-stages" title={heading} kind="custom"
      variant="plain" className={`ops-panel ops-kpi-panel ${tone}`} sourceRows={rows}
      headerControls={<button type="button" className="ops-text-button" onClick={onClose}
        aria-label={`收起${heading}`}>收起明细</button>}>
      {groups.map(({ label, rows: groupRows, empty, business }) => <section className="ops-kpi-group" key={label || title}>
        {label && <h3>{label}{groupRows.length > 0 && <span>{groupRows.length} 个环节</span>}</h3>}
        {groupRows.length > 0 ? <ol className="ops-detail-list" data-reviewed-rows>
          {groupRows.map((row, index) => <li key={row.id} data-stage={row.id}>
            <details className="ops-detail-entry">
              <summary>
                <span className="ops-detail-index" aria-hidden="true">{String(index + 1).padStart(2, "0")}</span>
                <span className="ops-detail-label">
                  <strong>{row.title}</strong>
                  <small>{row.bot || row.business}</small>
                </span>
                <Pill state={business ? row.serviceState : row.state} />
                <span className="ops-chevron" aria-hidden="true" />
              </summary>
              <div className="ops-detail-body ops-stage-detail">
                <StageDetails row={row} onOpenTopics={onOpenTopics} topicCount={topicCount} />
              </div>
            </details>
          </li>)}
        </ol> : <p className="ops-empty">{empty}</p>}
      </section>)}
    </DataComponent>}
  </div>;
}

function StageTable({ rows, hasData, filter, onFilter, selected, onSelect, onOpenTopics, topicCount }) {
  const shown = rows.filter((row) => filter === "all" || row.state === filter);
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

function Trend({ data, total }) {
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

function Alerts({ alerts, known }) {
  return <DataComponent id="operations-alert-list" queryId="active-alerts" title="当前告警"
    kind="custom" variant="plain" className="ops-panel ops-alerts"
    sourceRows={alerts.flatMap(group => group.items.map(item => ({
      type: group.title, severity: SEVERITY[group.severity], source: item.label, at: item.at,
    })))}>
    <div className="ops-alert-list" data-reviewed-rows>
      {alerts.map((group) => <details className="ops-alert" key={group.id}>
        <summary>
          <span className={`alert-bar ${group.severity}`} aria-hidden="true" />
          <span className="alert-main"><strong>{group.title}</strong>
            <small>{({ collector: "信息采集", analysis: "热点分析", topics: "选题管理", monitor: "系统监控", "wechat-weekly": "公众号周刊" })[group.stage] || "系统告警"}</small>
          </span>
          <span className={`ops-alert-count ${group.severity}`}>{group.items.length}</span>
          <span className="ops-chevron" aria-hidden="true" />
        </summary>
        <ul>{group.items.map((item, index) => <li key={`${item.label}-${index}`}><span>{item.label}</span><time>{stamp(item.at, day)}</time></li>)}</ul>
      </details>)}
      {!alerts.length && <p className="ops-empty">{known ? "已观测来源暂无告警" : "告警账本暂不可用"}</p>}
    </div>
  </DataComponent>;
}

function Activity({ events }) {
  const [extended, setExtended] = useState(false);
  const visible = events.slice(0, extended ? events.length : 6);
  return <DataComponent id="operations-activity" queryId="latest-events" title="最近更新"
    kind="custom" variant="plain" className="ops-panel ops-feed" sourceRows={visible}
    headerControls={events.length > 6 ? <button type="button" className="ops-text-button" onClick={() => setExtended(!extended)}
      aria-expanded={extended}>{extended ? "收起" : "展开"}</button> : null}>
    <ol data-reviewed-rows>
      {visible.map(entry => <li key={entry.id}>
        <span className={`activity-dot ${entry.tone}`} aria-hidden="true" />
        <div><strong>{entry.title}</strong><small>{entry.detail}</small></div>
        <time dateTime={entry.at}>{stamp(entry.at, day)}</time>
      </li>)}
    </ol>
    {!events.length && <p className="ops-empty">暂无可见更新</p>}
  </DataComponent>;
}

function Connectivity({ sources, state }) {
  return <DataComponent id="operations-connectivity" queryId="source-health" title="数据连接"
    kind="custom" variant="plain" className="ops-panel ops-connectivity" sourceRows={sources}>
    <div className="ops-connection-content">
      <RuntimeOrb state={state} />
      <ul className="ops-connections" data-reviewed-rows>
        {sources.map(item => <li key={item.id} className="ops-connection">
          <div className="connection-title"><strong>{item.label}</strong><Pill state={item.state} /></div>
          {item.hint && <small>{item.hint}</small>}
          {item.at && <time dateTime={item.at}>{stamp(item.at, day)}</time>}
        </li>)}
      </ul>
      {!sources.length && <p className="ops-empty">等待首次连接</p>}
    </div>
  </DataComponent>;
}

function WeeklyIssuePanel({ weekly }) {
  if (!weekly) return null;
  const statuses = {
    WAITING: "待开始", ANALYZING: "周度分析中", PLANNING: "策划中", PRODUCING: "制作及质检中",
    READY: "本地网页排版完成，待生成人工交接包", PREVIEW_READY: "本地试刊已完成",
    MANUAL_HANDOFF_READY: "人工交接包已生成，待人工发布",
    MANUALLY_PUBLISHED: "人工已回填发布", RETURNED_FOR_REVISION: "人工退回修改",
    BLOCKED: "交接准备受阻", RETRY: "待重试", SKIPPED: "本期停止", EXPIRED: "已过期",
    VERIFIED_PUSH: "历史平台回执，只读兼容",
  };
  const prettyDate = value => value ? value.slice(0, 10) : "—";
  return <section className="ops-panel" aria-label="公众号周刊" style={{ padding: "16px", marginTop: "12px" }}>
    <h2 style={{ margin: "0 0 10px", fontSize: "16px" }}>公众号周刊</h2>
    <p style={{ margin: "0 0 8px" }}>
      {prettyDate(weekly.week_start)} 至 {prettyDate(weekly.week_end)} · 素材 {weekly.raw_count ?? "—"} 条 ·
      合格选题 {weekly.eligible ?? "—"} 条 · 独立出处 {weekly.origin_count ?? "—"} 个
    </p>
    <p style={{ margin: "0 0 8px" }}>下次人工交接 {weekly.next_handoff?.replace("T", " ").slice(0, 16) || "—"}（北京时间）</p>
    <p role="status" style={{ margin: "0 0 8px" }}>{weekly.account_status}</p>
    {!!weekly.coverage_gaps?.length && <details><summary>来源覆盖待核对 {weekly.coverage_gaps.length} 项</summary>
      <ul>{weekly.coverage_gaps.map(name => <li key={name}>{name}</li>)}</ul>
    </details>}
    {(weekly.issues || []).map(issue => <details key={issue.issue_id + (issue.preview ? "-preview" : "")} style={{ marginTop: 8 }}>
      <summary>{issue.preview ? "本地试刊" : "刊期"} · {prettyDate(issue.week_start)} · {statuses[issue.status] || issue.status}</summary>
      {issue.reason && <p>{issue.reason}</p>}
      {issue.handoff_href && <p><a href={issue.handoff_href} target="_blank" rel="noreferrer">打开人工交接单</a></p>}
      <p>合格素材 {issue.eligible} 条 · 候选 {issue.candidate_count ?? "—"} 篇</p>
      {!!issue.themes?.length && <details><summary>周度洞察主题 {issue.themes.length} 个</summary>
        <ul>{issue.themes.map(theme => <li key={theme.title}>{theme.title} · {theme.evidence_count} 条证据<br />{theme.insight}</li>)}</ul>
      </details>}
      {!!issue.candidates?.length && <details><summary>候选文章评分 {issue.candidates.length} 篇</summary>
        <ol>{issue.candidates.map(candidate => <li key={candidate.title}>{candidate.role === "main" ? "主文" : "副文"} · {candidate.title} · {candidate.score} 分<br />{candidate.thesis}</li>)}</ol>
      </details>}
      <ol>{issue.articles.map((article, index) => <li key={article.title + index}>
        {article.role === "main" ? "头条" : index === 2 ? "次条-2" : "次条"} · {article.title} · {article.word_count} 字 · {article.score} 分
        {article.preview_href && <a href={article.preview_href} target="_blank" rel="noreferrer" style={{ marginLeft: 8 }}>预览</a>}
      </li>)}</ol>
    </details>)}
  </section>;
}

export function DashboardContent() {
  const { value, error, working, refresh, checks, applyControl } = useOverview();
  const route = useHashRoute();
  const [filter, setFilter] = useState("all");
  const [selected, setSelected] = useState(null);
  const [openPanel, setOpenPanel] = useState(null);
  const detailPanel = useRef(null);
  const tiles = useRef({});

  useEffect(() => {
    if (openPanel) detailPanel.current?.focus();
  }, [openPanel]);

  if (route === "data") {
    return <DataDashboardPage value={value} error={error} working={working} refresh={refresh} />;
  }

  function openTopics() {
    if (openPanel === TOPIC_PANEL) detailPanel.current?.focus();
    else setOpenPanel(TOPIC_PANEL);
  }

  function closeDetails() {
    setOpenPanel(null);
    tiles.current[openPanel]?.focus();
  }

  function tileControls(panelId) {
    return {
      panelId, expanded: openPanel === panelId,
      onClick: () => openPanel === panelId ? closeDetails() : setOpenPanel(panelId),
      tileRef: node => { tiles.current[panelId] = node; },
    };
  }

  const stats = value?.metrics || {};
  const stages = value?.stages || [];
  const planningStage = stages.find(row => row.id === "planning");
  const graphicStage = stages.find(row => row.id === "article");
  const sources = value?.sources || [];
  const previewUnavailable = error || sources.some(item => item.id === "harness" && item.state === "unavailable");
  const hasSourceIssue = sources.some(item => item.state === "offline" || item.state === "unavailable");
  const controlLabel = { pausing: "暂停中", paused: "已暂停", resetting: "重置中", reset_failed: "重置未完成" }[value?.control?.mode];
  const liveState = error ? "offline" : !value || controlLabel || hasSourceIssue ? "attention" : "ok";
  const liveLabel = error ? "连接中断" : !value ? "连接中" : controlLabel || (hasSourceIssue ? "部分来源中断" : "系统运行中");
  const topicsOpen = openPanel === TOPIC_PANEL;
  const empty = (total, message) => {
    if (total != null) return message;
    return value || error ? "暂时无法读取此清单" : "正在读取运行状态";
  };
  const summaries = [
    {
      panelId: "ops-registered-details", tone: "cyan", title: "已匹配机器人", value: stats.registered,
      suffix: stats.planned ? ` / ${stats.planned}` : null,
      groups: [{ rows: stages.filter(row => row.bot), empty: empty(stats.registered, "当前没有已匹配的机器人") }],
    },
    {
      panelId: "ops-running-details", tone: "mint", title: "执行中", value: stats.running,
      groups: [{ rows: stages.filter(row => row.state === "running"), empty: empty(stats.running, "当前没有执行中的环节") }],
    },
    {
      panelId: "ops-waiting-details", tone: "amber", title: "Harness 待处理", value: stats.waiting,
      note: stats.businessWaiting ? ` · 业务待处理 ${stats.businessWaiting}` : "",
      groups: [
        { label: "Harness 等待环节", rows: stages.filter(row => row.state === "waiting"),
          empty: empty(stats.waiting, "当前没有 Harness 等待环节") },
        { label: "业务待处理环节", rows: stages.filter(row => row.serviceState === "waiting"),
          empty: empty(stats.businessWaiting, "当前没有业务待处理环节"), business: true },
      ],
    },
  ];
  return <div className="ops-dashboard notranslate" lang="zh-CN" translate="no" data-dashboard-layout="full-width">
    <header className="ops-hero" data-status={liveState}>
      <div className="ops-hero-particles" aria-hidden="true">
        {HERO_PARTICLES.map((style, index) => <i key={index} style={style} />)}
      </div>
      <div className="ops-hero-context">
        <div className="ops-brand">
          <img src={yosoaiMark} alt="远朔科技 Logo" width="532" height="553" />
          <div className="ops-brand-name"><strong>YoSoAi</strong><small>远朔科技</small></div>
        </div>
        <div><h1>内容运营指挥台</h1>
          <div className="ops-project">AI 科技 B 端试点 <span>{value?.project || "ai-b2b-pilot"}</span></div>
        </div>
      </div>
      <div className="ops-hero-live">
        <div className="ops-hero-status">
          <div className="ops-hero-label" role="status"><i aria-hidden="true" />{liveLabel}</div>
          <small>{value ? `更新于 ${stamp(value.generatedAt)} · 北京时间` : "等待首份运行记录"}</small>
        </div>
        <button type="button" className="ops-refresh" onClick={refresh} aria-label="立即刷新" disabled={working}>
          <span aria-hidden="true" className={working ? "is-refreshing" : ""}>↻</span> 刷新
        </button>
      </div>
    </header>
    <nav className="ops-data-entry" aria-label="数据看板入口">
      <a className="ops-data-entry-card" href={DATA_ROUTE}>
        <span className="ops-data-entry-mark" aria-hidden="true"><i /><i /><i /></span>
        <span className="ops-data-entry-copy">
          <small>DATA DASHBOARD</small>
          <strong>数据看板</strong>
          <span>各平台数据呈现与受限观察证据</span>
        </span>
        <span className="ops-data-entry-arrow" aria-hidden="true">进入 →</span>
      </a>
    </nav>
    <ProjectControls control={value?.control} unavailable={error} onApplied={applyControl} />
    {error && <p className="ops-connection-warning" role="status">
      {value ? "暂时无法读取最新状态，当前显示上次成功读取的记录。" : "暂时无法连接数据服务，请重试。"}
    </p>}
    <WeeklyIssuePanel weekly={value?.wechatWeekly} />
    <section className="ops-overview" aria-label="运行概况">
      <DataComponent id="operations-kpis" queryId="harness-stages" title="运行概况" kind="custom"
        variant="plain" className="ops-kpi-section" showHeading={false} showActions={false} sourceRows={value ? [stats] : []}>
        <div className="ops-kpis" data-reviewed-rows>
          {summaries.map(({ panelId, title, value: total, suffix, tone, note }) => <Tile key={panelId}
            title={title} value={total} suffix={suffix} tone={tone} {...tileControls(panelId)}
            signal={openPanel === panelId ? "收起清单" : `查看清单${note || ""}`} />)}
          <Tile title="有效选题" value={stats.topicCount} suffix={stats.topicCapacity ? ` / ${stats.topicCapacity}` : null}
            signal={topicsOpen ? "收起选题明细" : stats.topicCount == null ? "查看题池明细" : `查看全部 ${stats.topicCount} 题`}
            tone="violet" {...tileControls(TOPIC_PANEL)} />
        </div>
      </DataComponent>
      {summaries.map(summary => <KpiDetails key={summary.panelId} summary={summary}
        open={openPanel === summary.panelId} panelRef={detailPanel}
        onClose={closeDetails} onOpenTopics={openTopics} topicCount={stats.topicCount} />)}
      <TopicPool pool={value?.topics} open={topicsOpen} unavailable={Boolean(value && !value.topics)}
        panelRef={topicsOpen ? detailPanel : null} onClose={closeDetails} />
    </section>
    <ContentPreviews planning={planningStage} graphic={graphicStage} video={stages.find(row => row.id === "video")}
      archive={value?.publishedArchive} unavailable={previewUnavailable} format={stampPreview} />
    <section className="ops-workspace" aria-label="工作链路与运行监测">
      <StageTable rows={stages} hasData={Boolean(value)} filter={filter} onFilter={setFilter}
        selected={selected} onSelect={setSelected} onOpenTopics={openTopics} topicCount={stats.topicCount} />
      <Trend data={value?.trend || []} total={value?.totals} />
      <aside className="ops-diagnostics" aria-label="数据连接与告警">
        <Connectivity sources={sources} state={liveState} />
        <Heartbeat checks={checks} stamp={stamp} />
        <Alerts alerts={value?.alerts || []} known={sources.some(item => item.id === "collector" && item.state !== "unavailable")} />
      </aside>
      <Activity events={value?.events || []} />
    </section>
  </div>;
}
