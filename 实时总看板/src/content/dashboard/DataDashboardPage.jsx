import React from "react";
import { DetailSection, Empty, Fields, Panel, Records, SelectFilter, Tag, When, useReadOnly, useViewState } from "./OperationsUI.jsx";
import { number, platformName } from "./operations-model.mjs";

export const DATA_ROUTE = "#/data-dashboard";
const labelByMetric = {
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
        ? <>{number(metric.metric_value)} {metric.unit}</> : <span title={metric.availability_reason || undefined}>缺失</span>}</dd>
    </div>)}</dl>
  </>;
}

function RestrictedObservation({ state }) {
  const { busy, error, data, refresh } = state;
  const items = data?.items || [];
  const [filter, set] = useViewState("restricted-observation", { window: "" });
  const windows = [...new Set(items.map(item => item.periodLabel).filter(Boolean))];
  const visible = filter.window ? items.filter(item => item.periodLabel === filter.window) : items;
  return <Panel title="小红书受限观察" caption="来源为创作者后台页面可见内容"
    action={<Tag tone="warn">账号绑定未验证 · 独立窗口</Tag>}>
    <p className="od-note">原生字段尚未映射标准指标。页面只显示月日，时区、统计边界及自然/付费范围待核验。各窗口独立展示，数据仅供查阅。</p>
    {error && <p className="od-note od-error" role="status">受限观察记录暂时无法更新{data && "，显示上次成功读取的记录"}。
      <button type="button" className="od-button" onClick={refresh}>重新读取</button></p>}
    {!data && busy && <Empty>正在读取本机受限观察记录</Empty>}
    {data && !items.length && <Empty>{data.databaseExists === false ? "本机尚无受限观察记录库" : "暂无受限观察记录"}</Empty>}
    {windows.length > 0 && <div className="od-toolbar">
      <SelectFilter label="原生统计窗口" value={filter.window} options={[["", "显示各窗口"], ...windows.map(window => [window, window])]}
        onChange={window => set({ window })} />
      <button type="button" className="od-button" disabled={busy} onClick={refresh}>刷新观察记录</button>
    </div>}
    <div className="od-observation-grid">{visible.map((item, index) =>
      <article className="od-observation" key={`${item.periodLabel}:${item.accountId}:${index}`}>
        <header><h3>{item.periodLabel || "观察窗口"}</h3><span>{item.windowDisplay || "日期未标注"}</span></header>
        <p className="od-meta">{item.accountId || "账号未标注"} · 采集于 <When value={item.capturedAt} /> · 北京时间</p>
        <dl className="od-metrics-fields" data-reviewed-rows>
          {(item.metrics || []).map((metric, position) => <div key={`${metric.name}:${position}`}>
            <dt>{metric.name || "未命名字段"}</dt>
            <dd>{metric.available === false ? metric.reason || "未读取" : metric.value ?? "—"}</dd>
          </div>)}
        </dl>
        {item.notice && <details className="od-observation-source"><summary>原始口径备注</summary><p>{item.notice}</p></details>}
      </article>)}</div>
  </Panel>;
}

function pickOptions(rows, field, label = value => value) {
  return [["", "全部"], ...[...new Set(rows.map(row => row[field]).filter(Boolean))].sort().map(value => [value, label(value)])];
}

export function DataDashboardPage({ route, index, snapshot, authorized }) {
  const observations = useReadOnly(route.tab === "account" ? "/api/dashboard/xhs-observations" : null, { interval: 15000 });
  const all = authorized.data?.items || [];
  const stage = name => snapshot.stages.find(row => row.id === name);
  if (route.tab === "review" || route.tab === "changes") {
    const bot = stage(route.tab === "review" ? "metrics" : "optimize");
    return <Panel title={route.tab === "review" ? "运营复盘" : "优化记录"}>
      <Empty>{bot?.business || "暂无可核对的复盘及策略记录"}</Empty>
      {bot?.workHistory?.length > 0 && <div className="od-note">
        <span>查看对应环节的实际执行记录</span><button type="button" className="od-button" onClick={() => route.open("bot", bot.id)}>
          查看 {bot.title}</button>
      </div>}
    </Panel>;
  }
  const isAccount = route.tab === "account";
  const rows = all.filter(row => row.object_type === (isAccount ? "ACCOUNT" : "CONTENT")).map(row => {
    const content = index.records.get(index.jobKeys.get(row.publish_job_id));
    return { ...row, id: row.snapshot_ref, title: isAccount ? row.account_id : content?.title || row.object_id, at: row.captured_at };
  });
  const filters = [["platform", "平台", platformName], ["account_id", "账号"], ["target_window", "统计窗口"]]
    .map(([id, label, presentation]) => ({ id, label, options: pickOptions(rows, id, presentation), match: (row, value) => row[id] === value }));
  return <div className="od-stack">
    <Panel title={isAccount ? "正式账号指标" : "正式作品指标"} caption="按授权快照与原统计窗口查看">
      {rows.length ? <Records stateKey={`formal-${route.tab}`} rows={rows} filters={filters}
        label={isAccount ? "搜索账号" : "搜索作品或账号"}
        searchText={row => `${row.title} ${row.account_id}`} onOpen={row => route.open("metric", row.snapshot_ref)}
        columns={[["名称", row => row.title], ["平台 / 账号", row => `${platformName(row.platform)} · ${row.account_id}`],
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
