import React, { useEffect, useState } from "react";
import { DataComponent } from "../../data-app-public.jsx";
import { GraphicGallery } from "./GraphicGallery.jsx";

function PreviewItem({ receipt, meta, children }) {
  const [expanded, setExpanded] = useState(false);
  return <li>
    <details onToggle={event => setExpanded(event.currentTarget.open)}>
      <summary>
        <span className="ops-preview-item">
          <strong>{receipt.title}</strong>
          <span className="ops-preview-meta">
            <span className="ops-preview-work">{receipt.work}</span>
            {meta}
          </span>
        </span>
        <span className="ops-preview-chevron" aria-hidden="true" />
      </summary>
      {expanded && <div className="ops-preview-body">{children}</div>}
    </details>
  </li>;
}

function PreviewList({ id, queryId, title, entries, stale, empty, render, listLabel = "回传清单", controls }) {
  return <DataComponent id={id} queryId={queryId} title={title}
    kind="custom" variant="plain" className="ops-panel ops-preview-panel" sourceRows={entries}
    showHeading={false} headerControls={controls || <span className="ops-preview-list-label">{listLabel}</span>}>
    <div data-reviewed-rows>
      {stale && entries.length > 0 && <p className="ops-preview-notice" role="status">连接中断，显示上次读取的清单。</p>}
      {entries.length ? <ul className="ops-preview-list">
        {entries.map(receipt => render(receipt, receipt.id ?? `${receipt.flow}:${receipt.work}`))}
      </ul> : <p className="ops-empty">{empty}</p>}
    </div>
  </DataComponent>;
}

function PreviewTime({ value, format }) {
  return value && <time dateTime={value}>{format(value)}</time>;
}

function PlanningPreviews({ title, stage, unavailable, format }) {
  return <PreviewList id="operations-planning-brief" queryId="harness-stages" title={title}
    entries={stage?.planningPreviews || []} stale={unavailable}
    empty={unavailable ? "暂时无法读取策划简报" : stage?.business || "正在读取策划简报"}
    render={(receipt, key) => <PreviewItem key={key} receipt={receipt} meta={<>
      <span className="ops-preview-tag" data-returned={receipt.decision === "退回"}>
        {receipt.decision === "退回" ? "已退回" : receipt.decision === "暂缓" ? "暂缓策划" : receipt.mode}
      </span>
      {receipt.decision === "退回" && <span>{receipt.mode}</span>}
      {receipt.prior && <span>历史回执</span>}
      <PreviewTime value={receipt.receivedAt} format={format} />
    </>}>
      <p className="ops-preview-reference">轮次 {receipt.flow}</p>
      <div className="ops-preview-prose">
        {receipt.lines.map((line, index) => {
          const label = line.match(/^([^：\n]{1,14}：)/)?.[1];
          return <p key={index}>{label ? <><strong>{label}</strong>{line.slice(label.length)}</> : line}</p>;
        })}
      </div>
    </PreviewItem>} />;
}

function GraphicText({ href, title }) {
  const [value, setValue] = useState({ text: null, failed: false });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setValue({ text: null, failed: false });
    (async () => {
      try {
        const response = await fetch(href, { signal: controller.signal, cache: "no-store" });
        if (!response.ok) throw new Error("图文正文读取失败");
        const text = await response.text();
        if (!controller.signal.aborted) setValue({ text, failed: false });
      } catch {
        if (!controller.signal.aborted) setValue({ text: null, failed: true });
      }
    })();
    return () => controller.abort();
  }, [href, attempt]);
  if (value.failed) return <div role="status">
    <p>暂时无法读取正文。</p>
    <button type="button" className="ops-text-button" onClick={() => setAttempt(attempt + 1)}>重试</button>
  </div>;
  if (value.text == null) return <p role="status">正在读取正文…</p>;
  const paragraphs = value.text.trim().split(/\r?\n[ \t]*\r?\n/);
  if (paragraphs[0] === `# ${title}`) paragraphs.shift();
  return paragraphs.map((paragraph, index) => <p key={index}>
    {/^https?:\/\/\S+$/i.test(paragraph)
      ? <a href={paragraph} target="_blank" rel="noreferrer">{paragraph}</a> : paragraph}
  </p>);
}

function GraphicPreviews({ title, stage, unavailable, format }) {
  const [passedOnly, setPassedOnly] = useState(false);
  const all = stage?.entries || [];
  const passed = all.filter(receipt => receipt.qualityPassed);
  return <PreviewList id="operations-graphic-previews" queryId="graphic-deliveries" title={title}
    entries={passedOnly ? passed : all} stale={unavailable}
    controls={<div className="ops-preview-filters" role="group" aria-label="筛选成品清单">
      <button type="button" aria-pressed={!passedOnly} onClick={() => setPassedOnly(false)}>
        全部成品{stage && <span>{all.length}</span>}
      </button>
      <button type="button" aria-pressed={passedOnly} onClick={() => setPassedOnly(true)}>
        质检通过{stage && <span>{passed.length}</span>}
      </button>
    </div>}
    empty={unavailable ? "暂时无法读取成品交付" : !stage ? "正在读取成品交付"
      : passedOnly ? "暂无质检通过的成品" : stage.business || "暂无成品交付"}
    render={(receipt, key) => <PreviewItem key={key} receipt={receipt} meta={<>
      <span className="ops-preview-tag">{receipt.delivery}</span>
      {(receipt.qualityStatus || receipt.qualityPassed) && <span
        className={`ops-preview-tag${receipt.qualityPassed ? " ops-preview-tag-passed" : ""}`}
        data-returned={!receipt.qualityPassed}>{receipt.qualityStatus || "质检通过"}</span>}
      {receipt.topicStatus && receipt.topicState !== "active" &&
        <span className="ops-preview-tag" data-returned="true">{receipt.topicStatus}</span>}
      {receipt.topicStatus == null && receipt.topicCurrent === false &&
        <span className="ops-preview-tag" data-returned="true">选题状态待核实</span>}
      {receipt.cards && <span>{receipt.cards.length} 张图卡</span>}
      <span>交付 <PreviewTime value={receipt.deliveredAt} format={format} /></span>
      {receipt.expiresAt && <span>预览保留至 <PreviewTime value={receipt.expiresAt} format={format} /></span>}
    </>}>
      {receipt.videoHref ? <a href={receipt.videoHref}>下载视频成品</a> : <div className="ops-preview-graphic">
        <section className="ops-preview-prose" aria-label="图文正文">
          <GraphicText href={receipt.textHref} title={receipt.title} />
        </section>
        <GraphicGallery cards={receipt.cards} />
      </div>}
    </PreviewItem>} />;
}

function ArchivedPreviews({ title, stage, unavailable, format }) {
  return <PreviewList id="operations-published-archive" queryId="published-archive" title={title}
    entries={stage || []} stale={unavailable} listLabel="归档清单"
    empty={unavailable ? "暂时无法读取发布归档" : "暂无已发布归档"}
    render={(receipt, key) => <PreviewItem key={key} receipt={receipt} meta={<>
      <span className="ops-preview-tag">{receipt.format === "video" ? "视频" : "图文"}</span>
      <span>{receipt.platform} · {receipt.account}</span>
      {receipt.publishedAt ? <PreviewTime value={receipt.publishedAt} format={format} /> : <span>公开时间未获知</span>}
    </>}>
      <p className="ops-preview-reference">核验于 <PreviewTime value={receipt.verifiedAt} format={format} />
        {" · "}归档于 <PreviewTime value={receipt.archivedAt} format={format} /></p>
      {receipt.publicUrl && <p><a href={receipt.publicUrl} target="_blank" rel="noreferrer">查看公开作品</a></p>}
      <ul className="ops-archive-files" aria-label="归档成品文件">
        {receipt.files.map(file => <li key={file.href}><a href={file.href}>{file.name}</a></li>)}
      </ul>
    </PreviewItem>} />;
}

export function ContentPreviews({ planning, graphic, video, archive, unavailable, format }) {
  const [open, setOpen] = useState(null);
  const pending = graphic || video ? {
    business: graphic?.business,
    entries: [...(graphic?.graphicPreviews || []), ...(video?.videoPreviews || [])]
      .sort((left, right) => (Date.parse(right.deliveredAt) || 0) - (Date.parse(left.deliveredAt) || 0)),
  } : null;
  const panels = [
    { id: "ops-planning-list", title: "策划简报内容", stage: planning, tone: "cyan",
      count: planning?.planningPreviews?.length, List: PlanningPreviews },
    { id: "ops-graphic-list", title: "成品预览", stage: pending, tone: "mint",
      count: pending?.entries.length, List: GraphicPreviews },
    { id: "ops-published-archive", title: "已发布归档", stage: archive, tone: "violet",
      count: archive?.length, List: ArchivedPreviews },
  ];
  return <section className="ops-content-previews" aria-label="内容预览">
    <div className="ops-preview-switches">
      {panels.map(({ id, title, count, tone }) => <button key={id} type="button" data-tone={tone}
        id={`${id}-toggle`} className="ops-preview-toggle" aria-controls={id}
        aria-expanded={open === id} onClick={() => setOpen(current => current === id ? null : id)}>
        <span className="ops-preview-toggle-title">{title}</span>
        {count != null && <span className="ops-preview-count">{count}<span className="ops-preview-count-unit"> 份</span></span>}
        <span className="ops-preview-chevron" aria-hidden="true" />
      </button>)}
    </div>
    {panels.map(({ id, title, stage, List }) => <div key={id} id={id}
      role="region" aria-labelledby={`${id}-toggle`} hidden={open !== id}>
      {open === id && <List title={title} stage={stage} unavailable={unavailable} format={format} />}
    </div>)}
  </section>;
}
