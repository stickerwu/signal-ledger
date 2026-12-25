export function planRoutes(state){
 const saved=new Map(state.targets.map(t=>[t.id,t])),out=[];
 for(const p of state.catalog.providers)for(const m of p.models){
  const id=p.id+'::'+m.model,t=saved.get(id);
  out.push({...t,...m,id,provider_id:p.id,provider_name:p.name,available:!!p.active,saved:!!t});
  saved.delete(id);
 }
 return out.concat([...saved.values()].map(t=>({...t,available:false,saved:true})));
}
export function filterRoutes(rows,query='',protocol='all'){
 const words=query.normalize('NFKC').trim().toLowerCase().split(/\s+/);
 const modelWords=new Set(rows.flatMap(r=>r.model.toLowerCase().split(/[-_/\s]+/)));
 return rows.filter(r=>{
  if(protocol!=='all'&&r.protocol!==protocol)return false;
  const model=r.model.toLowerCase(),all=[model,r.provider_name,r.provider_id].join(' ').normalize('NFKC').toLowerCase();
  // A version or model family in a supplier's name must not match the wrong model.
  return words.every(w=>(/^\d+\.\d+$/.test(w)||words.length>1&&modelWords.has(w)?model:all).includes(w));
 });
}
export function toggleSelection(selected,rows,checked){
 const next=new Set(selected);
 for(const r of rows){if(checked&&r.available!==false)next.add(r.id);else if(!checked)next.delete(r.id);}
 return next;
}
export function selectionState(selected,rows){
 if(!rows.length)return 'none';
 const n=rows.filter(r=>selected.has(r.id)).length;
 return n===0?'none':n===rows.length?'all':'partial';
}
/** @typedef {{auto_enabled?:boolean,interval_minutes?:number|null,adaptive?:{alert_minutes:number|null,recovery_count:number|null}|null}} Schedule */
/** @returns {{ids:Set<string>,interval:number,parallel:number,schedules:Record<string,Schedule>}} */
export function draftFrom(state){
 return {ids:new Set(state.targets.filter(t=>t.enabled&&t.auto_enabled!==false).map(t=>t.id)),
  interval:state.settings.interval_minutes,parallel:state.settings.parallel_targets,
  schedules:structuredClone(state.settings.provider_schedules||{})};
}
const inRange=(n,min,max)=>Number.isInteger(n)&&n>=min&&n<=max;
/** @param {Schedule} config @param {boolean} dynamic @param {number} fallback @param {Schedule['adaptive']} [previous] */
export function setScheduleMode(config,dynamic,fallback,previous){
 if(!dynamic)return {...config,adaptive:null};
 const minutes=config.interval_minutes??fallback;
 return {...config,interval_minutes:inRange(minutes,6,1440)?minutes:30,
  adaptive:config.adaptive??previous??{alert_minutes:5,recovery_count:3}};
}
/** @param {Record<string,Schedule>} schedules */
export function scheduleIssue(schedules){
 for(const [id,{interval_minutes:minutes,adaptive}] of Object.entries(schedules)){
  if((adaptive||minutes!=null)&&!inRange(minutes,adaptive?6:5,1440))return {id,field:'interval_minutes',message:adaptive?'常规间隔需为 6 至 1440 之间的整数。':'固定间隔留空或填写 5 至 1440 之间的整数。'};
  if(!adaptive)continue;
  if(!inRange(adaptive.alert_minutes,5,minutes-1))return {id,field:'alert_minutes',message:'异常间隔需为整数，至少 5 分钟且小于常规间隔。'};
  if(!inRange(adaptive.recovery_count,1,20))return {id,field:'recovery_count',message:'连续恢复次数需为 1 至 20 之间的整数。'};
 }
 return null;
}
// Every model has its own recovery streak. Never infer it from the latest badge.
export function liveCadence(targets){
 const active=targets.filter(t=>t.adaptive_status?.accelerated);
 const intervals=[...new Set(targets.map(t=>t.interval_minutes))].sort((a,b)=>a-b);
 const cadence=intervals.join(' / ')+' 分钟';
 if(!active.length)return (targets[0]?.adaptive_status?'常规 ':'固定 ')+cadence;
 if(targets.length>1)return cadence+' · '+active.length+' 条加急复检';
 const {streak,recovery_count}=active[0].adaptive_status;
 return '复检 '+cadence+' · 连续一致 '+streak+'/'+recovery_count;
}
