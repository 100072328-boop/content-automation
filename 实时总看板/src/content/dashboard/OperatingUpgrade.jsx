import React from "react";
import { DetailSection, Empty, Fields, Link, Panel, RecordTable, SelectFilter, Tag, When } from "./OperationsUI.jsx";
import { VisualIcon, Delta, ProgressRing, StatusMark } from "./Visuals.jsx";
import { dateKey, number, platformName } from "./operations-model.mjs";

export const periods = [["today", "今日"], ["yesterday", "昨日"], ["7d", "近 7 天"], ["30d", "近 30 天"]];
const areas = { topics: "选题管理", production: "内容制作", quality: "内容质检", publish: "平台发布" };
const workRoutes = { topics: ["content", "topics"], production: ["content", "articles"],
  quality: ["content", "rework"], publish: ["publishing", "jobs"] };

export const recoveryActions = {
  retry_draft: "原草稿等待自动复核",
  recheck_content: "旧版本已退出，等待有效成品",
  await_replacement: "等待合格备用稿或新排期",
  reconciling: "沿原提交自动对账",
  manual_verify: "需要人工核对平台记录",
  needs_operator: "需要处理账号或平台确认",
  platform_rejected: "平台已明确拒绝，保留失败回执",
};

const metricNames = {
  content_impression: "曝光", impressions: "曝光", content_view: "查看", content_read: "阅读",
  play_count: "播放", interaction_rate: "互动率", save_rate: "收藏率", share_rate: "分享率",
  net_follower_growth: "净增粉丝", content_ctr: "点击率", content_play: "播放",
  valid_consultations: "有效咨询", qualified_leads: "客户线索", account_total_impression: "账号曝光",
  account_impression: "账号曝光", account_total_view: "账号查看", like_rate: "点赞率", comment_rate: "评论率", account_net_followers_change: "净增粉丝",
};

const compare = (value, prior, unit = "") =>
  value == null || prior == null ? "环比数据不足" : `较上期 ${value > prior ? "+" : ""}${number(value - prior)}${unit}`;

export function OperatingBrief({ insight, snapshot, route }) {
  const data = insight.data;
  if (!data) return <Panel title="AI 运营简报">
    <Empty error={insight.error} retry={insight.error && insight.refresh}>
      {insight.error ? "运营依据暂不可读" : "正在读取真实运营记录"}
    </Empty>
  </Panel>;
  const { today, decision } = data;
  const published = today.published == null
    ? (today.knownPublished == null ? "暂不能确认实发量" : `已核实实发 ${today.knownPublished} 篇，${(today.undated || 0) + (today.unverified || 0)} 项的发布结果或日期待核实`)
    : `实发 ${today.published} 篇`;
  const active = decision.todayIssues[0];
  const routeIssue = row => route.open("publication", row.job);
  const risk = decision.risk ? "已过保底时间，暂无合格稿可补位" :
    active ? "当前发布任务受阻" : decision.risk === false ? "当前检查未见保底缺稿" : "发布风险依据待更新";
  const verified = decision.recoveries.length;
  const manual = decision.manual.length;
  const projectMode = snapshot.control?.mode;
  const projectLabel = { paused: "项目已暂停", pausing: "项目暂停中", resetting: "项目重置中", reset_failed: "重置异常" }[projectMode];
  const overallTone = decision.risk || active || manual || projectMode === "reset_failed" ? "bad"
    : projectLabel ? "warn" : projectMode === "running" && decision.risk === false ? "good" : "muted";
  const overallLabel = decision.risk ? "保底缺稿" : active ? "发布受阻" : manual ? "待人工处置"
    : projectLabel || (projectMode === "running" && decision.risk === false ? "运行正常" : "风险待核实");
  return <Panel title="AI 运营简报" action={<Tag dot tone={overallTone}>
    {decision.risk || active || manual ? "业务需关注" : snapshot.control?.mode !== "running" ? "查看项目状态" :
      decision.risk == null ? "运行中 · 风险待核实" : "项目运行中"}
  </Tag>}>
    <div className="od-brief-summary" data-reviewed-rows>
      <div className="od-brief-primary"><StatusMark tone={overallTone} size={30}/>
        <div><strong>{overallLabel}</strong>
        <span>{active?.title ? <button type="button" className="od-link od-text-button" onClick={() => routeIssue(active)}>{active.title}</button> : decision.risk ? "暂无合格稿可补位" : risk}</span></div></div>
      <div className="od-brief-counts">
        <button type="button" disabled={!active} onClick={() => active && routeIssue(active)}><strong>{decision.todayIssues.length}</strong><span>发布异常</span></button>
        <Link page="publishing" tab="jobs" params={{ status: "verify" }}><strong>{decision.historicalVerify.length}</strong><span>历史待核验</span></Link>
        <Link page="monitoring" tab="recovery" params={{ status: "recovered" }}><strong>{verified}</strong><span>近期恢复</span></Link>
      </div>
      <Link className="od-brief-action od-button" page="publishing" tab="selection">候选与保底<VisualIcon name="chevronRight" size={15}/></Link>
    </div>
    <details className="od-disclosure"><summary>运营简报详情</summary><div className="od-brief" data-reviewed-rows>
      <p><strong>今日</strong><span>{published}。{today.plans == null ? "发布计划待核实" : `登记 ${today.plans} 项发布计划`}。</span></p>
      <p><strong>重点</strong><span>{active && <button type="button" className="od-link od-text-button" onClick={() => routeIssue(active)}>
        {active.title || "当前发布异常"}</button>}{active && " · "}{risk}。</span></p>
      <p><strong>处置</strong><span>{manual ? <button type="button" className="od-link od-text-button" onClick={() => routeIssue(decision.manual[0])}>
        {manual} 项待人工核验或处理</button> : "本次发布检查未发现需立即人工处理的事项"}。
        {decision.historicalVerify.length > 0 && <> 历史待核验 {decision.historicalVerify.length} 项。</>}
        {verified > 0 && <> <Link page="monitoring" tab="recovery" params={{ status: "recovered" }}>可查近期恢复 {verified} 项</Link>。</>}
      </span></p>
      <p><strong>下一步</strong><span>{active ? recoveryActions[active.decision] : "按排期检查可发布内容"}。<Link page="publishing" tab="selection">查看候选与保底检查</Link>。</span></p>
    </div></details>
  </Panel>;
}

export function PeriodResults({ insight, period, setPeriod, route }) {
  const data = insight.data?.period === period ? insight.data : null;
  const results = data?.results;
  const prev = data?.previous;
  const published = !data ? insight.error ? "读取失败" : "读取中" : results?.published == null && results?.knownPublished != null
    ? (results.knownPublished > 0 ? `≥ ${number(results.knownPublished)}` : "待核实") : results?.published == null ? "缺数据" : number(results.published);
  const unresolved = (results?.undated || 0) + (results?.unverified || 0);
  const options = (data?.accountMetrics || []).filter(row => row.prior != null && row.value < row.prior);
  return <Panel title="经营结果" caption={results?.start && results?.end
    ? `${dateKey(results.start)} 至 ${dateKey(results.end)} · 北京时间` : undefined}
    action={<SelectFilter label="统计周期" value={period} onChange={setPeriod} options={periods} />}>
    <div className="od-result-strip" data-reviewed-rows>
      <Link page="publishing" tab="archive"><small className="od-icon-label"><VisualIcon name="send"/>实际发布</small><strong>{published}</strong>
        <span>{unresolved ? <Tag tone="warn">{unresolved} 项待核实</Tag> : <Delta value={results?.published} prior={prev?.published} unit=" 篇"/>}</span></Link>
      <Link page="publishing" tab="calendar"><small className="od-icon-label"><VisualIcon name="calendar"/>发布计划</small><strong>{results?.plans == null ? "缺数据" : number(results.plans)}</strong>
        <span><Delta value={results?.plans} prior={prev?.plans} unit=" 项"/></span></Link>
      <Link page="publishing" tab="jobs"><small className="od-icon-label"><VisualIcon name="target"/>计划完成率</small>
        <div className="od-ring-value"><strong>{results?.completion == null ? "待核实" : `${results.completion}%`}</strong><ProgressRing value={results?.completion} label="计划完成率"/></div>
        <span>{results?.pendingPlans ? `${results.pendingPlans} 项待对账` : <Delta value={results?.completion} prior={prev?.completion} unit=" 个百分点"/>}</span></Link>
      <Link page="bots" tab="list" params={{ view: "usage" }}><small className="od-icon-label"><VisualIcon name="coins"/>成本与自动化</small><strong className="od-value-unknown">缺数据</strong>
        <span>计价及自动执行证据待补</span></Link>
    </div>
    {data?.accountMetrics?.length ? <details className="od-optional"><summary>同口径账号指标 · 下降 {options.length} 项</summary>
      <RecordTable rows={data.accountMetrics} onOpen={row => route.open("metric", row.ref)} columns={[
        ["账号", row => `${platformName(row.platform)} · ${row.account}`],
        ["指标", row => metricNames[row.metric] || row.metric],
        ["本期", row => `${number(row.value)} ${row.unit || ""}`],
        ["数据截至", row => <When value={row.end} />],
        ["环比", row => compare(row.value, row.prior)],
      ]} />
    </details> : <p className="od-period-note od-icon-label"><VisualIcon name="lock" size={14}/><Link page="analytics" tab="account" title="曝光、阅读、播放、互动、收藏、分享、净增粉丝、咨询和线索">账号指标</Link>
      {data?.metricsConnected === false ? "未接入授权指标" : "授权窗口缺数据"}</p>}
  </Panel>;
}

export function OperatingDecisions({ insight, route }) {
  const state = insight.data?.decision;
  if (!state) return null;
  const area = state.bottleneck;
  const where = area && workRoutes[area];
  return <Panel title="运营判断" action={<Link page="analytics" tab="review">查看复盘证据 →</Link>}>
    <div className="od-decision-grid">
      <Link page="content" tab="topics"><VisualIcon name="target" size={20}/><span>可派发选题<strong>{state.dispatchable == null ? "缺数据" : number(state.dispatchable)}</strong></span></Link>
      <Link page="publishing" tab="selection"><VisualIcon name="package" size={20}/><span>今日合格稿<strong>{state.eligibleToday == null ? "缺数据" : number(state.eligibleToday)}</strong></span></Link>
      <Link page={where?.[0] || "monitoring"} tab={where?.[1] || "alerts"}><StatusMark tone={where ? "bad" : "muted"} size={22}/><span>当前瓶颈<strong>{areas[area] || "待核实"}</strong></span></Link>
    </div>
    <details className="od-disclosure"><summary>判断依据与学习记录</summary><Fields items={[
      ["选题可支撑", <><Link page="content" tab="topics">{state.topicDays == null ? "数据不足" : `约 ${state.topicDays} 天`}</Link>
        {state.dispatchable != null && ` · 当前可派发 ${state.dispatchable} 题`}
        {state.topicDemand && ` · 近 ${state.topicDemand.days} 个完整日的日交接中位数 ${state.topicDemand.daily}`}</>],
      ["合格稿可支撑", <><Link page="publishing" tab="selection">{state.eligibleDays == null ? "数据不足" :
        state.eligibleDays ? "今日保底有候选" : "今日缺稿"}</Link>
        {state.eligibleToday != null && ` · 可排入今日 ${state.eligibleToday} 篇`}</>],
      ["当前阻塞", where ? <><Link page={where[0]} tab={where[1]}>{areas[area]}</Link>
        {area === "quality" && ` · 在期返工 ${state.reworks} 份，今日可排期 0 篇`}
        {area === "publish" && ` · ${state.todayIssues.length} 项发布异常有处置记录`}</>
        : "暂未确认生产瓶颈"],
      ["重复异常", state.repeated.length ? state.repeated.map(row => <span key={`${row.reason}:${row.decision}`}>
        <Link page="publishing" tab="jobs" params={{ status: "issue" }}>{recoveryActions[row.decision]} · {row.count} 项</Link>
      </span>) : `今日可见发布记录暂无同因重复${state.reworks != null ? ` · 在期返工 ${state.reworks} 份` : ""}`],
      ["近期学习", state.recentLearning ? <button type="button" className="od-link od-text-button"
        onClick={() => route.open("review", state.recentLearning.id)}>
        {state.recentLearning.comparable == null ? "复盘依据待核实" : `B04 可比样本 ${state.recentLearning.comparable} 项`}
      </button> : "业务反馈样本待接入"],
      ["用量异常", <Link page="bots" tab="list" params={{ view: "usage" }}>可查模型用量，重复及返工归因数据待补</Link>],
    ]} /></details>
  </Panel>;
}

export function UsagePanel({ insight, period, setPeriod, snapshot, route }) {
  const usage = insight.data?.period === period ? insight.data.usage : null;
  const rows = usage?.rows?.filter(row => row.window === "current") || [];
  const roleNames = Object.fromEntries(snapshot.stages.map(row => [row.id, row.title]));
  const kinds = { turn: "工作会话", compaction: "上下文压缩", memory: "记忆整理", approval: "审批",
    image: "图片", "session-title": "会话标题" };
  return <Panel title="模型用量与运营成本" caption="仅计入能关联到本项目工作会话的真实用量"
    action={<SelectFilter label="用量周期" value={period} onChange={setPeriod} options={periods} />}>
    <Fields items={[["模型费用", "暂无可核算账单"], ["单篇生产及成功发布成本", "缺少完整归因和计价"],
      ["重复、无效及返工费用", "缺少调用用途与成品版本绑定"], ["真实自动化完成率", "缺少覆盖全部任务的执行方式及完成人回执"]]} />
    {rows.length > 0 ? <RecordTable rows={rows} onOpen={row => route.open("bot", row.role)}
      columns={[["环节", row => roleNames[row.role]], ["模型", row => row.model || "未知"],
        ["调用类别", row => kinds[row.kind] || row.kind], ["次数", row => number(row.calls)],
        ["输入", row => number(row.input)], ["缓存读取", row => number(row.cacheRead)],
        ["缓存写入", row => number(row.cacheWrite)], ["输出", row => number(row.output)]]} />
      : <Empty error={insight.error} retry={insight.error && insight.refresh}>
        {usage?.available ? "本周期未读取到可准确归入本项目会话的调用记录" : insight.busy ? "正在读取模型用量" : "用量账本数据不足"}
      </Empty>}
    <p className="od-note">输入、输出和缓存字段分别按账本展示。模型用量只覆盖会话可关联记录。</p>
  </Panel>;
}

export function RecoveryProgress({ job, route, at }) {
  const verification = job.verification;
  const expiry = Date.parse(job.expires_at);
  const retryAvailable = job.draft_retry_at && Date.parse(at) < expiry;
  return <DetailSection title="处理与结果核验">
    <Fields items={[
      ["外部提交", job.submitted ? "已进入提交检查点，沿原发布身份核验" : "无外部提交回执"],
      ["草稿重试", job.submit_retries != null ? number(job.submit_retries) : "—"],
      ["下次复查", (verification?.next_at || (retryAvailable && job.draft_retry_at)) &&
        <When value={verification?.next_at || job.draft_retry_at} />],
      ["最近核验", job.last_checked_at && <When value={job.last_checked_at} />],
      ["自动核验", verification?.state ? `${{ pending: "等待复查", exhausted: "已达上限，需人工核对",
        manual: "确需人工核对", resolved: "已获得明确结果" }[verification.state]} · ${verification.count} 次` : null],
      ["备用稿来源", job.replaces && <button type="button" className="od-link od-text-button"
        onClick={() => route.open("publication", job.replaces)}>{job.replaces}</button>],
    ]} />
    {verification?.history?.length > 0 && <RecordTable rows={verification.history.map(row => ({ ...row, id: row.at }))}
      columns={[["核验时间", row => <When value={row.at} />], ["原始结果", row => row.reason || row.result]]} />}
  </DetailSection>;
}
