import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { DataComponent } from "../../data-app-public.jsx";
import { VisualIcon as Icon, StatusMark } from "./Visuals.jsx";
import { dateKey, number, stamp } from "./operations-model.mjs";

export const sections = [
  ["overview", "运营总览", "monitor", []],
  ["content", "内容中心", "textDocument", [["all", "全部内容"], ["signals", "线索"], ["topics", "选题池"],
    ["plans", "策划简报"], ["articles", "图文成品"], ["videos", "视频成品"], ["rework", "质检返工"], ["passed", "已通过"]]],
  ["publishing", "发布中心", "calendar", [["calendar", "发布日历"], ["selection", "自动精选"], ["jobs", "发布工单"],
    ["weekly", "公众号周刊"], ["archive", "已发布归档"]]],
  ["analytics", "数据分析", "database", [["account", "账号分析"], ["works", "作品分析"], ["review", "运营复盘"], ["changes", "优化记录"]]],
  ["bots", "Bot 工作台", "sliders", [["flow", "工作流程"], ["list", "列表视图"]]],
  ["monitoring", "系统监控", "shieldCheck", [["alerts", "告警中心"], ["collector", "采集运行"], ["connections", "连接与心跳"],
    ["recovery", "处置记录"], ["logs", "运行日志"]]],
  ["settings", "项目设置", "settings", []],
];

export function routeHref(page, tab, params = {}) {
  const query = new URLSearchParams(Object.entries(params).filter(([, value]) => value != null && value !== ""));
  return `#/${page}${tab ? `/${tab}` : ""}${query.size ? `?${query}` : ""}`;
}

function readRoute() {
  const [pathname, query] = window.location.hash.slice(1).split("?");
  const [requested, tab] = pathname.split("/").filter(Boolean);
  const section = sections.find(([page]) => page === (requested === "data-dashboard" ? "analytics" : requested)) || sections[0];
  return { page: section[0], label: section[1], tabs: section[3],
    tab: section[3].find(([key]) => key === tab)?.[0] || section[3][0]?.[0],
    raw: window.location.hash, params: new URLSearchParams(query) };
}

export function useRoute() {
  const [route, setRoute] = useState(readRoute);
  useEffect(() => {
    const sync = () => setRoute(readRoute());
    window.addEventListener("hashchange", sync);
    window.addEventListener("popstate", sync);
    return () => {
      window.removeEventListener("hashchange", sync);
      window.removeEventListener("popstate", sync);
    };
  }, []);

  return { ...route, open(kind, id) {
    const params = Object.fromEntries(route.params);
    if (!route.params.has("detail")) {
      history.pushState({ ...history.state, operationsDrawer: true }, "", routeHref(route.page, route.tab, { ...params, detail: kind, id }));
    } else {
      history.replaceState(history.state, "", routeHref(route.page, route.tab, { ...params, detail: kind, id }));
    }
    setRoute(readRoute());
  }, close() {
    if (history.state?.operationsDrawer) {
      history.back();
    } else {
      const { detail, id, ...params } = Object.fromEntries(route.params);
      history.replaceState(history.state, "", routeHref(route.page, route.tab, params));
      setRoute(readRoute());
    }
  } };
}

export function useReadOnly(path, { interval = 0, validate, resetOnPath = true } = {}) {
  const [state, setState] = useState({ path, data: null, error: false, busy: Boolean(path), checkedAt: null });
  const [checks, setChecks] = useState([]);
  const active = useRef(null);
  const validator = useRef(validate);
  validator.current = validate;
  const refresh = useCallback(async () => {
    if (!path || active.current) return;
    const request = new AbortController();
    const started = performance.now();
    const timeout = setTimeout(() => request.abort(), 8000);
    active.current = request;
    setState(previous => ({
      path, data: resetOnPath && previous.path !== path ? null : previous.data,
      checkedAt: previous.checkedAt, error: previous.path === path && previous.error, busy: true,
    }));
    let ok = false;
    try {
      const response = await fetch(path, { signal: request.signal, cache: "no-store" });
      if (!response.ok) throw new Error(String(response.status));
      const data = await response.json();
      if (validator.current && !validator.current(data)) throw new Error("无效响应");
      if (active.current !== request) return;
      ok = true;
      setState({ path, data, error: false, busy: false, checkedAt: Date.now() });
    } catch {
      if (active.current === request) setState(previous => ({ ...previous, error: true, busy: false }));
    } finally {
      clearTimeout(timeout);
      if (active.current === request) {
        active.current = null;
        const check = { id: started, at: Date.now(), ok, duration: Math.round(performance.now() - started) };
        setChecks(previous => [...previous.slice(-11), check]);
      }
    }
  }, [path, resetOnPath]);

  useEffect(() => {
    if (!path) return;
    refresh();
    const timer = interval ? setInterval(() => { if (!document.hidden) refresh(); }, interval) : null;
    const visibility = () => { if (!document.hidden) refresh(); };
    if (interval) document.addEventListener("visibilitychange", visibility);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", visibility);
      const request = active.current;
      active.current = null;
      request?.abort();
    };
  }, [refresh, path, interval]);

  function applyData(update) {
    const request = active.current;
    active.current = null;
    request?.abort();
    setState(previous => ({ ...previous, data: previous.data ? update(previous.data) : null }));
    refresh();
  }

  return { ...(path && path !== state.path ? { data: null, error: false, busy: true } : state), refresh, checks, applyData };
}

export function Tag({ children, tone = "muted", icon }) {
  return <span className={`od-tag ${tone}`}><StatusMark tone={tone} icon={icon} size={14} />{children || "待核实"}</span>;
}

export function Empty({ children, error = false, retry }) {
  return <div className="od-empty" role={error ? "status" : undefined}>
    <StatusMark tone={error ? "bad" : "muted"} size={20}/><span>{children}</span>{retry && <button type="button" className="od-button" onClick={retry}>重试</button>}
  </div>;
}

export function Panel({ title, caption, action, children, evidence }) {
  const content = <>
    <header className="od-panel-head">
      <div>{title && <h2>{title}</h2>}{caption && <p>{caption}</p>}</div>
      {action}
    </header>
    <div className="od-panel-body" data-reviewed-rows>{children}</div>
  </>;
  return evidence ? <DataComponent id={evidence.id} queryId={evidence.query} title={title} kind="custom"
    className="od-panel" variant="plain" showHeading={false} sourceRows={evidence.rows}>{content}</DataComponent> :
    <section className="od-panel">{content}</section>;
}

export function Link({ page, tab, params, children, className = "od-link", current, title }) {
  return <a className={className} title={title} aria-current={current ? "page" : undefined} href={routeHref(page, tab, params)}>{children}</a>;
}

export function Tabs({ route }) {
  if (!route.tabs.length) return null;
  return <nav className="od-tabs" aria-label={`${route.label}子页面`}>
    {route.tabs.map(([id, label]) => <a key={id} href={routeHref(route.page, id)}
      aria-current={route.tab === id ? "page" : undefined}>{label}</a>)}
  </nav>;
}

export function Drawer({ title, subtitle, onClose, children }) {
  const dialog = useRef(null);
  const id = useId();
  useEffect(() => {
    const node = dialog.current;
    const opener = document.activeElement;
    if (!node.open) node.showModal();
    return () => {
      node.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus({ preventScroll: true });
    };
  }, []);
  return <dialog ref={dialog} className="od-drawer" aria-labelledby={id}
    onCancel={event => {
      if (event.target !== event.currentTarget) return;
      event.preventDefault();
      onClose();
    }}
    onClick={event => { if (event.target === event.currentTarget) onClose(); }}>
    <div className="od-drawer-frame">
      <header>
        <div>{subtitle && <span>{subtitle}</span>}<h2 id={id}>{title}</h2></div>
        <button type="button" className="od-icon-button" aria-label="关闭详情" onClick={onClose} autoFocus><Icon name="close" /></button>
      </header>
      <div className="od-drawer-body">{children}</div>
    </div>
  </dialog>;
}

const viewState = new Map();
export function useViewState(key, defaults) {
  const [state, setState] = useState(() => viewState.get(key) || defaults);
  const update = value => setState(previous => {
    const next = { ...previous, ...value };
    viewState.set(key, next);
    return next;
  });
  return [state, update];
}

export function Search({ value, onChange, label = "搜索记录" }) {
  return <label className="od-search"><Icon name="search" /><input type="search" aria-label={label}
    placeholder={label} value={value} onChange={event => onChange(event.target.value)} /></label>;
}

export function SelectFilter({ label, value, options, onChange }) {
  return <label className="od-select"><span>{label}</span><select value={value} onChange={event => onChange(event.target.value)}>
    {options.map(([id, text]) => <option key={id} value={id}>{text}</option>)}
  </select></label>;
}

export function Pagination({ page, total, size, onPage }) {
  const pages = Math.max(1, Math.ceil(total / size));
  return <div className="od-pagination">
    <span>{number(total)} 条记录 · 第 {page} / {pages} 页</span>
    <div>
      <button type="button" className="od-button" onClick={() => onPage(page - 1)} disabled={page === 1} aria-label="上一页"><Icon name="chevronLeft" /></button>
      <button type="button" className="od-button" onClick={() => onPage(page + 1)} disabled={page >= pages} aria-label="下一页"><Icon name="chevronRight" /></button>
    </div>
  </div>;
}

export function RecordTable({ columns, rows, onOpen, empty = "没有符合条件的记录" }) {
  if (!rows.length) return <Empty>{empty}</Empty>;
  return <div className="od-table-scroll"><table className="od-table" data-reviewed-rows>
    <thead><tr>{columns.map(column => <th key={column[0]} scope="col">{column[0]}</th>)}{onOpen && <th aria-label="详情" />}</tr></thead>
    <tbody>{rows.map(row => <tr key={row.id} className={onOpen ? "od-openable-row" : undefined}
      onClick={onOpen ? event => {
        if (event.defaultPrevented || event.target.closest("button, a, input, select, textarea, label, summary, [role='button'], [role='link']")) return;
        event.currentTarget.querySelector(".od-record")?.focus({ preventScroll: true });
        onOpen(row);
      } : undefined}>
      {columns.map(([label, cell], index) => <td key={label}>{index === 0 && onOpen
        ? <button type="button" className="od-record" aria-haspopup="dialog" onClick={() => onOpen(row)}>{cell(row)}</button> : cell(row)}</td>)}
      {onOpen && <td className="od-table-arrow" title="查看详情"><Icon name="chevronRight" size={13} /></td>}
    </tr>)}</tbody>
  </table></div>;
}

export function Records({ stateKey, rows, columns, onOpen, searchText, filters = [], sortValue = row => row.at,
  empty, label = "搜索标题、工单或 FLOW", size = 10 }) {
  const [state, set] = useViewState(stateKey, { q: "", order: "latest", page: 1 });
  const matches = useMemo(() => {
    const q = state.q.trim().toLocaleLowerCase();
    return rows.filter(row => (!q || searchText(row).toLocaleLowerCase().includes(q))
      && filters.every(filter => !state[filter.id] || filter.match(row, state[filter.id])))
      .sort((a, b) => {
        if (state.order === "title") return String(a.title || a.label).localeCompare(String(b.title || b.label), "zh-CN");
        const delta = (Date.parse(sortValue(b)) || 0) - (Date.parse(sortValue(a)) || 0);
        return state.order === "oldest" ? -delta : delta;
      });
  }, [state, rows, searchText, filters, sortValue]);
  const page = Math.min(state.page, Math.max(1, Math.ceil(matches.length / size)));
  return <>
    <div className="od-toolbar">
      <Search label={label} value={state.q} onChange={q => set({ q, page: 1 })} />
      {filters.map(filter => <SelectFilter key={filter.id} label={filter.label} value={state[filter.id] || ""}
        options={filter.options} onChange={value => set({ [filter.id]: value, page: 1 })} />)}
      <SelectFilter label="排序" value={state.order} onChange={order => set({ order, page: 1 })}
        options={[["latest", "最近更新"], ["oldest", "最早更新"], ["title", "按名称"]]} />
    </div>
    <RecordTable columns={columns} rows={matches.slice((page - 1) * size, page * size)} onOpen={onOpen} empty={empty} />
    <Pagination page={page} total={matches.length} size={size} onPage={page => set({ page })} />
  </>;
}

export function Fields({ items }) {
  return <dl className="od-fields">{items.filter(([, value]) => value != null && value !== "").map(([name, value]) =>
    <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>;
}

export function DetailSection({ title, children }) {
  return <section className="od-detail-section"><h3>{title}</h3>{children}</section>;
}

export function When({ value, dateOnly = false }) {
  return <time dateTime={value || undefined}>{dateOnly ? dateKey(value) || "—" : stamp(value)}</time>;
}
