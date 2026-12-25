import React,{useEffect,useRef,useState} from 'react';
import {createRoot} from 'react-dom/client';
import {MotionConfig} from 'framer-motion';
import {Search,ChevronDown,Check,CircleHelp,TriangleAlert,CircleX,WifiOff,Save,RotateCcw,Layers,SlidersHorizontal,Activity,Clock3,ArrowUpRight,Play,Pause,Database,Zap} from 'lucide-react';
import {PressButton} from './easyui/components/ui/PressButton';
import {StretchSwitch} from './easyui/components/ui/StretchSwitch';
import {SelectionBasket} from './easyui/components/ui/SelectionBasket';
import {planRoutes,filterRoutes,toggleSelection,selectionState,draftFrom,setScheduleMode,scheduleIssue,liveCadence} from './selection.mjs';

type State=any;
declare global {interface Window{ledger:{getState:()=>State;planIds:()=>string[];api:(path:string,body?:unknown)=>Promise<any>;refresh:()=>Promise<void>;toast:(message:string,error?:boolean)=>void;getTimeline:()=>any;selectTimeline:(provider:string)=>void;colorFor:(name:string)=>string}}}
const protocolNames:Record<string,string>={responses:'Responses',messages:'Messages',chat:'Chat Completions'};
function useLedger(){
 const [state,setState]=useState<State>(()=>window.ledger?.getState());
 useEffect(()=>{const listener=(e:Event)=>setState((e as CustomEvent).detail);window.addEventListener('ledger:state',listener);return()=>window.removeEventListener('ledger:state',listener);},[]);
 return state;
}
function CheckBox({value,label,onChange,disabled=false}:{value:string;label:string;onChange:(checked:boolean)=>void;disabled?:boolean}){
 const ref=useRef<HTMLInputElement>(null);
 useEffect(()=>{if(ref.current)ref.current.indeterminate=value==='partial';},[value]);
 return <input ref={ref} className="plan-checkbox" type="checkbox" aria-label={label} checked={value==='all'} disabled={disabled} onChange={e=>onChange(e.target.checked)}/>;
}
function Metrics(){
 const state=useLedger();if(!state)return null;
 const chosen=state.targets.filter((t:any)=>t.enabled&&t.auto_enabled!==false);
 const effective=chosen.filter((t:any)=>state.settings.provider_schedules?.[t.provider_id]?.auto_enabled!==false);
 const cards=[
  {label:'已启用线路',value:state.enabled_count,caption:new Set(state.targets.filter((t:any)=>t.enabled).map((t:any)=>t.provider_id)).size+' 个渠道 · 含手动线路',icon:Layers},
  {label:'自动检测计划',value:effective.length,caption:state.settings.auto_enabled?'自动运行 · '+effective.length*3+' 条探针 / 轮':'总开关已暂停 · 选择已保留',icon:Clock3},
  {label:'正在检测',value:state.executing_count??state.running_count,caption:(state.queued_count??0)+' 个排队 · 并行上限 '+state.settings.parallel_targets,icon:Activity},
  {label:'疑似不一致',value:state.counts.mismatch||0,caption:'仅比较已收录的可靠指纹',icon:Zap}
 ];
 return <div className="stat-grid">{cards.map(({label,value,caption,icon:Icon})=><div className="stat-card" key={label}><div className="stat-top"><span>{label}</span><Icon size={17}/></div><strong>{String(value).padStart(2,'0')}</strong><small>{caption}</small></div>)}</div>;
}
const shortTime=(stamp:number)=>new Date(stamp*1000).toLocaleTimeString('zh-CN',{timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
function Cadence({targets,offline=false}:{targets:State[];offline?:boolean}){
 if(!targets.length)return null;
 if(!targets.some(t=>t.auto_scheduled))return <span className="live-cadence">自动检测已暂停</span>;
 const next=targets.filter(t=>!t.active_run&&t.next_at).map(t=>t.next_at);
 const accelerated=targets.some(t=>t.adaptive_status?.accelerated);
 return <span className="live-cadence">
  <span className={accelerated?'is-accelerated':''}>{liveCadence(targets)}</span>
  {!offline&&next.length>0&&<span>下次 {shortTime(Math.min(...next))}</span>}
 </span>;
}
const channelIcons:Record<string,typeof Check>={consistent:Check,mismatch:TriangleAlert,failed:CircleX,interrupted:CircleX,insufficient:TriangleAlert,offline:WifiOff,queued:Clock3,running:Activity,stale:Clock3,pending:Clock3};
function ChannelBadge({signal,label}:{signal:string;label:string}){
 const Icon=channelIcons[signal]||CircleHelp;
 return <span className={'compare-badge status-'+signal}><Icon size={18} aria-hidden="true"/>{label}</span>;
}
function LiveChannel({targets,offline,history}:{targets:State[];offline:number;history:any}){
 if(targets.length>1){
  const count=(signal:string)=>targets.filter(t=>!t.active_run&&t.signal===signal).length;
  const active=targets.filter(t=>t.active_run).length,failures=count('failed')+count('interrupted');
  const [signal,label]=offline?['offline',offline+' 条不可用']:active?['running',active+' 条检测中']:count('mismatch')?['mismatch',count('mismatch')+' 条疑似不一致']:failures?['failed',failures+' 条失败']:count('consistent')===targets.length?['consistent','全部一致']:['uncertain',targets.length-count('consistent')+' 条待确认'];
  return <>
   <ChannelBadge signal={signal} label={label}/>
   <span className="compare-result">{targets.length} 个模型<span>{!history?'':history.unavailable?'历史不完整':history.changes+' 次可靠切换'}</span></span>
  </>;
 }
 const [t]=targets,run=t.active_run;
 // signal is validated by the server against the current configuration, protocol and bank.
 const result=t.latest?.state==='complete'&&['consistent','mismatch','uncertain','unlisted','stale'].includes(t.signal)?t.latest.result:null;
 const candidate=result?.prediction_name||result?.prediction;
 const rejected=['reject','not_model'].includes(result?.decision);
 const signal=offline?'offline':run?.state||t.signal;
 const status=offline?'线路不可用':run?(run.state==='queued'?'排队中':'检测中 '+run.progress+'/3'):t.signal_label;
 const prefix=t.signal==='stale'?'已过期':rejected?'未采纳':run||offline?'上轮':'';
 const waiting=t.signal==='pending'?(run?'等待本轮结果':'等待新观测'):t.signal_label;
 return <>
  <ChannelBadge signal={signal} label={status}/>
  <span className="compare-result">{candidate?<>
   {prefix&&<small>{prefix}</small>}<span>{candidate}</span>
   {result.probability!=null&&<span className="compare-score">{(result.probability*100).toFixed(2)}%</span>}
  </>:run||offline?waiting:t.model}</span>
 </>;
}
function TimelineChannels(){
 const state=useLedger();
 const [data,setData]=useState<any>(()=>window.ledger?.getTimeline()),[expanded,setExpanded]=useState(false);
 useEffect(()=>{const fn=(e:Event)=>setData((e as CustomEvent).detail);window.addEventListener('ledger:timeline',fn);setData(window.ledger.getTimeline());return()=>window.removeEventListener('ledger:timeline',fn);},[]);
 // Live cards stay visible while a different history range loads or a history request fails.
 const scheduled=new Map<string,State[]>();
 for(const t of state?.targets||[]){
  if(!t.enabled||t.auto_enabled===false||state.settings.provider_schedules?.[t.provider_id]?.auto_enabled===false)continue;
  const rows=scheduled.get(t.provider_id)||[];rows.push(t);scheduled.set(t.provider_id,rows);
 }
 const groups=[...scheduled],selectedIndex=groups.findIndex(([id])=>id===data?.provider);
 if(!groups.length)return <div className="channel-overview-empty" role="status">{!state||data?.loading?'正在读取自动检测计划与观测…':<>{state.catalog.providers.some((p:any)=>p.active&&p.models.length)?<>还没有自动检测计划。<button className="text-button" data-action="automation">选择渠道和模型 <ArrowUpRight size={14}/></button></>:<>启动本机 Magpie，或直接连接自己的模型接口。<button className="text-button" data-action="provider-add">添加供应商 <ArrowUpRight size={14}/></button></>}</>}</div>;
 const visible=expanded?groups:groups.slice(0,6);
 if(!expanded&&selectedIndex>=6)visible[5]=groups[selectedIndex];
 return <div className="compare-channels">
  <div className="compare-grid" id="compare-grid" data-count={visible.length}>{visible.map(([id,targets])=>{
   const history=data?.groups.find((g:any)=>g.id===id),name=targets[0].provider_name;
   const provider=state.catalog.providers.find((p:any)=>p.id===id);
   const offline=targets.filter(t=>!state.catalog.router_ready||!provider?.active||!provider.models.some((m:any)=>m.model===t.model)).length;
   const stats=history?(history.unavailable?'历史暂不可用':history.observations+' 次观测 · '+history.changes+' 次可靠切换'):'';
   const timing=targets.length===1&&!targets[0].active_run&&targets[0].next_at&&!offline?'下次 '+shortTime(targets[0].next_at):history?.schedule;
   return <PressButton key={id} variant="outline" className={'channel-card '+(id===data?.provider?'is-selected':'')} aria-pressed={id===data?.provider} title={['定位 '+name+' 的时间线',stats,timing].filter(Boolean).join(' · ')} onClick={()=>window.ledger.selectTimeline(id)}>
    <span className="compare-name"><Layers size={22} aria-hidden="true"/><strong>{name}</strong></span>
    <LiveChannel targets={targets} offline={offline} history={history}/>
    <Cadence targets={targets} offline={!!offline}/>
   </PressButton>;
  })}</div>
  {groups.length>6&&<PressButton className="compare-toggle" variant="ghost" aria-controls="compare-grid" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>{expanded?'收起渠道':'展开全部 '+groups.length+' 个渠道'}<ChevronDown size={15} aria-hidden="true"/></PressButton>}
 </div>;
}
type PlanDraft=ReturnType<typeof draftFrom>;
type Schedule=PlanDraft['schedules'][string];
const signature=(d:PlanDraft)=>JSON.stringify({ids:[...d.ids].sort(),interval:d.interval,parallel:d.parallel,schedules:Object.entries(d.schedules).sort()});
function ScheduleEditor({name,config,previous,interval,onChange,busy,issue}:{
 name:string;config:Schedule;previous?:Schedule;interval:number;onChange:(changes:Schedule)=>void;busy:boolean;issue:ReturnType<typeof scheduleIssue>;
}){
 const adaptive=config.adaptive;
 return <div className="schedule-editor">
  <div className="schedule-modes" role="group" aria-label={name+' 检测策略'}>
   {[false,true].map(dynamic=><button type="button" key={String(dynamic)} disabled={busy} aria-pressed={!!adaptive===dynamic}
    onClick={()=>{if(dynamic!==!!adaptive)onChange(setScheduleMode(config,dynamic,interval,previous?.adaptive));}}>{dynamic?'动态':'固定'}</button>)}
  </div>
  <label>{adaptive?'常规':'间隔'}<input type="number" min={adaptive?6:5} max="1440" required={!!adaptive} disabled={busy}
   aria-invalid={issue?.field==='interval_minutes'} aria-label={name+(adaptive?' 常规间隔分钟':' 检测间隔分钟')}
   placeholder={adaptive?'':String(interval)} value={config.interval_minutes??''} onChange={e=>onChange({interval_minutes:e.target.value===''?null:Number(e.target.value)})}/>分钟</label>
  {adaptive?<>
   <label>异常<input type="number" min="5" max={Math.max(5,(config.interval_minutes??1440)-1)} required disabled={busy}
    aria-invalid={issue?.field==='alert_minutes'} aria-label={name+' 异常间隔分钟'} value={adaptive.alert_minutes??''}
    onChange={e=>onChange({adaptive:{...adaptive,alert_minutes:e.target.value===''?null:Number(e.target.value)}})}/>分钟</label>
   <label>连续一致<input type="number" min="1" max="20" required disabled={busy} aria-invalid={issue?.field==='recovery_count'}
    aria-label={name+' 连续恢复次数'} value={adaptive.recovery_count??''}
    onChange={e=>onChange({adaptive:{...adaptive,recovery_count:e.target.value===''?null:Number(e.target.value)}})}/>次恢复</label>
  </>:config.interval_minutes==null&&<span>沿用默认间隔</span>}
  {issue&&<span className="schedule-error">{issue.message}</span>}
 </div>;
}
function Automation(){
 const state=useLedger();
 const [draft,setDraft]=useState<ReturnType<typeof draftFrom>|null>(null),[baseline,setBaseline]=useState('');
 const [query,setQuery]=useState(''),[protocol,setProtocol]=useState('all'),[collapsed,setCollapsed]=useState(new Set<string>());
 const [busy,setBusy]=useState(false),[error,setError]=useState(''),[onlyChosen,setOnlyChosen]=useState(false);
 const expectedPlan=useRef<string[]>([]),expectedSchedules=useRef<PlanDraft['schedules']>({});
 const remembered=useRef(new Map<string,Schedule>());
 const syncDraft=()=>{
  const next=draftFrom(state);setDraft(next);setBaseline(signature(next));
  expectedPlan.current=window.ledger.planIds();expectedSchedules.current=next.schedules;remembered.current.clear();
 };
 const dirty=!!draft&&signature(draft)!==baseline;
 useEffect(()=>{if(state&&!dirty&&!busy)syncDraft();},[state,busy]);
 useEffect(()=>{const fn=(e:BeforeUnloadEvent)=>{if(dirty){e.preventDefault();e.returnValue='';}};window.addEventListener('beforeunload',fn);return()=>window.removeEventListener('beforeunload',fn);},[dirty]);
 if(!state||!draft)return <div className="plan-loading">正在读取可用线路…</div>;
 const rows=planRoutes(state),available=rows.filter((r:any)=>r.available);
 const visible=filterRoutes(rows,query,protocol).filter((r:any)=>(!onlyChosen&&r.available)||draft.ids.has(r.id));
 const selectable=visible.filter((r:any)=>r.available);
 const savedProviders=new Set(state.targets.filter((t:any)=>t.enabled&&t.auto_enabled!==false).map((t:any)=>t.provider_id));
 const groups=[...new Set(visible.map((r:any)=>r.provider_id))].map(id=>({id:String(id),name:visible.find((r:any)=>r.provider_id===id)!.provider_name,items:visible.filter((r:any)=>r.provider_id===id)}))
  .sort((a,b)=>Number(savedProviders.has(b.id))-Number(savedProviders.has(a.id)));
 const effective=available.filter((r:any)=>draft.ids.has(r.id)&&draft.schedules[r.provider_id]?.auto_enabled!==false);
 const unavailableSelected=[...draft.ids].filter(id=>!available.some((r:any)=>r.id===id));
 const paused=available.filter((r:any)=>draft.ids.has(r.id)&&draft.schedules[r.provider_id]?.auto_enabled===false);
 const patch=(values:Partial<typeof draft>)=>{if(!busy)setDraft({...draft,...values});};
 const select=(items:any[],checked:boolean)=>patch({ids:toggleSelection(draft.ids,items,checked)});
 const schedule=(id:string,values:Schedule)=>{
  const previous=draft.schedules[id];
  if(values.adaptive===null&&previous?.adaptive)remembered.current.set(id,previous);
  patch({schedules:{...draft.schedules,[id]:{...previous,...values}}});
 };
 const issue=scheduleIssue(draft.schedules);
 const invalidRoute=issue&&rows.find((r:any)=>r.provider_id===issue.id&&(r.available||draft.ids.has(r.id)));
 const invalidName=issue&&(invalidRoute?.provider_name||issue.id);
 const resetOfflinePolicy=()=>{
  if(!issue)return;
  // The catalog can lose an unsaved provider while its policy is being edited.
  const schedules={...draft.schedules},saved=expectedSchedules.current[issue.id];
  if(saved)schedules[issue.id]=saved;else delete schedules[issue.id];
  patch({schedules});
 };
 const revealIssue=()=>{
  if(!issue)return;
  if(!invalidRoute){document.getElementById('plan-policy-error')?.scrollIntoView({block:'center'});return;}
  setQuery('');setProtocol('all');setOnlyChosen(false);
  const next=new Set(collapsed);next.delete(issue.id);setCollapsed(next);
  requestAnimationFrame(()=>{
   const input=document.querySelector<HTMLInputElement>('.schedule-editor input[aria-invalid=true]');
   input?.scrollIntoView({block:'center'});input?.focus({preventScroll:true});
  });
 };
 const reset=()=>{if(!busy){syncDraft();setError('');}};
 async function save(){
  if(!draft||busy||!dirty||unavailableSelected.length)return;
  if(issue){revealIssue();return;}
  setBusy(true);setError('');
  try{
   await window.ledger.api('/api/automation',{target_ids:[...draft.ids],expected_plan:expectedPlan.current,expected_schedules:expectedSchedules.current,interval_minutes:draft.interval,parallel_targets:draft.parallel,provider_schedules:draft.schedules});
   setBaseline(signature(draft));await window.ledger.refresh();window.ledger.toast('自动检测计划已保存，总开关状态保持不变');
  }catch(e){setError((e as Error).message);}finally{setBusy(false);}
 }
 async function toggleGlobal(){
  setBusy(true);setError('');
  try{await window.ledger.api('/api/settings',{auto_enabled:!state.settings.auto_enabled,...(state.settings.auto_enabled?{}:{expected_plan:expectedPlan.current,expected_schedules:expectedSchedules.current})});await window.ledger.refresh();window.ledger.toast(state.settings.auto_enabled?'已暂停自动检测，当前轮继续完成':'已开启已保存计划的自动检测');}
  catch(e){setError((e as Error).message);}finally{setBusy(false);}
 }
 return <form onSubmit={e=>{e.preventDefault();void save();}} className="automation-workspace">
  <div className="plan-heading"><div><div className="eyebrow">AUTOMATION</div><h1>自动检测计划</h1><p>先筛选渠道和模型，核对已选线路和每轮请求量后保存。</p></div><PressButton variant="secondary" disabled={busy||!dirty} onClick={reset}><RotateCcw size={15}/>撤销修改</PressButton></div>
  <div className="plan-layout"><div className="plan-content">
   <div className="plan-controls"><label className="plan-search"><Search size={16}/><input type="search" value={query} onKeyDown={e=>{if(e.key==='Enter'&&!e.nativeEvent.isComposing)e.preventDefault();}} onChange={e=>setQuery(e.target.value)} placeholder="搜索渠道名或模型 ID" aria-label="搜索自动检测渠道或模型"/></label><select value={protocol} onChange={e=>setProtocol(e.target.value)} aria-label="按接口筛选模型"><option value="all">全部接口</option>{Object.entries(protocolNames).map(([key,name])=><option key={key} value={key}>{name}</option>)}</select><label className="plan-only"><input className="plan-checkbox" type="checkbox" checked={onlyChosen} onChange={e=>setOnlyChosen(e.target.checked)}/>只看已选</label></div>
   <div className="plan-selection-bar"><div><CheckBox label="选择当前筛选的全部模型" disabled={busy||!selectable.length} value={selectionState(draft.ids,selectable)} onChange={v=>select(selectable,v)}/><span role="status">匹配 {selectable.length} 条可用线路</span></div>
    <div><button type="button" disabled={busy||!selectable.length} onClick={()=>select(selectable,true)}>追加匹配</button>
     <button type="button" disabled={busy||!selectable.length||onlyChosen} onClick={()=>patch({ids:toggleSelection(new Set(),selectable,true)})} title="用匹配的可用线路替换当前选择，保存后生效">仅选匹配</button>
     <button type="button" disabled={busy||!visible.some((r:any)=>draft.ids.has(r.id))} onClick={()=>select(visible,false)}>取消匹配</button></div>
   </div>
   <div className="plan-channel-list" aria-busy={busy}>
    {groups.map(g=>{
     const items=g.items.filter((r:any)=>r.available),config=draft.schedules[g.id]||{},isCollapsed=collapsed.has(g.id);
     const allRows=rows.filter((r:any)=>r.provider_id===g.id&&r.available),count=allRows.filter((r:any)=>draft.ids.has(r.id)).length;
     return <section className="plan-channel" key={g.id}>
      <header><CheckBox label={'选择渠道 '+g.name+' 当前筛选的模型'} value={selectionState(draft.ids,items)} disabled={!items.length||busy} onChange={v=>select(items,v)}/><button type="button" className="channel-expander" aria-expanded={!isCollapsed} aria-label={(isCollapsed?'展开':'折叠')+'渠道 '+g.name} onClick={()=>{const next=new Set(collapsed);next.has(g.id)?next.delete(g.id):next.add(g.id);setCollapsed(next);}}><span className="channel-glyph"><Layers size={17}/></span><span><b>{g.name}</b><small>{count} / {allRows.length} 已选择{g.id.startsWith('custom:')?' · 自定义供应商':g.id.startsWith('magpie:')&&state.catalog.providers.find((p:any)=>p.id===g.id)?.dynamic?' · 实际渠道由 Magpie 决定':''}</small></span><ChevronDown size={15} className={isCollapsed?'rotated':''}/></button>
      <div className="channel-plan-tools">{isCollapsed&&!!count&&<span>{config.adaptive?'动态':'固定'} · {config.interval_minutes??draft.interval} 分钟</span>}<StretchSwitch label={g.name+' 定时计划'} checked={count>0&&config.auto_enabled!==false} disabled={!count||!items.length||busy} onChange={v=>schedule(g.id,{auto_enabled:v})}/></div></header>
      {!isCollapsed&&(count>0||issue?.id===g.id)&&<ScheduleEditor name={g.name} config={config} previous={remembered.current.get(g.id)??expectedSchedules.current[g.id]} interval={draft.interval} busy={busy} onChange={values=>schedule(g.id,values)} issue={issue?.id===g.id?issue:null}/>}
      {!isCollapsed&&<div className="plan-model-grid">{g.items.map((r:any)=><label className={'plan-model '+(draft.ids.has(r.id)?'chosen ':'')+(!r.available?'unavailable':'')} key={r.id}>
       <input type="checkbox" checked={draft.ids.has(r.id)} disabled={busy||(!r.available&&!draft.ids.has(r.id))} aria-label={'自动检测 '+g.name+' / '+r.model} onChange={e=>select([r],e.target.checked)}/>
       <span><b>{r.model}</b><small>{r.available?protocolNames[r.protocol]||'目录接口': '当前不可用 · 保留历史'}{!r.saved?' · 保存后添加':''}</small>
        {r.available&&r.enabled&&r.auto_enabled!==false&&draft.ids.has(r.id)&&<span className="plan-current"><span>当前</span><Cadence targets={[r]}/></span>}
       </span><span className="model-check"><Check size={12}/></span></label>)}</div>}
     </section>;
    })}
    {!groups.length&&<div className="plan-empty"><Search size={26}/>{available.length?<><b>没有匹配的模型</b><span>试试模型名称或切换接口筛选。已选模型仍会保留。</span></>:<><b>暂无可用的模型</b><span>可以启动本机 Magpie，或手动添加供应商。</span><button type="button" className="text-button" data-action="provider-add">添加供应商</button></>}</div>}
   </div>
  </div><aside className="plan-summary">
   <div className="summary-title"><SlidersHorizontal size={18}/><h2>检测计划</h2><span className={'draft-badge '+(dirty?'is-dirty':'')}>{dirty?'未保存':'已保存'}</span></div>
   <div className="summary-count"><strong>{draft.ids.size}</strong><span>条线路已选择</span></div>
   <div className="summary-details"><p><span>计划内渠道</span><b>{new Set(effective.map((r:any)=>r.provider_id)).size} 个</b></p><p><span>计划内线路</span><b>{effective.length} 个</b></p><p><span>每轮最多请求</span><b>{effective.length*3} 条</b></p></div>
   <div className="plan-fields"><label>默认检测间隔<div><input type="number" disabled={busy} min="5" max="1440" required value={draft.interval} onChange={e=>patch({interval:Number(e.target.value)})} aria-label="默认检测间隔分钟"/><span>分钟</span></div></label><label>并行检测数量<div><input type="number" disabled={busy} min="1" max="8" required value={draft.parallel} onChange={e=>patch({parallel:Number(e.target.value)})} aria-label="计划并行检测数量"/><span>个目标</span></div></label></div>
   <p className="plan-hint"><Clock3 size={14}/>每个模型从上一轮结束起计算间隔。每轮 3 条探针顺序执行。</p>
   <p className="policy-hint">动态策略仅统计自动检测。出现一次可靠的疑似不一致就缩短间隔，连续一致达到设定次数后恢复。失败或不确定会打断连续计数，不触发加速。</p>
   {issue&&<p id="plan-policy-error" className="plan-error" role="alert">{invalidName} · {issue.message}<button type="button" onClick={invalidRoute?revealIssue:resetOfflinePolicy}>{invalidRoute?'定位并修改':'撤销此离线渠道的策略修改'}</button></p>}
   {paused.length>0&&<p className="plan-error" role="status">{paused.length} 条已选线路的渠道开关处于关闭状态，不参与定时检测。<button type="button" disabled={busy} onClick={()=>{const schedules={...draft.schedules};for(const r of paused)schedules[r.provider_id]={...schedules[r.provider_id],auto_enabled:true};patch({schedules});}}>开启所选渠道</button></p>}
   {unavailableSelected.length>0&&<p className="plan-error" role="alert">{unavailableSelected.length} 条已选线路暂不可用，请等待恢复或<button type="button" disabled={busy} onClick={()=>select(rows.filter((r:any)=>!r.available),false)}>移除离线选择</button>。</p>}
   {error&&<p className="plan-error" role="alert">{error}</p>}
   <PressButton fullWidth type="submit" disabled={!dirty||busy||!!unavailableSelected.length||!!issue}><Save size={16}/>{busy?'正在保存…':'保存检测计划'}</PressButton>
   <div className="global-auto"><StretchSwitch label="自动检测总开关" checked={state.settings.auto_enabled} disabled={busy||(!state.settings.auto_enabled&&(dirty||!effective.length||unavailableSelected.length>0))} onChange={()=>void toggleGlobal()}/><small>{state.settings.auto_enabled?'按已保存的选择执行，可随时暂停。':dirty?'先保存计划，再开启自动检测。':unavailableSelected.length?'部分已选线路暂不可用，恢复后可开启。':'当前已暂停。保存计划不会自动开始检测。'}</small></div>
   <button type="button" className="plan-history-link" data-action="overview">查看模型观测 <ArrowUpRight size={13}/></button>
  </aside></div>
  <div className="plan-bottom-note"><Database size={14}/>未选中的模型仍保留历史，也可以手动检测。指纹归因是候选线索，不证明真实身份。</div>
  <SelectionBasket mode="fixed" selectedCount={dirty?draft.ids.size:0} className="plan-basket" actions={[{id:'save',label:'保存计划',icon:<Save size={14}/>,variant:'primary',onClick:()=>{const form=document.querySelector<HTMLFormElement>('.automation-workspace');if(!busy)form?.requestSubmit();}},{id:'reset',label:'撤销修改',icon:<RotateCcw size={14}/>,onClick:reset}]} />
 </form>;
}
for(const [id,Component] of [['easyui-metrics',Metrics],['automation-root',Automation],['timeline-channels',TimelineChannels]] as const){
 const element=document.getElementById(id);if(element)createRoot(element).render(<MotionConfig reducedMotion="user"><Component/></MotionConfig>);
}
