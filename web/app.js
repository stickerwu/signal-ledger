'use strict';
const $=id=>document.getElementById(id);
const icon=(name)=>`<img class="icon" src="/icons/${name}.svg" alt="">`;
const token=document.querySelector('meta[name="monitor-token"]').content;
let state=null,renderKey='',historyTarget=null,historyDays=7,historyRows=[],historyTimeline=null,historyRequest=0,detailRequest=0,resultFilter='all';
const resultChannelOpen=new Map();
const escapeHtml=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const pct=v=>v==null?'—':(v*100).toFixed(2)+'%';
const when=t=>t?new Date(t*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'—';
const relative=t=>{if(!t)return'尚无结果';const seconds=Math.floor(Date.now()/1000-t);if(seconds<0)return Math.ceil(-seconds/60)+' 分钟后';if(seconds<60)return'刚刚';if(seconds<3600)return Math.floor(seconds/60)+' 分钟前';if(seconds<86400)return Math.floor(seconds/3600)+' 小时前';return Math.floor(seconds/86400)+' 天前';};
const duration=s=>s==null?'—':s<60?Math.round(s)+'s':Math.floor(s/60)+'m '+Math.round(s%60)+'s';
const labels={consistent:'与预期一致',mismatch:'疑似不一致',unlisted:'模型未收录',uncertain:'结果不确定',insufficient:'有效样本不足',failed:'探测失败',pending:'尚未检测',stale:'结果已过期',interrupted:'检测已中断',running:'检测中',queued:'等待空闲'};
const bankNames={modeltrace:'ModelTrace','lm-detector':'LM Detector'};
const bankName=id=>bankNames[id]||bankNames.modeltrace;
const protocolNames={responses:'Responses',messages:'Messages',chat:'Chat Completions'};
function catalogRoute(t){return state.catalog.providers.find(p=>p.id===t.provider_id)?.models.find(m=>m.model===t.model);}
function routeLabel(t){const route=catalogRoute(t);return protocolNames[route?.protocol]||'历史线路';}
function effortLabel(item){
 const c=item.probe_context;if(!c)return item.effort||'—';
 const effective=c.effective_effort||'协议默认';
 return effective+(c.requested_effort!==c.effective_effort?'（配置 '+c.requested_effort+'）':'');
}
const knownBanks=()=>state.banks||{modeltrace:{...state.bank,name:bankNames.modeltrace}};
const observationName=o=>o.candidate_label||o.candidate;
function resultName(result,item){const id=item?.model||result?.prediction;return result?.bank_version?.source==='lm-detector'?(item?.display_name||(!item&&result.prediction_name)||id):id;}
function unknownNote(result){
 const rejected=['reject','not_model'].includes(result?.decision);
 const details=[result?.unknown_probability!=null?'库外 '+pct(result.unknown_probability):'',rejected?'未采纳':''].filter(Boolean);
 return details.length?'<small class="unknown-note" title="'+escapeHtml(result.reject_reason_zh||'指纹不属于库内候选的估计概率')+'">'+details.join(' · ')+'</small>':'';
}
function historicalSignal(run){const aliases=run.result?.bank_aliases||{};return run.signal==='consistent'&&Object.values(aliases).includes(aliases[run.expected_model]||run.expected_model)?'与预期分组一致':null;}
const sourceLabels={import:'导入真实测试',manual:'手动检测',automatic:'自动检测',temporary:'临时检测'};
async function api(path,body){const response=await fetch(path,{method:body===undefined?'GET':'POST',headers:{'X-Monitor-Token':token,...(body!==undefined?{'Content-Type':'application/json'}:{})},body:body===undefined?undefined:JSON.stringify(body)});const data=await response.json();if(!response.ok)throw new Error(data.error||'本机请求未完成');return data;}
function emit(type,detail){if(typeof window!=='undefined')window.dispatchEvent(new CustomEvent('ledger:'+type,{detail}));}
function toast(message,error=false){emit('toast',{message,error});}
function badge(signal,text){return `<span class="badge ${escapeHtml(signal)}">${escapeHtml(text||labels[signal]||signal)}</span>`;}
function timeCell(t){return `<span data-relative="${t||''}" title="${when(t)}">${relative(t)}</span>`;}
const palette=['#5269dc','#c16d35','#258e7a','#8a59be','#b94c76','#2189ac','#737e94'];
function modelStyle(name){const known={'gpt-6-astra':['#5269dc','A'],'gpt-6.1-sol':['#258e7a','S'],'gpt-5.6-luna':['#c16d35','L'],'gpt-6-luna':['#8a59be','L6'],'gpt-5.6-sol':['#b94c76','S5']};if(known[name])return known[name];let hash=0;for(const c of name||'')hash=(hash*31+c.charCodeAt(0))>>>0;return[palette[hash%palette.length],(name||'?').replace(/^gpt-/,'').slice(0,2).toUpperCase()];}
function modelIcon(name){const [color]=modelStyle(name);return `<span class="model-icon" style="--model-color:${color}">${icon('cpu')}</span>`;}
function modelTag(name){return name?`<span class="model-tag">${modelIcon(name)}<span>${escapeHtml(name)}</span></span>`:'<span class="subtle">等待首轮结果</span>';}
function providerGroups(items,targetOf=item=>item){
 const groups=new Map();for(const item of items){const t=targetOf(item);if(!groups.has(t.provider_id))groups.set(t.provider_id,{id:t.provider_id,name:t.provider_name,items:[]});groups.get(t.provider_id).items.push(item);}return [...groups.values()];
}
function channelSchedule(id){const config=state.settings.provider_schedules?.[id]||{};return {policy:config.adaptive,minutes:config.interval_minutes||state.settings.interval_minutes,enabled:state.settings.auto_enabled&&config.auto_enabled!==false,inherited:!config.interval_minutes};}
function scheduleLabel(id){
 const s=channelSchedule(id);
 const cadence=s.policy?'动态 · 常规 '+s.minutes+' / 复检 '+s.policy.alert_minutes+' 分钟':'固定 '+s.minutes+' 分钟'+(s.inherited?' · 默认':'');
 return cadence+(s.enabled?'':' · 已暂停');
}
function targetCadence(t){
 if(!t.auto_scheduled)return t.auto_enabled===false?'仅手动检测':'自动计划已暂停';
 const s=t.adaptive_status;
 if(!s)return '固定 '+(t.interval_minutes||channelSchedule(t.provider_id).minutes)+' 分钟';
 return s.accelerated?'复检 '+t.interval_minutes+' 分钟 · 连续一致 '+s.streak+'/'+s.recovery_count:'常规 '+t.interval_minutes+' 分钟';
}
function cadenceSummary(plan){
 const dynamic=plan.filter(t=>t.adaptive_status),fast=dynamic.filter(t=>t.adaptive_status.accelerated).length;
 if(dynamic.length)return dynamic.length+' 条动态'+(fast?' · '+fast+' 条复检中':'')+(plan.length>dynamic.length?' · '+(plan.length-dynamic.length)+' 条固定':'');
 const minutes=new Set(plan.map(t=>t.interval_minutes||channelSchedule(t.provider_id).minutes));
 return minutes.size===1?'每轮结束 '+[...minutes][0]+' 分钟后再测':'按渠道分别计时';
}
let timelineProvider='',overviewScope=null,timelinePage=0,timelinePresentation={groups:[],provider:'',loading:true};
// A global pause preserves the plan's visible history. Manual-only models,
// disabled targets and channels excluded from the plan never occupy a lane.
function timelineTargets(){return state.targets.filter(t=>t.enabled&&t.auto_enabled!==false&&state.settings.provider_schedules?.[t.provider_id]?.auto_enabled!==false);}
function planIds(){return timelineTargets().map(t=>t.id);}
function routeAvailable(t){return state.catalog.router_ready&&state.catalog.providers.some(p=>p.id===t.provider_id&&p.active&&p.models.some(m=>m.model===t.model));}
function manualPlan(){return {target_id:'plan',target_ids:timelineTargets().filter(routeAvailable).map(t=>t.id)};}
let runPending=false,autoPending=false,lastStateRequest=0,refreshing=0,disconnected=false;
function renderPlanControls(){
 const plan=timelineTargets(),n=manualPlan().target_ids.length,active=plan.filter(t=>t.active_run).length;
 const models=new Set(plan.map(t=>t.model)),channels=new Set(plan.map(t=>t.provider_id));
 const auto=state.settings.auto_enabled;
 $('hero-model').textContent=models.size===1?plan[0].model:plan.length?plan.length+' 条线路':'';
 const cadence=cadenceSummary(plan);
 $('plan-description').textContent=plan.length?channels.size+' 个渠道 · '+(auto?'自动检测 · '+cadence:'自动检测已暂停'):'选择要自动检测的渠道与模型';
 $('plan-cost').textContent=!plan.length?'在「自动检测」中选择检测范围':!n?'当前没有可用线路':(n<plan.length?n+' / '+plan.length+' 条线路可用 · ':'')+'计划内每轮最多 '+n*3+' 次请求';
 $('auto-toggle').textContent=autoPending?'正在切换…':auto?'暂停自动检测':'开启自动检测';
 $('auto-toggle').disabled=disconnected||autoPending||(!auto&&!plan.length);
 $('run-all').title=$('plan-cost').textContent;
 $('run-all').disabled=disconnected||runPending||!n||active>0;
 $('run-label').textContent=runPending?'正在提交…':active?'检测中 · '+active:'检测本轮'+(n?' · '+n:'');
}
function updateChannelFilter(){
 const groups=providerGroups(timelineTargets());
 const selected=LedgerTimeline.chooseProvider(groups,timelineProvider);
 if(selected!==timelineProvider){timelineProvider=selected;timelinePage=0;}
}
function publishTimeline(loading=false){
 const groups=providerGroups(overviewCache||[],d=>d.target).map(g=>{
  const observations=g.items.flatMap(d=>d.observations),changes=g.items.flatMap(d=>d.changes);
  return {id:g.id,name:g.name,models:g.items.length,observations:observations.length,changes:changes.length,
   affected:new Set(changes.map(c=>c.target_id||g.items.find(d=>d.changes.includes(c))?.target.id)).size,
   unavailable:g.items.filter(d=>d.error).length,candidates:[...new Set(observations.filter(o=>o.reliable).map(observationName))].slice(0,4),schedule:scheduleLabel(g.id)};
 });
 timelinePresentation={groups,provider:timelineProvider,loading,error:!overviewCache&&!loading&&timelineTargets().length?'历史暂不可用，请刷新重试':''};
 if(typeof window!=='undefined')window.dispatchEvent(new CustomEvent('ledger:timeline',{detail:timelinePresentation}));
}
function selectTimelineProvider(provider,target){
 const lane=overviewCache?.findIndex(d=>d.target.provider_id===provider&&(!target||d.target.id===target))??-1;
 if(lane<0)return;
 timelineProvider=provider;
 timelinePage=Math.floor(lane/6);
 paintTimeline();publishTimeline();
 const chosen=target?Array.from($('overview-chart').querySelectorAll('[data-target-lane]')).find(el=>el.dataset.targetLane===target):$('overview-chart').querySelector('.compare-lane.is-focused');
 if(chosen?.getBoundingClientRect && chosen.getBoundingClientRect().bottom>window.innerHeight){
  chosen.scrollIntoView({block:'center',behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});
 }
}
async function refresh(){
 const request=++lastStateRequest;refreshing++;
 try{
  const data=await api('/api/state');if(request!==lastStateRequest)return;
  state=data;disconnected=false;$('offline-banner').classList.add('hidden');render();
 }catch(error){
  if(request!==lastStateRequest)return;
  disconnected=true;if(state)renderPlanControls();
  $('offline-banner').classList.remove('hidden');$('connection').classList.add('offline');$('connection').innerHTML='<i></i>本机服务未连接';
 }finally{refreshing--;}
}
function renderBankSources(){
 const list=Object.entries(knownBanks());
 const describe=(id,b)=>bankName(id)+' · '+b.models.length+' 类 · '+(b.commit||'').slice(0,7);
 const line=(id,b)=>describe(id,b)+' · '+(b.update?.message||'尚未检查')+(b.update?.last_checked?' · '+when(b.update.last_checked):'');
 const notices=list.filter(([,b])=>['error','checking'].includes(b.update?.state));
 $('bank-version').textContent=list.map(([id,b])=>bankName(id)+' '+b.models.length).join(' / ');
 const errors=notices.filter(([,b])=>b.update?.state==='error');
 $('bank-notice').textContent=errors.length?errors.map(([id])=>bankName(id)).join('、')+' 指纹库更新失败，继续使用当前版本。':'正在检查指纹库更新…';
 $('bank-message').title=notices.map(([id,b])=>line(id,b)).join(' / ');
 $('bank-message').classList.toggle('update-error',!!errors.length);
 $('bank-message').classList.toggle('hidden',!notices.length);
}
function render(){
 const ready=state.catalog.router_ready,magpie=state.catalog.magpie_ready??ready;
 $('connection').classList.toggle('offline',!ready);
 $('connection').innerHTML='<i></i>'+(magpie?'Magpie 已连接':ready?'自定义线路':'暂无可用线路');
 renderBankSources();
 updateOverviewSelection();
 $('scheduler-label').textContent=(state.settings.auto_enabled?cadenceSummary(timelineTargets()):'自动检测已暂停')+' · 并行 '+(state.settings.parallel_targets??2)+(state.running_count?' · '+(state.executing_count??state.running_count)+' 在跑 / '+(state.queued_count??0)+' 排队':'');
 renderPlanControls();
 $('updated-label').textContent='数据同步于 '+new Date().toLocaleTimeString('zh-CN',{hour12:false});
 if(typeof window!=='undefined')window.dispatchEvent(new CustomEvent('ledger:state',{detail:state}));
 const key=JSON.stringify([state.version,ready,$('search').value,resultFilter,$('show-archived').checked,state.targets.map(t=>[t.signal,t.interval_minutes,t.adaptive_status]),Object.values(knownBanks()).map(b=>b.commit),state.catalog.providers.map(p=>[p.id,p.name,p.active,p.models.map(m=>[m.model,m.protocol])])]);

 if(key!==renderKey){
  renderKey=key;updateChannelFilter();renderRows();
  if(activePage==='overview')loadOverview().catch(()=>{});
  else overviewDirty=true;
  if(historyTarget)loadHistory(true).catch(()=>{});
 }else if(activePage==='history'&&!historyTarget){
  // Stream samples arrive between database writes. Keep focus and open groups intact.
  const live=new Map(state.targets.map(t=>[t.id,t]));
  for(const el of document.querySelectorAll('[data-speed-id]')){
   const t=live.get(el.dataset.speedId);
   if(t?.active_run)el.textContent=LedgerSpeed.format(routeAvailable(t)?t.active_run.performance:null).text;
  }
 }
}
function renderRows(){
 const search=$('search').value.trim().toLowerCase(),filter=resultFilter;
 const rows=state.targets.filter(t=>$('show-archived').checked||t.enabled).filter(t=>(t.model+' '+t.provider_name).toLowerCase().includes(search)).filter(t=>filter==='all'||(filter==='problem'?!['consistent','mismatch','unlisted'].includes(t.signal):t.signal===filter)).sort((a,b)=>Number(b.enabled)-Number(a.enabled));
 $('target-count').textContent=state.enabled_count+' 个启用 / '+state.targets.length+' 个保存';
 $('target-rows').innerHTML=providerGroups(rows).map((group,index)=>`<details class="channel-results" data-result-provider="${escapeHtml(group.id)}" ${(resultChannelOpen.get(group.id)??index<3)?'open':''} role="group" aria-label="${escapeHtml(group.name)} 监测结果"><summary class="channel-result-header"><div>${icon('chevron-down')}<span class="channel-dot"></span><b>${escapeHtml(group.name)}</b><span>${group.items.length} 个模型</span></div><button class="text-button" data-action="channel-settings" data-provider="${escapeHtml(group.id)}" aria-label="设置 ${escapeHtml(group.name)} 检测间隔">${escapeHtml(scheduleLabel(group.id))} ${icon('ellipsis')}</button></summary>`+group.items.map(t=>{
  const latest=t.last_success,result=latest?.result,active=t.active_run,id=escapeHtml(t.id),candidate=result?.prediction;
  const next=(result?.results||[]).filter(r=>r.model!==candidate).slice(0,1);
  const status=t.enabled?badge(active?active.state:t.signal,active?null:t.signal_label):badge('pending','已暂停');
  return `<article class="result-row ${t.enabled?'':'archived-row'}"><div class="requested-model">${modelIcon(t.model)}<div><b>${escapeHtml(t.model)}</b><small>${escapeHtml(t.provider_name)} · ${routeLabel(t)} · ${escapeHtml(effortLabel(t))} · ${bankName(t.fingerprint_source)}${t.enabled?'':' · 暂停'}</small><span class="auto-mode-label">${escapeHtml(targetCadence(t))}</span><span class="route-speed" data-speed-id="${id}">${LedgerSpeed.format(routeAvailable(t)?LedgerSpeed.current(t):null).text}</span></div><img class="icon direction" src="/icons/arrow-right.svg" alt="指向候选"></div>
  <div class="best-candidate"><span class="column-label">${t.latest?.state==='complete'?'最可能的候选':'最近成功观测候选'}</span>${candidate?modelTag(resultName(result)):result?'<span class="subtle">本轮未形成候选</span>':modelTag()}<small>${t.expected_group?'比对分组 · 不能区分组内型号':!t.expected_enrolled?'未收录 · 近似候选':t.manual_expectation?'比对预期：'+escapeHtml(t.expected_model):'与请求模型比较'} · ${timeCell(latest?.finished_at)}</small></div>
  <div class="probability-cell"><span class="probability-pill">候选概率 <b>${pct(result?.probability)}</b></span>${unknownNote(result)}<small>${status}</small></div>
  <div class="runner-up"><span class="column-label">次可能的候选</span>${next.length?modelTag(resultName(result,next[0])):'<span class="subtle">等待有效结果</span>'}<small>${next.length?pct(next[0].probability):'—'}${latest?.result?.bank_version?' · '+bankName(latest.result.bank_version.source)+' '+escapeHtml(latest.result.bank_version.commit.slice(0,7)):''}</small></div>
  <div class="result-actions"><div class="row-run-status">${active?.state==='queued'?'等待并行空位':active?`<b>检测中 ${active.progress}/3</b> · <span data-elapsed="${active.started_at}">${duration(Date.now()/1000-active.started_at)}</span><div class="progress-track"><i style="width:${active.progress/3*100}%"></i></div>`:t.latest?.error?`<span class="result-error">${escapeHtml(t.latest.error)}</span>`:t.next_at?'下次 '+timeCell(t.next_at):'自动检测已暂停'}</div><div><button class="text-button" data-action="run" data-id="${id}" ${active||!t.enabled||!routeAvailable(t)?'disabled':''} aria-label="立即检测 ${escapeHtml(t.provider_name+' '+t.model)}">检测</button><button class="text-button" data-action="history" data-id="${id}" aria-label="历史趋势 ${escapeHtml(t.provider_name+' '+t.model)}">变化历史 ${icon('arrow-up-right')}</button><button class="icon-button" data-action="target-settings" data-id="${id}" aria-label="目标设置 ${escapeHtml(t.provider_name+' '+t.model)}">${icon('ellipsis')}</button></div></div></article>`;
 }).join('')+'</details>').join('')||'<div class="empty">没有符合条件的目标，可调整筛选或显示暂停线路。</div>';
}
document.addEventListener('toggle',event=>{if(event.target?.dataset?.resultProvider)resultChannelOpen.set(event.target.dataset.resultProvider,event.target.open);},true);
class TimelineView {
 constructor(min,max){this.domainMin=min;this.domainMax=max;this.min=min;this.max=max;}
 get span(){return this.max-this.min;}
 get fullSpan(){return this.domainMax-this.domainMin;}
 get isFull(){return this.span>=this.fullSpan-.001;}
 setWindow(min,span){span=Math.max(Math.min(300,this.fullSpan),Math.min(this.fullSpan,span));this.min=Math.max(this.domainMin,Math.min(this.domainMax-span,min));this.max=this.min+span;}
 setDomain(min,max,reset=false){const full=this.isFull;this.domainMin=min;this.domainMax=max;if(reset||full)this.reset();else this.setWindow(this.min,this.span);}
 reset(){this.min=this.domainMin;this.max=this.domainMax;}
 zoom(factor,anchor=.5){if(!Number.isFinite(factor)||factor<=0)return;anchor=Math.max(0,Math.min(1,anchor));const stamp=this.min+this.span*anchor,span=Math.max(Math.min(300,this.fullSpan),Math.min(this.fullSpan,this.span*factor));this.setWindow(stamp-span*anchor,span);}
 pan(seconds){this.setWindow(this.min+seconds,this.span);}
 moveTo(fraction){this.setWindow(this.domainMin+Math.max(0,Math.min(1,fraction))*(this.fullSpan-this.span),this.span);}
 fit(stamps){
  if(!stamps.length)return;
  let first=Infinity,last=-Infinity;
  for(const t of stamps){first=Math.min(first,t);last=Math.max(last,t);}
  const padding=Math.max(150,(last-first)*.02);
  this.setWindow(Math.max(this.domainMin,first-padding),Math.min(this.domainMax,last+padding)-Math.max(this.domainMin,first-padding));
 }
}
let overviewView=new TimelineView(0,1),overviewCache=null,overviewPeriod=null,timelineFrame=null,timelineDrag=null,suppressProbeUntil=0;
let overviewDays=7,overviewRequest=0,changeLimit=5,allStamps=[],autoFrame=true;
const stampOf=o=>o.finished_at||o.started_at;
const rangeDate=new Intl.DateTimeFormat('zh-CN',{month:'2-digit',day:'2-digit',timeZone:'Asia/Shanghai'});
const rangeClock=new Intl.DateTimeFormat('zh-CN',{hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZone:'Asia/Shanghai'});
const dateShort=t=>rangeDate.format(t*1000);
const timeShort=t=>rangeClock.format(t*1000);
const dateAndTime=t=>dateShort(t)+' '+timeShort(t);
function timelineUnavailable(message){
 $('cluster-records').hidden=true;
 overviewCache=null;allStamps=[];timelineClusters=[];timelineDrag=null;
 LedgerMatches.clear(message);
 hideComparisonCursor();comparisonBrush?.reset();
 $('overview-changes').innerHTML='<div class="empty">'+escapeHtml(message)+'</div>';
 $('overview-change-count').textContent=message;
 $('changes-more').hidden=true;$('timeline-pages').hidden=true;
 for(const id of ['timeline-ruler','timeline-pan-caption','timeline-visible-range','overview-legend'])$(id).textContent='';
 for(const id of ['timeline-zoom-in','timeline-zoom-out','timeline-fit','timeline-reset'])$(id).disabled=true;
 $('timeline-zoom-level').textContent='—';
}
function paintTimeline(){
 if(activePage!=='overview')return;
 if(!overviewCache)return;
 const page=LedgerTimeline.pageLanes(overviewCache,timelinePage);
 timelinePage=page.page;
 $('timeline-page-label').textContent='线路 '+(page.page*6+1)+'–'+(page.page*6+page.items.length)+' / '+page.total;
 $('timeline-page-prev').disabled=page.page===0;$('timeline-page-next').disabled=page.page>=page.pages-1;
 $('timeline-pages').hidden=page.pages<=1;
 const v=overviewView,lanes=page.items.map(d=>({...d,rangeLatest:d.observations.at(-1),observations:d.observations.filter(o=>stampOf(o)>=v.min&&stampOf(o)<=v.max),changes:d.changes.filter(c=>c.at>=v.min&&c.at<=v.max)}));
 drawOverview(lanes,v.min,v.max);
 LedgerMatches.sync(lanes,JSON.stringify([overviewDays,...lanes.map(l=>l.target.id)]),autoFrame||v.isFull?'rolling':v.min+':'+v.max);
 $('overview-chart').classList.toggle('is-zoomed',!v.isFull);
 const fmt=v.span<86400?dateAndTime:dateShort;
 $('timeline-visible-range').textContent=fmt(v.min)+' – '+fmt(v.max)+'（北京时间）';
 $('timeline-visible-range').title=when(v.min)+' — '+when(v.max);
 $('timeline-zoom-level').textContent=(v.fullSpan/v.span).toFixed(v.fullSpan/v.span<10?1:0)+'×';
 $('timeline-zoom-out').disabled=v.isFull;$('timeline-zoom-in').disabled=v.span<=300;$('timeline-reset').disabled=v.isFull;
 $('timeline-pan-caption').textContent='当前视窗 '+lanes.reduce((n,d)=>n+d.observations.length,0)+' / '+page.items.reduce((n,d)=>n+d.observations.length,0)+' 次观测';
 $('timeline-fit').disabled=!allStamps.length;
 if(page.total)comparisonBrush?.render(allStamps);else comparisonBrush?.reset();
}
function scheduleTimelinePaint(){if(timelineFrame!==null)return;timelineFrame=requestAnimationFrame(()=>{timelineFrame=null;paintTimeline();});}
function timelineAction(action){
 if(!overviewCache)return;
 if(action==='timeline-more'){changeLimit+=12;renderOverviewChanges();return;}
 if(action==='timeline-page-next'||action==='timeline-page-prev'){
  const page=LedgerTimeline.pageLanes(overviewCache,timelinePage+(action==='timeline-page-next'?1:-1));
  timelinePage=page.page;timelineProvider=page.items[0]?.target.provider_id||'';publishTimeline();
 }else{
  autoFrame=action==='timeline-fit';
  if(action==='timeline-in')overviewView.zoom(.5);
  if(action==='timeline-out')overviewView.zoom(2);
  if(action==='timeline-reset')overviewView.reset();
  if(action==='timeline-fit')overviewView.fit(allStamps);
 }
 scheduleTimelinePaint();
}
function overviewWindow(days,now=Date.now()/1000){return {min:now-days*86400,max:now};}
function updateOverviewSelection(){
 const range=overviewWindow(overviewDays);
 $('today-label').textContent=dateShort(range.min)+' – '+dateShort(range.max);
 $('today-label').title=when(range.min)+' — '+when(range.max)+'（北京时间）';
 document.querySelectorAll('[data-overview-days]').forEach(b=>{const selected=Number(b.dataset.overviewDays)===overviewDays;b.classList.toggle('selected',selected);b.setAttribute('aria-pressed',String(selected));});
}
function renderOverviewChanges(){LedgerChanges.render(overviewCache||[],changeLimit);}
async function loadOverview(){
 if(!state)return;const request=++overviewRequest,days=overviewDays;
 const range=overviewWindow(days),label=days===1?'近 24 小时':'近 '+days+' 天';
 updateChannelFilter();const targets=providerGroups(timelineTargets()).flatMap(group=>group.items);
 const scope=days+':'+JSON.stringify(targets.map(t=>t.id));
 if(overviewScope!==scope){changeLimit=5;timelineUnavailable('正在加载所选范围…');$('overview-chart').innerHTML='<div class="empty">正在读取自动检测模型的历史观测…</div>';publishTimeline(true);}
 updateOverviewSelection();if(!overviewCache)$('overview-summary').textContent=label+' · 正在加载…';$('overview-chart').classList.add('is-loading');
 try{
 const data=await Promise.all(targets.map(async t=>{try{return {target:t,...(await api('/api/history?target='+encodeURIComponent(t.id)+'&days='+days+'&limit=1'))};}catch(error){return {target:t,error:error.message,timeline:{observations:[],changes:[]}};}}));
 if(request!==overviewRequest)return;
 if(data.length&&data.every(d=>d.error))throw new Error('所选渠道的历史暂不可用，请刷新重试');
 const lanes=data.map(d=>({...d,observations:d.timeline.observations.filter(o=>{const stamp=o.finished_at||o.started_at;return !['running','queued'].includes(o.state)&&stamp>=range.min&&stamp<=range.max;}).sort((a,b)=>(a.finished_at||a.started_at)-(b.finished_at||b.started_at)),changes:d.timeline.changes.filter(c=>c.at>=range.min&&c.at<=range.max)}));
 const reset=overviewScope!==scope,initial=overviewPeriod===null;
 if(reset){
  autoFrame=initial&&days===7;
  timelinePage=Math.max(0,Math.floor(lanes.findIndex(d=>d.target.provider_id===timelineProvider)/6));
 }
 allStamps=lanes.flatMap(d=>d.observations.map(stampOf));
 overviewView.setDomain(range.min,range.max,reset);
 if(autoFrame&&allStamps.length>1){
  const first=allStamps.reduce((a,b)=>Math.min(a,b)),last=allStamps.reduce((a,b)=>Math.max(a,b));
  if(last-first>3600&&last-first<overviewView.fullSpan*.85)overviewView.fit([first,last]);
  else if(last-first>=overviewView.fullSpan*.85)overviewView.reset();
 }
 overviewPeriod=days;overviewScope=scope;overviewCache=lanes;
 paintTimeline();publishTimeline();renderOverviewChanges();
 const changes=lanes.flatMap(d=>d.changes);
 const count=lanes.reduce((n,d)=>n+d.observations.length,0);
 $('overview-summary').textContent=(data.some(d=>d.error)?'历史不完整 · 已读取 '+count+' 次观测，变化总数暂不可统计':count+' 次观测 · '+changes.length+' 次可靠切换');
 $('overview-summary').title=providerGroups(targets).length+' 个渠道 · '+when(range.min)+' — '+when(range.max)+'（北京时间）';
 }catch(error){
  if(request!==overviewRequest)return;
  timelineUnavailable('历史加载失败，请刷新重试');publishTimeline();
  $('overview-chart').innerHTML='<div class="empty">历史图加载失败，请点击刷新重试。</div>';$('overview-legend').innerHTML='';$('overview-changes').innerHTML='';$('overview-summary').textContent=label+' · 加载失败';toast(error.message,true);
 }finally{if(request===overviewRequest)$('overview-chart').classList.remove('is-loading');}
}
function timelineTick(stamp,index,min,max){
 const span=max-min;
 if(span<=900)return new Date(stamp*1000).toLocaleTimeString('zh-CN',{timeZone:'Asia/Shanghai',hourCycle:'h23',hour:'2-digit',minute:'2-digit',second:'2-digit'});
 return span>86400?dateAndTime(stamp):timeShort(stamp);
}
// Align ticks to Beijing clock boundaries, independent of the last poll time.
function timelineTicks(min,max,width){
 const span=max-min,capacity=Math.max(2,Math.min(7,Math.floor(width/(span>86400?132:86))));
 const steps=[30,60,120,180,300,600,900,1800,3600,7200,10800,14400,21600,28800,43200,86400,172800,259200,432000,604800,1296000];
 const step=steps.find(s=>s>=span/capacity)||1296000,offset=8*3600;
 const ticks=[];
 for(let t=Math.ceil((min+offset)/step)*step-offset;t<=max;t+=step)ticks.push(t);
 return ticks.length<2?[min,max]:ticks;
}
let timelineClusters=[];
const bandLabels={consistent:'一致',mismatch:'疑似不一致',uncertain:'不确定',failed:'失败',insufficient:'样本不足',unlisted:'未收录',empty:'无观测'};
function bandText(bin){
 return Object.entries(bin.counts).map(([key,n])=>bandLabels[key]+' '+n+' 次').join(' · ');
}
function bandCell(bin,index,d,first,marked){
 const rows=bin.observations,o=rows[0],n=rows.length;
 if(!n)return '<span class="band-empty" data-bin="'+index+'" aria-hidden="true"></span>';
 const status=LedgerTimeline.observationStatus(o);
 const summary=n>1?n+' 次观测 · '+bandText(bin):[observationName(o),o.probability!=null?pct(o.probability):'',bandLabels[status]].filter(Boolean).join(' · ');
 const route=d.target.provider_name+' · '+d.target.model;
 const details=n>1?dateAndTime(bin.start)+' – '+dateAndTime(bin.end)+' · '+summary+' · 展开记录':when(stampOf(o))+' · '+summary;
 const tip=escapeHtml(route+'\n'+details);
 let attrs='data-action="open-probe" data-id="'+escapeHtml(d.target.id)+'" data-run="'+escapeHtml(o.id)+'" data-stamp="'+Number(stampOf(o))+'"';
 if(n>1){const key=timelineClusters.push({target:d.target,observations:rows})-1;attrs='data-action="open-cluster" data-cluster="'+key+'"';}
 const segments=Object.entries(bin.counts).sort(([a],[b])=>a.localeCompare(b)).map(([key,size])=>'<i class="mark-'+key+'" style="flex:'+size+'"></i>').join('');
 return '<button type="button" class="band-cell'+(marked?' has-change':'')+'" data-bin="'+index+'" data-tip="'+escapeHtml(route+' · '+summary)+'" '+attrs+' tabindex="'+(first?'0':'-1')+'" aria-label="'+tip+'"><span aria-hidden="true">'+segments+'</span></button>';
}
function laneCaption(d,multi){
 const t=d.target,last=d.rangeLatest,name=escapeHtml(t.provider_name);
 const status=last?LedgerTimeline.observationStatus(last):null;
 const title=multi?'<small>'+escapeHtml(t.model)+'</small>':'';
 const label=last?((last.probability!=null?pct(last.probability)+' · ':'')+(status==='uncertain'?'结果不确定':labels[status])):d.error?'历史暂不可用':'暂无观测';
 const identity=last?(status==='uncertain'?'未确定 · ':'')+(observationName(last)||label):label;
 const tip=escapeHtml(t.provider_name+' · '+t.model+' · '+identity+(last?' · '+when(stampOf(last))+' · '+bankName(last.bank_source):''));
 const attrs=last?'data-action="open-probe" data-id="'+escapeHtml(t.id)+'" data-run="'+escapeHtml(last.id)+'"':'disabled';
 const laneTitle=escapeHtml('查看 '+t.provider_name+' · '+t.model+' 的逐次匹配');
 const toggle='<button type="button" class="lane-matches" aria-label="'+laneTitle+'" title="'+laneTitle+'" aria-expanded="false" aria-controls="match-panel" data-action="matches-lane" data-lane="'+escapeHtml(t.id)+'">'+icon('chevron-down')+'</button>';
 return '<div class="lane-caption"><button type="button" class="lane-label" '+attrs+' title="'+tip+'" aria-label="'+tip+'"><span><strong>'+name+'</strong>'+title+'<small>'+escapeHtml(label)+'</small></span></button>'+toggle+'</div>';
}
function drawOverview(lanes,min,max){
 const chart=$('overview-chart'),ruler=$('timeline-ruler');
 const focused=document.activeElement?.closest?.('.band-cell');
 const focusKey=focused?.closest('[data-target-lane]')?.dataset.targetLane;
 const focusBin=Number(focused?.dataset.bin);
 hideComparisonCursor();timelineClusters=[];
 if(!lanes.length){
  chart.innerHTML='<div class="empty">暂无已选入自动检测计划的模型。请在“自动检测”中选择渠道和模型并保存计划。</div>';
  ruler.innerHTML='';$('overview-legend').innerHTML='';return;
 }
 const width=chart.clientWidth||1140;
 const compact=width<680,labelWidth=compact?0:Math.min(230,Math.max(205,Math.round(width*.19)));
 const plot=width-labelWidth,count=Math.min(160,Math.max(12,Math.floor(plot/(compact?14:11))));
 chart.classList.toggle('is-compact',compact);
 const multi=new Set(overviewCache.map(d=>d.target.model)).size>1;
 chart.style.setProperty?.('--lane-width',labelWidth+'px');ruler.style.paddingLeft=labelWidth+'px';
 const seen=new Set(['consistent','mismatch','uncertain']);
 const rows=lanes.map(d=>{
  const bins=LedgerTimeline.timeBins(d.observations,min,max,count);
  const first=bins.findIndex(b=>b.observations.length);
  const changes=new Set($('timeline-annotations').checked?d.changes.map(c=>Math.min(count-1,Math.floor((c.at-min)/(max-min)*count))):[]);
  const track=bins.map((bin,i)=>{for(const key of Object.keys(bin.counts))seen.add(key);return bandCell(bin,i,d,i===first,changes.has(i));}).join('');
  const id=escapeHtml(d.target.id),name=escapeHtml(d.target.provider_name);
  return '<div role="group" aria-label="渠道 '+name+'" data-target-lane="'+id+'" class="compare-lane'+(timelineProvider===d.target.provider_id?' is-focused':'')+'">'+laneCaption(d,multi)+'<div class="band-track" style="--columns:'+count+'">'+(d.error?'<span class="unavailable-lane">历史暂不可用，请刷新重试</span>':track)+'</div></div>';
 });
 chart.innerHTML=rows.join('')+'<div class="time-guide" hidden aria-hidden="true"><span></span></div>';
 seen.add('empty');
 $('overview-legend').innerHTML=[...seen].map(s=>'<span><i class="mark-'+s+'"></i>'+bandLabels[s]+'</span>').join('');
 ruler.innerHTML='<span class="compare-sr">北京时间</span><div>'+timelineTicks(min,max,plot).map((stamp,i)=>{
  const x=(stamp-min)/(max-min),label=timelineTick(stamp,i,min,max);
  const half=label.length>8?46:label.length>5?33:22;
  return '<span style="left:clamp('+half+'px,'+x*100+'%,calc(100% - '+half+'px))">'+label+'</span>';
 }).join('')+'</div>';
 if(focusKey){
  const lane=[...chart.querySelectorAll('[data-target-lane]')].find(el=>el.dataset.targetLane===focusKey);
  const nearest=lane&&[...lane.querySelectorAll('.band-cell')].sort((a,b)=>Math.abs(a.dataset.bin-focusBin)-Math.abs(b.dataset.bin-focusBin))[0];
  if(nearest){for(const cell of lane.querySelectorAll('.band-cell'))cell.tabIndex=cell===nearest?0:-1;}
  (nearest||chart).focus({preventScroll:true});
 }
}
function openTimelineCluster(index){
 const cluster=timelineClusters[index];if(!cluster)return;
 $('cluster-title').textContent=cluster.target.model+' · '+cluster.observations.length+' 次观测';
 $('cluster-subtitle').textContent=cluster.target.provider_name+' · 相近时刻合并显示，以下是全部原始记录';
 $('cluster-rows').innerHTML=cluster.observations.map(o=>`<button class="cluster-row" data-action="open-probe" data-id="${escapeHtml(cluster.target.id)}" data-run="${escapeHtml(o.id)}"><time>${when(o.finished_at||o.started_at)}</time><span>${escapeHtml(observationName(o)||labels[o.signal||o.state]||'未确定')}</span><small>${(o.probability!=null?pct(o.probability)+' · ':'')+(labels[o.signal||o.state]||'未确定')} · ${bankName(o.bank_source)}</small>${icon('arrow-up-right')}</button>`).join('');
 const records=$('cluster-records');records.hidden=false;
 records.scrollIntoView({block:'nearest'});records.querySelector('button')?.focus({preventScroll:true});
}

const pages={overview:'模型观测',history:'线路与历史',events:'异常与恢复',temporary:'临时检测',automation:'自动检测',providers:'供应商',settings:'系统设置'};
let activePage='overview', overviewDirty=false, entry=0, navigation=0, foregroundHistory=0;
const positions=new Map();
function clearDetail(){
 historyTarget=null;historyRequest++;foregroundHistory=0;detailRequest++;historyRows=[];
 $('history-detail').hidden=true;$('history-index').hidden=false;
 $('probe-detail').innerHTML='';
}
// History entries keep the loopback URL stable for native window permission checks.
function activateView(page,{restore, target=null, days=7, run=null}={}){
 if(!Object.hasOwn(pages,page))return;
 const changed=page!==activePage||historyTarget!==target;
 if(typeof window!=='undefined' && (changed||restore)){
  positions.set(entry,{top:window.scrollY,focus:document.activeElement});
  if(positions.size>60)positions.delete(positions.keys().next().value);
  if(restore)entry=restore.entry;
  else {entry++;history.pushState({page,entry,target,days,run},'');}
 }
 if(historyTarget)clearDetail();
 hideComparisonCursor();
 activePage=page;
 for(const key in pages)$(key+'-view').hidden=page!==key;
 $('current-page-label').textContent=pages[page];
 document.title='Signal Ledger · '+pages[page];
 emit('view',page);
 if(typeof window==='undefined')return;
 if(page==='overview'){
  if(overviewDirty && state){overviewDirty=false;loadOverview().catch(()=>{});}
  else scheduleTimelinePaint();
 }
 if(!changed&&!restore)return;
 const ticket=++navigation,previous=restore && positions.get(entry);
 $('workspace').focus({preventScroll:true});
 // Vue restores inactive panels on its next render. Scroll only after they have height.
 if(!previous)window.scrollTo({top:0,behavior:'instant'});
 else requestAnimationFrame(()=>{
  if(ticket!==navigation)return;
  window.scrollTo({top:previous.top,behavior:'instant'});
  if(previous.focus?.isConnected)previous.focus.focus({preventScroll:true});
 });
}
function openSettings(tab,provider){
 activateView('settings');
 if(tab)emit('settings',{tab,provider});
}
async function openHistory(id,days=7,run=null,restore){
 const target=state?.targets.find(t=>t.id===id);
 if(!target){activateView('history',{restore});return;}
 activateView('history',{target:id,days,run,restore});
 historyTarget=id;historyDays=days;historyRows=[];
 $('history-title').textContent=target.model;
 $('history-subtitle').textContent=target.provider_name+' · 预期 '+target.expected_model+' · '+effortLabel(target);
 $('history-index').hidden=true;$('history-detail').hidden=false;
 $('history-error').hidden=true;
 for(const key of ['history-facts','history-rows','change-list','history-chart','chart-legend','probe-detail'])$(key).innerHTML='';
 $('history-count').textContent='正在读取…';$('more-history').classList.add('hidden');
 const ticket=historyRequest+1;
 try{
  if(await loadHistory() && run && historyTarget===id)await probeDetail(run);
 }catch(error){if(historyTarget===id && ticket===historyRequest){$('history-error').hidden=false;$('history-error').textContent=error.message;$('history-count').textContent='请刷新重试';}}
}
async function loadHistory(quiet=false,more=false){
 if(!historyTarget || (quiet&&foregroundHistory))return;
 const request=++historyRequest;
 if(!quiet)foregroundHistory=request;
 try{return await fetchHistory(request,more);}
 finally{if(foregroundHistory===request)foregroundHistory=0;}
}
async function fetchHistory(request,more){
 const id=historyTarget,days=historyDays,offset=more?historyRows.length:0,size=more?100:Math.max(100,historyRows.length),pages=[];
 for(let loaded=0;loaded<size;loaded+=1000){const data=await api('/api/history?target='+encodeURIComponent(id)+'&days='+days+'&limit='+Math.min(1000,size-loaded)+'&offset='+(offset+loaded));pages.push(data);if(data.runs.length<Math.min(1000,size-loaded))break;}
 if(id!==historyTarget||request!==historyRequest)return;$('history-error').hidden=true;const data=pages[0];historyTimeline=data.timeline;const rows=pages.flatMap(p=>p.runs);historyRows=more?[...historyRows,...rows]:rows;
 $('history-facts').innerHTML=`<div>可靠候选切换<strong>${historyTimeline?.summary.changes??'—'} 次</strong></div><div>区间完整检测<strong>${data.summary.complete} / ${data.summary.total}</strong></div><div>失败 / 未确定<strong>${historyTimeline?.summary.failed??0} / ${historyTimeline?.summary.uncertain??0}</strong></div>`;
 $('history-count').textContent='已加载 '+historyRows.length+' / '+data.summary.total+' 条记录';$('period-buttons').querySelectorAll('button').forEach(b=>b.classList.toggle('selected',Number(b.dataset.days)===historyDays));
 $('history-rows').innerHTML=historyRows.map(r=>`<tr><td>${when(r.started_at)}<div class="time-sub">${sourceLabels[r.source]||r.source} · ${r.progress}/3 探针 · ${escapeHtml(effortLabel(r))} · ${protocolNames[r.probe_context?.protocol]||'历史接口未记录'} · ${bankName(r.fingerprint_source)} · 配置 ${r.config_revision||1}</div></td><td><span class="candidate ${r.signal}">${escapeHtml(resultName(r.result)||'—')}</span></td><td>${badge(r.signal||r.state,historicalSignal(r))}<div class="time-sub">${pct(r.result?.probability)}</div></td><td>${LedgerSpeed.format(r.performance).latency}</td><td>${LedgerSpeed.format(r.performance).speed}</td><td>${duration(r.elapsed)}</td><td><button class="row-action" data-action="probe-detail" data-run="${escapeHtml(r.id)}">详情</button></td></tr>`).join('')||'<tr><td colspan="7" class="empty">这个时间范围内还没有记录。</td></tr>';
 $('more-history').classList.toggle('hidden',historyRows.length>=data.summary.total);renderChart(historyTimeline?.observations||[]);renderChanges(historyTimeline?.changes||[]);return true;
}
function renderChart(rows){
 if(!rows.length){$('history-chart').innerHTML='<div class="empty">这个时间范围内还没有观测。完成首轮后会显示候选时间线。</div>';$('chart-legend').innerHTML='';return;}
 const models=[...new Set(rows.filter(observationName).map(observationName))].sort();const hasGap=rows.some(r=>!r.candidate);const lanes=[...models,...(hasGap?['未完成']:[])];const height=80+lanes.length*48;const min=rows[0].started_at,max=rows.at(-1).started_at;
 const x=t=>max===min?440:146+(t-min)/(max-min)*560,y=r=>30+lanes.indexOf(observationName(r)||'未完成')*48;
 let svg=`<svg viewBox="0 0 740 ${height}" role="img" aria-label="按时间排列的候选模型观测，失败与不确定结果单独标记">`;
 lanes.forEach((m,i)=>{const cy=30+i*48;svg+=`<line x1="146" x2="706" y1="${cy}" y2="${cy}" stroke="#e4e9f2" stroke-dasharray="3 4"/><text x="2" y="${cy+4}" fill="${m==='未完成'?'#8792a7':modelStyle(m)[0]}" font-size="11">${escapeHtml(m)}</text>`;});
 let prev=null;
 rows.forEach(r=>{const cx=x(r.started_at),cy=y(r),color=observationName(r)?modelStyle(observationName(r))[0]:'#9aa6ba';if(prev&&prev.reliable&&r.reliable&&prev.config_revision===r.config_revision&&prev.bank_commit===r.bank_commit&&prev.bank_source===r.bank_source&&JSON.stringify(prev.probe_context??null)===JSON.stringify(r.probe_context??null))svg+=`<path d="M ${x(prev.started_at)} ${y(prev)} L ${cx} ${cy}" fill="none" stroke="#b5c0d5" stroke-dasharray="3 4"/>`;svg+=`<circle cx="${cx}" cy="${cy}" r="${r.reliable?4.5:3.5}" fill="${r.reliable?color:'#fff'}" stroke="${color}" stroke-width="1.8"><title>${escapeHtml(when(r.started_at)+' · '+(observationName(r)||labels[r.state])+' · '+pct(r.probability)+' · '+bankName(r.bank_source))}</title></circle>`;prev=r;});
 if(max>min){for(let i=1;i<4;i++){const stamp=min+(max-min)*i/4,cx=x(stamp);svg+=`<line x1="${cx}" x2="${cx}" y1="15" y2="${height-35}" stroke="#edf0f6"/><text x="${cx}" y="${height-32}" text-anchor="middle" font-size="9" fill="#8693a8">${new Date(stamp*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})}</text>`;}}
 const ty=height-16;svg+=`<text x="146" y="${ty}" font-size="10" fill="#78869e">${escapeHtml(when(min))}</text><text x="706" y="${ty}" text-anchor="end" font-size="10" fill="#78869e">${escapeHtml(when(max))}</text></svg>`;
 $('history-chart').innerHTML=svg;$('chart-legend').innerHTML=models.map(m=>modelTag(m)).join('')+'<span>实心 ≥90% · 空心未确定 · 虚线仅连接观测，不代表精确切换时刻</span>';
}
function renderChanges(changes){
 $('change-list').innerHTML=changes.length?changes.map(c=>`<button class="change-item" data-action="probe-detail" data-run="${escapeHtml(c.run_id)}"><span class="change-icon">${icon('arrow-left-right')}</span><span class="change-content"><span class="change-models">${modelTag(c.from_model)}<span class="change-arrow">→</span>${modelTag(c.to_model)}</span><span class="change-caption">${when(c.at)} 观测到 · ${pct(c.probability)}${c.gap_count?' · 中间有 '+c.gap_count+' 次未确定观测':''}</span></span><span class="change-detail">查看探针 ↗</span></button>`).join(''):'<div class="empty small-empty">区间内未发现可靠候选切换。低置信度和失败记录仍显示在下方。</div>';
}
async function probeDetail(runId){const id=historyTarget,request=++detailRequest;const run=await api('/api/runs/'+encodeURIComponent(runId));if(!id||id!==historyTarget||request!==detailRequest)return;$('probe-detail').innerHTML=`<section class="probe-view"><header><h3>探针详情</h3><button data-action="hide-probe" class="text-button">收起</button></header><p class="dialog-copy">开始 ${when(run.started_at)}${run.finished_at?` · 结束 ${when(run.finished_at)}`:''}</p><p class="dialog-copy">当时预期 ${escapeHtml(run.expected_model||'—')} · ${escapeHtml(effortLabel(run))} · ${protocolNames[run.probe_context?.protocol]||'历史接口未记录'} · 配置 ${run.config_revision||1}</p>${run.error?`<p class="warning">${escapeHtml(run.error)}</p>`:''}<p class="warning">数字指纹反映有限候选库中的相似性，接口自报模型名称也不能证明实际身份。</p>${run.result?'<p class="dialog-copy">评分库版本：'+bankName(run.result.bank_version?.source||run.fingerprint_source)+' '+escapeHtml(run.result.bank_version?.commit||'6cd4a8f（内置库）')+' · 前 3 个候选：'+(run.result.results||[]).slice(0,3).map(r=>escapeHtml(resultName(run.result,r))+' '+pct(r.probability)).join(' / ')+'</p>'+unknownNote(run.result)+(run.result.reject_reason_zh?'<p class="dialog-copy">'+escapeHtml(run.result.reject_reason_zh)+'</p>':''):''}${run.probes.map(p=>`<details><summary>探针 ${p.ordinal} · ${p.valid?'有效':'失败 / 不足'} · ${p.parsed_count} / ${p.expected_count} 个数字 · ${duration(p.elapsed)} · ${LedgerSpeed.format(p.performance).text}</summary>${p.error?`<p class="warning">${escapeHtml(p.error)}</p>`:''}<p>实际提示词</p><pre>${escapeHtml(p.prompt)}</pre><p>原始输出</p><pre>${escapeHtml(p.text||'无有效输出')}</pre></details>`).join('')}</section>`;$('probe-detail').scrollIntoView({behavior:'instant',block:'start'});}
async function exportHistory(target){const data=await api('/api/export'+(target?'?target='+encodeURIComponent(target):''));const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download='modeltrace-history-'+new Date().toISOString().slice(0,10)+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);toast('历史记录已导出，不包含 API Key');}
document.addEventListener('click',async event=>{const button=event.target.closest('button,[data-action="open-probe"],[data-action="open-cluster"]');if(!button)return;const action=button.dataset.action;if(['open-probe','open-cluster'].includes(action)&&Date.now()<suppressProbeUntil)return;try{
  if(action?.startsWith('matches-')){await LedgerMatches.action(action.slice(8),button);return;}
 if(action?.startsWith('timeline-')){timelineAction(action);return;}
 if(button.dataset.overviewDays){
  const days=Number(button.dataset.overviewDays);
  if(days!==overviewDays)overviewScope=null;
  overviewDays=days;await loadOverview();return;
 }
 if(action==='refresh'){
  const page=activePage,previous=renderKey;
  await refresh();
  if(page!==activePage||disconnected)return;
  if(page==='overview' && previous===renderKey)await loadOverview();
  else if(historyTarget)await loadHistory(true);
  else emit('refresh',page);
 }
 if(action==='bank-check'){await api('/api/bank/check',{source:button.dataset.bankSource||'all'});toast('正在检查上游指纹库');await refresh();}
 if(action==='bank-rollback'){await api('/api/bank/rollback',{source:button.dataset.bankSource||'modeltrace'});toast('已回退上一版指纹库');await refresh();}
 if(button.dataset.days){historyDays=Number(button.dataset.days);historyRows=[];detailRequest++;$('probe-detail').innerHTML='';await loadHistory();return;}
 if(action==='reload')location.reload();
 if(Object.hasOwn(pages,action)){
  if(action==='history' && button.dataset.id){await openHistory(button.dataset.id);return;}
  activateView(action);
  if(action==='temporary' && button.dataset.provider)emit('temporary',{provider:button.dataset.provider});
  return;
 }
 if(action==='bank-details')openSettings('banks');
 if(action==='provider-add'){activateView('providers');emit('provider-add');}
 if(action==='channel-settings')openSettings('channels',button.dataset.provider);
 if(action==='add'||action==='target-settings'){
  if(!state)return;
  if(action==='add'&&!state.catalog.providers.some(p=>p.active&&p.models.length)){activateView('providers');emit('provider-add');}
  else emit('target',button.dataset.id);
 }
 if(action==='close-cluster'){$('cluster-records').hidden=true;$('overview-chart').focus({preventScroll:true});}
 if(action==='open-cluster'){hideComparisonCursor();openTimelineCluster(Number(button.dataset.cluster));return;}
 if(action==='open-probe')await openHistory(button.dataset.id,overviewDays,button.dataset.run);
 if(action==='history-back')history.back();
 if(action==='hide-probe'){detailRequest++;$('probe-detail').innerHTML='';}
 if(action==='more-history')await loadHistory(false,true);
 if(action==='probe-detail')await probeDetail(button.dataset.run);
 if(action==='export'||action==='export-target')await exportHistory(action==='export-target'?historyTarget:null);
 if(action==='run-all'||action==='run'){
  if(!state||disconnected||runPending||button.disabled)return;
  const batch=action==='run-all',payload=batch?manualPlan():{target_id:button.dataset.id};
  if(batch&&(!payload.target_ids.length||timelineTargets().some(t=>t.active_run)))return;
  runPending=true;button.disabled=true;renderPlanControls();
  try{
   const result=await api('/api/run',payload);
   toast(result.started.length?'已开始 '+result.started.length+' 条线路的检测，每条 3 次请求':'目标已在检测中或已暂停');
  }finally{await refresh();runPending=false;if(!batch)button.disabled=!!state.targets.find(t=>t.id===payload.target_id)?.active_run;renderPlanControls();}
 }
 if(action==='toggle-auto'){
  if(!state||disconnected||autoPending||button.disabled)return;
  const enable=!state.settings.auto_enabled;autoPending=true;renderPlanControls();
  try{await api('/api/settings',{auto_enabled:enable,expected_settings:{auto_enabled:!enable},...(enable?{expected_plan:planIds()}:{})});toast(enable?'已开启自动检测':'已暂停自动检测，已开始的探针会继续完成');}
  finally{await refresh();autoPending=false;renderPlanControls();}
 }
 }catch(error){toast(error.message,true);}});
const timelineChart=$('overview-chart');
const comparisonBrush=globalThis.LedgerBrush?.attach($('compare-brush'),()=>overviewView,()=>{autoFrame=false;scheduleTimelinePaint();});
$('timeline-annotations').addEventListener('change',paintTimeline);
function hideComparisonCursor(){
 const guide=$('overview-chart').querySelector('.time-guide');if(guide)guide.hidden=true;
 $('timeline-tooltip').classList.add('hidden');
}
function timelineGeometry(){return timelineChart.querySelector('.band-track')?.getBoundingClientRect();}
function showComparisonCursor(point){
 const track=point?.closest?.('.band-track');
 if(!track||timelineDrag?.moved||!overviewCache){hideComparisonCursor();return;}
 const cell=point.getBoundingClientRect(),rect=timelineChart.getBoundingClientRect(),x=cell.left+cell.width/2;
 const guide=timelineChart.querySelector('.time-guide');
 const step=overviewView.span/track.children.length,from=overviewView.min+Number(point.dataset.bin)*step,to=from+step;
 guide.hidden=false;guide.style.left=(x-rect.left)+'px';
 const badge=guide.querySelector('span');
 const formatTime=t=>overviewView.span<=900?timelineTick(t,0,overviewView.min,overviewView.max):dateAndTime(t);
 badge.textContent=point.dataset.stamp?formatTime(Number(point.dataset.stamp)):formatTime(from)+' – '+(dateShort(from)===dateShort(to)&&overviewView.span>900?timeShort(to):formatTime(to));
 const half=badge.offsetWidth/2+2;
 badge.style.left=Math.max(half-(x-rect.left),Math.min(0,rect.right-x-half))+'px';
 const tip=$('timeline-tooltip');
 const badgeBox=badge.getBoundingClientRect();
 const before=badgeBox.left-rect.left,after=rect.right-badgeBox.right;
 if(!point.dataset.tip||Math.max(before,after)<250){tip.classList.add('hidden');return;}
 // Keep every other channel unobstructed when inspecting an observation.
 tip.textContent=point.dataset.tip;tip.classList.remove('hidden');
 tip.style.maxWidth=(Math.max(before,after)-14)+'px';
 tip.style.left=(after>=before?badgeBox.right+12:badgeBox.left-12-tip.offsetWidth)+'px';
 tip.style.top=(badgeBox.top+(badgeBox.height-tip.offsetHeight)/2)+'px';
}
timelineChart.addEventListener('pointerleave',hideComparisonCursor);
timelineChart.addEventListener('pointerdown',hideComparisonCursor);
timelineChart.addEventListener('pointermove',event=>{if(!timelineDrag&&event.pointerType!=='touch')showComparisonCursor(event.target.closest?.('[data-bin]'));});
timelineChart.addEventListener('focusin',event=>{if(event.target.matches?.('.band-cell:focus-visible'))showComparisonCursor(event.target);});
timelineChart.addEventListener('focusout',hideComparisonCursor);
if(typeof window!=='undefined')window.addEventListener('scroll',hideComparisonCursor,{passive:true});
timelineChart.addEventListener('wheel',event=>{
 hideComparisonCursor();
 const geometry=timelineGeometry();if(!geometry||!overviewCache)return;
 if(event.clientX<geometry.left||event.clientX>geometry.left+geometry.width)return;
 const horizontal=event.shiftKey||Math.abs(event.deltaX)>Math.abs(event.deltaY);if(horizontal&&overviewView.isFull)return;
 if(!horizontal&&event.deltaY>0&&overviewView.isFull)return;
 autoFrame=false;event.preventDefault();const unit=event.deltaMode===1?16:event.deltaMode===2?geometry.width:1;
 if(horizontal)overviewView.pan((event.deltaX||event.deltaY)*unit/geometry.width*overviewView.span);
 else overviewView.zoom(Math.exp(Math.max(-240,Math.min(240,event.deltaY*unit))*.002),(event.clientX-geometry.left)/geometry.width);
 scheduleTimelinePaint();
},{passive:false});
timelineChart.addEventListener('pointerdown',event=>{
 const geometry=timelineGeometry();if(!geometry||event.button!==0||overviewView.isFull||!event.target.closest?.('.band-track'))return;
 timelineDrag={id:event.pointerId,x:event.clientX,min:overviewView.min,span:overviewView.span,width:geometry.width,moved:false};
});
timelineChart.addEventListener('pointermove',event=>{
 const drag=timelineDrag;if(!drag||event.pointerId!==drag.id)return;
 if(!drag.moved&&Math.abs(event.clientX-drag.x)<4)return;
 if(!drag.moved){autoFrame=false;drag.moved=true;hideComparisonCursor();timelineChart.setPointerCapture(drag.id);timelineChart.classList.add('is-dragging');}
 overviewView.setWindow(drag.min-(event.clientX-drag.x)/drag.width*drag.span,drag.span);scheduleTimelinePaint();
});
function finishTimelineDrag(event){if(!timelineDrag||event.pointerId!==timelineDrag.id)return;if(timelineDrag.moved)suppressProbeUntil=Date.now()+250;timelineDrag=null;timelineChart.classList.remove('is-dragging');}
document.addEventListener('pointerup',finishTimelineDrag);document.addEventListener('pointercancel',finishTimelineDrag);timelineChart.addEventListener('lostpointercapture',finishTimelineDrag);
timelineChart.addEventListener('keydown',event=>{
 const cell=event.target.closest?.('.band-cell');
 if(event.key==='Escape'){hideComparisonCursor();return;}
 if(cell&&['ArrowLeft','ArrowRight','Home','End'].includes(event.key)){
  const cells=[...cell.parentElement.querySelectorAll('.band-cell')],index=cells.indexOf(cell);
  const next=event.key==='Home'?0:event.key==='End'?cells.length-1:index+(event.key==='ArrowRight'?1:-1);
  event.preventDefault();if(cells[next]){cell.tabIndex=-1;cells[next].tabIndex=0;cells[next].focus();}return;
 }
 if(!cell&&event.target!==timelineChart)return;
 if(['+','=','-','0','ArrowLeft','ArrowRight'].includes(event.key))event.preventDefault();else return;
 autoFrame=false;
 if(event.key==='+'||event.key==='=')overviewView.zoom(.5);if(event.key==='-')overviewView.zoom(2);if(event.key==='0')overviewView.reset();
 if(event.key==='ArrowLeft')overviewView.pan(-overviewView.span*.2);if(event.key==='ArrowRight')overviewView.pan(overviewView.span*.2);scheduleTimelinePaint();
});
$('show-archived').addEventListener('change',()=>state&&renderRows());
$('search').addEventListener('input',()=>state&&renderRows());
document.addEventListener('keydown',event=>{
 const el=event.target;
 if((event.key==='Enter'||event.key===' ')&&el.tagName!=='BUTTON'&&['open-probe','open-cluster'].includes(el.dataset?.action)){
  event.preventDefault();el.click();
 }
});
function refreshTimes(now=Date.now()){document.querySelectorAll('[data-relative]').forEach(e=>{e.textContent=relative(Number(e.dataset.relative));});document.querySelectorAll('[data-elapsed]').forEach(e=>{e.textContent=duration(Math.max(0,now/1000-Number(e.dataset.elapsed)));});}
setInterval(refreshTimes,1000);
if(typeof window!=='undefined'){
 history.scrollRestoration='manual';
 history.replaceState({page:activePage,entry},'');
 window.addEventListener('popstate',({state:restore})=>{
  if(!restore)return;
  if(restore.target)openHistory(restore.target,restore.days,restore.run,restore);
  else activateView(restore.page,{restore});
 });
 document.querySelector('.skip-workspace').addEventListener('click',e=>{e.preventDefault();$('workspace').focus();});
 window.ledger={getState:()=>state,getView:()=>activePage,planIds,api,refresh,toast,getTimeline:()=>timelinePresentation,
  selectTimeline:selectTimelineProvider,colorFor:name=>modelStyle(name)[0],filterResults(value){resultFilter=value;if(state)renderRows();}};
}
if(typeof ResizeObserver!=='undefined'){let lastWidth=0;new ResizeObserver(entries=>{const width=entries[0].contentRect.width;if(Math.abs(width-lastWidth)>1){lastWidth=width;scheduleTimelinePaint();}}).observe(timelineChart);}
refresh();setInterval(()=>{if(!refreshing)refresh();},2000);
