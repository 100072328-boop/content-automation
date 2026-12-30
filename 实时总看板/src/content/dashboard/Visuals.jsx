import React from "react";
import { Icon as BaseIcon } from "../../data-app-public.jsx";
import { number, platformName } from "./operations-model.mjs";
import xhsLogo from "./xiaohongshu-logo.png";
import wxLogo from "./wechat-official-accounts-logo.png";

// All workspace marks use a 24px grid and a consistent 1.75px stroke.
const paths = {
  pause: <><rect x="6" y="4" width="4" height="16" rx="1"/><rect x="14" y="4" width="4" height="16" rx="1"/></>,
  trash: <><path d="M3 6h18M8 6V3h8v3M5 6l1 15h12l1-15M10 10v7m4-7v7"/></>,
  search: <><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/></>,
  close: <path d="m6 6 12 12M18 6 6 18"/>,
  chevronDown: <path d="m6 9 6 6 6-6"/>,
  globe: <><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18 14 14 0 0 1 0-18"/></>,
  monitor: <><rect x="3" y="4" width="18" height="14" rx="2"/><path d="M8 22h8m-4-4v4M6 12h3l2-4 3 7 2-3h2"/></>,
  textDocument: <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zM14 2v6h6M8 13h8M8 17h6"/></>,
  calendar: <><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 10h18"/></>,
  database: <><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14c0 4 18 4 18 0V5M3 12c0 4 18 4 18 0"/></>,
  sliders: <><rect x="5" y="6" width="14" height="13" rx="3"/><path d="M12 2v4M3 11v4m18-4v4M9 11h.01M15 11h.01M9 15h6"/></>,
  shieldCheck: <><path d="M12 22s8-4 8-11V5l-8-3-8 3v6c0 7 8 11 8 11zM9 12l2 2 4-4"/></>,
  radar: <><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><path d="m12 12 8-8"/><circle cx="12" cy="12" r="1"/></>,
  chart: <><path d="M3 3v18h18M7 16l4-5 4 2 6-7"/></>,
  target: <><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/></>,
  package: <><rect x="3" y="4" width="18" height="17" rx="2"/><path d="M3 9h18M9 4v5m6-5v5M9 14h6"/></>,
  image: <><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8" cy="8" r="1.5"/><path d="m3 17 5-5 4 4 3-3 6 6"/></>,
  video: <><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m10 9 5 3-5 3z"/></>,
  send: <><path d="m22 2-7 20-4-9-9-4 20-7zM22 2 11 13"/></>,
  checkCircle: <><circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/></>,
  playCircle: <><circle cx="12" cy="12" r="9"/><path d="m10 8 6 4-6 4z"/></>,
  clock: <><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></>,
  alert: <><path d="m12 3 10 18H2L12 3zM12 9v4m0 4h.01"/></>,
  info: <><circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8h.01"/></>,
  unknown: <><circle cx="12" cy="12" r="9" strokeDasharray="3 3"/><path d="M9 12h6"/></>,
  lock: <><rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3M12 14v3"/></>,
  coins: <><ellipse cx="10" cy="6" rx="7" ry="3"/><path d="M3 6v4c0 4 14 4 14 0V6M3 10v4c0 3 8 4 12 1M3 14v4c0 3 7 4 11 2"/><circle cx="18" cy="17" r="4"/></>,
  arrowUp: <path d="M12 19V5m-6 6 6-6 6 6"/>,
  arrowDown: <path d="M12 5v14m-6-6 6 6 6-6"/>,
  minus: <path d="M5 12h14"/>,
  link: <><path d="m10 13 4-4m-6 7-2 2a4 4 0 0 1-6-6l5-5a4 4 0 0 1 6 0m2 10a4 4 0 0 0 6 0l5-5a4 4 0 0 0-6-6l-2 2" transform="translate(1 1) scale(.9)"/></>,
  chevronRight: <path d="m9 18 6-6-6-6"/>,
  chevronLeft: <path d="m15 18-6-6 6-6"/>,
  arrowUpRight: <path d="M7 17 17 7M7 7h10v10"/>,
  refresh: <><path d="M20 7v5h-5M4 17v-5h5"/><path d="M5 8a8 8 0 0 1 15 4M19 16a8 8 0 0 1-15-4"/></>,
  settings: <><path d="M10 3h4l1 3 3 1 3 3v4l-3 1-1 3-3 3h-4l-1-3-3-1-3-3v-4l3-1 1-3z"/><circle cx="12" cy="12" r="3"/></>,
};
export function VisualIcon({ name, size = 18, className = "" }) {
  return paths[name] ? <svg className={`od-icon ${className}`} width={size} height={size} viewBox="0 0 24 24"
    fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>
    : <BaseIcon name={name} size={size} className={className}/>;
}

export const stageIcons = { control: "sliders", collector: "radar", analysis: "chart", topics: "target",
  planning: "textDocument", article: "image", video: "video", quality: "shieldCheck", publish: "send",
  metrics: "chart", optimize: "target", engage: "link", monitor: "monitor" };
const stateIcons = { good: "checkCircle", accent: "playCircle", warn: "clock", bad: "alert", muted: "unknown" };
export function StatusMark({ tone = "muted", size = 15, icon }) {
  return <span className={`od-state-mark ${tone}`}><VisualIcon name={icon || stateIcons[tone] || "unknown"} size={size}/></span>;
}

export function PlatformLogo({ platform, size = 26 }) {
  const logos = { xiaohongshu: xhsLogo, wechat: wxLogo };
  const src = logos[platform];
  return src ? <img className="od-brand-logo" src={src} width={size} height={size} alt={platformName(platform)} />
    : <VisualIcon name="globe" size={size}/>;
}

export function Capacity({ value, max, label = "库存容量" }) {
  const valid = Number.isFinite(value) && Number.isFinite(max) && max > 0 && value >= 0;
  if (!valid) return <span className="od-data-missing" title={`${label}：缺少库存或容量数据`}>容量待核实</span>;
  return <div className="od-capacity" aria-label={`${label} ${value} / ${max}`}>
    <div className="od-capacity-track" role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={max}
      aria-valuenow={Math.min(value, max)} aria-valuetext={`${value} / ${max}`}>
      <span style={{ width: `${Math.min(100, value/max*100)}%` }} /></div>
    <small>{number(value)} / {number(max)}</small>
  </div>;
}

export function ProgressRing({ value, label }) {
  if (!Number.isFinite(value) || value < 0) return null;
  const fraction = Math.min(100, value);
  return <svg className="od-ring" width="44" height="44" viewBox="0 0 44 44" role="img" aria-label={`${label} ${value}%`}>
    <circle cx="22" cy="22" r="18" fill="none" stroke="var(--od-border)" strokeWidth="4"/>
    <circle cx="22" cy="22" r="18" fill="none" stroke="var(--od-accent)" strokeWidth="4"
      strokeDasharray={`${fraction*1.131} 113.1`} transform="rotate(-90 22 22)"/>
  </svg>;
}

export function Delta({ value, prior, unit = "" }) {
  if (!Number.isFinite(value) || !Number.isFinite(prior)) return <span className="od-data-missing">环比缺数据</span>;
  const change = value-prior;
  return <span className="od-delta" title={`较上期 ${change > 0 ? "+" : ""}${number(change)}${unit}`}>
    <VisualIcon name={change > 0 ? "arrowUp" : change < 0 ? "arrowDown" : "minus"} size={14}/>
    {change > 0 ? "+" : ""}{number(change)}{unit}<small>环比</small>
  </span>;
}

export function Sparkline({ points, label }) {
  if (!Array.isArray(points) || points.length < 2 || points.some(point => !Number.isFinite(point))) return null;
  const max = Math.max(1, ...points);
  const line = points.map((point, index) => [2 + 48 * index / (points.length - 1), 18 - 16 * point / max].join(",")).join(" ");
  return <svg className="od-sparkline" viewBox="0 0 52 20" width="52" height="20" role="img" aria-label={label}>
    <title>{label} · {points.join("、")}</title>
    <polyline points={line} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round"/>
  </svg>;
}
