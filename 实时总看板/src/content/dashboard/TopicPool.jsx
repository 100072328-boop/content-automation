import React from "react";
import { DataComponent } from "../../data-app-public.jsx";

const TYPE_LABELS = { hot_event: "热点选题", evergreen: "常青选题", fast_news: "时效选题", news: "时效选题" };
const FORMAT_LABELS = { article: "文章", image_note: "图文笔记", short_video: "短视频" };
const beijingTime = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  timeZone: "Asia/Shanghai", hour12: false,
});

function TopicAngle({ angle, alternative }) {
  const decision = angle.editorialDecision;
  const tier = { priority: "优先制作", produce: "正常制作", observe: "观察", hold: "暂不制作" };
  const fields = [
    ["选题评分", angle.score == null ? null : String(angle.score) + " 分"],
    ["制作资格", decision ? tier[decision.tier] : angle.editorialRequired ? "待传播价值复核" : null],
    ["置信度", decision ? (decision.confidence === "low" ? "低 · 热度证据不足" : "中 · 有限观察") : null],
    ["用户为什么关注", decision?.motivation],
    ["信息增量", decision?.insight],
    ["利益关联", decision?.stakes],
    ["讨论问题", decision?.discussion],
    ["表达边界", decision?.boundary],
    ["合并材料", angle.memberTitles?.length > 1 ? angle.memberTitles.join("；") : null],
    ["关注依据", angle.priorityDetail?.attention?.basis],
    ["目标读者", angle.audience],
    ["业务问题", angle.question],
    ["创作切入点", angle.angle],
    ["有效至", angle.validUntil && beijingTime.format(new Date(angle.validUntil))],
  ];
  const sources = new Map();
  for (const evidence of angle.evidence) {
    if (evidence.url && !sources.has(evidence.url)) sources.set(evidence.url, evidence.publisher);
  }

  return <div className="topic-angle">
    {alternative && <h4>{angle.title}</h4>}
    <dl>
      {fields.filter(([, value]) => value).map(([label, value]) => <div key={label}>
        <dt>{label}</dt><dd>{value}</dd>
      </div>)}
      {sources.size > 0 && <div>
        <dt>原线索</dt>
        <dd className="topic-source-links">
          {Array.from(sources, ([url, publisher]) => <a key={url} href={url} target="_blank" rel="noopener noreferrer">
            {publisher || "打开原线索"} <span aria-hidden="true">↗</span>
          </a>)}
        </dd>
      </div>}
    </dl>
    {angle.evidence.length > 0 && <div className="topic-evidence">
      <h4>已核实依据</h4>
      <ul>{angle.evidence.map((evidence) => <li key={evidence.id}>
        <p>{evidence.claim}</p>
        {(evidence.publisher || evidence.locator) && <small title={evidence.locator || undefined}>
          {[evidence.publisher, evidence.locator].filter(Boolean).join(" · ")}
        </small>}
      </li>)}</ul>
    </div>}
  </div>;
}

export function TopicPool({ pool, open, unavailable, onClose, panelRef }) {
  const items = pool?.items || [];
  const sourceRows = items.map(({ id, angles }) => ({
    id,
    title: angles[0].title,
    score: angles[0].score,
    audience: angles[0].audience,
    question: angles[0].question,
    angle: angles[0].angle,
    validUntil: angles[0].validUntil,
  }));
  return <div id="ops-topic-pool" ref={panelRef} tabIndex={-1} hidden={!open}>
    {open && <DataComponent id="operations-topic-pool" queryId="active-topics" title="有效选题明细"
      kind="custom" variant="plain" className="ops-panel ops-topic-pool" sourceRows={sourceRows}
      headerControls={<button type="button" className="ops-text-button" onClick={onClose} aria-label="收起有效选题明细">收起明细</button>}>
      {Boolean(pool) && <p className="topic-pool-meta">
        {items.length} 道有效选题
        {pool.revision > 0 && <span>题池修订 {pool.revision}</span>}
        {pool.appliedAt && <span>入库于 {beijingTime.format(new Date(pool.appliedAt))}</span>}
      </p>}
      {pool?.editorial && <p className="topic-pool-notice">
        {pool.editorial.mode === "shadow" ? "新版影子评估" : "新版选题评估"} · 最近一轮评估 {pool.editorial.scored} 个事件
        {pool.editorial.errors > 0 && ` · ${pool.editorial.errors} 次模型调用待重试`}
      </p>}
      {pool?.notice && <p className="topic-pool-notice" role="status">{pool.notice}</p>}
      <ol className="topic-pool-list ops-detail-list" data-reviewed-rows>
        {items.map(({ id, angles }, index) => {
          const primary = angles[0];
          return <li key={id}>
            <details className="topic-entry ops-detail-entry">
              <summary>
                <span className="topic-index ops-detail-index" aria-hidden="true">{String(index + 1).padStart(2, "0")}</span>
                <span className="topic-title-group ops-detail-label">
                  <strong>{primary.title}</strong>
                  <small>{[TYPE_LABELS[primary.type] || primary.type, ...primary.formats.map((format) => FORMAT_LABELS[format] || format)]
                    .filter(Boolean).join(" · ")}</small>
                </span>
                {primary.score != null && <span className="topic-score" title="选题评分">{primary.score} <small>分</small></span>}
                <span className="ops-chevron" aria-hidden="true" />
              </summary>
              <div className="topic-entry-body ops-detail-body">
                {angles.map((angle, angleIndex) => <TopicAngle key={angle.id} angle={angle} alternative={angleIndex > 0} />)}
              </div>
            </details>
          </li>;
        })}
      </ol>
      {items.length === 0 && !pool?.notice && <p className="ops-empty">{pool ? "当前题池没有有效选题" : unavailable ? "暂时无法读取题池明细" : "正在读取题池明细"}</p>}
    </DataComponent>}
  </div>;
}
