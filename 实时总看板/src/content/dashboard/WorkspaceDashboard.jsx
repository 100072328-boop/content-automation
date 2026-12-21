import React, { useEffect, useRef, useState } from "react";
import { DataComponent } from "../../data-app-public.jsx";
import {
  ROLES, STATUS, PRESETS, DAY, dateKey, stamp, num, pct, statusTone, sum, dataRows,
  elapsedInfo, covered, terminalRate, rangeLabel, after, getRange, useRemote,
  Badge, Panel, Kpi, change, Trend, BotBars, HistoryTable, LiveAlerts, RecentEvents,
} from "./AnalyticsDashboard.jsx";
import { StageTable, CollectorTrend, MonitorReceipts, DailySelection, PublicationJobsTable, QualityReceipts } from "./OperationsDetails.jsx";
import { ContentPreviews } from "./ContentPreviews.jsx";
import { TopicPool } from "./TopicPool.jsx";
import { WeeklyIssuePanel } from "./WeeklyIssuePanel.jsx";
import { PlatformObservations } from "./DataDashboardPage.jsx";
import { ProjectControls } from "./ProjectControls.jsx";
import { Heartbeat, RuntimeOrb, RuntimeParticles } from "./RuntimeSignals.jsx";
import yosoaiMark from "./yosoai-approved-mark-reverse.png";
import xiaohongshuLogo from "./xiaohongshu-logo.png";
import wechatOfficialAccountsLogo from "./wechat-official-accounts-logo.png";
import "./workspace.css";

const NAV = [
  {id:"overview",label:"运营总览",description:"业务成果、当前进度与关键异常"},
  {id:"content-production",label:"内容生产",description:"选题、策划、待发布成品、质检及公众号周刊"},
  {id:"bots",label:"Bot 运行",description:"实时工作链路与各环节任务状态"},
  {id:"accounts",label:"账号与发布",description:"发布排期、已发布归档与平台运营数据"},
  {id:"data-dashboard",label:"数据分析",description:"周期趋势、分类对比、任务明细及导出"},
  {id:"monitor",label:"系统监控",description:"告警、数据连接、处置回执与最近事件"},
  {id:"settings",label:"项目管理",description:"项目启停、重置范围与运行配置"},
];
const iconPaths={
  overview:"M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  "content-production":"M7 3h10l4 4v14H3V3h4M16 3v5h5M7 12h10M7 16h7",
  bots:"M6 6h12v12H6zM9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4M10 10h.01M14 10h.01M9 14h6",
  accounts:"M15 20v-2a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v2M13 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0M16 11l3 3 3-3M19 14V6",
  "data-dashboard":"M3 20h18M5 17v-5M10 17V8M15 17V4M20 17V10",
  monitor:"M3 5h18v14H3zM5 13h3l2-5 3 8 2-3h4",
  settings:"M12 8a4 4 0 1 0 0 8 4 4 0 1 0 0-8M10 2h4l.8 3 2 .9 2.7-1.5 2.1 3.6-2.3 2v3l2.3 2-2.1 3.6-2.7-1.5-2 .9-.8 3h-4l-.8-3-2-.9-2.7 1.5-2.1-3.6 2.3-2v-3l-2.3-2 2.1-3.6 2.7 1.5 2-.9z",
};
const CONTROLS = {running:"运行中",pausing:"暂停中",paused:"已暂停",resetting:"重置中",reset_failed:"重置未完成"};
const FLOW = ["control","collector","analysis","topics","planning","article","quality","publish"];
const initialDetail = {category:"works",status:"",role:"",search:"",order:"desc",page:1,day:""};
const allowedRoute = () => {
  const [id,sub=""]=(window.location.hash.replace(/^#\/?/,"")||"overview").split("/");
  return {id:NAV.some(n=>n.id===id)?id:"overview",sub};
};
const pathFor=(id,sub)=>"#/"+id+(sub?"/"+sub:"");
const stageBy=(stages,id)=>stages.find(s=>s.id===id);
const previewRows=stages=>{
  const article=stageBy(stages,"article")?.graphicPreviews;
  const video=stageBy(stages,"video")?.videoPreviews;
  return Array.isArray(article)||Array.isArray(video)?[...(article||[]),...(video||[])]:null;
};
const listCount=(value)=>Array.isArray(value)?value.length:null;
const sumAlerts=(groups)=>groups.reduce((n,g)=>n+(g.items?.length||0),0);

function NavIcon({id}){
  return <svg viewBox="0 0 24 24" width="19" height="19" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" strokeLinecap="round"><path d={iconPaths[id]}/></svg>;
}
function Sidebar({route,go,stats,value,error}){
  const cn=[{label:"运营",ids:NAV.slice(0,5)},{label:"系统",ids:NAV.slice(5)}];
  return <aside className="ws-sidebar" aria-label="工作台导航">
    <a className="ws-brand" href={pathFor("overview")} onClick={e=>{e.preventDefault();go("overview");}}>
      <span className="ws-brand-mark"><img src={yosoaiMark} alt="远朔科技" width="35" height="35"/></span>
      <span><strong>YoSoAi</strong><small>内容运营指挥台</small></span>
    </a>
    <div className="ws-project"><span className="ws-project-indicator"/><div><strong>AI 科技 B 端试点</strong><small>ai-b2b-pilot</small></div></div>
    <nav>
      {cn.map(group=><div className="ws-nav-group" key={group.label}><div className="ws-nav-label">{group.label}</div>{group.ids.map(item=><a key={item.id} href={pathFor(item.id)} className={route.id===item.id?"active":""} aria-current={route.id===item.id?"page":undefined}
        onClick={event=>{if(!event.metaKey&&!event.ctrlKey){event.preventDefault();go(item.id);}}}><NavIcon id={item.id}/><span>{item.label}</span>{item.id==="monitor"&&stats.critical.length>0&&<i className="ws-nav-count">{stats.critical.length}</i>}</a>)}</div>)}
    </nav>
    <div className="ws-side-footer"><span className={"ws-status-dot "+(error?"bad":value?"good":"warn")}/><div><strong>{error?"连接中断":value?"本机数据连接":"等待数据连接"}</strong><small>{value?.preview?"独立预览 · 只读":"项目数据隔离"}</small></div></div>
  </aside>;
}
function PeriodSelector({preset,range,draft,setDraft,compare,setCompare,setPeriod,selectRange,today}){
  return <div className="ad-range ws-range"><div className="ad-presets" role="group" aria-label="统计周期">{PRESETS.map(([key,label])=><button key={key} aria-pressed={preset===key} className={preset===key?"active":""} onClick={()=>setPeriod(key)}>{label}</button>)}</div>
    <div className="ad-range-right"><label>对比 <select aria-label="对比方式" value={compare} onChange={e=>setCompare(e.target.value)}><option value="previous">环比</option><option value="yoy">同比</option></select></label><span className="ad-range-date">{range.start} 至 {range.end}</span></div>
    {preset==="custom"&&<form className="ad-custom" onSubmit={e=>{e.preventDefault();if(draft.start<=draft.end&&(Date.parse(draft.end)-Date.parse(draft.start))/DAY<366)selectRange(draft);}}>
      <label>开始 <input aria-label="开始日期" type="date" required max={draft.end||today} value={draft.start} onChange={e=>setDraft(d=>({...d,start:e.target.value}))}/></label>
      <label>结束 <input aria-label="结束日期" type="date" required min={draft.start} max={today} value={draft.end} onChange={e=>setDraft(d=>({...d,end:e.target.value}))}/></label>
      <button className="ad-button primary" type="submit">应用</button>{(Date.parse(draft.end)-Date.parse(draft.start))/DAY>=366&&<small>最多366天</small>}
    </form>}
  </div>;
}
function SectionLabel({title,note,action}){return <div className="ad-section-label"><h2>{title}</h2>{action||<span>{note}</span>}</div>;}
function ViewLink({children,onClick}){return <button type="button" className="ad-link ws-view-link" onClick={onClick}>{children} <span aria-hidden="true">→</span></button>;}
function MetricLine({label,value,note,tone}){return <div className="ws-metric-line"><span>{label}</span><strong className={tone||""}>{value}</strong>{note&&<small>{note}</small>}</div>;}
function SmallKpis({items}){
  return <div className="ws-small-kpis">{items.map(item=><Kpi key={item.title} {...item}/>)}</div>;
}
function CoreMetrics({value,model,history,openHistory,go}){
  const {metrics,critical,warnings,workRows,validWorks,current,previous,verified,previousVerified,archives,workRate,prevRate,graphic,prevGraphic}=model;
  const status=history.error?"统计读取中断":history.loading?"正在统计":history.data?"已读取":"待连接";
  return <>
    <SectionLabel title="核心指标" note={"周期数据 · "+status+"　｜　实时指标独立刷新"}/>
    {history.error&&<p className="ad-notice warn">周期统计暂不可读{history.data?"，显示最近读取结果":""} <button onClick={history.reload}>重试</button></p>}
    <DataComponent id="workspace-kpis" queryId="analytics-period" kind="custom" variant="plain" showHeading={false} showActions={false} title="核心指标" sourceRows={workRows||[]} className="ad-kpi-wrapper">
      <div className="ad-kpis" data-reviewed-rows>
        <Kpi title="已验证公开内容" value={current&&archives?num(verified.length):"—"} suffix="篇" caption="周期 · 验证公开时间" delta={archives&&previous?{text:"对比期账本 "+num(previousVerified.length)+" 篇",tone:"neutral"}:null} onClick={()=>go("accounts","period-archive")}/>
        <Kpi title="Bot 工单完成率" value={pct(workRate)} caption="周期 · 完成 / 终态工单" tone="green" delta={change(workRate,prevRate,validWorks,true)} onClick={()=>openHistory()}/>
        <Kpi title="图文制作工单完成" value={num(graphic)} suffix="单" caption="周期 · 工单状态" delta={change(graphic,prevGraphic,validWorks)} onClick={()=>openHistory({role:"article",status:"done"})}/>
        <Kpi title="有效题池" value={num(metrics.topicCount)} suffix={metrics.topicCapacity?" / "+metrics.topicCapacity:""} caption={metrics.topicCount!=null&&metrics.topicCapacity?"实时 · 目标达成 "+pct(metrics.topicCount/metrics.topicCapacity):"实时 · 暂待核实"} onClick={()=>go("content-production","topics")}/>
        <Kpi title="异常与预警" value={value?num(critical.length):"—"} suffix="组异常" caption={value?"实时 · "+num(warnings.length)+" 组预警":"等待告警账本"} tone={critical.length?"red":"orange"} onClick={()=>go("monitor","critical")}/>
      </div>
    </DataComponent>
  </>;
}
function RuntimeStrip({value,model,go,openHistory}){
  const {metrics,sources,collectionRows}=model;
  const success=sum(collectionRows,r=>r.status==="success"),failed=sum(collectionRows,r=>r.status==="failed");
  return <div className="ws-runtime-strip">
    <button onClick={()=>go("bots","registered")}><span>已匹配 Bot</span><b>{num(metrics.registered)} <small>/ {num(metrics.planned)}</small></b></button>
    <button onClick={()=>go("bots","running")}><span>执行中环节</span><b>{num(metrics.running)}</b></button>
    <button onClick={()=>go("bots","waiting")}><span>Harness 待处理</span><b>{num(metrics.waiting)}</b></button>
    <button onClick={()=>openHistory({category:"collection"})}><span>采集成功率<span className="ws-mini-label"> 周期</span></span><b>{pct(success!=null&&failed!=null&&success+failed?success/(success+failed):null)}</b></button>
    <button className="ws-runtime-connection" onClick={()=>go("monitor","sources")}>
      <span className="ws-runtime-connection-copy">
        <span className="ws-runtime-connection-label">正常连接来源 <b>{value?num(sources.filter(s=>s.state==="ok").length):"—"} <small>/ {value?num(sources.length):"—"}</small></b></span>
        <span className="ws-connection-segments" aria-label={sources.length?sources.map(s=>s.label+" "+(STATUS[s.state]||s.state)).join("，"):"等待连接数据"}>
          {sources.map(s=><i key={s.id} className={statusTone(s.state)} title={s.label+" · "+(STATUS[s.state]||s.state)}/>)}
          {!sources.length&&<i className="neutral"/>}
        </span>
      </span>
      <span className="ws-runtime-arrow" aria-hidden="true">→</span>
    </button>
  </div>;
}
function TrendPanel({model,category,setCategory,metric,setMetric,openHistory}){
  const {current,previous}=model;
  const predicate=metric==="all"?()=>true:r=>r.status===metric;
  const a=sum(dataRows(current,category),predicate),b=sum(dataRows(previous,category),predicate);
  const delta=change(a,b,covered(current,category)&&covered(previous,category));
  if(metric==="all")delta.tone="neutral";
  if(["failed","stopped"].includes(metric)&&a!=null&&b!=null&&delta.tone!=="neutral")delta.tone=a>b?"bad":a<b?"good":"neutral";
  return <Panel title="运行趋势" sub={category==="works"?"按工单终态时间统计":"按采集运行结束时间统计"} action={<div className="ad-chart-controls"><select aria-label="趋势分类" value={category} onChange={e=>{setCategory(e.target.value);setMetric("all");}}><option value="works">Bot 工单</option><option value="collection">采集运行</option></select><select aria-label="趋势指标" value={metric} onChange={e=>setMetric(e.target.value)}><option value="all">全部</option>{(category==="works"?["done","failed","stopped"]:["success","failed"]).map(s=><option key={s} value={s}>{STATUS[s]}</option>)}</select></div>}>
    <div className="ad-trend-numbers"><strong>{num(a)}</strong><span>本期{category==="works"?"终态工单":"采集运行"} · {metric==="all"?"全部":STATUS[metric]}</span><span className={"ad-delta "+delta.tone}>{delta.text}</span></div>
    <DataComponent id="workspace-trend" queryId="analytics-period" kind="custom" variant="plain" title="周期运行趋势" showHeading={false} showActions={false} sourceRows={dataRows(current,category)||[]}><div data-reviewed-rows><Trend period={current} comparison={previous} category={category} metric={metric} onDay={day=>openHistory({category,status:metric==="all"?"":metric,day})}/></div></DataComponent>
    <div className="ad-coverage">{current?.[category]?.earliest?"最早留存 "+current[category].earliest+" · ":""}{!covered(current,category)?"本期历史覆盖不完整 · ":""}{!covered(previous,category)?"对比期覆盖不足":"对比按同等周期长度及当日已过时间"}</div>
  </Panel>;
}
function PriorityAlerts({model,value,error,go}){
  const groups=[...model.critical,...model.warnings];
  return <Panel title="需要关注" sub="实时 · 未关闭异常及预警" action={<ViewLink onClick={()=>go("monitor")}>查看全部</ViewLink>} className="ws-priority">
    <div className="ws-alert-summary"><div><span className="ws-status-dot bad"/> <strong>{value?num(model.critical.length):"—"}</strong><span>异常组</span></div><div><span className="ws-status-dot warn"/> <strong>{value?num(model.warnings.length):"—"}</strong><span>预警组</span></div></div>
    <div className="ws-priority-list">{groups.slice(0,4).map((group,i)=><button key={group.id+group.stage+i} onClick={()=>go("monitor",group.severity)}><i className={"ws-status-dot "+statusTone(group.severity)}/><span><strong>{group.title}</strong><small>{ROLES[group.stage]||group.stage} · {stamp(group.at)}</small></span><Badge tone={statusTone(group.severity)}>{num(group.items?.length)} 项</Badge></button>)}
      {!groups.length&&<p className="ad-empty">{value&&!error?"当前无可见异常或预警":"等待告警账本"}</p>}
    </div>
  </Panel>;
}
function FlowSummary({stages,go}){
  return <Panel title="内容工作链路" sub="实时 · 各环节当前 Harness 状态" action={<ViewLink onClick={()=>go("bots")}>工作链路明细</ViewLink>}>
    <div className="ws-flow">{FLOW.map(id=>{
      const stage=stageBy(stages,id);
      return <button key={id} onClick={()=>go("bots",id)} className="ws-flow-step"><span className={"ws-status-dot "+statusTone(stage?.state)}/><strong>{ROLES[id]}</strong><small>{STATUS[stage?.state]||"待核实"}</small></button>;
    })}</div>
  </Panel>;
}
function ProductionSummary({model,go}){
  const {metrics,stages,pending,qualityCount,elapsed}=model;
  const progress=metrics.topicCount!=null&&metrics.topicCapacity?metrics.topicCount/metrics.topicCapacity:null;
  return <Panel title="内容生产" sub="当前有效题池及成品 · 实际交付" action={<ViewLink onClick={()=>go("content-production")}>进入生产</ViewLink>}>
    <div className="ws-summary-metrics">
      <MetricLine label="策划简报" value={num(listCount(stageBy(stages,"planning")?.planningPreviews))}/>
      <MetricLine label="待发布成品" value={num(pending?.length)}/>
      <MetricLine label="质检通过" value={num(qualityCount)} tone="good"/>
    </div>
    <div className="ad-progress"><span>有效题池目标</span><b>{pct(progress)}</b><div><i style={{width:progress==null?"0":Math.min(100,progress*100)+"%"}}/></div></div>
    <div className="ad-elapsed"><span>本期图文工单平均耗时</span><strong>{elapsed.minutes==null?"—":elapsed.minutes.toFixed(1)+" 分钟"}</strong><small>有效时间 {elapsed.count} 单 · 含工单等待</small></div>
  </Panel>;
}
function AccountSummary({model,value,go}){
  const {archives}=model;
  return <Panel title="账号运营与转化" sub="发布归档及数据授权状态" action={<ViewLink onClick={()=>go("accounts")}>账号与发布</ViewLink>}>
    <div className="ad-platform"><span><strong>小红书</strong><small>累计已验证公开 {archives?num(archives.filter(a=>a.platform==="xiaohongshu").length):"—"} 篇</small></span><Badge tone="warn">指标待授权</Badge></div>
    <div className="ad-platform"><span><strong>微信公众号</strong><small>周刊人工交接 · {value?.wechatWeekly?.account_status||"等待刊期记录"}</small></span><Badge tone={value?.wechatWeekly?"blue":"neutral"}>{value?.wechatWeekly?"已接入刊期":"待接入"}</Badge></div>
    <div className="ad-conversion"><div><span>曝光 / 互动 / 转化</span><strong>—</strong><small>官方数据及转化事件待接入</small></div><div><span>真实自动化完成率</span><strong>—</strong><small>人工介入记录待接入</small></div></div>
  </Panel>;
}
function Overview({value,error,model,history,go,openHistory,trendProps}){
  return <>
    <CoreMetrics value={value} model={model} history={history} go={go} openHistory={openHistory}/>
    <RuntimeStrip value={value} model={model} go={go} openHistory={openHistory}/>
    <SectionLabel title="趋势与异常" note={model.previous?"对比期 "+rangeLabel(model.previous):"北京时间 · 自然日统计"}/>
    <div className="ws-overview-primary"><TrendPanel model={model} {...trendProps} openHistory={openHistory}/><PriorityAlerts value={value} error={error} model={model} go={go}/></div>
    <SectionLabel title="业务运行" note="实时快照（与周期筛选独立）"/>
    <FlowSummary stages={model.stages} go={go}/>
    <div className="ws-two-col"><ProductionSummary model={model} go={go}/><AccountSummary model={model} value={value} go={go}/></div>
  </>;
}
function AnalyticsPage({value,model,history,go,openHistory,trendProps,range,compare,detail,setDetail,historyRef}){
  return <>
    <CoreMetrics value={value} model={model} history={history} go={go} openHistory={openHistory}/>
    <SectionLabel title="趋势与分类对比" note={model.previous?"对比期 "+rangeLabel(model.previous):"北京时间 · 自然日统计"}/>
    <div className="ad-grid ad-trend-grid"><TrendPanel model={model} {...trendProps} openHistory={openHistory}/>
      <Panel title="Bot 环节执行分布" sub="本期终态工单 · 点击查看工单"><DataComponent id="workspace-role-bars" queryId="analytics-period" title="环节执行分布" kind="custom" variant="plain" showHeading={false} showActions={false} sourceRows={model.workRows||[]}><div data-reviewed-rows><BotBars rows={model.workRows} onRole={role=>openHistory({role})}/></div></DataComponent></Panel>
    </div>
    <div className="ws-two-col"><ProductionSummary model={model} go={go}/><AccountSummary model={model} value={value} go={go}/></div>
    <HistoryTable range={range} compare={compare} detail={detail} setDetail={setDetail} sectionRef={historyRef}/>
    <p className="ws-note">统计来源：项目采集运行账本、直接可见且非隐私工单、题池以及已验证公开归档。留存期限、重置和首次记录影响历史覆盖。</p>
  </>;
}
function PageTabs({tabs,active,onChange,label}){
  return <nav className="ws-tabs" aria-label={label}>{tabs.map(tab=><button key={tab.id} type="button" aria-current={active===tab.id?"page":undefined} className={active===tab.id?"active":""} onClick={()=>onChange(tab.id)}>{tab.label}{tab.count!=null&&<span>{num(tab.count)}</span>}</button>)}</nav>;
}
function ContentWorkspace({value,error,model,sub,go}){
  const {metrics,stages,pending,qualityCount}=model;
  const planning=stageBy(stages,"planning"),graphic=stageBy(stages,"article"),video=stageBy(stages,"video"),quality=stageBy(stages,"quality");
  const unavailable=error||!value||model.sources.some(item=>item.id==="harness"&&item.state==="unavailable");
  const tabs=[{id:"topics",label:"有效题池",count:metrics.topicCount},{id:"planning",label:"策划简报",count:listCount(planning?.planningPreviews)},{id:"previews",label:"待发布成品",count:pending?.length},{id:"quality",label:"质检回执",count:listCount(quality?.qualityReceipts)},{id:"weekly",label:"公众号周刊"}];
  const active=tabs.some(t=>t.id===sub)?sub:"topics", progress=metrics.topicCount!=null&&metrics.topicCapacity?metrics.topicCount/metrics.topicCapacity:null;
  return <>
    <SmallKpis items={[
      {title:"有效题池 · 实时",value:num(metrics.topicCount),suffix:metrics.topicCapacity?" / "+metrics.topicCapacity:"",caption:"目标完成率 "+pct(progress),onClick:()=>go("content-production","topics")},
      {title:"策划简报 · 实时",value:num(listCount(planning?.planningPreviews)),suffix:"份",caption:"当前有效简报回执",onClick:()=>go("content-production","planning")},
      {title:"待发布成品 · 实时",value:num(pending?.length),suffix:"份",caption:"图文与视频当前有效清单",onClick:()=>go("content-production","previews")},
      {title:"成品质检通过 · 实时",value:num(qualityCount),suffix:"份",caption:"当前成品绑定有效质检回执",tone:"green",onClick:()=>go("content-production","quality")},
    ]}/>
    <PageTabs label="内容生产分类" tabs={tabs} active={active} onChange={id=>go("content-production",id)}/>
    {active==="topics"&&<div className="ops-dashboard ws-legacy"><TopicPool pool={value?.topics} open unavailable={unavailable||!value?.topics}/></div>}
    {["planning","previews"].includes(active)&&<div className="ops-dashboard ws-legacy"><ContentPreviews planning={planning} graphic={graphic} video={video} unavailable={unavailable} format={stamp} only={active==="planning"?"ops-planning-list":"ops-graphic-list"}/></div>}
    {active==="quality"&&<div className="ws-two-col ws-align-start"><Panel title="当前可用质检通过成品" sub="通过回执需与成品版本及有效期匹配"><div className="ws-content-list">{(pending||[]).filter(r=>r.qualityPassed).map(r=><div key={r.identity||r.work}><span><strong>{r.title}</strong><small>{r.work} · {stamp(r.deliveredAt)}</small></span><Badge tone="good">已通过</Badge></div>)}{!qualityCount&&<p className="ad-empty">{pending?"暂无当前可核实的通过成品":"成品数据待确认"}</p>}</div><ViewLink onClick={()=>go("content-production","previews")}>前往成品预览</ViewLink></Panel><Panel title="最近质检回执" sub="按当前账本返回的回执展示" className="ws-receipt-panel"><div className="ops-dashboard ws-legacy">{quality?.qualityReceipts?.length?<QualityReceipts receipts={quality.qualityReceipts}/>:<p className="ad-empty">暂无可核实回执</p>}</div></Panel></div>}
    {active==="weekly"&&<div className="ops-dashboard ws-legacy">{value?.wechatWeekly?<WeeklyIssuePanel weekly={value.wechatWeekly}/>:<p className="ad-empty">公众号周刊账本暂不可读</p>}</div>}
  </>;
}
function BotWorkspace({value,model,sub,go,openHistory}){
  const {metrics,stages}=model;
  const allowedFilters=["all","registered","running","waiting","businessWaiting","missing"];
  const [filter,setFilter]=useState(allowedFilters.includes(sub)?sub:"all"),[selected,setSelected]=useState(ROLES[sub]?sub:null),[search,setSearch]=useState("");
  const filtered=stages.filter(s=>[s.title,s.bot,s.business,s.harnessStatus].some(v=>String(v||"").toLowerCase().includes(search.toLowerCase())));
  const onFilter=f=>{setFilter(f);setSelected(null);};
  const onSelect=id=>setSelected(id);
  return <>
    <SmallKpis items={[
      {title:"已匹配机器人",value:num(metrics.registered),suffix:metrics.planned?" / "+metrics.planned:"",caption:"本项目 Harness 角色名单",onClick:()=>onFilter("registered")},
      {title:"执行中环节",value:num(metrics.running),suffix:"个",caption:"当前 Harness 执行状态",tone:"green",onClick:()=>onFilter("running")},
      {title:"Harness 待处理",value:num(metrics.waiting),suffix:"个",caption:"调度等待或依赖",tone:"orange",onClick:()=>onFilter("waiting")},
      {title:"业务待处理",value:num(metrics.businessWaiting),suffix:"个",caption:"独立业务环节等待状态",tone:"orange",onClick:()=>onFilter("businessWaiting")},
    ]}/>
    <FlowSummary stages={stages} go={go}/>
    <div className="ws-bot-area">
      <section className="ws-bot-list"><div className="ws-list-toolbar"><input type="search" aria-label="搜索 Bot" placeholder="搜索环节、Bot 或业务结果" value={search} onChange={e=>{setSearch(e.target.value);setSelected(null);}}/><button className="ad-button" onClick={()=>openHistory({role:selected||""})}>周期工单明细 →</button></div>
      <div className="ops-dashboard ws-legacy"><StageTable rows={filtered} hasData={Boolean(value)} filter={filter} onFilter={onFilter} selected={selected} onSelect={onSelect} onOpenTopics={()=>go("content-production","topics")} topicCount={metrics.topicCount}/></div></section>
      <div className="ws-bot-side"><div className="ops-dashboard ws-legacy"><CollectorTrend data={value?.trend||[]} total={value?.totals}/></div><Panel title="采集与分析" sub="实时 · 独立运行队列">
        <MetricLine label="采集等待队列" value={num(stageBy(stages,"collector")?.queue)}/>
        <MetricLine label="热点分析" value={stageBy(stages,"analysis")?.business||"—"}/>
        <MetricLine label="最新分析批次" value={stageBy(stages,"analysis")?.latestBatch||"—"}/>
        <ViewLink onClick={()=>openHistory({category:"collection"})}>采集运行历史</ViewLink>
      </Panel></div>
    </div>
  </>;
}
function AccountsWorkspace({value,error,model,sub,go}){
  const {archives,verified,current,stages}=model,publish=stageBy(stages,"publish");
  const [archiveScope,setArchiveScope]=useState(sub==="period-archive"?"period":"all");
  const active=sub==="period-archive"?"archive":["release","archive","observations","conversion"].includes(sub)?sub:"release";
  const jobs=publish?.publicationJobs;
  const activeJobs=jobs?.filter(j=>!j.historical&&j.status!=="PRE_RESET_TASK"&&j.status!=="VERIFIED_PUBLIC");
  return <>
    <SmallKpis items={[
      {title:"累计验证公开",value:num(archives?.length),suffix:"篇",caption:"已归档且有公开验证回执",onClick:()=>go("accounts","archive")},
      {title:"本期验证公开",value:current&&archives?num(verified.length):"—",suffix:"篇",caption:"按验证时间与统计周期",onClick:()=>go("accounts","period-archive")},
      {title:"待处置发布工单",value:num(activeJobs?.length),suffix:"单",caption:"现行未验证公开排期",tone:"orange",onClick:()=>go("accounts","release")},
      {title:"业务转化率",value:"—",caption:"官方转化事件待接入",onClick:()=>go("accounts","conversion")},
    ]}/>
    <Panel title="平台账号" sub="实际接入与数据授权状态"><div className="ws-account-grid">
      <div className="ws-account-card"><img className="ws-platform-icon xhs" src={xiaohongshuLogo} alt=""/><div><h3>小红书</h3><p>已接入发布账本 · 运营指标待授权</p></div><Badge tone="warn">待数据授权</Badge></div>
      <div className="ws-account-card"><img className="ws-platform-icon wx" src={wechatOfficialAccountsLogo} alt=""/><div><h3>微信公众号</h3><p>{value?.wechatWeekly?.account_status||"刊期账本待接入"}</p></div><Badge tone={value?.wechatWeekly?"good":"neutral"}>{value?.wechatWeekly?"刊期已接入":"待接入"}</Badge></div>
    </div></Panel>
    <PageTabs label="账号与发布分类" tabs={[{id:"release",label:"发布排期",count:jobs?.length},{id:"archive",label:"已发布归档",count:archives?.length},{id:"observations",label:"平台受限观察"},{id:"conversion",label:"转化与授权"}]} active={active} onChange={id=>go("accounts",id)}/>
    {active==="release"&&<>
      <div className="ws-two-col ws-release-summary">
        <Panel title="今日自动精选" sub="小红书 · 按现行授权与发布窗口" className="ws-receipt-panel"><div className="ops-dashboard ws-legacy">{publish?.dailySelection?<DailySelection selection={publish.dailySelection} compact/>:<p className="ad-empty">暂无今日精选账本</p>}</div></Panel>
        <Panel title="公众号周刊" sub="刊期与人工交接" action={<Badge tone={value?.wechatWeekly?"good":"neutral"}>{value?.wechatWeekly?"刊期已接入":"待接入"}</Badge>}>
          <div className="ws-weekly-summary">
            <div><span>本周素材窗口</span><strong>{value?.wechatWeekly?.week_start?.slice(0,10)||"—"}{value?.wechatWeekly?.week_end&&" 至 "+value.wechatWeekly.week_end.slice(0,10)}</strong></div>
            <div><span>下期交付目标（北京时间）</span><strong>{value?.wechatWeekly?.next_handoff?stamp(value.wechatWeekly.next_handoff):"—"}</strong></div>
          </div>
          <ViewLink onClick={()=>go("content-production","weekly")}>查看周刊及人工交接</ViewLink>
        </Panel>
      </div>
      <Panel title="小红书发布工单" sub="排期、提交、平台回执及原因 · 北京时间" action={<span className="ws-note">{jobs?num(jobs.length)+" 单":""}</span>}>
        {jobs?.length?<PublicationJobsTable jobs={jobs}/>:<p className="ad-empty">暂无可见发布工单</p>}
      </Panel>
    </>}
    {active==="archive"&&<div className="ws-stack"><div className="ws-list-toolbar"><label>归档范围 <select aria-label="归档范围" value={archiveScope} onChange={e=>setArchiveScope(e.target.value)}><option value="all">累计全部</option><option value="period">所选统计周期</option></select></label><span className="ws-note">按验证公开时间筛选 · 公开时间未获知时保留原始状态</span></div><div className="ops-dashboard ws-legacy"><ContentPreviews archive={archiveScope==="period"?verified:archives} unavailable={error||!value} format={stamp} only="ops-published-archive"/></div></div>}
    {active==="observations"&&<div className="ops-dashboard ws-legacy"><PlatformObservations/></div>}
    {active==="conversion"&&<Panel title="业务转化与数据授权" sub="当前官方授权及业务事件接入情况"><div className="ws-conversion-grid">{[["曝光量","平台授权指标待接入"],["互动量","平台授权指标待接入"],["获客线索","转化事件待接入"],["转化率","转化事件及可比口径待接入"],["自动化完成率","人工介入标记待接入"]].map(([name,reason])=><div key={name}><span>{name}</span><strong>—</strong><small>{reason}</small></div>)}</div><ViewLink onClick={()=>go("accounts","observations")}>查看受限观察的原始窗口</ViewLink></Panel>}
  </>;
}
function SourcesPanel({sources,liveState,projectStatus}){
  return <Panel title="数据连接" sub="按现有账本心跳及状态实时读取"><div className="ws-source-body"><div className="ws-source-signal"><RuntimeOrb state={liveState}/><div><span className={"ad-live "+(liveState==="ok"?"good":liveState==="offline"?"bad":"warn")}><i/>{projectStatus}</span><strong>{sources.length?num(sources.filter(s=>s.state==="ok").length):"—"} <small>/ {sources.length?num(sources.length):"—"}</small></strong><span>正常连接来源</span></div></div><div className="ws-source-list">{sources.map(s=><div key={s.id}><span><strong>{s.label}</strong><small>{s.hint||"等待数据"}</small></span><time>{stamp(s.at)}</time><Badge tone={statusTone(s.state)}>{STATUS[s.state]||s.state}</Badge></div>)}{!sources.length&&<p className="ad-empty">等待首次连接</p>}</div></div></Panel>;
}
function MonitoringWorkspace({value,error,model,sub,go,checks,liveState,projectStatus}){
  const {sources,alerts,critical,warnings,stages}=model,monitor=stageBy(stages,"monitor")?.monitor;
  return <>
    <SmallKpis items={[
      {title:"当前异常组",value:value?num(critical.length):"—",caption:value?num(sumAlerts(critical))+" 项告警记录":"等待告警账本",tone:"red",onClick:()=>go("monitor","critical")},
      {title:"当前预警组",value:value?num(warnings.length):"—",caption:value?num(sumAlerts(warnings))+" 项告警记录":"等待告警账本",tone:"orange",onClick:()=>go("monitor","warning")},
      {title:"正常连接来源",value:value?num(sources.filter(s=>s.state==="ok").length):"—",suffix:value?" / "+sources.length:"",caption:"实时 · 当前连接状态",onClick:()=>go("monitor","sources")},
      {title:"监控待确认处置",value:num(monitor?.pendingReceipts),caption:"E01 监控账本",tone:"orange",onClick:()=>go("monitor","receipts")},
    ]}/>
    <div className="ws-two-col ws-monitor-grid">
      <div className="ws-stack" id="ws-alerts"><LiveAlerts key={sub} alerts={alerts} known={Boolean(value)&&!error&&sources.every(s=>!["offline","unavailable"].includes(s.state))} initialFilter={["critical","warning","info"].includes(sub)?sub:"all"}/></div>
      <div className="ws-stack" id="ws-sources"><SourcesPanel sources={sources} liveState={liveState} projectStatus={projectStatus}/><div className="ops-dashboard ws-legacy"><Heartbeat checks={checks} stamp={stamp}/></div></div>
    </div>
    <Panel title="E01 监控与恢复处置" sub="实际巡检、通知、恢复及历史回执" className="ws-receipt-panel"><div id="ws-receipts" className="ops-dashboard ws-legacy">{monitor?<MonitorReceipts monitor={monitor}/>:<p className="ad-empty">E01 处置账本暂不可读</p>}</div></Panel>
    <RecentEvents events={value?.events||[]}/>
  </>;
}
function ManagementWorkspace({value,error,applyControl}){
  const control=value?.control;
  return <>
    <Panel title="项目运行控制" sub="当前状态与原有管理权限"><div className="ws-management-grid">
      <MetricLine label="项目状态" value={CONTROLS[control?.mode]||"—"} tone={control?.mode==="running"?"good":"warn"}/>
      <MetricLine label="最近状态变更" value={stamp(control?.changedAt)}/>
      <MetricLine label="最近重置完成" value={stamp(control?.lastResetAt)}/>
      <MetricLine label="管理密码状态" value={control?control.passwordReady?"已设置":"待设置":"—"}/>
    </div>
    {value?.preview&&<p className="ad-notice warn">当前是独立只读预览。可查看操作与清空范围，实际执行需正式替换后通过管理密码验证。</p>}
    <div className="ops-dashboard ws-legacy ws-management-controls"><ProjectControls control={control} unavailable={error} onApplied={applyControl} readOnlyPreview={Boolean(value?.preview)}/></div>
    </Panel>
    <div className="ws-two-col ws-align-start">
      <Panel title="启停规则" sub="按当前项目门禁运行"><ol className="ws-management-rules"><li><strong>暂停项目</strong><p>停止接收新工作，在途任务按既有规则完成安全收尾。</p></li><li><strong>开启项目</strong><p>恢复接单，并按照线索时效规则及原有授权继续业务。</p></li><li><strong>重置线索与题池</strong><p>清空当前项目线索、分析记录和题池，取消旧采集待办。重置后保持暂停。</p></li></ol></Panel>
      <Panel title="重置后的数据与额度" sub="现行规则"><dl className="ws-management-rules"><div><dt>恢复额度</dt><dd>采集、分析、选题、策划、图文制作。</dd></div><div><dt>保留数据</dt><dd>已发布归档、平台运营数据、观察记录、历史工单、Bot 配置、来源规则及已占用发布额度。</dd></div><div><dt>项目隔离</dt><dd>按项目工作区、项目角色及项目 ID 统计，管理操作仅作用于当前项目。</dd></div></dl></Panel>
    </div>
  </>;
}
export function WorkspaceDashboard({value,error,working,refresh,checks,applyControl}){
  const [route,setRoute]=useState(allowedRoute),[preset,setPreset]=useState("7"),today=dateKey(new Date());
  const [range,setRange]=useState(()=>getRange("7",today)),[draft,setDraft]=useState(range),[compare,setCompare]=useState("previous");
  const [category,setCategory]=useState("works"),[metric,setMetric]=useState("all"),[detail,setDetail]=useState(initialDetail),[scrollToHistory,setScrollToHistory]=useState(false);
  const historyRef=useRef(null);
  useEffect(()=>{const sync=()=>{setRoute(allowedRoute());window.scrollTo({top:0,behavior:"instant"});};window.addEventListener("hashchange",sync);return()=>window.removeEventListener("hashchange",sync);},[]);
  const go=(id,sub="")=>{const next=pathFor(id,sub);if(window.location.hash!==next)window.location.hash=next;else setRoute({id,sub});};
  const openHistory=(patch={})=>{setDetail({...initialDetail,...patch});setScrollToHistory(true);go("data-dashboard");};
  useEffect(()=>{if(route.id==="data-dashboard"&&scrollToHistory&&historyRef.current){historyRef.current.scrollIntoView({block:"start",behavior:"smooth"});setScrollToHistory(false);}},[route.id,scrollToHistory]);
  useEffect(()=>{if(route.id==="monitor"&&["sources","receipts"].includes(route.sub)){const element=document.getElementById("ws-"+route.sub);element?.scrollIntoView({block:"start",behavior:"smooth"});}},[route.id,route.sub]);
  const selectRange=next=>{setRange(next);setDraft(next);setDetail(d=>({...d,day:"",page:1}));};
  const setPeriod=key=>{setPreset(key);if(key!=="custom")selectRange(getRange(key,today));};
  const history=useRemote("/api/dashboard/analytics?"+new URLSearchParams({...range,compare}));
  const current=history.data?.current,previous=history.data?.comparison,workRows=dataRows(current,"works"),prevRows=dataRows(previous,"works");
  const metrics=value?.metrics||{},sources=value?.sources||[],stages=value?.stages||[],alerts=value?.alerts||[],archives=value?.publishedArchive;
  const pending=previewRows(stages),qualityCount=pending?.filter(r=>r.qualityPassed).length;
  const model={
    current,previous,workRows,collectionRows:dataRows(current,"collection"),metrics,sources,stages,alerts,archives,pending,qualityCount,
    verified:archives?.filter(r=>after(r.verifiedAt,current))||[],previousVerified:archives?.filter(r=>after(r.verifiedAt,previous))||[],
    critical:alerts.filter(a=>a.severity==="critical"),warnings:alerts.filter(a=>a.severity==="warning"),
    workRate:terminalRate(current),prevRate:terminalRate(previous),validWorks:covered(current,"works")&&covered(previous,"works"),
    graphic:sum(workRows,r=>r.role==="article"&&r.status==="done"),prevGraphic:sum(prevRows,r=>r.role==="article"&&r.status==="done"),elapsed:elapsedInfo(workRows),
  };
  const projectStatus=error?"连接中断":!value?"正在连接":value.control?.mode!=="running"?(CONTROLS[value.control?.mode]||"状态待核实"):sources.some(s=>["offline","unavailable"].includes(s.state))?"部分来源中断":"系统在线";
  const liveState=error?"offline":projectStatus==="系统在线"?"ok":"attention";
  const page=NAV.find(n=>n.id===route.id)||NAV[0],showPeriod=["overview","data-dashboard","accounts"].includes(route.id),trendProps={category,setCategory,metric,setMetric};
  return <div className="ad-dashboard ws-dashboard notranslate" lang="zh-CN" translate="no" data-dashboard-layout="full-width">
    <Sidebar route={route} go={go} stats={model} value={value} error={error}/>
    <div className="ws-main">
      <header className="ws-header" data-status={liveState}><RuntimeParticles/><div className="ws-header-copy"><div className="ws-breadcrumb">内容运营 / {page.label}</div><div className="ad-title-row"><h1>{page.label}</h1>{value?.preview&&<Badge tone="blue">独立预览</Badge>}</div><p>{page.description}</p></div><div className="ws-header-actions"><span className={"ad-live "+(projectStatus==="系统在线"?"good":error?"bad":"warn")}><i/>{projectStatus}</span><small>{value?"更新 "+stamp(value.generatedAt)+"（北京时间）":"等待数据"}</small><button className="ad-button" onClick={()=>{refresh();history.reload();}} disabled={working}>↻ 刷新</button></div></header>
      {error&&<p className="ad-notice bad" role="status">实时连接中断，部分内容可能为上次读取结果。</p>}
      {showPeriod&&<PeriodSelector {...{preset,range,draft,setDraft,compare,setCompare,setPeriod,selectRange,today}}/>}
      <div className="ws-page" data-view={route.id}>
        {route.id==="overview"&&<Overview {...{value,error,model,history,go,openHistory,trendProps}}/>}
        {route.id==="data-dashboard"&&<AnalyticsPage {...{value,model,history,go,openHistory,trendProps,range,compare,detail,setDetail,historyRef}}/>}
        {route.id==="content-production"&&<ContentWorkspace {...{value,error,model,sub:route.sub,go}}/>}
        {route.id==="bots"&&<BotWorkspace key={route.sub} {...{value,model,sub:route.sub,go,openHistory}}/>}
        {route.id==="accounts"&&<AccountsWorkspace key={route.sub} {...{value,error,model,sub:route.sub,go}}/>}
        {route.id==="monitor"&&<MonitoringWorkspace {...{value,error,model,sub:route.sub,go,checks,liveState,projectStatus}}/>}
        {route.id==="settings"&&<ManagementWorkspace {...{value,error,applyControl}}/>}
      </div>
      <footer className="ws-footer"><span>内容运营系统 · ai-b2b-pilot</span><span>北京时间 · 实时状态每 5 秒刷新 · 周期统计每 15 秒刷新</span></footer>
    </div>
  </div>;
}
