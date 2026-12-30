import { PlatformLogo } from "./Visuals.jsx";
import React from "react";
import { DetailSection, Empty, Fields, Panel, RecordTable, Records, SelectFilter, Tag, When, useReadOnly, useViewState } from "./OperationsUI.jsx";
import { dateKey, number, platformName } from "./operations-model.mjs";

export const DATA_ROUTE = "#/data-dashboard";
const availabilityLabels = {
  NOT_YET_DUE: ["等待统计窗口", "warn"], PENDING_SOURCE: ["等待数据源", "warn"],
  MISSING: ["缺数据", "muted"], NOT_AUTHORIZED: ["未授权", "muted"],
  NOT_SUPPORTED: ["平台不支持", "muted"], NOT_APPLICABLE: ["不适用", "muted"], INVALID: ["待核实", "bad"],
};
const labelByMetric = {
  content_impression: "曝光", content_view: "查看", content_read: "阅读", content_ctr: "点击率",
  read_completion_rate: "阅读完成率", video_completion_rate: "完播率",
  impressions: "曝光", views: "阅读 / 播放", reads: "阅读", ctr: "点击率", click_rate: "点击率",
  interactions: "互动", likes: "点赞", comments: "评论", favorites: "收藏", shares: "分享",
  new_followers: "涨粉", completion_rate: "完播率",
};

export function MetricsFields({ item }) {
  return <>
    <Fields items={[["平台 / 账号", `${platformName(item.platform)} · ${item.account_id}`],
      ["采集来源", item.source_id || "授权导出"], ["统计窗口", item.target_window],
      ["起止", <><When value={item.window_start} /> 至 <When value={item.window_end} /></>],
      ["采集时间", <When value={item.captured_at} />], ["平台时区", item.platform_timezone],
      ["流量口径", item.organic_paid_scope]]} />
    <dl className="od-metrics-fields">{(item.metrics || []).map((metric, position) => <div key={`${metric.metric_key}:${position}`}>
      <dt>{labelByMetric[metric.metric_key] || metric.metric_name_native || metric.metric_key || "指标"}</dt>
      <dd>{metric.availability_status === "AVAILABLE" && metric.metric_value != null
        ? <>{number(metric.metric_value)} {metric.unit}</> : <span title={metric.availability_reason || undefined}><Tag tone={availabilityLabels[metric.availability_status]?.[1] || "muted"}>{availabilityLabels[metric.availability_status]?.[0] || "待核实"}</Tag></span>}</dd>
    </div>)}</dl>
  </>;
}

function RestrictedObservation({ state }) {
  const { busy, error, data, refresh } = state;
  const items = data?.items || [];
  const [filter, set] = useViewState("restricted-observation", { window: "" });
  const windows = [...new Set(items.map(item => item.periodLabel).filter(Boolean))];
  const visible = filter.window ? items.filter(item => item.periodLabel === filter.window) : items;
  const populated = visible.filter(item => item.metrics?.length);
  const missing = visible.filter(item => !item.metrics?.length);
  return <Panel title="小红书受限观察" caption="来源为创作者后台页面可见内容"
    action={<Tag tone="warn">账号绑定未验证 · 独立窗口</Tag>}>
    <details className="od-disclosure"><summary>查看受限数据口径</summary><p>原生字段尚未映射标准指标。页面只显示月日，时区、统计边界及自然/付费范围待核验。各窗口独立展示，数据仅供查阅。</p></details>
    {error && <p className="od-note od-error" role="status">受限观察记录暂时无法更新{data && "，显示上次成功读取的记录"}。
      <button type="button" className="od-button" onClick={refresh}>重新读取</button></p>}
    {!data && busy && <Empty>正在读取本机受限观察记录</Empty>}
    {data && !items.length && <Empty>{data.databaseExists === false ? "本机尚无受限观察记录库" : "暂无受限观察记录"}</Empty>}
    {windows.length > 0 && <div className="od-toolbar">
      <SelectFilter label="原生统计窗口" value={filter.window} options={[["", "显示各窗口"], ...windows.map(window => [window, window])]}
        onChange={window => set({ window })} />
      <button type="button" className="od-button" disabled={busy} onClick={refresh}>刷新观察记录</button>
    </div>}
    <div className="od-observation-grid">{populated.map((item, index) =>
      <article className="od-observation" key={`${item.periodLabel}:${item.accountId}:${index}`}>
        <header><h3 className="od-icon-label"><PlatformLogo platform="xiaohongshu" size={20}/>{item.periodLabel || "观察窗口"}</h3><span>{item.windowDisplay || "日期未标注"}</span></header>
        <p className="od-meta">{item.accountId || "账号未标注"} · 采集于 <When value={item.capturedAt} /> · 北京时间</p>
        <dl className="od-metrics-fields" data-reviewed-rows>
          {(item.metrics || []).map((metric, position) => <div key={`${metric.name}:${position}`}>
            <dt>{metric.name || "未命名字段"}</dt>
            <dd>{metric.available === false ? metric.reason || "未读取" : metric.value ?? "缺数据"}</dd>
          </div>)}
        </dl>
        {item.notice && <details className="od-observation-source"><summary>原始口径备注</summary><p>{item.notice}</p></details>}
      </article>)}</div>
    {missing.length > 0 && <details className="od-disclosure"><summary>未读取到指标的观察记录 · {missing.length} 条</summary>
      {missing.map((item, index) => <div className="od-observation" key={index}>
        <h3 className="od-icon-label"><PlatformLogo platform="xiaohongshu" size={20}/>{item.periodLabel || "观察窗口"} · {item.accountId || "账号未标注"}</h3>
        <p className="od-meta">{item.windowDisplay || "日期未标注"} · 采集于 <When value={item.capturedAt} /></p>
        <Tag tone="muted">缺数据</Tag>{item.notice && <p>{item.notice}</p>}
      </div>)}
    </details>}
  </Panel>;
}

function pickOptions(rows, field, label = value => value) {
  return [["", "全部"], ...[...new Set(rows.map(row => row[field]).filter(Boolean))].sort().map(value => [value, label(value)])];
}

const cycles = { daily: "日度", weekly: "周度", monthly: "月度" };
const optimizationLabels = { active: "已生效", trial: "试运行", rolled_back: "已回滚" };
const actions = {
  shadow: "影子评估", confirmed: "已确认", rolled_back: "已回滚", continue_trial: "继续试运行",
  trial_started: "试运行已开始", insufficient_evidence_or_no_change: "证据不足或无需调整",
  previously_evaluated: "该版本已评估",
};

const evaluationReasons = {
  matched_samples_pending: "等待足够的同口径作品", nonnegative_change: "观察到的相对表现未下降",
  negative_change: "可比作品的相对表现下降", insufficient_samples_at_deadline: "观察期结束，样本仍不足",
};

export function ReviewDetail({ row }) {
  return <><DetailSection title="选题回看范围">
    <Fields items={[["周期", cycles[row.cycle]], ["统计期", row.period], ["生成时间", <When value={row.at} />],
      ["关联选题", row.linked], ["可比样本", row.comparable], ["策略版本", row.strategy],
      ["评估结论", actions[row.action] || "观察中"], ["试验匹配样本", row.trial?.matched_trial_posts],
      ["相对表现中位变化", row.trial?.median_change], ["评估依据", evaluationReasons[row.trial?.reason]],
      ["前版", row.trial?.parent], ["所需匹配样本", row.trial?.required_trial_posts],
      ["观察开始", row.trial?.started_at && <When value={row.trial.started_at} />],
      ["观察截止", row.trial?.deadline && <When value={row.trial.deadline} />],
      ["出版效果归因", "关联观察，标题、封面、正文、制作及分发影响需结合各自证据核对"]]} />
  </DetailSection>
    {!!row.outcomes?.length && <DetailSection title="关联作品与真实效果"><RecordTable rows={row.outcomes.map(item => ({ ...item, id: `${item.flow}:${item.snapshot}` }))}
      columns={[["内容标识", item => item.flow], ["账号与形式", item => item.profile],
        ["窗口", item => item.window], ["相对表现", item => number(item.effect)], ["授权快照", item => item.snapshot]]} /></DetailSection>}
    {!!row.patterns?.length && <DetailSection title="可比选题表现"><RecordTable rows={row.patterns.map(item => ({ ...item, id: `${item.profile}:${item.window}:${item.kind}` }))}
      columns={[["账号与形式", item => item.profile], ["窗口", item => item.window], ["方向", item => item.kind],
        ["样本数", item => item.samples], ["相对表现", item => number(item.relative_response)]]} /></DetailSection>}
  </>;
}

export function OptimizationDetail({ row }) {
  return <DetailSection title="方法或策略版本">
    <Fields items={[["版本", row.version], ["上版", row.parent], ["环节", row.role || "选题管理"],
      ["登记时间", <When value={row.at || row.created_at} />], ["状态", row.state ? optimizationLabels[row.state] : row.active ? "当前方法" : "历史方法"],
      ["盲评案例数", row.cases], ["评估题集版本", row.fixture], ["适用范围", row.scope], ["评估边界", row.limitations]]} />
    {row.method && <p>{row.method}</p>}
    {row.shifts && <RecordTable rows={Object.entries(row.shifts).map(([id, shifts]) => ({ id, shifts }))} columns={[
      ["账号与形式", item => item.id], ["方向调整", item =>
        Object.entries(item.shifts).map(([kind, shift]) => `${kind} ${number(shift)}`).join(" · ")],
    ]} />}
  </DetailSection>;
}

function LearningRecords({ route, learning, snapshot }) {
  const review = route.tab === "review";
  const model = learning.data;
  const stages = Object.fromEntries(snapshot.stages.map(row => [row.id, row]));
  const rows = (review ? model?.reviews || [] : [...(model?.strategies || []), ...(model?.methods || [])].map(row => ({
    ...row, id: row.version, at: row.created_at || row.at,
  }))).map(row => ({ ...row, title: review ? `${cycles[row.cycle] || row.cycle} · ${row.period}` : row.method || row.version }));
  return <div className="od-stack"><Panel title={review ? "运营复盘" : "优化记录"} caption={review ? "选题运营回看 · 同口径可比样本"
    : "选题策略和策划、图文方法版本"}>
    {rows.length ? <Records stateKey={`data-learning-${route.tab}`} rows={rows}
      label={review ? "搜索复盘周期或策略版本" : "搜索版本或方法"}
      searchText={row => `${row.title} ${row.strategy || row.version || ""}`}
      onOpen={row => route.open(review ? "review" : "optimization", row.id)}
      columns={review ? [["复盘周期", row => row.title], ["关联选题", row => number(row.linked)],
        ["可比样本", row => number(row.comparable)], ["状态", row => actions[row.action] || (row.comparable ? "已有样本" : "观察中")],
        ["记录时间", row => <When value={row.at} />]] : [["版本 / 方法", row => row.title],
        ["环节", row => ({ C02: "策划", C03: "图文制作" })[row.role] || "选题管理"],
        ["状态", row => <Tag tone={row.active || row.state === "active" ? "good" : "muted"}>
          {optimizationLabels[row.state] || (row.active ? "当前方法" : "历史方法")}</Tag>],
        ["记录时间", row => <When value={row.at} />]]} />
      : <Empty error={learning.error} retry={learning.error && learning.refresh}>
        {learning.busy ? "正在读取本机账本" : learning.error ? "现有复盘与优化账本暂不可读" : "当前无可读复盘或策略版本"}
      </Empty>}
    <div className="od-note"><span>{review ? `授权指标：${stages.metrics?.business || "待核实"}` :
      `平台策略回写：${stages.optimize?.business || "待核实"}`}</span></div>
  </Panel>
    {!review && <Panel title="最近学习到的内容" caption="候选经验与实际生效版本分别记录">
      <RecordTable rows={model?.cases || []} empty={learning.busy ? "正在读取案例账本" : "暂无可读案例"}
        columns={[["案例", row => <><strong>{row.source_title || "内部案例"}</strong><small>{row.role}</small></>],
          ["发现与方法", row => <>{row.weakness || "问题待记录"}{row.method && <small>{row.method}</small>}</>],
          ["业务效果", row => row.effect_evidence || "尚待验证"], ["收录", row => <When value={row.at} />]]} />
    </Panel>}
  </div>;
}

export function DataDashboardPage({ route, index, snapshot, authorized, learning }) {
  const observations = useReadOnly(route.tab === "account" ? "/api/dashboard/xhs-observations" : null, { interval: 15000 });
  const all = authorized.data?.items || [];
  if (route.tab === "review" || route.tab === "changes") return <LearningRecords route={route} learning={learning} snapshot={snapshot} />;
  const isAccount = route.tab === "account";
  const rows = all.filter(row => row.object_type === (isAccount ? "ACCOUNT" : "CONTENT")).map(row => {
    const content = index.records.get(index.metricKeys.get(row.snapshot_ref));
    return { ...row, windowEnd: dateKey(row.window_end), id: row.snapshot_ref, title: isAccount ? row.account_id : content?.title || row.object_id, at: row.captured_at };
  });
  const filters = [["platform", "平台", platformName], ["account_id", "账号"], ["target_window", "统计窗口"], ["windowEnd", "窗口截止日期"]]
    .map(([id, label, presentation]) => ({ id, label, options: pickOptions(rows, id, presentation), match: (row, value) => row[id] === value }));
  return <div className="od-stack">
    <Panel title={isAccount ? "正式账号指标" : "正式作品指标"} caption="按授权快照与原统计窗口查看">
      {rows.length ? <Records stateKey={`formal-${route.tab}`} rows={rows} filters={filters}
        label={isAccount ? "搜索账号" : "搜索作品或账号"}
        searchText={row => `${row.title} ${row.account_id}`} onOpen={row => route.open("metric", row.snapshot_ref)}
        columns={[["名称", row => row.title], ["平台 / 账号", row => <span className="od-icon-label"><PlatformLogo platform={row.platform} size={21}/>{platformName(row.platform)} · {row.account_id}</span>],
          ["统计窗口", row => row.target_window], ["截止时间", row => <When value={row.window_end} />],
          ["采集时间", row => <When value={row.captured_at} />]]} />
        : <Empty error={authorized.error} retry={authorized.error && authorized.refresh}>{authorized.error ? "授权指标账本暂不可读"
          : authorized.busy && !authorized.data ? "正在读取授权指标" : authorized.data?.connected
            ? "当前暂无完整且窗口核验通过的授权指标" : "官方授权指标尚未接入"}</Empty>}
    </Panel>
    {isAccount && <RestrictedObservation state={observations} />}
  </div>;
}

export function MetricDetail({ item, onContent }) {
  return <DetailSection title="授权统计快照">
    <MetricsFields item={item} />
    {onContent && <button type="button" className="od-button" onClick={onContent}>查看作品全链路</button>}
  </DetailSection>;
}
