import React from "react";
import { VisualIcon as Icon, PlatformLogo, Capacity } from "./Visuals.jsx";
import { DetailSection, Empty, Fields, Link, Panel, RecordTable, Records, Tag, When, useViewState } from "./OperationsUI.jsx";
import { WeeklyIssuePanel } from "./WeeklyIssuePanel.jsx";
import { DAILY_SELECTION_STATES, PUBLICATION_PHASES, PUBLICATION_REASONS } from "./StageDetails.jsx";
import { dateKey, needsVerification, number, platformName, publicationState, releaseIssue } from "./operations-model.mjs";
import { recoveryActions } from "./OperatingUpgrade.jsx";

const reasons = { ...PUBLICATION_REASONS,
  SET_DECLARATION_UNCONFIRMED: "未能确认内容声明，已停止提交",
  AI_FOCUS_NOT_CURRENT: "成品关联的选题主线已变更，需核对当前版本",
  CREATOR_CONFIRMED_RECORD: "创作后台已确认记录",
  PLATFORM_CONFIRMED_SUBMIT: "平台已确认提交",
  OUTSIDE_SCHEDULE_WINDOW: "已超出本次排期窗口",
  OUTSIDE_ACCOUNT_WINDOW: "超出账号可发布时段",
  MATCHING_MANAGER_RECORD_NOT_FOUND: "创作后台尚未找到可唯一关联的发布记录",
  VERIFICATION_ATTEMPT_ERROR: "本次核验未取得有效结果",
};
export const reasonLabel = code => reasons[code] || (code ? "原因待核对" : null);

export function PublicationTag({ status }) {
  const [label, tone] = publicationState[status] || ["状态待核实", "muted"];
  return <Tag tone={tone}>{label}</Tag>;
}

export function JobDetail({ job }) {
  const codes = [...new Set([job.reason, job.submission_reason, job.reconcile_reason].filter(Boolean))];
  return <div className="od-detail-block">
    <Fields items={[["发布状态", <><PublicationTag status={job.status} /> {job.historical && <Tag>历史工单</Tag>}</>],
      ["账号", job.account || job.account_id], ["排期开启", <When value={job.starts_at} />],
      ["排期截止", <When value={job.expires_at} />], ["执行尝试", <When value={job.attempted_at} />],
      ["最近步骤", PUBLICATION_PHASES[job.phase]], ["步骤时间", job.phase_at && <When value={job.phase_at} />],
      ["发布工单", job.job_id], ["关联质检", job.quality_ref], ["排期版本", job.plan_ref], ["规则版本", job.policy_ref],
      ["精选评分", job.daily_selection_score], ["业务优先级", job.daily_priority_score]]} />
    {codes.length > 0 && <ul className="od-reasons">{codes.map(code => <li key={code}>{reasonLabel(code)} <code>{code}</code></li>)}</ul>}
  </div>;
}

const jobColumns = [
  ["发布内容", row => <><strong>{row.title || "发布工单"}</strong><small>{row.job_id}</small></>],
  ["状态", row => <><PublicationTag status={row.status} />{row.historical && <small>历史工单</small>}</>],
  ["账号", row => row.account || row.account_id || "待分配"],
  ["排期", row => <When value={row.starts_at} />],
  ["原因", row => <span title={row.reason || undefined}>{reasonLabel(row.reason) || "—"}</span>],
];

function offsetDay(date, offset) {
  const base = new Date(`${date}T12:00:00+08:00`);
  base.setUTCDate(base.getUTCDate() + offset);
  return dateKey(base);
}

function ReleaseCalendar({ jobs, snapshot, openJob }) {
  const today = dateKey(snapshot.generatedAt);
  const [state, set] = useViewState("release-calendar", { day: null });
  const selected = state.day || today;
  const days = Array.from({ length: 7 }, (_, index) => offsetDay(selected, index - 3));
  const onDay = date => jobs.filter(job => dateKey(job.starts_at) === date && job.status !== "PRE_RESET_TASK");
  const todayJobs = onDay(today);
  const verify = jobs.filter(needsVerification);
  const todayVerify = verify.filter(job => !job.historical && dateKey(job.attempted_at || job.starts_at) === today);
  const historicalVerify = verify.filter(job => !todayVerify.includes(job));
  const noDate = jobs.filter(job => !job.starts_at && !job.historical && !["PRE_RESET_TASK", "VERIFIED_PUBLIC"].includes(job.status));
  const selection = snapshot.stages.find(row => row.id === "publish")?.dailySelection;
  return <div className="od-stack">
    <div className="od-metric-grid od-short-metrics">
      {[["今日计划", todayJobs.length, "按排期开启日期"], ["在排期", todayJobs.filter(job => job.status === "SCHEDULED").length, "今日计划仍待提交"],
        ["提交待核验", todayVerify.length, `历史待核验 ${historicalVerify.length} 项`], ["今日剩余额度", selection?.remaining, selection?.account || "额度回执待接入"]]
        .map(([label, value, note]) => <div className="od-metric" key={label}><span><Icon name={{"今日计划":"calendar","在排期":"clock","提交待核验":"unknown","今日剩余额度":"package"}[label]}/>{label}</span><strong>{value == null ? "缺数据" : number(value)}</strong>{label === "今日剩余额度" && <Capacity value={value} max={selection?.daily_limit} label="剩余额度"/>}<small>{note}</small></div>)}
    </div>
    <Panel title="发布日历" caption="排期按北京时间显示" action={<div className="od-inline">
      <button type="button" className="od-button" aria-label="前一周" onClick={() => set({ day: offsetDay(selected, -7) })}><Icon name="chevronLeft" /></button>
      <button type="button" className="od-button" onClick={() => set({ day: null })}>今天</button>
      <button type="button" className="od-button" aria-label="后一周" onClick={() => set({ day: offsetDay(selected, 7) })}><Icon name="chevronRight" /></button>
    </div>}>
      <div className="od-calendar" aria-label="选择排期日期">{days.map(date => {
        const records = onDay(date);
        return <button type="button" key={date} aria-pressed={selected === date} onClick={() => set({ day: date })}>
          <span>{new Intl.DateTimeFormat("zh-CN", { weekday: "short", timeZone: "Asia/Shanghai" }).format(new Date(`${date}T12:00:00+08:00`))}</span>
          <strong>{date.slice(5)}</strong><small>{records.length ? `${records.length} 项计划` : "无计划"}</small>
        </button>;
      })}</div>
      <h3 className="od-table-caption">{selected === today ? "今日发布计划" : selected}</h3>
      <RecordTable columns={jobColumns} rows={onDay(selected)} onOpen={openJob} empty="该日无可见排期" />
    </Panel>
    <Panel title="今日提交待核验"><RecordTable columns={jobColumns} rows={todayVerify} onOpen={openJob} empty="今日暂无待核验提交" /></Panel>
    <Panel title="历史待核验"><RecordTable columns={jobColumns} rows={historicalVerify} onOpen={openJob} empty="账本中暂无历史待核验任务" /></Panel>
    {!!noDate.length && <Panel title="尚未排期"><RecordTable columns={jobColumns} rows={noDate} onOpen={openJob} /></Panel>}
  </div>;
}

function Selection({ selection, route, index }) {
  if (!selection) return <Empty>今日自动精选尚无当前账本回执</Empty>;
  const candidates = (selection.candidates || []).map((item, position) => ({ ...item, id: item.work, position }));
  const excluded = (selection.excluded || []).map((item, position) => ({ ...item, id: `${item.work}:${position}` }));
  const open = item => {
    const id = index.bound(item.work);
    route.open(id ? "content" : "selection", id || item.work);
  };
  return <div className="od-stack">
    <Panel title="今日自动精选" caption={`${selection.date} · ${selection.account || "账号待分配"}`}
      action={<Tag tone={["registration_blocked","topic_pool_unverified","no_qualified_draft"].includes(selection.status) ? "bad" : ["fallback_satisfied","registered","ready"].includes(selection.status) ? "good" : DAILY_SELECTION_STATES[selection.status] ? "warn" : "muted"}>{DAILY_SELECTION_STATES[selection.status] || "状态待核实"}</Tag>}>
      <Fields items={[["每日额度", selection.daily_limit], ["已确认公开", selection.verified_public],
        ["已排期或待核验", selection.reserved], ["剩余额度", <Capacity value={selection.remaining} max={selection.daily_limit} label="剩余额度"/>],
        ["保底时间", selection.fallback_at && <When value={selection.fallback_at} />], ["候选门槛", selection.minimum_score], ["上次检查", <When value={selection.checked_at} />],
        ["登记结果", selection.registration?.reason && <>{reasonLabel(selection.registration.reason)} <code>{selection.registration.reason}</code></>]]} />
    </Panel>
    <Panel title="候选内容">
      <Records stateKey="release-candidates" rows={candidates} searchText={row => `${row.title} ${row.work}`} onOpen={open}
        sortValue={row => row.starts_at} columns={[
          ["候选", row => <><strong>{row.title || row.work}</strong><small>{row.position ? "备选" : "当前首选"} · {row.work}</small></>],
          ["选题评分", row => number(row.score)], ["优先依据", row => row.editorial_priority === "major_launch" ? "重要新品" :
            row.selection_reason === "hotspot" ? "热点" : "常规候选"], ["质检", row => row.quality_ref || "—"],
          ["可用时间", row => <><When value={row.starts_at} /> 至 <When value={row.expires_at} /></>]]} />
    </Panel>
    <Panel title="未入选原因">
      <Records stateKey="release-excluded" rows={excluded} searchText={row => `${row.work} ${reasonLabel(row.reason)} ${row.reason}`}
        label="搜索工单或原因" onOpen={open}
        columns={[["候选工单", row => row.title || row.work], ["原因", row => reasonLabel(row.reason) || "待核实"],
          ["原始代码", row => <code>{row.reason || "—"}</code>]]} empty="今日暂无排除记录" />
    </Panel>
  </div>;
}

export function SelectionDetail({ selection, work }) {
  const candidate = selection?.candidates?.find(item => item.work === work);
  const excluded = selection?.excluded?.filter(item => item.work === work) || [];
  return <DetailSection title={candidate?.title || work}>
    {candidate && <Fields items={[["选题评分", candidate.score], ["质检工单", candidate.quality_ref],
      ["可用时间", <><When value={candidate.starts_at} /> 至 <When value={candidate.expires_at} /></>]]} />}
    {excluded.map((item, index) => <p key={index}>{reasonLabel(item.reason)} <code>{item.reason}</code></p>)}
    {!candidate && !excluded.length && <p className="od-muted">该工单已退出当前精选窗口</p>}
  </DetailSection>;
}

export function PublishingCenter({ snapshot, route, index, insight }) {
  const stage = snapshot.stages.find(row => row.id === "publish");
  const jobs = (stage?.publicationHistory || stage?.publicationJobs || []).map(row => ({ ...row, id: row.job_id }));
  const openJob = job => route.open("publication", job.job_id);
  const attention = insight.data?.attention || [];
  const actions = new Map(attention.map(row => [row.job, row]));
  const columns = [...jobColumns, ["处置", row => {
    const action = actions.get(row.job_id);
    if (action?.replacedBy) return "已登记合格备用稿";
    return recoveryActions[action?.decision] || "—";
  }]];
  const filters = [{ id: "status", label: "状态", options: [["", "全部状态"], ["verify", "待核验"],
    ["issue", "发布异常"], ...Object.entries(publicationState).map(([id, [label]]) => [id, label])],
    match: (row, value) => value === "verify" ? needsVerification(row) : value === "issue" ? releaseIssue(row) : row.status === value,
  }];
  if (route.tab === "weekly") return snapshot.wechatWeekly ? <WeeklyIssuePanel weekly={snapshot.wechatWeekly}
    onOpen={id => route.open("weekly", id)} /> : <Empty>公众号周刊还没有可读账本</Empty>;
  if (route.tab === "archive") {
    const rows = snapshot.publishedArchive || [];
    const archiveFilters = [["platform", "平台", platformName], ["account", "账号", value => value]]
      .map(([id, label, display]) => ({
        id, label, options: [["", "全部"], ...[...new Set(rows.map(row => row[id]).filter(Boolean))].sort().map(value => [value, display(value)])],
        match: (row, value) => row[id] === value,
      }));
    return <Panel title="公开作品" caption="由公开核验回执和冻结成品组成" evidence={{ id: "operations-published-archive", query: "published-archive", rows }}>
      <Records stateKey="release-archive" rows={rows} filters={archiveFilters} onOpen={row => route.open("content", index.archiveKeys.get(row.id))}
        searchText={row => `${row.title} ${row.account} ${row.work}`} sortValue={row => row.publishedAt || row.verifiedAt}
        columns={[["作品", row => <span className="od-archive-title">
          {row.coverHref ? <img src={row.coverHref} alt="" loading="lazy" /> : <span className="od-cover-empty"><Icon name="textDocument" /></span>}
          <strong>{row.title}</strong></span>],
          ["平台 / 账号", row => <><span className="od-icon-label"><PlatformLogo platform={row.platform} size={23}/>{platformName(row.platform)}</span><small>{row.account}</small></>],
          ["发布时间", row => row.publishedAt ? <When value={row.publishedAt} /> : <span className="od-muted">未记录</span>],
          ["核验", row => <><Tag tone="good">确认公开</Tag><small><When value={row.verifiedAt} /></small></>],
          ["公开链接", row => row.publicUrl ? <a href={row.publicUrl} target="_blank" rel="noreferrer">打开 ↗</a> : "待补齐"]]} />
    </Panel>;
  }
  if (snapshot.sources.some(source => source.id === "publish" && source.state === "unavailable"))
    return <Empty error>发布账本暂不可读</Empty>;
  if (route.tab === "selection") return <Selection selection={stage?.dailySelection} route={route} index={index} />;
  if (route.tab === "jobs") return <Panel title="发布工单" caption="含最近的历史工单、原因和执行回执">
    <Records stateKey={`release-jobs-${route.params.get("status") || "all"}`}
      rows={route.params.get("status") === "verify" ? jobs.filter(needsVerification) :
        route.params.get("status") === "issue" ? jobs.filter(releaseIssue) : jobs}
      columns={columns} filters={filters} searchText={row => `${row.title || ""} ${row.work} ${row.job_id} ${row.account || ""} ${row.reason || ""} ${reasonLabel(row.reason) || ""}`}
      onOpen={openJob} sortValue={row => row.attempted_at || row.starts_at} />
  </Panel>;
  return <ReleaseCalendar jobs={jobs} snapshot={snapshot} openJob={openJob} />;
}
