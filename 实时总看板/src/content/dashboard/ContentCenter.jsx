import React, { useEffect, useState } from "react";
import { DetailSection, Empty, Fields, Link, Pagination, Panel, Records, RecordTable,
  Search, SelectFilter, Tag, When, useReadOnly, useViewState } from "./OperationsUI.jsx";
import { VisualIcon, Capacity, PlatformLogo } from "./Visuals.jsx";
import { GraphicGallery } from "./GraphicGallery.jsx";
import { GraphicText } from "./ContentPreviews.jsx";
import { TopicAngle, TYPE_LABELS, FORMAT_LABELS } from "./TopicPool.jsx";
import { JobDetail } from "./PublishingCenter.jsx";
import { MetricsFields } from "./DataDashboardPage.jsx";
import { platformName, number, publicationState } from "./operations-model.mjs";

function contentTone(row) {
  if (row.archives.length) return "good";
  if (row.jobs.length) return publicationState[row.jobs[0].status]?.[1] || "muted";
  if (row.rework) return "bad";
  if (row.passed || row.articles.length || row.videos.length || row.plans.length) return "good";
  return row.topics.length ? "warn" : "muted";
}
const contentColumns = [
  ["内容", row => <><strong className="od-icon-label"><VisualIcon name={row.videos.length ? "video" : row.articles.length ? "image" : row.plans.length ? "textDocument" : row.topics.length ? "target" : "package"}/>{row.title}</strong>{row.flows.length === 0 && <small>关联待核实</small>}</>],
  ["当前阶段", row => <Tag tone={contentTone(row)}>{row.stage}</Tag>],
  ["选题分", row => number(row.score)],
  ["最近更新", row => <When value={row.at} />],
];
const category = {
  topics: row => row.topics.length, plans: row => row.plans.length, articles: row => row.articles.length,
  videos: row => row.videos.length, rework: row => row.rework, passed: row => row.passed,
};

function SignalTable({ route }) {
  const [state, set] = useViewState("signals", { q: "", order: "new", page: 1 });
  const [query, setQuery] = useState(state.q);
  useEffect(() => {
    const timer = setTimeout(() => setQuery(state.q), 260);
    return () => clearTimeout(timer);
  }, [state.q]);
  const listing = useReadOnly(`/api/dashboard/signals?${new URLSearchParams({ q: query, page: state.page, sort: state.order })}`);
  const data = listing.data;
  return <Panel title="采集线索" caption="按本机采集账本查询，打开线索可查看原文和已保存版本。">
    <div className="od-toolbar">
      <Search value={state.q} label="搜索线索标题、来源标识或编号" onChange={q => set({ q, page: 1 })} />
      <SelectFilter label="排序" value={state.order} onChange={order => set({ order, page: 1 })}
        options={[["new", "最近发现"], ["old", "最早发现"], ["title", "按标题"]]} />
    </div>
    {data ? <>
      <RecordTable rows={data.items} empty="没有符合条件的线索"
        columns={[["线索标题", row => row.title], ["来源", row => row.source], ["原发时间", row => <When value={row.source_published_at} />],
          ["首次发现", row => <When value={row.first_discovered_at} />]]} onOpen={row => route.open("signal", row.id)} />
      <Pagination page={data.page} size={data.limit} total={data.total} onPage={page => set({ page })} />
    </> : <Empty error={listing.error} retry={listing.error && listing.refresh}>
      {listing.error ? "线索账本暂不可读" : "正在读取线索"}
    </Empty>}
  </Panel>;
}

export function ContentCenter({ snapshot, route, index }) {
  if (route.tab === "signals") return <SignalTable route={route} />;
  const rows = index.rows.filter(category[route.tab] || (() => true));
  const topic = snapshot?.topics;
  const title = route.tabs.find(([key]) => key === route.tab)?.[1];
  const query = route.tab === "topics" ? "active-topics" : ["articles", "videos", "passed"].includes(route.tab)
    ? "graphic-deliveries" : "harness-stages";
  const stages = [...new Set(rows.map(row => row.stage))].sort();
  const stageFilter = { id: "stage", label: "阶段", options: [["", "全部阶段"], ...stages.map(value => [value, value])],
    match: (row, value) => row.stage === value };
  return <Panel title={title} evidence={{ id: `operations-content-${route.tab}`, query, rows }}>
    {route.tab === "topics" && topic && <div className="od-note">
      <strong>正式题池</strong><Capacity value={snapshot.metrics?.topicCount} max={snapshot.metrics?.topicCapacity}/>
      {topic.appliedAt && <span>入库于 <When value={topic.appliedAt} /> · 修订 {topic.revision}</span>}
      {topic.notice && <span>{topic.notice}</span>}
      {topic.editorial && <span>{topic.editorial.mode === "shadow" ? "影子评估" : "选题评估"} · 最近评估 {topic.editorial.scored} 个事件
        {topic.editorial.errors > 0 && ` · ${topic.editorial.errors} 次待重试`}</span>}
    </div>}
    <Records stateKey={`content-${route.tab}`} rows={rows} columns={contentColumns} filters={[stageFilter]}
      searchText={row => [row.title, ...row.works, ...row.flows, ...row.topics.map(topic => topic.title)].join(" ")}
      onOpen={row => route.open("content", row.id)}
      empty={route.tab === "videos" ? "暂无可用的视频成品回执" : "当前范围没有可见记录"} />
  </Panel>;
}

export function SignalDetail({ id }) {
  const request = useReadOnly(`/api/dashboard/signals?id=${encodeURIComponent(id)}`);
  if (!request.data) return <Empty error={request.error} retry={request.error && request.refresh}>
    {request.error ? "线索暂不可读，可能已退出可见范围" : "正在读取原始线索"}
  </Empty>;
  const { item, versions } = request.data;
  return <>
    <DetailSection title={item.title}>
      <Fields items={[["来源", item.source], ["原发时间", <When value={item.source_published_at} />],
        ["首次发现", <When value={item.first_discovered_at} />], ["最后采集", <When value={item.last_collected_at} />],
        ["线索编号", item.id], ["当前版本", item.content_version]]} />
      {item.summary && <p>{item.summary}</p>}
      {item.canonical_url && <a href={item.canonical_url} target="_blank" rel="noreferrer">打开原文 ↗</a>}
      <p className="od-muted">采集记录的独立版本，暂无可核对的生产工单关联。</p>
    </DetailSection>
    <DetailSection title="历史版本">
      {versions.map(version => <details key={version.content_version}><summary>版本 {version.content_version} · <When value={version.observed_at} /></summary>
        <p>{version.title}</p><p>{version.summary}</p>
        {version.canonical_url && <a href={version.canonical_url} target="_blank" rel="noreferrer">来源地址 ↗</a>}
      </details>)}
      {!versions.length && <p className="od-muted">暂无其他版本记录</p>}
    </DetailSection>
  </>;
}

function TopicDetail({ topic }) {
  const scoreLabels = { freshness: "时效", importance: "重要性", audience: "受众价值", relevance: "相关性",
    certainty: "可信度", differentiation: "差异化", evidence: "证据", attention: "关注度", utility: "实用性" };
  return <div className="od-detail-block">
    <h4>{topic.title}</h4>
    <Fields items={[["选题评分", topic.score != null ? `${topic.score} 分` : "待核实"],
      ["选题类型", TYPE_LABELS[topic.type] || topic.type],
      ["适合形式", topic.formats?.map(format => FORMAT_LABELS[format] || format).join("、")],
      [topic.historical ? "历史快照" : "正式入库", <When value={topic.enteredAt} />], ["题池修订", topic.revision], ["发布优先级", topic.priorityScore]]} />
    <TopicAngle angle={topic} alternative={false} />
    {topic.editorialFocus && <Fields items={[["技术主题", topic.editorialFocus.subject], ["本次变化", topic.editorialFocus.increment],
      ["读者价值", topic.editorialFocus.reader_value]]} />}
    {!!topic.memberTitles?.length && <p>同事件材料 · {topic.memberTitles.join(" / ")}</p>}
    {["scoreDetail", "priorityDetail"].map((field, index) => {
      const entries = Object.entries(topic[field] || {}).filter(([, item]) => item?.basis || item?.points != null);
      if (!entries.length) return null;
      return <details key={field}><summary>{index ? "发布优先级依据" : "选题评分依据"}</summary><ul>
        {entries.map(([dimension, detail]) => <li key={dimension}>
          <strong>{scoreLabels[dimension] || dimension}{detail.points != null && ` · ${detail.points} 分`}</strong>
          {detail.basis && <p>{detail.basis}</p>}
        </li>)}</ul></details>;
    })}
  </div>;
}

function ArchiveDetail({ archive }) {
  return <div className="od-detail-block">
    <Fields items={[["平台", <span className="od-icon-label"><PlatformLogo platform={archive.platform} size={20}/>{platformName(archive.platform)}</span>], ["账号", archive.account],
      ["公开时间", <When value={archive.publishedAt} />], ["核验时间", <When value={archive.verifiedAt} />],
      ["归档时间", <When value={archive.archivedAt} />]]} />
    {!!archive.cards?.length && <GraphicGallery cards={archive.cards} compact />}
    {archive.textHref && <details><summary>归档正文</summary><div className="ops-preview-prose">
      <GraphicText href={archive.textHref} title={archive.title} /></div></details>}
    {archive.publicUrl && <a href={archive.publicUrl} target="_blank" rel="noreferrer">查看公开作品 ↗</a>}
    <details><summary>下载归档附件 · {archive.files.length} 项</summary><ul>
      {archive.files.map(file => <li key={file.href}><a href={file.href}>{file.name}</a></li>)}
    </ul></details>
  </div>;
}

export function ContentDetail({ row, previewFirst }) {
  const flow = row.flows[0];
  const query = new URLSearchParams({ flow: flow || "", archive: row.topics.length ? "" : row.archives[0]?.id || "" });
  const trace = useReadOnly(flow ? `/api/dashboard/flow-trace?${query}` : null);
  const topics = row.topics.length ? row.topics : trace.data?.topic ? [trace.data.topic] : [];
  const plans = [...row.plans, ...(trace.data?.plans || []).filter(plan => !row.plans.some(item => item.work === plan.work))];
  const handoffs = trace.data?.steps?.length ? trace.data.steps : row.handoffs;
  const production = <>
    <DetailSection title="成品与预览">
      {[...row.articles, ...row.videos].map((item, index) => <div key={item.identity || item.work} className="od-detail-block">
        <h4>{item.title}</h4>
        <p className="od-meta">{[item.work, item.delivery, item.qualityStatus, item.topicStatus].filter(Boolean).join(" · ")}</p>
        {item.expiresAt && <p className="od-muted">预览保留至 <When value={item.expiresAt} /></p>}
        {!!item.cards?.length && <GraphicGallery cards={item.cards} compact />}
        {item.textHref && <details open={index === 0}><summary>成品正文</summary><div className="ops-preview-prose">
          <GraphicText href={item.textHref} title={item.title} /></div></details>}
        {item.videoHref && <><video controls preload="none" src={item.videoHref} /><a href={item.videoHref}>下载视频成品</a></>}
      </div>)}
      {!row.articles.length && !row.videos.length && <p className="od-muted">暂无可预览的在期成品，已归档文件见发布记录</p>}
    </DetailSection>
    <DetailSection title="质检结果">
      {row.quality.length ? row.quality.map(item => <div key={item.work} className="od-detail-block">
        <p><Tag tone={item.code === "QUALITY_CLEAR" ? "good" : "warn"}>{item.label}</Tag>
          <span className="od-meta"> {item.sourceWork} → {item.work} · <When value={item.at} /></span></p>
        {!row.qualityCurrent.includes(item) && <p className="od-muted">历史回执 · 与当前成品版本不一致</p>}
        {item.summary && <p>{item.summary}</p>}
        {!!item.issues?.length && <ul>{item.issues.map((issue, index) => <li key={index}>
          {issue.location} · {issue.problem} · 处理方 {issue.owner}</li>)}</ul>}
      </div>) : <p className="od-muted">暂无可关联的质检回执</p>}
    </DetailSection>
  </>;
  return <>
    <Fields items={[["当前阶段", <Tag tone={row.archives.length ? "good" : row.rework ? "bad" : "accent"}>{row.stage}</Tag>],
      ["最近更新", <When value={row.at} />]]} />
    {!row.flows.length && <p className="od-note">原始线索或生产流程的关联待核实。当前显示已有回执。</p>}
    {previewFirst && production}
    <DetailSection title="原始线索与选题">
      {topics.length ? topics.map(topic => <TopicDetail key={topic.id} topic={topic} />)
        : <p className="od-muted">当前快照无可关联的正式选题或原文记录</p>}
    </DetailSection>
    <DetailSection title="策划简报">
      {plans.length ? plans.map(plan => <div key={plan.work} className="od-detail-block">
        <p className="od-meta">{plan.decision} · {plan.mode} · {plan.work} · <When value={plan.receivedAt} /></p>
        {(plan.fullLines || plan.lines || []).map((line, index) => <p key={index}>{line}</p>)}
      </div>) : <p className="od-muted">暂无可关联的策划简报</p>}
    </DetailSection>
    {!previewFirst && production}
    <DetailSection title="排期与发布记录">
      {row.jobs.map(job => <JobDetail key={job.job_id} job={job} />)}
      {row.archives.map(archive => <ArchiveDetail key={archive.id} archive={archive} />)}
      {!row.jobs.length && !row.archives.length && <p className="od-muted">暂无发布记录</p>}
    </DetailSection>
    <DetailSection title="运营数据">
      {row.metrics.length ? row.metrics.map(item => <MetricsFields key={item.snapshot_ref} item={item} />)
        : <p className="od-muted">暂无与发布回执核对成功的授权作品指标</p>}
      <Link page="analytics" tab="works">作品分析 →</Link>
    </DetailSection>
    <DetailSection title="版本与交接记录">
      <Fields items={[["FLOW", row.flows.join("、") || "待核实"], ["工单", [...new Set([...row.works, ...handoffs.map(item => item.work?.replace(/^#/, ""))])].filter(Boolean).join("、") || "暂无可核对编号"],
        ["选题版本", row.topics.map(item => item.id).join("、")]]} />
      {!!handoffs.length && <ul>{handoffs.map((step, index) => <li key={`${step.work}:${index}`}>
        {step.from} → {step.to} · {step.work} · {step.status} · <When value={step.at} />
      </li>)}</ul>}
      {flow && trace.busy && <p className="od-muted">正在读取该流程的历史交接</p>}
      {trace.error && <Empty error retry={trace.refresh}>历史交接暂不可读</Empty>}
      <details><summary>成品版本凭据</summary><ul>
        {[...row.articles, ...row.videos, ...row.archives].map(item => <li key={item.identity || item.id}>
          {item.work} · {item.identity || item.id}</li>)}
      </ul></details>
    </DetailSection>
  </>;
}
