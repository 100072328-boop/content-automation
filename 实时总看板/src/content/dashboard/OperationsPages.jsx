import React from "react";
import { VisualIcon as Icon, Capacity, PlatformLogo, StatusMark, Sparkline, stageIcons } from "./Visuals.jsx";
import { DetailSection, Empty, Fields, Link, Panel, RecordTable, Records, Search, SelectFilter, Tag, When, useViewState } from "./OperationsUI.jsx";
import { CollectionRuns, StageDetails, Trend } from "./StageDetails.jsx";
import { businessLabels, businessState, botGroups, dateKey, dailyPublished, needsVerification, number,
  releaseIssue, runtimeLabels, runtimeState, stamp, tones } from "./operations-model.mjs";
import { reasonLabel } from "./PublishingCenter.jsx";
import { OperatingBrief, OperatingDecisions, PeriodResults, UsagePanel } from "./OperatingUpgrade.jsx";

const severity = { critical: ["严重", "bad"], warning: ["重要", "warn"], info: ["提醒", "accent"], record: ["记录", "muted"] };
const alertTone = value => severity[value] || severity.record;

function AlertTag({ level }) {
  const [label, tone] = alertTone(level);
  return <Tag tone={tone} icon={level === "critical" || level === "warning" ? "alert" : level === "info" ? "info" : "unknown"}>{label}</Tag>;
}

export function alertGroups(snapshot) {
  return (snapshot.alerts || []).map(group => ({
    ...group, id: `${group.stage}:${group.id}`, source: snapshot.stages.find(stage => stage.id === group.stage)?.title
      || (group.stage === "wechat-weekly" ? "公众号周刊" : group.stage),
  })).sort((a, b) => ["critical", "warning", "info", "record"].indexOf(a.severity)
    - ["critical", "warning", "info", "record"].indexOf(b.severity) || (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0));
}

function OverviewMetric({ label, value, note, page, tab, params, icon, capacity }) {
  return <Link page={page} tab={tab} params={params} className="od-metric od-metric-link">
    <span><Icon name={icon} size={18}/>{label}<Icon name="arrowUpRight" size={13} /></span>
    <strong>{value == null ? <span className="od-value-unknown">缺数据</span> : number(value)}</strong>
    {capacity !== undefined && <Capacity value={value} max={capacity}/>}
    <small>{note}</small>
  </Link>;
}

function listSum(rows, predicate) {
  return rows ? rows.filter(predicate).length : null;
}

function overviewData(snapshot, insight) {
  const stages = Object.fromEntries(snapshot.stages.map(row => [row.id, row]));
  const { metrics = {}, topics, publishedArchive: archive, wechatWeekly: weekly } = snapshot;
  const jobs = stages.publish?.publicationHistory || stages.publish?.publicationJobs;
  const today = dateKey(snapshot.generatedAt);
  const publishKnown = snapshot.sources.some(source => source.id === "publish" && source.state === "ok");
  const todayJobs = jobs?.filter(job => dateKey(job.starts_at) === today && job.status !== "PRE_RESET_TASK");
  const verified = dailyPublished(archive, weekly, today);
  const scheduled = todayJobs?.filter(job => job.status === "SCHEDULED");
  const pending = listSum(jobs, needsVerification);
  const articles = stages.article?.graphicPreviews;
  const videos = stages.video?.videoPreviews;
  const deliverables = articles || videos ? [...(articles || []), ...(videos || [])] : null;
  const planning = stages.planning?.planningPreviews;
  const passed = listSum(deliverables, item => item.qualityPassed);
  const rework = listSum(deliverables, item => item.qualityStatus === "退回返工");
  const waiting = metrics.businessWaiting;
  const checks = insight?.data?.decision;
  const steps = [
    ["信息采集", "collector", stages.collector?.queue, snapshot.totals?.success, null, "最近 24 小时", "monitoring", "collector"],
    ["热点分析", "analysis", stages.analysis?.analysisPending, null, null, "当前批次"],
    ["选题管理", "topics", topics?.dispatchable, metrics.topicCount, null, "可派发 / 正式库存", "content", "topics"],
    ["内容策划", "planning", null, planning?.length, null, "在期", "content", "plans"],
    ["内容制作", "article", null, deliverables?.length, null, "在期", "content", "articles"],
    ["内容质检", "quality", null, passed, rework, "在期", "content", "rework"],
    ["平台发布", "publish", scheduled?.length, insight?.data?.today?.published, checks?.todayIssues?.length,
      "北京时间今日", "publishing", "calendar", scheduled?.map(job => job.starts_at).sort()[0]],
    ["数据复盘", "metrics", null, checks?.recentLearning?.comparable, null, "最近复盘可比样本", "analytics", "review"],
  ];
  return { stages, metrics, topics, archive, weekly, jobs, today, publishKnown, verified, pending,
    articles, videos, deliverables, passed, rework, waiting, steps };
}

export function OverviewPage({ snapshot, route, insight, period, setPeriod }) {
  const { stages, metrics, topics, archive, weekly, jobs, today, publishKnown, verified, pending,
    articles, videos, deliverables, passed, rework, waiting, steps } = overviewData(snapshot, insight);
  const manualAlerts = alertGroups(snapshot).filter(group =>
    ["publish", "analysis", "wechat-weekly"].includes(group.stage) ||
    group.stage === "monitor" && /manual_intervention|publication_uncertain|daily_production_shortfall|completed_without_valid_result/.test(group.id));
  const releaseAttention = (jobs || []).filter(job => !job.historical && releaseIssue(job) &&
    dateKey(job.attempted_at || job.starts_at) === today);
  const jobRefs = new Set(releaseAttention.map(job => job.work));
  const attention = [...releaseAttention.map(job => ({
    id: job.job_id, title: job.title || job.job_id, label: reasonLabel(job.reason) || "发布回执待核对",
    tone: "bad", action: () => route.open("publication", job.job_id),
  })), ...manualAlerts.map(group => {
    const items = group.items.filter(item => !jobRefs.has(item.work) || !group.id.includes("publication"));
    if (!items.length) return null;
    const [label, tone] = alertTone(group.severity);
    return { id: group.id, title: group.title, label: `${group.source} · ${items.length} 项`, tone,
      badge: label, action: () => route.open("alert", group.id) };
  }).filter(Boolean)];
  return <div className="od-stack od-overview od-overview-upgraded">
    <OperatingBrief insight={insight} snapshot={snapshot} route={route} />
    <PeriodResults insight={insight} period={period} setPeriod={setPeriod} route={route} />
    <div className="od-inventory-head"><h2>实时库存与进度</h2></div>
    <div className="od-metric-grid od-inventory" aria-label="实时生产指标">
      <OverviewMetric label="正式题池" icon="target" value={metrics.topicCount} capacity={metrics.topicCapacity ?? null} note={`可派发 ${number(topics?.dispatchable)}`} page="content" tab="topics" />
      <OverviewMetric label="已知在期交付" icon="package" value={deliverables?.length} note={`图文 ${number(articles?.length)} · 视频 ${videos == null ? "无回执" : number(videos.length)}`} page="content" tab="articles" />
      <OverviewMetric label="已核实质检通过" icon="shieldCheck" value={passed} note={`在期成品返工 ${number(rework)} 份`} page="content" tab="passed" />
      <OverviewMetric label="业务待处理" icon="clock" value={waiting} note="" page="bots" tab="list" params={{ business: "waiting" }} />
    </div>
    <Panel title="内容运营流程" action={<Link page="bots" tab="flow">查看工作流程 →</Link>}>
      <div className="od-flow od-flow-evidence">
        {steps.map(([label, id, pending, completed, blocked, scope, page, tab, next], index) => {
          const stage = stages[id];
          const reserved = next && Date.parse(next) > Date.parse(snapshot.generatedAt) ? next : null;
          const [status, tone] = blocked > 0 || ["offline", "unavailable", "failed", "attention"].includes(stage?.serviceState) || ["offline", "unavailable", "failed"].includes(runtimeState(stage || {}))
            ? ["异常", "bad"] : stage?.state === "running" || stage?.serviceState === "running" ? ["执行中", "accent"] :
            stage?.serviceState === "ok" ? ["正常", "good"] : stage?.serviceState === "waiting" ? ["等待", "warn"] : ["待核实", "muted"];
          const metric = ({collector:"24h 成功",analysis:"待分析",topics:"可派发",planning:"在期简报",article:"在期成品",quality:"已通过",publish:"今日实发",metrics:"可比样本"})[id];
          const value = ["analysis", "topics"].includes(id) ? pending : completed;
          const detail = `${scope} · 待处理 ${number(pending)} · ${id === "topics" ? "库存" : "完成"} ${number(completed)} · 阻塞 ${number(blocked)} · 最近 ${stamp(stage?.businessAt || stage?.harnessAt)} · 下次 ${reserved ? stamp(reserved) : "未见计划回执"}`;
          return <React.Fragment key={label}>
            <div className={`od-flow-step od-flow-node ${tone}`} title={detail}>
              <button type="button" className="od-node-main" onClick={() => route.open("bot", id)} aria-label={`${label} · ${status} · 查看详情`}>
                <span className="od-node-icon"><Icon name={stageIcons[id]} size={23}/></span>
                <strong>{label}</strong>
                <span className="od-node-number">{value == null ? "—" : number(value)}<small>{value == null ? "待核实" : metric}</small>{id === "collector" && <Sparkline points={snapshot.trend?.map(point => point.success)} label="近24小时采集成功趋势"/>}</span>
                <span className="od-node-status"><StatusMark tone={tone} size={13}/>{status}{blocked > 0 && ` ${blocked}`}</span>
              </button>
              {page && <Link className="od-node-link" page={page} tab={tab} title={`打开${label}记录`}><Icon name="arrowUpRight" size={14}/></Link>}
            </div>
            {index !== steps.length - 1 && <span className="od-flow-connector" aria-hidden="true"><Icon name="chevronRight" size={12}/></span>}
          </React.Fragment>;
        })}
      </div>
    </Panel>
    <OperatingDecisions insight={insight} route={route} />
    <div className="od-overview-grid">
      <Panel title="需要关注" action={<Link page="monitoring" tab="alerts">告警中心 →</Link>}>
        {attention.length ? <ul className="od-attention">{attention.slice(0, 4).map(item => <li key={item.id}>
          <button type="button" onClick={item.action}><StatusMark tone={item.tone} size={18}/>
            <span><strong>{item.title}</strong><small>{item.label}</small></span>
            <Icon name="chevronRight" size={13} /></button>
        </li>)}</ul> : <Empty>当前可读回执中暂无明确业务异常</Empty>}
        {attention.length > 4 && <div className="od-panel-foot">
          <Link page="monitoring" tab="alerts">查看其余告警</Link><Link page="publishing" tab="jobs" params={{ status: "issue" }}>查看发布异常</Link>
        </div>}
      </Panel>
      <Panel title="平台运营" action={<Link page="publishing" tab="calendar">发布中心 →</Link>}>
        <div className="od-platforms">
          <Link className="od-platform" page="publishing" tab="jobs">
            <PlatformLogo platform="xiaohongshu" size={30}/><span><strong>小红书</strong><small>{stages.publish?.dailySelection?.account || "发布账本"}</small></span>
            <span><strong>{publishKnown && Array.isArray(archive) ? `今日已核实 ${verified.records.length}` : "账本待核实"}</strong><small>待核验 {number(pending)}</small></span>
          </Link>
          <Link className="od-platform" page="publishing" tab="weekly">
            <PlatformLogo platform="wechat" size={30}/><span><strong>微信公众号</strong><small>{weekly?.author || "账号待核实"}</small></span>
            <span><strong>{weekly?.enabled ? "人工交接" : weekly ? "已停用" : "待接入"}</strong>
              <small>{weekly?.next_handoff ? <>下期 <When value={weekly.next_handoff} /></> : "暂无交付计划"}</small></span>
          </Link>
        </div>
      </Panel>
    </div>
  </div>;
}

function RuntimeTag({ row }) {
  const state = runtimeState(row);
  return <Tag tone={tones[state]} dot>{runtimeLabels[state]}</Tag>;
}

function BusinessTag({ row }) {
  const state = businessState(row);
  return <Tag tone={tones[state]} dot>{businessLabels[state]}</Tag>;
}

export function BotWorkbench({ snapshot, route, insight, period, setPeriod }) {
  const rows = snapshot.stages;
  const [state, set] = useViewState(`bot-${route.tab}-${route.params.get("business") || "all"}`, {
    q: "", runtime: "", business: route.params.get("business") || "",
  });
  const query = state.q.trim().toLowerCase();
  const shown = rows.filter(row => (!query || `${row.title} ${row.bot || ""} ${row.business}`.toLowerCase().includes(query))
    && (!state.runtime || runtimeState(row) === state.runtime)
    && (!state.business || businessState(row) === state.business));
  const open = id => route.open("bot", id);
  if (route.params.get("view") === "usage") return <div className="od-stack">
    <div><Link className="od-button" page="bots" tab="list">返回环节列表</Link></div>
    <UsagePanel insight={insight} period={period} setPeriod={setPeriod} snapshot={snapshot} route={route} />
  </div>;
  return <Panel title={route.tab === "flow" ? "职责与交接" : "运行与业务清单"}
    caption={`已匹配 ${number(snapshot.metrics?.registered)} / ${number(snapshot.metrics?.planned)} · Harness 等待 ${number(snapshot.metrics?.waiting)} · 业务待处理 ${number(snapshot.metrics?.businessWaiting)}`}
    evidence={{ id: "operations-work-stages", query: "harness-stages", rows: shown }}>
    <div className="od-toolbar">
      <Link className="od-button" page="bots" tab="list" params={{ view: "usage" }}>模型用量与成本</Link>
      <Search label="搜索环节或 Bot" value={state.q} onChange={q => set({ q })} />
      <SelectFilter label="机器人运行" value={state.runtime} options={[["", "全部运行状态"], ...Object.entries(runtimeLabels)]}
        onChange={runtime => set({ runtime })} />
      <SelectFilter label="业务处理" value={state.business} options={[["", "全部业务状态"], ...Object.entries(businessLabels)]}
        onChange={business => set({ business })} />
    </div>
    {route.tab === "flow" && shown.length ? <div className="od-bot-lanes">{botGroups.map(([title, ids]) => {
      const group = ids.map(id => shown.find(row => row.id === id)).filter(Boolean);
      if (!group.length) return null;
      return <section key={title}><h3>{title}</h3><div>{group.map(row =>
        <button type="button" key={row.id} onClick={() => open(row.id)}>
          <strong className="od-icon-label"><Icon name={stageIcons[row.id]} size={20}/>{row.title}</strong><span className="od-inline"><RuntimeTag row={row} /><BusinessTag row={row} /></span>
          <small className="od-bot-summary" title={row.business}>{row.business}</small>
        </button>)}</div></section>;
    })}</div> : <RecordTable rows={shown} onOpen={row => open(row.id)} columns={[
      ["工作环节", row => <><strong className="od-icon-label"><Icon name={stageIcons[row.id]} size={18}/>{row.title}</strong><small>{row.bot || "未匹配机器人"}</small></>],
      ["机器人运行", row => <RuntimeTag row={row} />], ["业务处理", row => <BusinessTag row={row} />],
      ["当前任务", row => row.currentWork || "—"], ["最近业务结果", row => row.business],
      ["最近执行", row => <When value={row.harnessAt} />]]} empty="当前组合下没有匹配环节" />}
  </Panel>;
}

export function BotDetail({ row, route, snapshot, insight }) {
  const flow = route.page === "overview" ? overviewData(snapshot, insight).steps.find(step => step[1] === row.id) : null;
  const issues = alertGroups(snapshot).filter(group => group.stage === row.id || group.items.some(item => item.role === row.id));
  return <>
    {flow && <DetailSection title="流程统计详情">
      <Fields items={[["统计范围", flow[5]], ["待处理", number(flow[2])], [row.id === "topics" ? "正式库存" : "完成", number(flow[3])],
        ["阻塞", number(flow[4])], ["最近回执", <When value={row.businessAt || row.harnessAt}/>],
        ["下次计划", flow[8] && Date.parse(flow[8]) > Date.parse(snapshot.generatedAt) ? <When value={flow[8]}/> : "未见计划回执"]]} />
      {flow[6] && <Link className="od-button" page={flow[6]} tab={flow[7]}>查看{flow[0]}记录</Link>}
    </DetailSection>}
    <Fields items={[["机器人", row.bot || "未匹配"], ["机器人运行", <RuntimeTag row={row} />],
      ["业务处理", <BusinessTag row={row} />], ["当前任务", row.currentWork || "暂无当前任务"]]} />
    <div className="ops-stage-detail od-bot-detail">
      <StageDetails row={row} topicCount={snapshot.metrics?.topicCount}
        onOpenTopics={() => { window.location.hash = "/content/topics"; }} />
    </div>
    {issues.length > 0 && <DetailSection title="关联异常">
      {issues.map(group => <button className="od-button" type="button" key={group.id} onClick={() => route.open("alert", group.id)}>{group.title}</button>)}
    </DetailSection>}
    <DetailSection title="近期执行记录">
      <RecordTable rows={(row.workHistory || []).map((item, index) => ({ ...item, id: `${item.work}:${index}` }))}
        columns={[["工单", item => item.work], ["执行状态", item => item.status], ["更新时间", item => <When value={item.at} />]]}
        empty="暂无可读的历史执行记录" />
    </DetailSection>
  </>;
}

function ConnectionChecks({ checks }) {
  const latest = checks.at(-1);
  return <Panel title="本机请求心跳" caption="可见页面每 5 秒检查一次">
    <Fields items={[["最近请求", <Tag tone={latest ? latest.ok ? "good" : "bad" : "warn"}>{latest ? latest.ok ? "成功" : "失败" : "等待请求"}</Tag>],
      ["响应耗时", latest ? `${latest.duration} ms` : "—"], ["记录时间", latest && <When value={latest.at} />]]} />
    <div className="od-heart" aria-label="近 12 次请求结果">{checks.map(check =>
      <span key={check.id} className={check.ok ? "good" : "bad"} title={`${stamp(check.at)} · ${check.ok ? "成功" : "失败"} · ${check.duration}ms`} />)}</div>
  </Panel>;
}

export function MonitorCenter({ snapshot, route, checks, detail }) {
  const groups = alertGroups(snapshot);
  const stage = name => snapshot.stages.find(row => row.id === name);
  const monitor = stage("monitor")?.monitor;
  const current = groups.reduce((sum, group) => sum + group.items.length, 0);
  const status = route.params.get("status");
  if (route.tab === "collector") {
    const sources = detail.data?.health?.map(row => ({ ...row, id: row.source_id, title: row.source, at: row.last_checked_at }));
    return <div className="od-stack">
      <Trend data={snapshot.trend || []} total={snapshot.totals} />
      <Panel title="来源健康" caption={sources ? `${sources.length} 个来源 · ${number(snapshot.sourceHealth?.failed)} 条失败状态` : undefined}>
        {sources ? <Records stateKey="collector-source-health" rows={sources} label="搜索采集来源"
          searchText={row => `${row.source} ${row.source_id} ${row.error_code || ""}`}
          onOpen={row => route.open("source", row.id)} columns={[
            ["来源", row => row.source], ["状态", row => <Tag tone={row.status === "success" ? "good" : row.status ? "bad" : "muted"}>{row.status === "success" ? "采集成功" : "采集异常"}</Tag>],
            ["最近检查", row => <When value={row.last_checked_at} />], ["最近成功", row => <When value={row.last_success_at} />],
            ["连续失败", row => number(row.consecutive_failures)]]} />
          : <Empty error={detail.error} retry={detail.error && detail.refresh}>{detail.busy ? "正在读取来源健康" : "来源健康明细暂不可读"}</Empty>}
      </Panel>
      {stage("collector")?.collectionRuns?.length > 0 && <Panel title="最近采集执行" action={<Link page="bots" tab="flow"
        params={{ detail: "bot", id: "collector" }}>采集环节 →</Link>}>
        <CollectionRuns heading="运行结果" runs={stage("collector").collectionRuns} />
      </Panel>}
    </div>;
  }
  if (route.tab === "connections") return <div className="od-stack">
    <Panel title="服务连接" evidence={{ id: "operations-connectivity", query: "source-health", rows: snapshot.sources }}>
      <RecordTable rows={snapshot.sources} columns={[
        ["数据连接", row => row.label], ["状态", row => <Tag tone={tones[row.state]} dot>{({ ok: "正常", attention: "需关注",
          offline: "离线", unavailable: "读取中断" })[row.state] || row.state}</Tag>],
        ["最近心跳 / 更新", row => <When value={row.at} />], ["来源说明", row => row.hint || "—"]]} />
    </Panel>
    <ConnectionChecks checks={checks} />
  </div>;
  if (route.tab === "logs") return <Panel title="最近运行更新" caption="可见业务账本的最近 18 条记录"
    evidence={{ id: "operations-activity", query: "latest-events", rows: snapshot.events }}>
    <Records stateKey="monitor-logs" rows={snapshot.events.map(row => ({ ...row, label: row.title }))} label="搜索运行记录"
      searchText={row => `${row.title} ${row.detail}`} onOpen={row => route.open("log", row.id)} columns={[
        ["事件", row => row.title], ["结果", row => row.detail], ["时间", row => <When value={row.at} />]]} />
  </Panel>;
  if (route.tab === "recovery") {
    const rows = monitor?.receipts || [];
    return <Panel title="自动处置记录" caption={`累计回执 ${number(monitor?.totalReceipts)} · 待确认 ${number(monitor?.pendingReceipts)} · 最近 20 条可查`}>
      <Fields items={[["最近巡检", <When value={monitor?.scanAt} />], ["最近处置", <When value={monitor?.cycleAt} />],
        ["最近通知结果", monitor?.lastDispatch]]} />
      <div className="od-toolbar"><Link page="monitoring" tab="recovery">全部回执</Link>
        <Link page="monitoring" tab="recovery" params={{ status: "recovered" }}>已核实恢复</Link></div>
      <Records stateKey={`recovery-${status || "all"}`} rows={rows.filter(item => !status || item.code === status)}
        onOpen={row => route.open("recovery", row.id)} label="搜索工单、环节或处置状态"
        searchText={row => `${row.subject} ${row.role} ${row.kind} ${row.status}`} columns={[
          ["影响对象", row => <>{row.subject}<small>{row.role}</small></>], ["处置类型", row => row.kind],
          ["处置结果", row => <Tag tone={row.code === "recovered" ? "good" : "muted"}>{row.status}</Tag>],
          ["记录时间", row => <When value={row.at} />]]} empty="当前范围没有可见处置回执" />
    </Panel>;
  }
  const historical = status === "closed";
  const historyRows = [...(detail.data?.collectorHistory || []), ...(detail.data?.monitorHistory || [])];
  const filters = [{ id: "severity", label: "级别", options: [["", "全部级别"], ...Object.entries(severity).map(([id, [label]]) => [id, label])],
    match: (row, value) => row.severity === value }];
  return <Panel title={historical ? "历史已关闭告警" : "当前告警"}
    caption={historical ? `来源：采集调度与 E01 · E01 累计已关闭 ${number(monitor?.closedAlerts)} 条`
      : `${groups.length} 组 · ${current} 个未关闭或正在发生的告警条目 · E01 处置回执 ${number(monitor?.totalReceipts)} 条`}
    evidence={{ id: historical ? "operations-closed-alerts" : "operations-alert-list", query: "active-alerts", rows: historical ? historyRows : groups }}>
    <div className="od-toolbar"><Link page="monitoring" tab="alerts" className={historical ? "od-button" : "od-button active"}>当前</Link>
      <Link page="monitoring" tab="alerts" params={{ status: "closed" }} className={historical ? "od-button active" : "od-button"}>历史已关闭</Link>
      <Link page="monitoring" tab="recovery">查看处置 →</Link></div>
    {historical && (!detail.data || detail.data.collectorHistory == null || detail.data.monitorHistory == null) &&
      <p className="od-note">{detail.busy ? "正在读取历史告警账本" : "部分历史账本暂不可读"}</p>}
    <Records stateKey={`alerts-${historical ? "closed" : "active"}`} rows={historical ? historyRows : groups}
      filters={filters} label="搜索告警、来源或工单" searchText={row =>
        `${row.title} ${row.source} ${row.work || ""} ${row.items?.map(item => item.label).join(" ") || ""}`}
      onOpen={row => route.open(historical ? "closedAlert" : "alert", row.id)}
      columns={[["告警", row => row.title], ["级别", row => <AlertTag level={row.severity} />], ["来源 / 环节", row => row.source],
        [historical ? "关闭时间" : "告警条目", row => historical ? <When value={row.closedAt} /> : number(row.items.length)],
        ["最近观察", row => <When value={row.at} />]]} empty={historical ? "当前范围无历史记录" : "当前范围无可见告警"} />
  </Panel>;
}

export function AlertDetail({ group, snapshot, route, index }) {
  const monitor = snapshot.stages.find(row => row.id === "monitor")?.monitor;
  const items = group.items || [group];
  return <>
    <Fields items={[["级别", <AlertTag level={group.severity} />], ["来源 / 环节", group.source],
      ["最近观察", <When value={group.at} />], ["关闭时间", group.closedAt && <When value={group.closedAt} />],
      ["处置结果", group.resolution]]} />
    <DetailSection title="影响对象与原始记录">
      {items.map((item, position) => {
        const related = (monitor?.receipts || []).filter(receipt =>
          (item.work && receipt.work === item.work) || (item.flow && receipt.flow === item.flow));
        const content = index.bound(item.work) || (item.flow && index.records.has(item.flow) ? item.flow : null);
        return <div key={item.id || `${item.sourceId || item.label}:${position}`} className="od-detail-block">
          <Fields items={[["影响对象", item.label || item.source || group.source], ["工单", item.work], ["FLOW", item.flow],
            ["首次观察", item.firstAt && <When value={item.firstAt} />], ["最近观察", <When value={item.at} />],
            ["原因代码", <code>{item.code || group.code || group.id}</code>]]} />
          {content && <button className="od-button" type="button" onClick={() => route.open("content", content)}>查看内容链路</button>}
          {related.length > 0 && <ul>{related.map(receipt => <li key={receipt.id}>
            <button className="od-link od-text-button" type="button" onClick={() => route.open("recovery", receipt.id)}>
              {receipt.status} · <When value={receipt.at} /></button>
          </li>)}</ul>}
        </div>;
      })}
    </DetailSection>
  </>;
}

export function RecoveryDetail({ item }) {
  return <Fields items={[["工单 / 对象", item.subject], ["业务环节", item.role], ["处置类型", item.kind],
    ["处置结果", item.status], ["结果原因", item.reason], ["尝试次数", item.attempts], ["记录时间", <When value={item.at} />],
    ["计划复核", item.nextAt && <When value={item.nextAt} />], ["状态码", item.code && <code>{item.code}</code>]]} />;
}
