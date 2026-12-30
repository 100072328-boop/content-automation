import React, { useLayoutEffect, useMemo, useRef, useState } from "react";
import { VisualIcon as Icon } from "./Visuals.jsx";
import { ContentCenter, ContentDetail, SignalDetail } from "./ContentCenter.jsx";
import { DataDashboardPage, MetricDetail, OptimizationDetail, ReviewDetail } from "./DataDashboardPage.jsx";
import { AlertDetail, BotDetail, BotWorkbench, MonitorCenter, OverviewPage, RecoveryDetail, alertGroups } from "./OperationsPages.jsx";
import { JobDetail, PublishingCenter, SelectionDetail } from "./PublishingCenter.jsx";
import { RecoveryProgress } from "./OperatingUpgrade.jsx";
import { Drawer, Empty, Fields, Link, Panel, Tabs, Tag, When, sections, useReadOnly, useRoute, useViewState } from "./OperationsUI.jsx";
import { ProjectControls } from "./ProjectControls.jsx";
import { IssueDetails, issueKey } from "./WeeklyIssuePanel.jsx";
import { contentIndex, dateKey, stamp } from "./operations-model.mjs";
import yosoaiMark from "./yosoai-approved-mark-reverse.png";
import "./dashboard.css";

const controlLabels = {
  running: ["项目运行中", "good"], pausing: ["项目暂停中", "warn"], paused: ["项目已暂停", "warn"],
  resetting: ["项目重置中", "warn"], reset_failed: ["项目重置未完成", "bad"],
};
const overviewEndpoint = "/api/dashboard/overview";
const validateOverview = data => Array.isArray(data.stages) && typeof data.generatedAt === "string";

function Sidebar({ route, collapsed, onCollapse }) {
  return <aside className="od-sidebar">
    <div className="od-brand">
      <img src={yosoaiMark} width="32" height="32" alt="远朔科技 Logo" />
      <span><strong>远朔科技</strong><small>内容运营工作台</small></span>
    </div>
    <nav className="od-nav" aria-label="工作台导航">
      {sections.filter(section => section[0] !== "settings").map(([id, label, icon]) =>
        <Link key={id} page={id} className={`od-nav-item ${route.page === id ? "selected" : ""}`}
          current={route.page === id}>
          <Icon name={icon} size={17} /><span>{label}</span><i aria-hidden="true" />
        </Link>)}
    </nav>
    <div className="od-sidebar-foot">
      <nav aria-label="项目管理入口"><Link page="settings" current={route.page === "settings"} className={`od-nav-item ${route.page === "settings" ? "selected" : ""}`}>
        <Icon name="settings" size={17} /><span>项目设置</span><i aria-hidden="true" />
      </Link></nav>
      <button className="od-nav-item od-collapse" type="button" onClick={onCollapse} aria-label={collapsed ? "展开侧栏" : "折叠侧栏"}
        aria-expanded={!collapsed}>
        <Icon name={collapsed ? "chevronRight" : "chevronLeft"} /><span>折叠侧栏</span>
      </button>
    </div>
  </aside>;
}

function Topbar({ snapshot, resource, authorized, monitoring, insight }) {
  const [control, tone] = controlLabels[snapshot?.control?.mode] || ["项目状态待核实", "muted"];
  const outage = snapshot?.sources?.some(source => ["offline", "unavailable"].includes(source.state));
  const connection = resource.error ? "连接中断" : !snapshot ? "正在连接" : outage ? "部分来源中断" : "数据已连接";
  function refresh() {
    resource.refresh();
    authorized.refresh();
    monitoring.refresh();
    insight.refresh();
  }
  return <header className="od-topbar">
    <div className="od-project" title={snapshot?.project}>AI 科技 B 端试点</div>
    <div className="od-topbar-status">
      <Tag tone={tone} dot>{control}</Tag>
      <Tag tone={resource.error ? "bad" : outage ? "warn" : snapshot ? "good" : "muted"} dot>{connection}</Tag>
      <span className="od-update" title="北京时间">更新于 {stamp(snapshot?.generatedAt, false)}</span>
      <button type="button" className="od-button od-refresh" onClick={refresh} disabled={resource.busy} aria-label="立即刷新">
        <Icon name="refresh" size={14} /><span>刷新</span>
      </button>
    </div>
  </header>;
}

function ProjectSettings({ snapshot, resource }) {
  const [label, tone] = controlLabels[snapshot?.control?.mode] || ["状态待核实"];
  return <div className="od-stack">
    <Panel title="项目状态" action={<Tag tone={tone} dot>{label}</Tag>}>
      <Fields items={[["项目", "AI 科技 B 端试点"], ["项目标识", snapshot.project],
        ["状态变更", <When value={snapshot.control?.changedAt} />],
        ["上次重置", <When value={snapshot.control?.lastResetAt} />]]} />
    </Panel>
    <Panel title="运行管理" caption="操作前须验证管理密码。重置前会显示数据清空范围。">
      <ProjectControls control={snapshot.control} unavailable={resource.error}
        onApplied={control => resource.applyData(previous => ({ ...previous, control }))} />
    </Panel>
  </div>;
}

function DrawerContent({ route, snapshot, index, monitor, authorized, learning, insight }) {
  const kind = route.params.get("detail");
  const id = route.params.get("id");
  const retained = useRef(null);
  if (!kind || !id || !snapshot) return null;

  let data;
  let title;
  let subtitle;
  let body;
  if (kind === "content") {
    data = index.records.get(id);
    subtitle = "内容全链路";
  } else if (kind === "bot") {
    data = snapshot.stages.find(row => row.id === id);
    subtitle = "工作环节";
  } else if (kind === "signal") {
    title = `线索 #${id}`;
    subtitle = "原始线索";
    body = <SignalDetail id={id} />;
  } else if (kind === "weekly") {
    data = snapshot.wechatWeekly?.issues?.find(issue => issueKey(issue) === id);
    subtitle = "公众号周刊";
  } else if (kind === "alert") {
    data = alertGroups(snapshot).find(row => row.id === id);
    subtitle = "当前告警";
  } else if (kind === "closedAlert") {
    data = [...(monitor.data?.collectorHistory || []), ...(monitor.data?.monitorHistory || [])].find(row => row.id === id);
    subtitle = "已关闭告警";
  } else if (kind === "recovery") {
    data = snapshot.stages.find(row => row.id === "monitor")?.monitor?.receipts?.find(item => item.id === id);
    subtitle = "处置回执";
  } else if (kind === "source") {
    data = monitor.data?.health?.find(row => row.source_id === id);
    subtitle = "采集来源";
  } else if (kind === "log") {
    data = snapshot.events.find(row => row.id === id);
    subtitle = "运行记录";
  } else if (kind === "selection") {
    title = id;
    subtitle = "自动精选";
    body = <SelectionDetail work={id} selection={snapshot.stages.find(row => row.id === "publish")?.dailySelection} />;
  } else if (kind === "publication") {
    data = snapshot.stages.find(row => row.id === "publish")?.publicationHistory?.find(job => job.job_id === id);
    title = data?.title || id;
    subtitle = "发布与异常处置";
  } else if (kind === "review") {
    data = learning.data?.reviews?.find(item => item.id === id);
    subtitle = "运营复盘";
  } else if (kind === "optimization") {
    data = [...(learning.data?.strategies || []), ...(learning.data?.methods || [])].find(item => item.version === id);
    subtitle = "优化记录";
  } else if (kind === "metric") {
    data = authorized.data?.items?.find(item => item.snapshot_ref === id);
    subtitle = "统计快照";
  }
  const live = Boolean(data);
  if (data) retained.current = { kind, id, data };
  else if (retained.current?.kind === kind && retained.current?.id === id) data = retained.current.data;

  if (data) {
    title ||= data.title || data.subject || data.source || data.issue_id || data.account_id || data.period || data.version;
    if (kind === "content") body = <ContentDetail row={data}
      previewFirst={route.page === "content" && ["articles", "videos"].includes(route.tab)} />;
    if (kind === "bot") body = <BotDetail row={data} snapshot={snapshot} route={route} insight={insight} />;
    if (kind === "weekly") body = <IssueDetails issue={data} />;
    if (kind === "alert" || kind === "closedAlert") body = <AlertDetail group={data} snapshot={snapshot} route={route} index={index} />;
    if (kind === "recovery") body = <RecoveryDetail item={data} />;
    if (kind === "source") body = <Fields items={[["来源", data.source], ["标识", data.source_id], ["状态", data.status],
      ["最近检查", <When value={data.last_checked_at} />], ["最近成功", <When value={data.last_success_at} />],
      ["连续失败", data.consecutive_failures], ["原始错误码", data.error_code]]} />;
    if (kind === "log") body = <Fields items={[["时间", <When value={data.at} />], ["结果", data.detail], ["环节", data.stage]]} />;
    if (kind === "review") body = <ReviewDetail row={data} />;
    if (kind === "optimization") body = <OptimizationDetail row={data} />;
    if (kind === "publication") {
      const content = index.jobKeys.get(id);
      body = <><JobDetail job={data} /><RecoveryProgress job={data} route={route} at={snapshot.generatedAt} />
        {content && <button className="od-button" type="button" onClick={() => route.open("content", content)}>查看内容与质检</button>}</>;
    }
    if (kind === "metric") {
      const contentId = index.metricKeys.get(data.snapshot_ref);
      body = <MetricDetail item={data} onContent={contentId ? () => route.open("content", contentId) : undefined} />;
    }
  }

  return <Drawer key={`${kind}:${id}`} title={title || "记录详情"} subtitle={subtitle} onClose={route.close}>
    {!live && data && <p className="od-note" role="status">记录已退出当前查询范围，显示上次读取的详情。</p>}
    {body || <Empty>{monitor.busy || authorized.busy || learning.busy ? "正在读取详细记录" : "当前回执中没有这条记录"}</Empty>}
  </Drawer>;
}

export function DashboardContent() {
  const route = useRoute();
  const [view, setView] = useViewState("operating-period", { period: "today" });
  const period = view.period;
  const setPeriod = period => setView({ period });
  const resource = useReadOnly(overviewEndpoint, { interval: 5000, validate: validateOverview });
  const snapshot = resource.data;
  const monitoring = useReadOnly(route.page === "monitoring" || ["closedAlert", "source"].includes(route.params.get("detail"))
    ? "/api/dashboard/monitor-details" : null, { interval: 30000 });
  const authorized = useReadOnly(route.page === "analytics" ||
    ["content", "metric"].includes(route.params.get("detail")) ? "/api/dashboard/authorized-metrics" : null, { interval: 30000 });
  const learning = useReadOnly((route.page === "analytics" && ["review", "changes"].includes(route.tab)) ||
    ["review", "optimization"].includes(route.params.get("detail"))
    ? "/api/dashboard/learning-records" : null, { interval: 30000 });
  const insight = useReadOnly(["overview", "publishing"].includes(route.page) ||
    route.page === "bots" && route.params.get("view") === "usage"
    ? `/api/dashboard/operating-insights?period=${period}` : null, { interval: 45000 });
  const index = useMemo(() => contentIndex(snapshot, authorized.data?.items), [snapshot, authorized.data]);
  const [collapsed, setCollapsed] = useState(() => window.innerWidth < 880);
  const scroll = useRef(null);
  const savedScroll = useRef({});
  const viewKey = `${route.page}/${route.tab || ""}/${route.params.get("status") || route.params.get("business") || ""}`;

  useLayoutEffect(() => {
    if (!scroll.current) return;
    scroll.current.scrollTop = savedScroll.current[viewKey] || 0;
  }, [viewKey]);

  const common = { snapshot, route, index, authorized, learning, insight, period, setPeriod };
  return <div className="ops-dashboard od-shell notranslate" lang="zh-CN" translate="no" data-dashboard-layout="viewport"
    data-collapsed={collapsed}>
    <Sidebar route={route} collapsed={collapsed} onCollapse={() => setCollapsed(value => !value)} />
    <div className="od-workspace">
      <Topbar snapshot={snapshot} resource={resource} authorized={authorized} monitoring={monitoring} insight={insight} />
      <div className="od-scroll" ref={scroll} onScroll={event => { savedScroll.current[viewKey] = event.currentTarget.scrollTop; }}>
        <div className="od-page">
          <header className="od-page-head"><h1>{route.label}</h1>
            {route.page === "overview" && <span>{dateKey(snapshot?.generatedAt) || "—"} · 北京时间</span>}
          </header>
          <Tabs route={route} />
          {resource.error && <div className="od-note od-error" role="status">
            {snapshot ? "实时更新中断，当前显示上次成功读取的记录。" : "暂时无法连接本机看板数据服务。"}
            <button className="od-button" type="button" onClick={resource.refresh}>重新读取</button>
          </div>}
          {snapshot ? <div key={viewKey}>
            {route.page === "overview" && <OverviewPage {...common} />}
            {route.page === "content" && <ContentCenter {...common} />}
            {route.page === "publishing" && <PublishingCenter {...common} />}
            {route.page === "analytics" && <DataDashboardPage {...common} />}
            {route.page === "bots" && <BotWorkbench {...common} />}
            {route.page === "monitoring" && <MonitorCenter {...common} checks={resource.checks} detail={monitoring} />}
            {route.page === "settings" && <ProjectSettings snapshot={snapshot} resource={resource} />}
          </div> : !resource.error && <Empty>正在连接内容运营数据</Empty>}
        </div>
      </div>
    </div>
    <DrawerContent key={route.params.has("detail") ? "drawer-open" : "drawer-closed"} {...common} monitor={monitoring} />
  </div>;
}
