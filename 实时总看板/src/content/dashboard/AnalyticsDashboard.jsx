import React, { useEffect, useMemo, useRef, useState } from "react";
import { DataComponent } from "../../data-app-public.jsx";
import { ContentPreviews } from "./ContentPreviews.jsx";
import { TopicPool } from "./TopicPool.jsx";
import { WeeklyIssuePanel } from "./WeeklyIssuePanel.jsx";
import "./analytics.css";

const ROLES = {control:"总控调度",collector:"信息采集",analysis:"热点分析",topics:"选题管理",planning:"内容策划",article:"图文制作",video:"视频制作",quality:"内容质检",publish:"平台发布",metrics:"运营数据",optimize:"运营优化",engage:"评论与私信",monitor:"系统监控","wechat-weekly":"公众号周刊"};
const STATUS = {done:"完成",failed:"失败",stopped:"停止",success:"成功",running:"执行中",waiting:"待处理",idle:"待命",missing:"未匹配",offline:"离线",ok:"正常",attention:"需关注",unavailable:"读取中断",unknown:"未知"};
const PRESETS = [["today","今日"],["yesterday","昨日"],["7","最近7天"],["30","最近30天"],["week","本周"],["month","本月"],["custom","自定义"]];
const DAY = 86400000;
const fmt = new Intl.DateTimeFormat("zh-CN",{timeZone:"Asia/Shanghai",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false});
const dateKey = date => new Intl.DateTimeFormat("en-CA",{timeZone:"Asia/Shanghai",year:"numeric",month:"2-digit",day:"2-digit"}).format(date);
const dateShift = (day,n) => new Date(Date.parse(day+"T00:00:00Z")+n*DAY).toISOString().slice(0,10);
const dayOf = at => at ? dateKey(new Date(at)) : "";
const stamp = at => at ? fmt.format(new Date(at)) : "—";
const num = n => n == null ? "—" : Number(n).toLocaleString("zh-CN");
const pct = n => n == null ? "—" : (n*100).toFixed(1)+"%";
const statusTone = status => ["done","success","ok"].includes(status)?"good":["failed","offline","unavailable","critical"].includes(status)?"bad":["waiting","attention","warning","stopped","missing"].includes(status)?"warn":"neutral";
const sum = (rows, predicate = () => true) => rows?.reduce((n,row)=>n+(predicate(row)?row.count:0),0) ?? null;
const dataRows = (period, category) => {
  const data=period?.[category];
  if(!data?.earliest || data.earliest>rangeEnd(period)) return null;
  return data.daily;
};
const rangeEnd = period => dateShift(period.endExclusive.slice(0,10),period.endExclusive.slice(11,19)==="00:00:00"?-1:0);
const elapsedInfo = rows => {
  const items=rows?.filter(r=>r.role==="article"&&r.status==="done")||[];
  const count=items.reduce((n,r)=>n+(r.elapsedCount||0),0);
  return {count,minutes:count?items.reduce((n,r)=>n+(r.elapsedMs||0),0)/count/60000:null};
};
const covered = (period,category) => Boolean(period?.[category]?.earliest && period[category].earliest < period.start.slice(0,10));
const terminalRate = period => {const rows=dataRows(period,"works"); const n=sum(rows); return n ? sum(rows,r=>r.status==="done")/n : null;};
const rangeLabel = period => period ? period.start.slice(0,10)+" — "+dateShift(period.endExclusive.slice(0,10),period.endExclusive.slice(11,19)==="00:00:00"?-1:0) : "—";
const after = (at,period) => at && period && Date.parse(at)>=Date.parse(period.start) && Date.parse(at)<Date.parse(period.endExclusive);
const getRange = (preset, today) => {
  let start=today,end=today;
  if(preset==="yesterday") start=end=dateShift(today,-1);
  if(preset==="7"||preset==="30") start=dateShift(today,1-Number(preset));
  if(preset==="week") start=dateShift(today,-((new Date(today+"T00:00:00Z").getUTCDay()+6)%7));
  if(preset==="month") start=today.slice(0,7)+"-01";
  return {start,end};
};

function useRemote(url, interval=15000) {
  const [state,setState]=useState({url:null,data:null,error:false,loading:true});
  const [revision,setRevision]=useState(0);
  useEffect(()=>{
    let active=true, pending=false, controller;
    async function load(){
      if(pending)return;
      pending=true; controller=new AbortController();
      setState(s=>s.url===url?{...s,loading:!s.data}:{url,data:null,error:false,loading:true});
      const timeout=setTimeout(()=>controller.abort(),10000);
      try {
        const response=await fetch(url,{signal:controller.signal,cache:"no-store"});
        if(!response.ok)throw new Error();
        const data=await response.json();
        if(active)setState({url,data,error:false,loading:false});
      }catch{if(active)setState(s=>({url,data:s.url===url?s.data:null,error:true,loading:false}));}
      finally{pending=false;clearTimeout(timeout);}
    }
    load();const timer=setInterval(load,interval);
    return()=>{active=false;clearInterval(timer);controller?.abort();};
  },[url,interval,revision]);
  return {...(state.url===url?state:{data:null,error:false,loading:true}),reload:()=>setRevision(v=>v+1)};
}
function Badge({ children,tone="neutral" }) {return <span className={"ad-badge "+tone}>{children}</span>;}
function Panel({title,sub,children,action,className=""}){return <section className={"ad-panel "+className}><header className="ad-panel-head"><div><h2>{title}</h2>{sub&&<p>{sub}</p>}</div>{action}</header>{children}</section>;}
function Kpi({title,value,suffix,caption,delta,tone="blue",onClick}){
  return <button className={"ad-kpi "+tone} onClick={onClick} title={caption}><span className="ad-kpi-title">{title}<span aria-hidden="true">↗</span></span><strong>{value}<small>{suffix}</small></strong><span className="ad-kpi-foot">{delta&&<span className={"ad-delta "+delta.tone}>{delta.text}</span>}{caption}</span></button>;
}
function change(a,b,valid,rate=false){
  if(!valid||a==null||b==null)return {text:"对比数据不足",tone:"neutral"};
  const diff=a-b;
  if(rate)return {text:(diff>0?"+":"")+(diff*100).toFixed(1)+"个百分点",tone:diff>0?"good":diff<0?"bad":"neutral"};
  if(!b)return {text:"上期基数为0",tone:"neutral"};
  const v=diff/b;
  return {text:(v>0?"+":"")+(v*100).toFixed(1)+"%",tone:v>0?"good":v<0?"warn":"neutral"};
}
function Trend({period,comparison,category,metric,onDay}){
  const days=useMemo(()=>{
    if(!period)return [];
    const out=[];let d=period.start.slice(0,10);
    while(d<=period.endExclusive.slice(0,10)&&out.length<366){
      if(d===period.endExclusive.slice(0,10)&&period.endExclusive.slice(11,19)==="00:00:00")break;
      out.push(d); d=dateShift(d,1);
    }
    return out;
  },[period]);
  const predicate=metric==="all"?()=>true:r=>r.status===metric;
  const series=(p,key)=>days.map((d,i)=>{
    const local=p?dateShift(p.start.slice(0,10),i):null;
    return local&&p[key]?.earliest&&local>=p[key].earliest?sum(p[key].daily,r=>r.day===local&&predicate(r)):null;
  });
  const values=series(period,category), prev=series(comparison,category);
  if(!values.length||values.every(v=>v==null))return <div className="ad-empty">该统计范围暂无可核实的趋势记录</div>;
  const max=Math.max(1,...values.filter(v=>v!=null),...prev.filter(v=>v!=null));
  const top=18,bottom=171,left=42,right=615;
  const step=(right-left)/Math.max(1,days.length-1), x=i=>days.length===1?(left+right)/2:left+i*step, y=v=>bottom-v/max*(bottom-top);
  const path=arr=>arr.map((v,i)=>v==null?"":((i===0||arr[i-1]==null?"M":"L")+x(i)+" "+y(v))).join(" ");
  const ticks=[0,.25,.5,.75,1].map(k=>Math.round(max*k)).filter((v,i,a)=>a.indexOf(v)===i);
  return <div className="ad-chart">
    <svg viewBox="0 0 640 205" role="img" aria-label="按北京时间日期展示当前及对比周期完成量">
      {ticks.map(v=><g key={v}><line x1={left} x2={right} y1={y(v)} y2={y(v)} stroke="#e5eaf2" strokeDasharray={v?"3 4":""}/><text x={left-8} y={y(v)+4} textAnchor="end">{v}</text></g>)}
      <path d={path(prev)} fill="none" stroke="#a0aec0" strokeWidth="2" strokeDasharray="5 5" strokeLinejoin="round"/>
      <path d={path(values)} fill="none" stroke="#2563eb" strokeWidth="2.8" strokeLinejoin="round" strokeLinecap="round"/>
      {values.map((v,i)=>v!=null&&<g key={days[i]} onClick={()=>onDay(days[i])} tabIndex={days.length>40?-1:0} role="button" aria-label={days[i]+" "+v+" 条，查看明细"} onKeyDown={e=>{if(e.key==="Enter"||e.key===" ")onDay(days[i]);}} className="ad-chart-point"><title>{days[i]} · 本期 {v} · 对比 {prev[i]??"暂无"}</title><circle cx={x(i)} cy={y(v)} r={Math.max(2,Math.min(4,step/4))} fill="#2563eb" stroke="#fff" strokeWidth="1.4"/><circle cx={x(i)} cy={y(v)} r={Math.max(4,Math.min(13,step/2))} fill="transparent"/></g>)}
      {days.map((d,i)=>(i===0||i===days.length-1||i%Math.max(1,Math.ceil(days.length/6))===0)&&<text key={d} x={x(i)} y={195} textAnchor={i===0?"start":i===days.length-1?"end":"middle"}>{d.slice(5)}</text>)}
    </svg>
    <div className="ad-chart-legend"><span><i/> 本期</span><span><i className="ad-dashed"/> 对比周期</span><small>点击数据点查看当天记录</small></div>
  </div>;
}
function BotBars({rows,onRole}){
  if(!rows)return <div className="ad-empty">工单账本暂不可读</div>;
  const items=Object.keys(ROLES).map(role=>({role,done:sum(rows,r=>r.role===role&&r.status==="done"),failed:sum(rows,r=>r.role===role&&r.status==="failed"),stopped:sum(rows,r=>r.role===role&&r.status==="stopped")})).filter(r=>r.done+r.failed+r.stopped).sort((a,b)=>(b.done+b.failed+b.stopped)-(a.done+a.failed+a.stopped));
  const max=Math.max(1,...items.map(r=>r.done+r.failed+r.stopped));
  return items.length?<div className="ad-bars">{items.map(r=><button className="ad-bar-row" key={r.role} onClick={()=>onRole(r.role)} title={ROLES[r.role]+" · 完成 "+r.done+" · 失败 "+r.failed+" · 停止 "+r.stopped}><span>{ROLES[r.role]}</span><span className="ad-bar-track"><i style={{width:r.done/max*100+"%"}}/><i className="bad" style={{width:r.failed/max*100+"%"}}/><i className="warn" style={{width:r.stopped/max*100+"%"}}/></span><b>{r.done+r.failed+r.stopped}</b></button>)}<div className="ad-chart-legend"><span><i/> 完成</span><span><i className="ad-red"/> 失败</span><span><i className="ad-orange"/> 停止</span></div></div>:<p className="ad-empty">本期无终态工单</p>;
}
function csv(rows,filename){
  const escape=value=>{let text=String(value??"");if(/^[=+\-@\t\r]/.test(text))text="'"+text;return '"'+text.replaceAll('"','""')+'"';};
  const data=[["时间（北京时间）","类型","编号","状态","记录","原因"],...rows.map(r=>[r.at?new Date(r.at).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai"}):"",ROLES[r.category]||r.category,r.id,STATUS[r.status]||r.status,r.detail,r.reason])].map(r=>r.map(escape).join(",")).join("\r\n");
  const url=URL.createObjectURL(new Blob(["\uFEFF",data],{type:"text/csv;charset=utf-8"}));const a=document.createElement("a");a.href=url;a.download=filename;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function HistoryTable({range,compare,detail,setDetail,sectionRef}){
  const {category,status,role,search,order,page,day}=detail;
  const dates=day?{start:day,end:day}:range;
  const params=new URLSearchParams({...dates,compare,category,status,role,search,order,page:String(page)});
  const url="/api/dashboard/analytics/details?"+params;
  const remote=useRemote(url,30000);
  const [expanded,setExpanded]=useState(null),[exportNote,setExportNote]=useState("");
  const update=(patch)=>{setDetail(d=>({...d,...patch,page:1}));setExpanded(null);setExportNote("");};
  const rows=remote.data?.items||[], total=remote.data?.total;
  const pages=Math.max(1,Math.ceil((total||0)/20));
  async function exportRows(){
    setExportNote("正在生成 CSV");
    try{const response=await fetch(url+"&export=1");if(!response.ok)throw new Error();const data=await response.json();
      if(data.total>data.items.length){setExportNote("记录超过1万条，请缩小日期范围再导出");return;}
      csv(data.items,"运营明细_"+dates.start+"_"+dates.end+".csv");setExportNote("已导出 "+data.items.length+" 条记录");
    }catch{setExportNote("导出失败，请重试");}
  }
  return <section ref={sectionRef} className="ad-panel ad-history" aria-label="周期任务明细"><header className="ad-panel-head"><div><h2>周期任务明细</h2><p>{dates.start} — {dates.end} · 账本记录实际结束时间</p></div><button className="ad-button" disabled={remote.loading||remote.error||total==null} onClick={exportRows}>↓ 导出 CSV</button></header>
    <div className="ad-table-controls"><select aria-label="记录分类" value={category} onChange={e=>update({category:e.target.value,status:"",role:""})}><option value="works">Bot 工单</option><option value="collection">采集运行</option></select>
      <select aria-label="记录状态" value={status} onChange={e=>update({status:e.target.value})}><option value="">全部状态</option>{(category==="works"?["done","failed","stopped"]:["success","failed"]).map(s=><option key={s} value={s}>{STATUS[s]}</option>)}</select>
      {category==="works"&&<select aria-label="Bot 分类" value={role} onChange={e=>update({role:e.target.value})}><option value="">全部 Bot</option>{Object.entries(ROLES).filter(([r])=>r!=="wechat-weekly").map(([r,l])=><option key={r} value={r}>{l}</option>)}</select>}
      <input type="search" aria-label="搜索记录" placeholder={category==="works"?"搜索工单号 / 标题":"搜索来源 / 运行编号"} value={search} onChange={e=>update({search:e.target.value})}/>
      {day&&<button className="ad-button" onClick={()=>update({day:""})}>清除日期下钻 ×</button>}
    </div>
    {remote.error&&<p className="ad-notice bad">明细读取失败{remote.data?"，显示上次读取记录":""} <button onClick={remote.reload}>重试</button></p>}
    <div className="ad-table-scroll"><table><thead><tr><th><button onClick={()=>update({order:order==="asc"?"desc":"asc"})}>结束时间 {order==="asc"?"↑":"↓"}</button></th><th>环节 / 来源</th><th>编号</th><th>状态</th><th>任务记录</th><th>详情</th></tr></thead><tbody>
      {rows.map((r,i)=><React.Fragment key={r.id+"-"+r.category+"-"+r.at+"-"+i}><tr><td>{stamp(r.at)}</td><td>{ROLES[r.category]||r.category}</td><td className="ad-mono">{r.id}</td><td><Badge tone={statusTone(r.status)}>{STATUS[r.status]||r.status}</Badge></td><td className="ad-truncate" title={r.detail}>{r.detail}</td><td><button className="ad-link" onClick={()=>setExpanded(expanded===i?null:i)}>{expanded===i?"收起":"查看"}</button></td></tr>{expanded===i&&<tr><td colSpan="6"><div className="ad-record-detail"><strong>{r.detail}</strong><p>结束于 {stamp(r.at)}（北京时间） · {STATUS[r.status]||r.status}</p>{r.reason&&<p>原因 / 记录说明 {r.reason}</p>}</div></td></tr>}</React.Fragment>)}
      {!rows.length&&<tr><td colSpan="6" className="ad-empty">{remote.loading?"正在读取记录…":remote.error?"账本暂不可读":"没有符合筛选条件的记录"}</td></tr>}
    </tbody></table></div><footer className="ad-table-foot"><span>{total==null?"—":num(total)+" 条记录"} {exportNote&&" · "+exportNote}</span><div><button disabled={page<=1} onClick={()=>setDetail(d=>({...d,page:page-1}))}>上一页</button><span>{page} / {pages}</span><button disabled={page>=pages} onClick={()=>setDetail(d=>({...d,page:page+1}))}>下一页</button></div></footer>
  </section>;
}
function LiveAlerts({alerts,known}){
  const [filter,setFilter]=useState("all");
  const filtered=alerts.filter(a=>filter==="all"||a.severity===filter);
  return <Panel title="异常与预警" sub="实时 · 当前未关闭的告警组" action={<select aria-label="告警级别" value={filter} onChange={e=>setFilter(e.target.value)}><option value="all">全部</option><option value="critical">异常</option><option value="warning">预警</option><option value="info">提示</option></select>} className="ad-alert-panel">
    {!known&&<p className="ad-notice warn">告警来源尚未全部确认</p>}
    <div className="ad-alerts">{filtered.map((a,i)=><details key={a.id+"-"+a.stage+"-"+i}><summary><span className={"ad-alert-dot "+statusTone(a.severity)}/><span><strong>{a.title}</strong><small>{ROLES[a.stage]||a.stage} · {stamp(a.at)}</small></span><Badge tone={statusTone(a.severity)}>{a.items?.length||0} 条</Badge><span className="ad-chevron">›</span></summary><ul>{(a.items||[]).map((item,j)=><li key={j}><span>{item.label}</span><small>{stamp(item.at)}</small></li>)}</ul></details>)}
    {!filtered.length&&<p className="ad-empty">{known?"当前筛选无告警":"等待告警账本"}</p>}</div>
  </Panel>;
}
function LiveStages({stages,onRole}){
  return <Panel title="Bot 运行状态" sub="实时 · 展开查看业务结果和任务状态"><div className="ad-stage-list">{stages.map(r=><details key={r.id}><summary><span><strong>{r.title}</strong><small>{r.business}</small></span><Badge tone={statusTone(r.state)}>{STATUS[r.state]||r.state}</Badge><span className="ad-chevron">›</span></summary><div className="ad-stage-detail"><p>{r.bot||"角色尚未匹配"} · {r.harnessStatus||"暂无任务状态"} · {stamp(r.harnessAt)}</p><p>执行中 {num(r.running)} 单 · 等待 {num(r.pending)} 单 · 业务状态 {STATUS[r.serviceState]||"待确认"}</p><p>{r.business}{r.notice?" · "+r.notice:""}</p><button className="ad-link" onClick={()=>onRole(r.id)}>查看本期终态工单 →</button></div></details>)}</div></Panel>;
}
function RecentEvents({events}){
  const [search,setSearch]=useState("");
  const rows=events.filter(r=>[r.title,r.detail,ROLES[r.stage]].some(v=>String(v||"").toLowerCase().includes(search.toLowerCase())));
  return <section className="ad-panel ad-content-panel"><details><summary className="ad-observation-summary"><span><strong>最近运行事件</strong><small>实时账本 · 最近 {events.length} 条</small></span><span className="ad-chevron">›</span></summary><div className="ad-table-controls ad-event-search"><input aria-label="搜索最近运行事件" value={search} onChange={e=>setSearch(e.target.value)} placeholder="搜索环节、事件或结果"/></div><div className="ad-events">{rows.map(r=><div key={r.id}><time>{stamp(r.at)}</time><span><strong>{ROLES[r.stage]||r.stage} · {r.title}</strong><small>{r.detail}</small></span><Badge tone={statusTone(r.tone)}>{r.tone==="critical"?"异常":r.tone==="ok"?"正常":"记录"}</Badge></div>)}{!rows.length&&<p className="ad-empty">暂无符合条件的事件</p>}</div></details></section>;
}
export function AnalyticsDashboard({value,error,working,refresh,observations}){
  const today=dateKey(new Date());
  const [preset,setPreset]=useState("7"),[range,setRange]=useState(()=>getRange("7",today)),[draft,setDraft]=useState(range),[compare,setCompare]=useState("previous"),[metric,setMetric]=useState("all");
  const [chartCategory,setChartCategory]=useState("works"),[detail,setDetail]=useState({category:"works",status:"",role:"",search:"",order:"desc",page:1,day:""}),[topicOpen,setTopicOpen]=useState(false);
  const historyRef=useRef(null),archiveRef=useRef(null),alertsRef=useRef(null),topicRef=useRef(null),accountsRef=useRef(null);
  const rangeParams=new URLSearchParams({...range,compare});
  const history=useRemote("/api/dashboard/analytics?"+rangeParams);
  const current=history.data?.current,previous=history.data?.comparison;
  const workRows=dataRows(current,"works"),prevRows=dataRows(previous,"works");
  const elapsed=elapsedInfo(workRows);
  const workRate=terminalRate(current),prevRate=terminalRate(previous);
  const graphic=sum(workRows,r=>r.role==="article"&&r.status==="done"),prevGraphic=sum(prevRows,r=>r.role==="article"&&r.status==="done");
  const collectionRows=dataRows(current,"collection");
  const collSuccess=sum(collectionRows,r=>r.status==="success"),collFailed=sum(collectionRows,r=>r.status==="failed");
  const trendPredicate=metric==="all"?()=>true:r=>r.status===metric;
  const trendCurrent=sum(dataRows(current,chartCategory),trendPredicate),trendPrevious=sum(dataRows(previous,chartCategory),trendPredicate);
  const trendDelta=change(trendCurrent,trendPrevious,covered(current,chartCategory)&&covered(previous,chartCategory));
  if(metric==="all")trendDelta.tone="neutral";
  if(["failed","stopped"].includes(metric)&&trendCurrent!=null&&trendPrevious!=null&&trendDelta.tone!=="neutral")
    trendDelta.tone=trendCurrent>trendPrevious?"bad":trendCurrent<trendPrevious?"good":"neutral";
  const stats=value?.metrics||{},stages=value?.stages||[],sources=value?.sources||[],alerts=value?.alerts||[],archives=value?.publishedArchive;
  const verified=archives?.filter(r=>after(r.verifiedAt,current))||[],previousVerified=archives?.filter(r=>after(r.verifiedAt,previous))||[],critical=alerts.filter(a=>a.severity==="critical"),warnings=alerts.filter(a=>a.severity==="warning");
  const validWorks=covered(current,"works")&&covered(previous,"works");
  const alertsKnown=!!value&&!error&&sources.every(s=>!["unavailable","offline"].includes(s.state));
  const state=error?"连接中断":!value?"正在连接":value.control?.mode!=="running"?"项目 "+(value.control?.mode||"状态未知"):sources.some(s=>["offline","unavailable"].includes(s.state))?"部分来源中断":"系统在线";
  const openHistory=(patch={})=>{setDetail(d=>({...d,category:"works",status:"",role:"",search:"",day:"",...patch,page:1}));historyRef.current?.scrollIntoView({behavior:"smooth",block:"start"});};
  const scroll=ref=>ref.current?.scrollIntoView({behavior:"smooth",block:"start"});
  const selectRange=(next)=>{setRange(next);setDraft(next);setDetail(d=>({...d,day:"",page:1}));};
  const setPeriod=key=>{setPreset(key);if(key!=="custom")selectRange(getRange(key,today));};
  const stage=id=>stages.find(s=>s.id===id);
  const periodStatus=history.error?"统计读取中断":history.loading?"正在统计":history.data?"已读取":"待连接";
  const previewCount=stage("article")?.graphicPreviews?.length;
  const qualityCount=stage("article")?.graphicPreviews?.filter(r=>r.qualityPassed).length;
  return <div className="ad-dashboard" lang="zh-CN" translate="no" data-dashboard-layout="full-width">
    <header className="ad-top"><div className="ad-head-left"><a className="ad-back" href="#/overview">‹ 返回总览</a><div><div className="ad-title-row"><h1>数据看板</h1><Badge tone="blue">AI 科技 B 端试点</Badge></div><p>内容运营 · 业务结果与自动化运行监测</p></div></div><div className="ad-top-right"><span className={"ad-live "+(state==="系统在线"?"good":"warn")}><i/>{state}</span><small>{value?"更新 "+stamp(value.generatedAt)+"（北京时间）":"等待数据"}</small><button className="ad-button" onClick={()=>{refresh();history.reload();}} disabled={working}>↻ 刷新</button></div></header>
    {error&&<p className="ad-notice bad" role="status">实时状态连接中断，部分内容可能为上次读取结果。</p>}
    <div className="ad-range"><div className="ad-presets" role="group" aria-label="统计周期">{PRESETS.map(([key,label])=><button key={key} className={preset===key?"active":""} onClick={()=>setPeriod(key)}>{label}</button>)}</div><div className="ad-range-right"><label>对比 <select aria-label="对比方式" value={compare} onChange={e=>setCompare(e.target.value)}><option value="previous">环比</option><option value="yoy">同比</option></select></label><span className="ad-range-date">{range.start} 至 {range.end}</span></div>
      {preset==="custom"&&<form className="ad-custom" onSubmit={e=>{e.preventDefault();if(draft.start<=draft.end&&((Date.parse(draft.end)-Date.parse(draft.start))/DAY)<366)selectRange(draft);}}><label>开始 <input type="date" required max={draft.end||today} value={draft.start} onChange={e=>setDraft(d=>({...d,start:e.target.value}))}/></label><label>结束 <input type="date" required min={draft.start} max={today} value={draft.end} onChange={e=>setDraft(d=>({...d,end:e.target.value}))}/></label><button className="ad-button primary" type="submit">应用</button>{(Date.parse(draft.end)-Date.parse(draft.start))/DAY>=366&&<small>最多366天</small>}</form>}
    </div>
    <div className="ad-section-label"><h2>核心指标</h2><span>周期数据 · {periodStatus} · 实时状态随看板刷新</span></div>
    {history.error&&<p className="ad-notice warn">历史统计暂不可读{history.data?"，显示最近读取结果":""} <button onClick={history.reload}>重试</button></p>}
    <DataComponent id="analytics-kpis" queryId="analytics-period" kind="custom" variant="plain" showHeading={false} showActions={false} title="核心指标" sourceRows={workRows||[]} className="ad-kpi-wrapper">
      <div className="ad-kpis" data-reviewed-rows>
        <Kpi title="已验证公开内容" value={current&&archives?num(verified.length):"—"} suffix="篇" caption="按验证公开时间 · 小红书归档" delta={archives&&previous?{text:"对比期账本 "+num(previousVerified.length)+" 篇",tone:"neutral"}:null} onClick={()=>scroll(archiveRef)}/>
        <Kpi title="Bot工单完成率" value={pct(workRate)} caption="完成 /（完成＋失败＋停止）" tone="green" delta={change(workRate,prevRate,validWorks,true)} onClick={()=>openHistory()}/>
        <Kpi title="图文制作工单完成" value={num(graphic)} suffix="单" caption="Harness 工单 · 业务交付另核" delta={change(graphic,prevGraphic,validWorks)} onClick={()=>openHistory({role:"article",status:"done"})}/>
        <Kpi title="有效题池（实时）" value={num(stats.topicCount)} suffix={stats.topicCapacity?" / "+stats.topicCapacity:""} caption={stats.topicCount!=null&&stats.topicCapacity?"题池目标达成 "+pct(stats.topicCount/stats.topicCapacity):"题池暂无可核验结果"} onClick={()=>{setTopicOpen(true);scroll(topicRef);}}/>
        <Kpi title="异常 · 预警（实时）" value={value?num(critical.length):"—"} suffix="组异常" caption={value?num(warnings.length)+" 组预警 · 查看原因":"等待告警账本"} tone={critical.length?"red":"orange"} onClick={()=>scroll(alertsRef)}/>
      </div>
    </DataComponent>
    <div className="ad-live-strip"><div><small>已匹配 Bot</small><b>{num(stats.registered)} <span>/ {num(stats.planned)}</span></b></div><div><small>执行中环节</small><b>{num(stats.running)}</b></div><div><small>待处理环节</small><b>{num(stats.waiting)}</b></div><div><small>采集成功率（周期）</small><b>{pct(collSuccess!=null&&collFailed!=null&&collSuccess+collFailed?collSuccess/(collSuccess+collFailed):null)}</b></div><div><small>正常连接来源</small><b>{value?num(sources.filter(s=>s.state==="ok").length):"—"} <span>/ {value?num(sources.length):"—"}</span></b></div></div>
    <div className="ad-section-label"><h2>业务趋势与分类</h2><span>{previous?"对比期 "+rangeLabel(previous):"北京时间 · 按自然日统计"}</span></div>
    <div className="ad-grid ad-trend-grid">
      <Panel title="运行趋势" sub={chartCategory==="works"?"按工单终态时间统计":"按采集运行结束时间统计"} action={<div className="ad-chart-controls"><select aria-label="趋势分类" value={chartCategory} onChange={e=>{setChartCategory(e.target.value);setMetric("all");}}><option value="works">Bot 工单</option><option value="collection">采集运行</option></select><select aria-label="趋势指标" value={metric} onChange={e=>setMetric(e.target.value)}><option value="all">全部</option>{(chartCategory==="works"?["done","failed","stopped"]:["success","failed"]).map(s=><option key={s} value={s}>{STATUS[s]}</option>)}</select></div>}>
        <div className="ad-trend-numbers"><strong>{num(trendCurrent)}</strong><span>本期{chartCategory==="works"?"终态工单":"采集运行"} · {metric==="all"?"全部":STATUS[metric]}</span><span className={"ad-delta "+trendDelta.tone}>{trendDelta.text}</span></div>
        <DataComponent id="analytics-trend" queryId="analytics-period" kind="custom" variant="plain" title="周期运行趋势" showHeading={false} showActions={false} sourceRows={dataRows(current,chartCategory)||[]}><div data-reviewed-rows><Trend period={current} comparison={previous} category={chartCategory} metric={metric} onDay={day=>openHistory({category:chartCategory,status:metric==="all"?"":metric,day})}/></div></DataComponent><div className="ad-coverage">{current?.[chartCategory]?.earliest?"最早留存 "+current[chartCategory].earliest+" · ":""}{!covered(current,chartCategory)?"本期历史覆盖不完整 · ":""}{!covered(previous,chartCategory)?"对比期覆盖不足": "对比按同等周期长度及当日已过时间"}</div>
      </Panel>
      <Panel title="Bot 环节执行分布" sub="本期终态工单 · 点击环节查看明细"><DataComponent id="analytics-role-bars" queryId="analytics-period" title="环节执行分布" kind="custom" variant="plain" showHeading={false} showActions={false} sourceRows={workRows||[]}><div data-reviewed-rows><BotBars rows={workRows} onRole={role=>openHistory({role})}/></div></DataComponent></Panel>
    </div>
    <div className="ad-grid ad-business-grid">
      <Panel title="内容生产" sub="当前可用成品 · 仍在有效期内"><div className="ad-stat-grid"><div><small>策划简报回执</small><b>{num(stage("planning")?.planningPreviews?.length)}</b></div><div><small>图文成品预览</small><b>{num(previewCount)}</b></div><div><small>成品质检通过</small><b className="ad-green">{num(qualityCount)}</b></div></div><div className="ad-elapsed"><span>本期图文工单平均耗时</span><strong>{elapsed.minutes==null?"—":elapsed.minutes.toFixed(1)+" 分钟"}</strong><small>有效开始与结束时间 · {elapsed.count} 单 · 含工单等待时间</small></div><div className="ad-progress"><span>有效题池目标</span><b>{stats.topicCount!=null&&stats.topicCapacity?pct(stats.topicCount/stats.topicCapacity):"—"}</b><div><i style={{width:(stats.topicCapacity?Math.min(100,stats.topicCount/stats.topicCapacity*100):0)+"%"}}/></div></div><button className="ad-link" onClick={()=>{setTopicOpen(true);scroll(topicRef);}}>查看选题明细 →</button><button className="ad-link" onClick={()=>scroll(archiveRef)}>查看内容预览 →</button></Panel>
      <Panel title="账号运营与业务转化" sub="平台数据授权与发布记录"><div className="ad-platform"><span><strong>小红书</strong><small>已验证归档 · 累计 {archives?num(archives.filter(a=>a.platform==="xiaohongshu").length):"—"} 篇</small></span><Badge tone="warn">运营指标待授权</Badge></div><div className="ad-platform"><span><strong>微信公众号</strong><small>周刊采用人工交接发布</small></span><Badge tone={value?.wechatWeekly?"blue":"neutral"}>{value?.wechatWeekly?"已接入刊期":"待接入"}</Badge></div><div className="ad-conversion"><div><span>曝光 / 互动 / 转化率</span><strong>—</strong><small>官方授权指标及转化事件未接入</small></div><div><span>自动化完成率</span><strong>—</strong><small>人工介入标记待接入</small></div></div><button className="ad-link" onClick={()=>scroll(accountsRef)}>查看原始受限观察 →</button></Panel>
      <Panel title="系统运行" sub="实时 · 数据连接和同步状态"><div className="ad-sources">{sources.map(s=><div key={s.id} title={s.hint}><span>{s.label}</span><Badge tone={statusTone(s.state)}>{STATUS[s.state]||s.state}</Badge></div>)}{!sources.length&&<p className="ad-empty">等待数据源</p>}</div></Panel>
    </div>
    <div className="ad-section-label"><h2>运行明细与异常</h2><span>周期任务支持筛选、搜索、排序及导出</span></div>
    <div ref={alertsRef} className="ad-grid ad-live-grid"><LiveAlerts alerts={alerts} known={alertsKnown}/><LiveStages stages={stages} onRole={role=>openHistory({role})}/></div>
    <RecentEvents events={value?.events||[]}/><HistoryTable range={range} compare={compare} detail={detail} setDetail={setDetail} sectionRef={historyRef}/>
    <section ref={archiveRef} className="ad-panel ad-content-panel"><header className="ad-panel-head"><div><h2>发布归档与内容预览</h2><p>发布归档以验证公开时间筛选，策划和成品按当前有效状态呈现。</p></div><Badge tone="blue">本期 {current&&archives?num(verified.length):"—"} 篇已验证</Badge></header>
      <div className="ad-archive">{verified.map(r=><div key={r.id}><span><strong>{r.title}</strong><small>{r.platform} · 验证于 {stamp(r.verifiedAt)}</small></span>{r.publicUrl&&<a href={r.publicUrl} target="_blank" rel="noreferrer">查看公开内容 ↗</a>}</div>)}{!verified.length&&<p className="ad-empty">本期暂无验证公开归档记录</p>}</div>
      <div className="ops-dashboard ad-legacy"><ContentPreviews planning={stage("planning")} graphic={stage("article")} video={stage("video")} archive={archives} unavailable={error||!value} format={stamp}/></div>
    </section>
    <div ref={topicRef} className="ad-panel ad-content-panel"><header className="ad-panel-head"><div><h2>当前有效题池</h2><p>实时快照 · 与周期筛选独立</p></div><button className="ad-button" onClick={()=>setTopicOpen(v=>!v)}>{topicOpen?"收起":"展开明细"} · {num(stats.topicCount)} 题</button></header><div className="ops-dashboard ad-legacy"><TopicPool pool={value?.topics} open={topicOpen} unavailable={!value?.topics||error} onClose={()=>setTopicOpen(false)}/></div></div>
    <div className="ops-dashboard ad-legacy"><WeeklyIssuePanel weekly={value?.wechatWeekly}/></div>
    <section ref={accountsRef} className="ad-panel ad-content-panel"><details><summary className="ad-observation-summary"><span><strong>平台受限观察记录</strong><small>按原始独立窗口展示 · 不参与业务统计及导出</small></span><Badge tone="warn">未验证账号 · 不可比较</Badge></summary><div className="ops-dashboard ad-legacy">{observations}</div></details></section>
    <footer className="ad-footer"><span>统计口径 · 采集运行账本、项目内直接工单（排除隐私、去重工单）、题池及已验证公开归档。重置与历史留存影响覆盖，未授权数据以 — 表示。</span><span>所有时间均为北京时间 · 本机只读数据</span></footer>
  </div>;
}
