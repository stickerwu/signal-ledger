'use strict';
// The strip and this list share the same filtered lane objects. Only a ranking
// needs a second read, and it always comes from the saved run, never a new probe.
globalThis.LedgerMatches=(()=>{
 const size=8;
 const rendered=new WeakMap();
 let lanes=[],scope='',opened=false,filter='',page=0,detail=null,anchor='',manualWindow='';
 const valid=p=>Number.isFinite(p)&&p>=0&&p<=1;
 const keyOf=row=>row.observation.id;
 const at=row=>stampOf(row.observation);
 const time=new Intl.DateTimeFormat('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',timeZone:'Asia/Shanghai',hourCycle:'h23'});
 function resetPage(){page=0;anchor='';detail=null;}
 function update(node,html){
  // Avoid replacing focused rows when the chart repaints with identical data.
  if(rendered.get(node)===html)return;
  const active=document.activeElement;
  const focus=active?.dataset?.action&&node.contains?.(active)?active.dataset:null;
  node.innerHTML=html;
  rendered.set(node,html);
  if(focus){
   const next=[...node.querySelectorAll('button')].find(b=>b.dataset.action===focus.action&&b.dataset.run===focus.run&&b.dataset.lane===focus.lane);
   next?.focus({preventScroll:true});
  }
 }
 function meter(value){
  if(!valid(value))return '<span class="match-nil">—</span>';
  return '<span class="match-score"><span class="match-track" aria-hidden="true"><i style="width:'+value*100+'%"></i></span><b>'+pct(value)+'</b></span>';
 }
 function ranking(d){
  if(d.error)return '<div class="match-note" role="alert">读取排名失败，已保留当次记录。<button data-action="matches-retry" data-run="'+escapeHtml(d.id)+'">重试</button></div>';
  if(d.loading)return '<div class="match-note" role="status">正在读取本次评分…</div>';
  const score=d.score;
  const rejected=['reject','not_model'].includes(score?.decision);
  const list=(Array.isArray(score?.results)?score.results:[]).filter(r=>r?.model&&valid(r.probability)).sort((a,b)=>b.probability-a.probability).slice(0,3);
  if(!list.length)return '<p class="match-note">这次检测没有保存候选排名，可查看探针了解详情。</p>';
  const ranks=list.map((r,i)=>'<div class="match-rank"><span class="match-ordinal">'+(i+1)+'</span><strong>'+escapeHtml(resultName(score,r))+'</strong>'+meter(r.probability)+'</div>').join('');
  const notes=[rejected?'未采纳此候选':'',valid(score.unknown_probability)?'库外概率 '+pct(score.unknown_probability):'',score.reject_reason_zh||''].filter(Boolean);
  return '<div class="match-ranking"><div class="match-rank-title">库内候选排名<span>'+escapeHtml(bankName(score.bank_version?.source||d.source))+'</span></div>'+ranks+(notes.length?'<p class="match-reason">'+escapeHtml(notes.join(' · '))+'</p>':'')+'</div>';
 }
 function rowHtml({target:t,observation:o}){
  const status=LedgerTimeline.observationStatus(o);
  const name=observationName(o),stamp=stampOf(o),scored=!!name&&valid(o.probability);
  const signal=o.state==='interrupted'?'interrupted':status;
  const label=labels[signal]||'结果不确定';
  const id=escapeHtml(o.id),expanded=detail?.id===o.id;
  const title=escapeHtml(t.provider_name+' · '+t.model+' · '+when(stamp));
  const date=new Date(stamp*1000);
  const info='<time datetime="'+date.toISOString()+'" title="'+escapeHtml(when(stamp))+'">'+time.format(date)+'</time>'+
   '<span class="match-route"><b>'+escapeHtml(t.provider_name)+'</b><small><span class="match-prefix">请求 </span>'+escapeHtml(t.model)+'</small></span>'+
   '<span class="match-model">'+(name?'<span class="match-prefix">最匹配 </span>'+escapeHtml(name):'<span class="match-nil">无候选</span>')+'</span>'+
   meter(scored?o.probability:null)+'<span class="match-state state-'+status+'"><i class="mark-'+status+'"></i>'+label+'</span>';
  const content=scored?'<button type="button" class="match-main" data-action="matches-rank" data-run="'+id+'" aria-expanded="'+expanded+'" aria-label="'+(expanded?'收起':'展开')+title+' 的候选排名，最匹配 '+escapeHtml(name)+' '+pct(o.probability)+'，'+label+'">'+icon('chevron-down')+info+'</button>':'<div class="match-main">'+info+'</div>';
  return '<div role="listitem" class="match-entry'+(expanded?' expanded':'')+'"><div class="match-columns">'+content+'<button type="button" class="match-probe" data-action="open-probe" data-id="'+escapeHtml(t.id)+'" data-run="'+id+'" aria-label="查看 '+title+' 的探针">探针'+icon('arrow-up-right')+'</button></div>'+(expanded?ranking(detail):'')+'</div>';
 }
 function render(){
  const trigger=$('match-toggle');
  trigger.disabled=!lanes.length&&!opened;
  trigger.setAttribute?.('aria-expanded',String(opened));
  $('match-toggle-label').textContent=opened?'收起逐次匹配':'展开逐次匹配';
  $('match-panel').hidden=!opened;
  for(const b of $('overview-chart').querySelectorAll('[data-action="matches-lane"]')){
   b.setAttribute('aria-expanded',String(opened&&filter===b.dataset.lane));
  }
  if(!opened)return;
  const selected=lanes.filter(l=>!filter||l.target.id===filter);
  const rows=selected.flatMap(l=>l.observations.map(observation=>({target:l.target,observation})))
   .sort((a,b)=>at(b)-at(a)||String(keyOf(a)).localeCompare(String(keyOf(b))));
  const pages=Math.max(1,Math.ceil(rows.length/size));
  // Keep a page being read stable if a new round arrives during polling.
  if(anchor){const i=rows.findIndex(r=>keyOf(r)===anchor);if(i>=0)page=Math.floor(i/size);}
  page=Math.max(0,Math.min(pages-1,page));
  const visible=rows.slice(page*size,(page+1)*size);
  if(detail&&!visible.some(r=>keyOf(r)===detail.id))detail=null;
  anchor=detail?.id||(page>0&&visible.length?keyOf(visible[0]):'');
  const uncertain=selected.some(l=>l.error);
  const multi=new Set(lanes.map(l=>l.target.model)).size>1;
  const chip=(id,label)=>'<button type="button" data-action="matches-filter" data-lane="'+escapeHtml(id)+'" aria-pressed="'+(filter===id)+'">'+escapeHtml(label)+'</button>';
  update($('match-filters'),lanes.length>1?chip('','全部线路')+lanes.map(({target:t})=>chip(t.id,t.provider_name+(multi?' · '+t.model:''))).join(''):'');
  $('match-count').textContent='当前视窗 '+rows.length+' 次'+(uncertain?' · 历史不完整':'');
  $('match-head').hidden=!rows.length;
  const empty=uncertain?'这条线路的历史暂不可用，请刷新重试。':'当前视窗没有观测，可拖动选区或恢复完整范围。';
  update($('match-rows'),visible.map(rowHtml).join('')||'<div class="match-note">'+empty+'</div>');
  $('match-pages').hidden=pages<=1;
  $('match-page').textContent=(page+1)+' / '+pages;
  $('match-prev').disabled=page===0;$('match-next').disabled=page===pages-1;
 }
 function sync(next,key,windowKey){
  lanes=next;
  if(key!==scope){scope=key;filter='';resetPage();}
  if(windowKey!==manualWindow){manualWindow=windowKey;resetPage();}
  if(!lanes.some(l=>l.target.id===filter))filter='';
  render();
 }
 function clear(message){
  lanes=[];scope='';filter='';resetPage();
  $('match-toggle').disabled=!opened;
  update($('match-filters'),'');$('match-count').textContent='';
  $('match-head').hidden=$('match-pages').hidden=true;
  update($('match-rows'),'<div class="match-note">'+escapeHtml(message)+'</div>');
 }
 function reveal(){
  const panel=$('match-panel');
  if(!panel.getBoundingClientRect)return;
  const top=panel.getBoundingClientRect().top;
  if(top<80||top+250>window.innerHeight)panel.scrollIntoView({block:'start',behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});
 }
 async function action(type,button){
  const {lane='',run}=button.dataset;
  if(type==='toggle'||type==='close'||type==='lane'){
   const close=type==='close'||(opened&&(type==='toggle'||lane===filter));
   opened=!close;filter=type==='lane'&&!close?lane:'';resetPage();render();
   if(opened)reveal();else if(type==='close')$('match-toggle').focus();
   return;
  }
  if(!opened)return;
  if(type==='filter'){filter=lane;resetPage();render();return;}
  if(type==='prev'||type==='next'){page+=type==='prev'?-1:1;detail=null;anchor='';render();reveal();return;}
  if(type!=='rank'&&type!=='retry')return;
  if(type==='rank'&&detail?.id===run){detail=null;anchor='';render();return;}
  const record=lanes.filter(l=>!filter||l.target.id===filter).map(l=>l.observations.find(o=>o.id===run)).find(Boolean);
  if(!record)return;
  const pending={id:run,source:record.bank_source,loading:true};
  detail=pending;render();
  try{
   const data=await api('/api/runs/'+encodeURIComponent(run));
   if(detail!==pending)return;
   if(data.id!==run)throw new Error('检测记录不匹配');
   pending.score=data.result;
  }catch(error){if(detail!==pending)return;pending.error=true;}
  pending.loading=false;render();
 }
 return Object.freeze({sync,clear,action});
})();
