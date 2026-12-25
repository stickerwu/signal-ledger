'use strict';
// Shared by the DOM chart and Node regressions; never changes observations.
globalThis.LedgerTimeline=Object.freeze({
 chooseProvider(groups,current){return groups.some(g=>g.id===current)?current:(groups[0]?.id||'');},
 pageLanes(lanes,page,size=6){
  const pages=Math.max(1,Math.ceil(lanes.length/size)),current=Math.max(0,Math.min(pages-1,Math.trunc(page)||0));
  return {items:lanes.slice(current*size,(current+1)*size),page:current,pages,total:lanes.length};
 },
 observationStatus(o){
  if(!o||o.state==='running'||o.state==='queued')return null;
  if(o.state==='interrupted'||o.state==='failed')return 'failed';
  if(o.state==='insufficient')return 'insufficient';
  const signal=o.signal;
  if(signal==='failed'||signal==='interrupted')return 'failed';
  if(signal==='insufficient'||signal==='unlisted')return signal;
  if(o.reliable===true&&(signal==='consistent'||signal==='mismatch'))return signal;
  return 'uncertain';
 },
 timeBins(observations,min,max,count){
  if(!Number.isFinite(min)||!Number.isFinite(max)||max<=min||!Number.isFinite(max-min)
   ||!Number.isInteger(count)||count<1||count>4096)return [];
  const step=(max-min)/count;
  const bins=Array.from({length:count},(_,i)=>({start:min+i*step,end:i===count-1?max:min+(i+1)*step,observations:[],counts:{}}));
  if(!Array.isArray(observations))return bins;
  const stamp=o=>o?.finished_at||o?.started_at;
  const rows=observations.filter(o=>{
   const t=stamp(o);return Number.isFinite(t)&&t>=min&&t<=max;
  }).sort((a,b)=>stamp(a)-stamp(b));
  // Compare with the exact published boundaries: rounding epoch seconds back to
  // a slot number can put an observation on the wrong side of a shared edge.
  let i=0;
  for(const row of rows){
   const status=LedgerTimeline.observationStatus(row);
   if(!status)continue;
   while(i<count-1&&stamp(row)>=bins[i].end)i++;
   const bin=bins[i];
   bin.observations.push(row);
   bin.counts[status]=(bin.counts[status]||0)+1;
  }
  return bins;
 },
 clusterObservations(rows,min,max,width,gap=24){
  const span=Math.max(1,max-min),groups=[];
  const ordered=rows.filter(o=>{const t=o.finished_at||o.started_at;return t>=min&&t<=max;}).slice().sort((a,b)=>(a.finished_at||a.started_at)-(b.finished_at||b.started_at));
  for(const o of ordered){
   const pixel=((o.finished_at||o.started_at)-min)/span*width,last=groups.at(-1);
   if(last&&pixel-last.mean<gap){last.observations.push(o);last.mean+=(pixel-last.mean)/last.observations.length;}
   else groups.push({observations:[o],mean:pixel});
  }
  return groups.map(({observations})=>({observations,
   stamp:observations.reduce((sum,o)=>sum+(o.finished_at||o.started_at),0)/observations.length,
   mixed:new Set(observations.map(o=>JSON.stringify([o.candidate_label||o.candidate,o.reliable,o.state]))).size>1}));
 }
});
