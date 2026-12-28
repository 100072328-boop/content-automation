import React, { useState } from "react";
import { DataComponent } from "../../data-app-public.jsx";
import "./weekly-issue.css";

const STATUSES = {
  WAITING: "待开始", ANALYZING: "周度分析中", PLANNING: "策划中", PRODUCING: "制作及质检中",
  WAITING_C03_VISUAL: "等待 C03 实际交付本版视觉",
  WAITING_C05_REVIEW: "等待 C05 独立打开实图复核",
  VISUAL_REVIEW_PASSED: "C05 已通过，正在生成绑定本版的成品",
  VERSION_APPROVAL_PENDING: "新版本 C05 已复核，待用户认可激活（旧版已冻结）",
  LEGACY_HANDOFF_FROZEN: "旧 C01 交接包已冻结，等待新版交付与 C05 复核",
  READY: "本地网页排版完成，待生成人工交接包", PREVIEW_READY: "本地试刊已完成",
  MANUAL_HANDOFF_READY: "人工交接包已生成，待人工发布",
  MANUALLY_PUBLISHED: "人工已回填发布", RETURNED_FOR_REVISION: "人工退回修改",
  BLOCKED: "交接准备受阻", RETRY: "待重试", SKIPPED: "本期停止", EXPIRED: "已过期",
  PRE_RESET_TASK: "重置前任务已停止", HISTORICAL_HANDOFF: "历史交接 · 只读",
  VERIFIED_PUSH: "历史平台回执，只读兼容",
};
const STATUS_TONES = {
  ANALYZING: "cyan", PLANNING: "cyan", PRODUCING: "cyan", READY: "cyan",
  WAITING_C03_VISUAL: "cyan", WAITING_C05_REVIEW: "cyan", VISUAL_REVIEW_PASSED: "cyan",
  VERSION_APPROVAL_PENDING: "amber",
  LEGACY_HANDOFF_FROZEN: "amber",
  PREVIEW_READY: "mint", MANUAL_HANDOFF_READY: "mint", MANUALLY_PUBLISHED: "mint",
  VERIFIED_PUSH: "mint", BLOCKED: "amber", RETRY: "amber", RETURNED_FOR_REVISION: "amber",
  SKIPPED: "amber", EXPIRED: "amber",
};
const VERSION_STATUS_LABELS = {
  candidate: "C05 已复核通过 · 待用户明确认可后激活",
  active: "当前生效版本 · 已获用户认可 · 可人工发布",
  superseded: "历史版本 · 已被替代 · 只读",
  published: "历史版本 · 人工已回填发布",
  returned: "历史版本 · 人工已退回",
};
const date = value => value?.slice(0, 10) || "—";
const number = value => value == null ? "—" : value.toLocaleString("zh-CN");
const issueKey = issue => `${issue.issue_id}${issue.preview ? "-preview" : ""}`;

function Metric({ label, value, unit, tone }) {
  return <div className="weekly-metric" data-tone={tone}>
    <span>{label}</span>
    <strong>{number(value)} <small>{unit}</small></strong>
  </div>;
}

function IssueToggle({ issue, expanded, onToggle }) {
  const key = issueKey(issue);
  return <button type="button" className="weekly-issue-toggle" aria-expanded={expanded === key}
    aria-controls="weekly-issue-details" onClick={() => onToggle(key)}>
    <span className="weekly-issue-heading"><strong>{issue.preview ? "本地试刊" : "刊期"}</strong><time dateTime={issue.week_start}>{date(issue.week_start)}</time></span>
    <span className="weekly-status" data-tone={STATUS_TONES[issue.status] || "muted"}>{STATUSES[issue.status] || issue.status || "状态未知"}</span>
    <span className="weekly-chevron" aria-hidden="true" />
  </button>;
}

function IssueDetails({ issue }) {
  const articles = issue.articles || [];
  const historical = issue.status === "HISTORICAL_HANDOFF";
  return <div className="weekly-issue-body">
    <div className="weekly-issue-facts">
      <p>素材 {number(issue.raw_count)} 条 · 合格素材 {number(issue.eligible)} 条 · 候选 {number(issue.candidate_count)} 篇</p>
      {issue.handoff_href && <a className="weekly-link" href={issue.handoff_href} target="_blank" rel="noreferrer">
        {historical ? "查看历史交接单 ↗" : "打开人工交接单 ↗"}
      </a>}
    </div>
    {issue.reason && <p className="weekly-issue-reason">{issue.reason}</p>}
    {!!issue.handoff_versions?.length && <div className="weekly-version-list" aria-label="版本化人工交接">
      <strong>版本化人工交接</strong>
      <ul>{issue.handoff_versions.map(version => <li key={version.version_id}>
        <div className="weekly-version-head">
          <strong>{version.version_id}</strong>
          <span className="weekly-status" data-tone={historical ? "muted" : version.status === "active" ? "mint" : version.status === "candidate" ? "amber" : "cyan"}>
            {historical ? (version.status === "candidate" ? "重置前候选 · 未启用" : "历史版本 · 只读") : (VERSION_STATUS_LABELS[version.status] || version.status)}
          </span>
          {!version.valid && <span className="weekly-status" data-tone="amber">交接包校验未通过</span>}
        </div>
        {version.user_approval_ref && <p>用户认可依据：{version.user_approval_ref}</p>}
        <p className="weekly-version-hash">版本包哈希：{version.handoff_hash?.slice(0, 16)}…</p>
        <div className="weekly-version-links">
          {version.handoff_href && <a className="weekly-link" href={version.handoff_href} target="_blank" rel="noreferrer">
            {historical ? "查看版本存档 ↗" : version.status === "candidate" ? "查看候选交接资料 ↗" : "打开版本交接单 ↗"}
          </a>}
          {version.download_href && <a className="weekly-link" href={version.download_href}>下载交接单 HTML</a>}
          {version.manifest_href && <a className="weekly-link" href={version.manifest_href}>下载版本清单（SHA-256）</a>}
          {version.review_href && <a className="weekly-link" href={version.review_href}>下载 C05 独立复核报告</a>}
        </div>
      </li>)}</ul>
    </div>}
    {issue.handoff_legacy && <details className="weekly-inner-details">
      <summary>旧交接包历史 <span>只读留存，不参与当前发布</span></summary>
      <p>{issue.handoff_legacy.label}</p>
      {issue.handoff_legacy.handoff_hash && <p className="weekly-version-hash">旧包哈希：{issue.handoff_legacy.handoff_hash.slice(0, 16)}…</p>}
    </details>}
    {!!issue.themes?.length && <details className="weekly-inner-details">
      <summary>周度洞察主题 <span>{issue.themes.length} 个</span></summary>
      <ul>{issue.themes.map((theme, index) => <li key={`${theme.title}-${index}`}>
        <strong>{theme.title}</strong><small>{number(theme.evidence_count)} 条证据</small><p>{theme.insight}</p>
      </li>)}</ul>
    </details>}
    {!!issue.candidates?.length && <details className="weekly-inner-details">
      <summary>候选文章评分 <span>{issue.candidates.length} 篇</span></summary>
      <ol>{issue.candidates.map((candidate, index) => <li key={`${candidate.title}-${index}`}>
        <strong>{candidate.title}</strong><small>{candidate.role === "main" ? "主文" : "副文"} · {number(candidate.score)} 分</small><p>{candidate.thesis}</p>
      </li>)}</ol>
    </details>}
    {!!articles.length && <ul className="weekly-articles" aria-label="成品文章">
      {articles.map((article, index) => <li key={`${article.title}-${index}`}>
        <span className="weekly-article-role">{article.role === "main" ? "头条" : index === 2 ? "次条-2" : "次条"}</span>
        <div><strong>{article.title}</strong><small>{number(article.word_count)} 字 · {number(article.score)} 分</small></div>
        {article.preview_href && <a className="weekly-link" href={article.preview_href} target="_blank" rel="noreferrer">预览 ↗</a>}
      </li>)}
    </ul>}
  </div>;
}

export function WeeklyIssuePanel({ weekly }) {
  const [expanded, setExpanded] = useState(null);
  const [showHistory, setShowHistory] = useState(false);
  if (!weekly) return null;
  const gaps = weekly.coverage_gaps;
  const issues = weekly.issues || [];
  const recent = [issues.find(issue => !issue.preview), issues.find(issue => issue.preview)].filter(Boolean);
  const history = issues.filter(issue => !recent.includes(issue));
  const selectedIssue = issues.find(issue => issueKey(issue) === expanded);
  const coverageOpen = expanded === "coverage" && !!gaps?.length;
  const toggle = key => setExpanded(previous => previous === key ? null : key);
  const manualHandoff = weekly.next_handoff?.replace("T", " ").slice(0, 16) || "—";
  return <DataComponent id="operations-wechat-weekly" queryId="wechat-weekly" title="公众号周刊"
    kind="custom" variant="plain" className="ops-panel weekly-panel" showHeading={false} showActions={false} sourceRows={[weekly]}>
    <div data-reviewed-rows>
      <header className="weekly-header">
        <div className="weekly-heading">
          <h2>公众号周刊</h2>
          {weekly.enabled === false && <span className="weekly-status" data-tone="amber">已停用</span>}
          <p className="weekly-period">本周素材窗口 <time dateTime={weekly.week_start}>{date(weekly.week_start)}</time> <span>至</span> <time dateTime={weekly.week_end}>{date(weekly.week_end)}</time></p>
        </div>
        <div className="weekly-handoff">
          <span>下期交付目标 <small>北京时间</small></span>
          <time dateTime={weekly.next_handoff}>{manualHandoff}</time>
        </div>
      </header>
      <div className="weekly-metrics">
        <Metric label="本周素材" value={weekly.raw_count} unit="条" tone="cyan" />
        <Metric label="合格选题" value={weekly.eligible} unit="条" tone="mint" />
        <Metric label="独立出处" value={weekly.origin_count} unit="个" tone="violet" />
        <button type="button" className="weekly-metric weekly-coverage" data-tone={gaps == null ? "muted" : gaps.length ? "amber" : "mint"}
          aria-expanded={coverageOpen} aria-controls="weekly-coverage-details" disabled={!gaps?.length} onClick={() => toggle("coverage")}>
          <span>来源覆盖待核对</span>
          <strong>{number(gaps?.length)} <small>项</small></strong>
          {!!gaps?.length && <span className="weekly-chevron" aria-hidden="true" />}
        </button>
      </div>
      <div className="weekly-coverage-details" id="weekly-coverage-details" hidden={!coverageOpen}>
        {coverageOpen && <ul>{gaps.map((name, index) => <li key={`${name}-${index}`}>{name}</li>)}</ul>}
      </div>
      {!!recent.length && <div className="weekly-issues" aria-label="最近刊期及本地试刊">
        {recent.map(issue => <IssueToggle key={issueKey(issue)} issue={issue} expanded={expanded} onToggle={toggle} />)}
      </div>}
      {!!history.length && <>
        <button type="button" className="weekly-history-toggle" aria-expanded={showHistory} aria-controls="weekly-history"
          onClick={() => {
            if (showHistory && history.includes(selectedIssue)) setExpanded(null);
            setShowHistory(!showHistory);
          }}>{showHistory ? "收起历史刊期" : "更多历史刊期"} {history.length} 期 <span className="weekly-chevron" aria-hidden="true" /></button>
        <div id="weekly-history" className="weekly-issues" aria-label="历史刊期" hidden={!showHistory}>
          {history.map(issue => <IssueToggle key={issueKey(issue)} issue={issue} expanded={expanded} onToggle={toggle} />)}
        </div>
      </>}
      <div id="weekly-issue-details" hidden={!selectedIssue}>
        {selectedIssue && <IssueDetails key={issueKey(selectedIssue)} issue={selectedIssue} />}
      </div>
      <p className="weekly-account" role="status">{weekly.account_status}</p>
    </div>
  </DataComponent>;
}
