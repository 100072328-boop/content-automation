import React, { useCallback, useEffect, useRef, useState } from "react";
import yosoaiMark from "./yosoai-approved-mark-reverse.png";
import "./dashboard.css";

export const DATA_ROUTE = "#/data-dashboard";
const OVERVIEW_ROUTE = "#/overview";

const time = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
});
const day = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
});
const count = value => value == null ? "—" : Number(value).toLocaleString("zh-CN");
const stamp = (value, formatter = time) => value ? formatter.format(new Date(value)) : "—";
const STATES = {
  ok: "正常", idle: "待命", running: "执行中", waiting: "待处理", offline: "离线",
  missing: "未匹配", unknown: "状态未知", unavailable: "读取中断", attention: "需关注",
  paused: "已暂停",
};

function useObservations() {
  const [state, setState] = useState({ loading: true, error: false, data: null });
  const ongoing = /** @type {import("react").MutableRefObject<AbortController | null>} */ (useRef(null));

  const load = useCallback(async () => {
    if (ongoing.current) return;
    const request = new AbortController();
    ongoing.current = request;
    const timer = setTimeout(() => request.abort("timeout"), 6500);
    try {
      const response = await fetch("/api/dashboard/xhs-observations", { cache: "no-store", signal: request.signal });
      if (!response.ok) throw new Error("unavailable");
      const payload = await response.json();
      if (!Array.isArray(payload.items)) throw new Error("invalid");
      if (ongoing.current === request) setState({ loading: false, error: false, data: payload });
    } catch {
      if (ongoing.current === request) setState(previous => ({ ...previous, loading: false, error: true }));
    } finally {
      clearTimeout(timer);
      if (ongoing.current === request) ongoing.current = null;
    }
  }, []);

  useEffect(() => {
    load();
    const timer = setInterval(load, 15000);
    return () => {
      clearInterval(timer);
      const request = ongoing.current;
      ongoing.current = null;
      request?.abort();
    };
  }, [load]);

  return { ...state, reload: load };
}

function HealthPill({ state }) {
  return <span className={`ops-data-pill ${state}`}>{STATES[state] || state}</span>;
}

function KpiCard({ title, value, suffix = "", note = "", tone = "" }) {
  return <div className={`ops-data-kpi ${tone}`}>
    <div className="ops-data-kpi-label"><i aria-hidden="true" />{title}</div>
    <div className="ops-data-kpi-value">{value}{suffix && <small>{suffix}</small>}</div>
    {note && <div className="ops-data-kpi-note">{note}</div>}
  </div>;
}

function KpiStrip({ value }) {
  const metrics = value?.metrics || {};
  const totals = value?.totals || {};
  return <section className="ops-data-kpis" aria-label="运行指标概览">
    <KpiCard title="执行中环节" value={count(metrics.running)} tone="mint" note={value ? "Harness 实时状态" : "等待运行状态"} />
    <KpiCard title="Harness 待处理" value={count(metrics.waiting)} tone="amber"
      note={metrics.businessWaiting != null ? `另有业务待处理 ${count(metrics.businessWaiting)} 项` : "等待运行状态"} />
    <KpiCard title="有效选题" value={count(metrics.topicCount)} suffix={metrics.topicCapacity != null ? ` / ${count(metrics.topicCapacity)}` : ""}
      tone="violet" note="当前有效题池" />
    <KpiCard title="已匹配机器人" value={count(metrics.registered)} suffix={metrics.planned != null ? ` / ${count(metrics.planned)}` : ""}
      note="已登记 / 计划登记" />
    <KpiCard title="采集成功" value={count(totals.success)} tone="mint" note="近 24 小时提交" />
    <KpiCard title="采集失败" value={count(totals.failed)} tone="red" note="近 24 小时提交" />
    <KpiCard title="采集告警" value={count(metrics.collectorAlerts)} tone="amber" note="当前未关闭告警" />
  </section>;
}

function TrendPanel({ trend, totals }) {
  const points = Array.isArray(trend) ? trend : [];
  const largest = Math.max(1, ...points.map(point => (point.success || 0) + (point.failed || 0) + (point.other || 0)));
  const scale = Math.max(4, Math.ceil(largest / 4) * 4);
  const label = point => `${stamp(point.at, day)} 起，成功 ${point.success || 0}，失败 ${point.failed || 0}${point.other ? `，其他 ${point.other}` : ""}`;
  const ticks = points.filter((_, index) => index % 3 === 0);
  return <section className="ops-data-panel" aria-label="采集趋势">
    <div className="ops-data-panel-head"><h2>采集趋势 · 近 24 小时</h2><span>每柱 2 小时</span></div>
    {points.length ? <>
      <div className="ops-data-trend-summary">
        <span><i className="success" aria-hidden="true" />成功<b>{count(totals?.success ?? 0)}</b></span>
        <span><i className="failed" aria-hidden="true" />失败<b>{count(totals?.failed ?? 0)}</b></span>
        {(totals?.other ?? 0) > 0 && <span><i className="other" aria-hidden="true" />其他<b>{count(totals.other)}</b></span>}
      </div>
      <div className="ops-data-chart" data-reviewed-rows>
        <div className="ops-data-axis" aria-hidden="true">
          {[scale, scale * .75, scale * .5, scale * .25, 0].map(value => <span key={value}>{value}</span>)}
        </div>
        <ol className="ops-data-bars" aria-label="每两小时采集成功、失败和其他数量">
          {points.map(point => <li key={point.at} className="ops-data-bar" title={label(point)} aria-label={label(point)}>
            <span className="ops-data-stack" aria-hidden="true">
              {["success", "failed", "other"].map(state => <i key={state} className={state}
                style={{ height: `${(point[state] || 0) * 100 / scale}%` }} />)}
            </span>
          </li>)}
        </ol>
      </div>
      <div className="ops-data-times" aria-hidden="true">
        {ticks.map(point => <time dateTime={point.at} key={point.at}>{stamp(point.at, day)}</time>)}
      </div>
    </> : <p className="ops-empty">暂无近 24 小时采集运行记录</p>}
  </section>;
}

function StagesPanel({ stages }) {
  const rows = Array.isArray(stages) ? stages : [];
  return <section className="ops-data-panel" aria-label="环节运行状态">
    <div className="ops-data-panel-head"><h2>环节运行状态</h2><span>{rows.length ? `${rows.length} 个环节` : "等待读取"}</span></div>
    {rows.length ? <ul className="ops-data-stages" data-reviewed-rows>
      {rows.map(row => <li key={row.id} className="ops-data-stage">
        <div className="ops-data-stage-head">
          <strong>{row.title}</strong>
          <HealthPill state={row.state} />
        </div>
        <small>{row.bot || "Harness 名单未匹配"}</small>
        <p>{row.business || "暂无业务结果记录"}</p>
        <time dateTime={row.businessAt || undefined}>{row.businessAt ? `结果时间 ${stamp(row.businessAt, day)}` : "暂无结果时间"}</time>
      </li>)}
    </ul> : <p className="ops-empty">正在读取项目运行状态</p>}
  </section>;
}

function RestrictedObservation({ state }) {
  const { loading, error, data, reload } = state;
  const items = data?.items || [];
  return <section className="ops-data-panel ops-data-restricted" aria-label="小红书受限观察">
    <div className="ops-data-restricted-head">
      <h2>小红书受限观察</h2>
      <span className="ops-data-badge">受限证据 · 不可比较</span>
      <span className="ops-data-badge neutral">非官方授权接口 / 非授权导出 / 非生产快照</span>
      {error && <button type="button" className="ops-text-button ops-data-retry" onClick={reload}>重新读取</button>}
    </div>
    <div className="ops-data-scope" role="note">
      <strong>口径边界</strong>
      <ul>
        <li>来源为创作者后台页面可见内容，不是官方授权指标接口，也不是授权导出或生产指标快照。</li>
        <li>账号绑定状态为未验证；原生页面字段尚未映射标准指标，不可比较，不用于生产决策或 M3 验收。</li>
        <li>页面仅显示 MM-DD；时区、统计边界、曝光定义及自然/付费范围均未核实。官方数据权限尚未取得。</li>
        <li>近 7 日与近 30 日为独立统计窗口，仅按原样展示，不合并、不跨窗口汇总比较。</li>
      </ul>
    </div>
    {loading && !data && <p className="ops-empty">正在读取本机受限观察记录</p>}
    {error && <p className="ops-data-warning" role="status">
      {data ? "受限观察记录暂时无法更新，当前显示上次成功读取的记录。" : "小红书受限观察记录暂不可用，其余运行数据不受影响。"}
    </p>}
    {!loading && !error && data && items.length === 0 && <p className="ops-empty">
      暂无小红书受限观察记录{data.databaseExists === false ? "（本机尚未生成观察记录库）" : ""}。取得官方数据权限前，本区不会调用平台接口。
    </p>}
    {items.length > 0 && <div className="ops-data-obs-grid">
      {items.map((item, index) => <article key={`${item.periodLabel || "窗口"}-${item.capturedAt || index}`} className="ops-data-obs-card">
        <div className="ops-data-obs-head">
          <strong>{item.periodLabel || "观察窗口"}</strong>
          <span className="ops-data-window">{item.windowDisplay || "日期未标注"}</span>
          <span className="ops-data-badge neutral">账号绑定未验证 · 未映射标准指标</span>
        </div>
        <p className="ops-data-obs-meta">
          账号 {item.accountId || "未标注"} · 采集于 {stamp(item.capturedAt, day)}（北京时间）· 记录为受限观察
        </p>
        <dl className="ops-data-metrics" data-reviewed-rows>
          {(item.metrics || []).map((metric, metricIndex) => <div
            key={`${metric.name || "指标"}-${metricIndex}`} className={`ops-data-metric${metric.available === false ? " unavailable" : ""}`}>
            <dt>{metric.name || "未命名字段"}</dt>
            <dd>{metric.available === false ? (metric.reason || "未读取") : (metric.value ?? "—")}</dd>
          </div>)}
        </dl>
        <p className="ops-data-obs-note">
          {item.notice || "页面仅显示 MM-DD；时区、统计边界和曝光口径未验证；来源为创作者后台页面可见内容，不是官方授权指标接口。"}
        </p>
      </article>)}
    </div>}
  </section>;
}

function AlertsPanel({ alerts }) {
  const groups = Array.isArray(alerts) ? alerts : [];
  return <section className="ops-data-panel" aria-label="采集告警">
    <div className="ops-data-panel-head"><h2>告警</h2><span>{groups.length ? `${groups.length} 组` : "等待读取"}</span></div>
    {groups.length ? <div className="ops-data-alert-list" data-reviewed-rows>
      {groups.map(group => <details className="ops-alert" key={group.id}>
        <summary>
          <span className={`alert-bar ${group.severity}`} aria-hidden="true" />
          <span className="alert-main"><strong>{group.title}</strong>
            <small>{group.stage === "collector" ? "信息采集" : group.stage === "analysis" ? "热点分析" : "选题管理"}</small>
          </span>
          <span className={`ops-alert-count ${group.severity}`}>{group.items?.length ?? 0}</span>
          <span className="ops-chevron" aria-hidden="true" />
        </summary>
        <ul>{(group.items || []).map((item, index) => <li key={`${item.label}-${index}`}>
          <span>{item.label}</span><time dateTime={item.at}>{stamp(item.at, day)}</time>
        </li>)}</ul>
      </details>)}
    </div> : <p className="ops-empty">暂无当前告警</p>}
  </section>;
}

function ActivityPanel({ events }) {
  const [extended, setExtended] = useState(false);
  const all = Array.isArray(events) ? events : [];
  const visible = all.slice(0, extended ? all.length : 8);
  return <section className="ops-data-panel" aria-label="最近更新">
    <div className="ops-data-panel-head">
      <h2>最近更新</h2>
      {all.length > 8 && <button type="button" className="ops-text-button" onClick={() => setExtended(!extended)} aria-expanded={extended}>
        {extended ? "收起" : `展开全部 ${all.length} 条`}
      </button>}
    </div>
    {visible.length ? <ol className="ops-data-activity" data-reviewed-rows>
      {visible.map(entry => <li key={entry.id}>
        <span className={`activity-dot ${entry.tone}`} aria-hidden="true" />
        <div><strong>{entry.title}</strong><small>{entry.detail}</small></div>
        <time dateTime={entry.at}>{stamp(entry.at, day)}</time>
      </li>)}
    </ol> : <p className="ops-empty">暂无可见更新</p>}
  </section>;
}

export function DataDashboardPage({ value, error, working, refresh }) {
  const observations = useObservations();
  const liveState = error ? "offline" : !value ? "attention" : "ok";
  const statusLabel = error ? "连接中断" : !value ? "读取中" : "数据已更新";
  const refreshing = working || observations.loading;

  function refreshAll() {
    refresh();
    observations.reload();
  }

  return <div className="ops-dashboard ops-data-page notranslate" lang="zh-CN" translate="no" data-dashboard-layout="full-width">
    <header className="ops-hero ops-data-hero" data-status={liveState}>
      <div className="ops-hero-context">
        <div className="ops-brand">
          <img src={yosoaiMark} alt="远朔科技 Logo" width="532" height="553" />
          <div className="ops-brand-name"><strong>YoSoAi</strong><small>远朔科技</small></div>
        </div>
        <div>
          <a className="ops-data-back" href={OVERVIEW_ROUTE}>← 返回总览</a>
          <h1>数据看板</h1>
          <div className="ops-project">运行指标 · 采集趋势 · 受限观察证据 <span>{value?.project || "本机只读记录"}</span></div>
        </div>
      </div>
      <div className="ops-hero-live">
        <div className="ops-hero-status">
          <div className="ops-hero-label" role="status"><i aria-hidden="true" />{statusLabel}</div>
          <small>{value ? `更新于 ${stamp(value.generatedAt)} · 北京时间` : error ? "等待数据服务恢复" : "等待首份运行记录"}</small>
        </div>
        <button type="button" className="ops-refresh" onClick={refreshAll} aria-label="刷新数据看板" disabled={refreshing}>
          <span aria-hidden="true" className={refreshing ? "is-refreshing" : ""}>↻</span> 刷新
        </button>
      </div>
    </header>
    {error && <p className="ops-connection-warning" role="status">
      {value ? "暂时无法读取最新状态，当前显示上次成功读取的记录。" : "暂时无法连接数据服务，请重试。"}
    </p>}
    <div className="ops-data-content">
      <KpiStrip value={value} />
      <div className="ops-data-grid">
        <TrendPanel trend={value?.trend} totals={value?.totals} />
        <StagesPanel stages={value?.stages} />
      </div>
      <RestrictedObservation state={observations} />
      <div className="ops-data-bottom">
        <AlertsPanel alerts={value?.alerts} />
        <ActivityPanel events={value?.events} />
      </div>
    </div>
  </div>;
}
