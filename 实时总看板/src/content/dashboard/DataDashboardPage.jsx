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
const stamp = (value, formatter = time) => value ? formatter.format(new Date(value)) : "—";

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
      {data ? "受限观察记录暂时无法更新，当前显示上次成功读取的记录。" : "小红书受限观察记录暂不可用。"}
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
          <div className="ops-project">各平台数据呈现 <span>{value?.project || "本机只读记录"}</span></div>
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
      <RestrictedObservation state={observations} />
    </div>
  </div>;
}
