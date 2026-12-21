import React, { useEffect, useMemo, useState } from "react";
import "./analytics.css";

const ROLES = {control:"总控调度",collector:"信息采集",analysis:"热点分析",topics:"选题管理",planning:"内容策划",article:"图文制作",video:"视频制作",quality:"内容质检",publish:"平台发布",metrics:"运营数据",optimize:"运营优化",engage:"评论与私信",monitor:"系统监控","wechat-weekly":"公众号周刊"};
const STATUS = {done:"完成",failed:"失败",stopped:"停止",success:"成功",running:"执行中",waiting:"待处理",idle:"待命",missing:"未匹配",offline:"离线",ok:"正常",attention:"需关注",unavailable:"读取中断",unknown:"未知"};
const PRESETS = [["today","今日"],["yesterday","昨日"],["7","最近7天"],["30","最近30天"],["week","本周"],["month","本月"],["custom","自定义"]];
const DAY = 86400000;
const fmt = new Intl.DateTimeFormat("zh-CN",{timeZone:"Asia/Shanghai",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false});
const dateKey = date => new Intl.DateTimeFormat("en-CA",{timeZone:"Asia/Shanghai",year:"numeric",month:"2-digit",day:"2-digit"}).format(date);
const dateShift = (day,n) => new Date(Date.parse(day+"T00:00:00Z")+n*DAY).toISOString().slice(0,10);
const stamp = at => at ? fmt.format(new Date(at)) : "—";
const num = n => n == null ? "—" : Number(n).toLocaleString("zh-CN");
const pct = n => n == null ? "—" : (n*100).toFixed(1)+"%";
const statusTone = status => ["done","success","ok","running"].includes(status)?"good":["failed","offline","unavailable","critical"].includes(status)?"bad":["waiting","attention","warning","stopped","missing"].includes(status)?"warn":"neutral";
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
  const [expanded,setExpanded]=useState(null),[exportResult,setExportResult]=useState(null);
  const exportNote=exportResult?.url===url?exportResult.note:"";
  const setExportNote=note=>setExportResult({url,note});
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
  return <section ref={sectionRef} className="ad-panel ad-history" aria-label="周期任务明细"><header className="ad-panel-head"><div><h2>周期任务明细</h2><p>{dates.start} — {dates.end} · 账本记录实际结束时间</p></div><button className="ad-button" disabled={remote.loading||remote.error||total==null||exportNote==="正在生成 CSV"} onClick={exportRows}>↓ 导出 CSV</button></header>
    <div className="ad-table-controls"><select aria-label="记录分类" value={category} onChange={e=>update({category:e.target.value,status:"",role:""})}><option value="works">Bot 工单</option><option value="collection">采集运行</option></select>
      <select aria-label="记录状态" value={status} onChange={e=>update({status:e.target.value})}><option value="">全部状态</option>{(category==="works"?["done","failed","stopped"]:["success","failed"]).map(s=><option key={s} value={s}>{STATUS[s]}</option>)}</select>
      {category==="works"&&<select aria-label="Bot 分类" value={role} onChange={e=>update({role:e.target.value})}><option value="">全部 Bot</option>{Object.entries(ROLES).filter(([r])=>r!=="wechat-weekly").map(([r,l])=><option key={r} value={r}>{l}</option>)}</select>}
      <input type="search" aria-label="搜索记录" placeholder={category==="works"?"搜索工单号 / 标题":"搜索来源 / 运行编号"} value={search} onChange={e=>update({search:e.target.value})}/>
      {day&&<button className="ad-button" onClick={()=>update({day:""})}>清除日期下钻 ×</button>}
    </div>
    {remote.error&&<p className="ad-notice bad">明细读取失败{remote.data?"，显示上次读取记录":""} <button onClick={remote.reload}>重试</button></p>}
    <div className="ad-table-scroll"><table><thead><tr><th><button onClick={()=>update({order:order==="asc"?"desc":"asc"})}>结束时间 {order==="asc"?"↑":"↓"}</button></th><th>环节 / 来源</th><th>编号</th><th>状态</th><th>任务记录</th><th>详情</th></tr></thead><tbody>
      {rows.map(r=>{const key=r.id+"-"+r.category+"-"+r.at;return <React.Fragment key={key}><tr><td>{stamp(r.at)}</td><td>{ROLES[r.category]||r.category}</td><td className="ad-mono">{r.id}</td><td><Badge tone={statusTone(r.status)}>{STATUS[r.status]||r.status}</Badge></td><td className="ad-truncate" title={r.detail}>{r.detail}</td><td><button className="ad-link" onClick={()=>setExpanded(expanded===key?null:key)}>{expanded===key?"收起":"查看"}</button></td></tr>{expanded===key&&<tr><td colSpan="6"><div className="ad-record-detail"><strong>{r.detail}</strong><p>结束于 {stamp(r.at)}（北京时间） · {STATUS[r.status]||r.status}</p>{r.reason&&<p>原因 / 记录说明 {r.reason}</p>}</div></td></tr>}</React.Fragment>;})}
      {!rows.length&&<tr><td colSpan="6" className="ad-empty">{remote.loading?"正在读取记录…":remote.error?"账本暂不可读":"没有符合筛选条件的记录"}</td></tr>}
    </tbody></table></div><footer className="ad-table-foot"><span>{total==null?"—":num(total)+" 条记录"} {exportNote&&" · "+exportNote}</span><div><button disabled={remote.loading||page<=1} onClick={()=>setDetail(d=>({...d,page:page-1}))}>上一页</button><span>{page} / {total==null?"—":pages}</span><button disabled={remote.loading||page>=pages} onClick={()=>setDetail(d=>({...d,page:page+1}))}>下一页</button></div></footer>
  </section>;
}
function LiveAlerts({alerts,known,initialFilter="all"}){
  const [filter,setFilter]=useState(initialFilter);
  const filtered=alerts.filter(a=>filter==="all"||a.severity===filter);
  return <Panel title="异常与预警" sub="实时 · 当前未关闭的告警组" action={<select aria-label="告警级别" value={filter} onChange={e=>setFilter(e.target.value)}><option value="all">全部</option><option value="critical">异常</option><option value="warning">预警</option><option value="info">提示</option></select>} className="ad-alert-panel">
    {!known&&<p className="ad-notice warn">告警来源尚未全部确认</p>}
    <div className="ad-alerts">{filtered.map((a,i)=><details key={a.id+"-"+a.stage+"-"+i}><summary><span className={"ad-alert-dot "+statusTone(a.severity)}/><span><strong>{a.title}</strong><small>{ROLES[a.stage]||a.stage} · {stamp(a.at)}</small></span><Badge tone={statusTone(a.severity)}>{a.items?.length||0} 条</Badge><span className="ad-chevron">›</span></summary><ul>{(a.items||[]).map((item,j)=><li key={j}><span>{item.label}</span><small>{stamp(item.at)}</small></li>)}</ul></details>)}
    {!filtered.length&&<p className="ad-empty">{known?"当前筛选无告警":"等待告警账本"}</p>}</div>
  </Panel>;
}
function RecentEvents({events}){
  const [search,setSearch]=useState("");
  const rows=events.filter(r=>[r.title,r.detail,ROLES[r.stage]].some(v=>String(v||"").toLowerCase().includes(search.toLowerCase())));
  return <section className="ad-panel ad-content-panel"><details><summary className="ad-observation-summary"><span><strong>最近运行事件</strong><small>实时账本 · 最近 {events.length} 条</small></span><span className="ad-chevron">›</span></summary><div className="ad-table-controls ad-event-search"><input aria-label="搜索最近运行事件" value={search} onChange={e=>setSearch(e.target.value)} placeholder="搜索环节、事件或结果"/></div><div className="ad-events">{rows.map(r=><div key={r.id}><time>{stamp(r.at)}</time><span><strong>{ROLES[r.stage]||r.stage} · {r.title}</strong><small>{r.detail}</small></span><Badge tone={statusTone(r.tone)}>{r.tone==="critical"?"异常":r.tone==="ok"?"正常":"记录"}</Badge></div>)}{!rows.length&&<p className="ad-empty">暂无符合条件的事件</p>}</div></details></section>;
}

export { ROLES, STATUS, PRESETS, DAY, dateKey, stamp, num, pct, statusTone, sum, dataRows, elapsedInfo, covered, terminalRate, rangeLabel, after, getRange, useRemote, Badge, Panel, Kpi, change, Trend, BotBars, HistoryTable, LiveAlerts, RecentEvents };
