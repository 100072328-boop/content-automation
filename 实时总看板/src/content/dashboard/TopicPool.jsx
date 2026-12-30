import React from "react";

const TYPE_LABELS = { hot_event: "热点选题", evergreen: "常青选题", fast_news: "时效选题", news: "时效选题" };
const FORMAT_LABELS = { article: "文章", image_note: "图文笔记", short_video: "短视频" };
const beijingTime = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  timeZone: "Asia/Shanghai", hour12: false,
});

export function TopicAngle({ angle, alternative }) {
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


export { TYPE_LABELS, FORMAT_LABELS };
