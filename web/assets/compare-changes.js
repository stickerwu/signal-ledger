'use strict';
// Only show switches computed by the server, which already checks bank and configuration continuity.
globalThis.LedgerChanges=Object.freeze({
 render(lanes,limit=5){
  const partial=lanes.some(lane=>lane.error);
  const mixed=new Set(lanes.map(lane=>lane.target.model)).size>1;
  const rows=lanes.flatMap(({target,changes})=>changes.map(change=>({target,change})))
   .sort((a,b)=>b.change.at-a.change.at);
  const count=$('overview-change-count'),more=$('changes-more');
  count.textContent=partial?'变化统计不完整 · 仅显示已读取的记录':'按观测时间倒序，仅比较同配置、同库版本的可靠候选。';
  count.classList.toggle('is-incomplete',partial);
  more.hidden=rows.length<=limit;
  more.textContent=partial?'显示更多':'显示更多（剩余 '+Math.max(0,rows.length-limit)+' 条）';
  const list=$('overview-changes');
  if(!rows.length){
   const message=partial?'部分渠道历史暂不可用，已读取的记录中暂无可靠候选切换。':'所选时段内暂无可靠候选切换。';
   list.innerHTML='<div class="switch-empty" role="listitem">'+message+'</div>';
   return;
  }
  const compactTime=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  const html=rows.slice(0,limit).map(({target,change:c})=>{
   const time=new Date(c.at*1000),stamp=when(c.at),provider=escapeHtml(target.provider_name),model=escapeHtml(target.model);
   return `<div class="switch-row" role="listitem">
    <time datetime="${time.toISOString()}" title="${escapeHtml(stamp)}">${compactTime.format(time)}</time>
    <span class="switch-route">${icon('layers')}<span><strong>${provider}</strong>${mixed?`<small>${model}</small>`:''}</span></span>
    <span class="switch-pair"><span>${escapeHtml(c.from_model)}</span>${icon('arrow-right')}<span>${escapeHtml(c.to_model)}</span></span>
    <span class="switch-score">${pct(c.probability)}${c.gap_count?`<small>间隔 ${escapeHtml(c.gap_count)} 次未确定</small>`:''}</span>
    <button type="button" class="text-button" data-action="open-probe" data-id="${escapeHtml(target.id)}" data-run="${escapeHtml(c.run_id)}" aria-label="查看 ${provider} ${model} ${escapeHtml(stamp)} 的变化探针">查看探针 ${icon('arrow-up-right')}</button>
   </div>`;
  }).join('');
  // Preserve keyboard focus when a poll returns the same records.
  if(list.innerHTML!==html)list.innerHTML=html;
 }
});
