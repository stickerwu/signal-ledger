import {test} from 'node:test';
import assert from 'node:assert/strict';
import {filterRoutes,toggleSelection,selectionState,planRoutes,draftFrom,setScheduleMode,scheduleIssue,liveCadence} from '../ui/selection.mjs';
test('switching a five-minute plan to adaptive sets usable defaults and preserves the paused channel',()=>{
 const state={settings:{interval_minutes:5,provider_schedules:{a:{auto_enabled:false,interval_minutes:null},b:{interval_minutes:60}}},targets:[]};
 const draft=draftFrom(state);
 draft.schedules.a=setScheduleMode(draft.schedules.a,true,draft.interval);
 assert.deepEqual(draft.schedules.a,{auto_enabled:false,interval_minutes:30,adaptive:{alert_minutes:5,recovery_count:3}});
 assert.equal(setScheduleMode(draft.schedules.b,true,draft.interval).interval_minutes,60);
 assert.deepEqual(setScheduleMode(draft.schedules.a,false,draft.interval),{auto_enabled:false,interval_minutes:30,adaptive:null});
 const custom={alert_minutes:10,recovery_count:4};
 const fixed=setScheduleMode({...draft.schedules.a,adaptive:custom},false,5);
 assert.deepEqual(setScheduleMode(fixed,true,5,custom).adaptive,custom);
 assert.deepEqual(state.settings.provider_schedules.a,{auto_enabled:false,interval_minutes:null});
});
test('validate the full plan even when a channel has been filtered out or collapsed',()=>{
 const schedules={fixed:{interval_minutes:5},hidden:{interval_minutes:30,adaptive:{alert_minutes:5,recovery_count:3}}};
 assert.equal(scheduleIssue(schedules),null);
 for(const [field,value] of [['interval_minutes',5],['interval_minutes',null],['interval_minutes',1441],['alert_minutes',4],['alert_minutes',30],['recovery_count',0],['recovery_count',1.5],['recovery_count',21]]){
  const draft=structuredClone(schedules);
  if(field==='interval_minutes')draft.hidden[field]=value;
  else draft.hidden.adaptive[field]=value;
  const issue=scheduleIssue(draft);
  assert.equal(issue.id,'hidden');assert.equal(issue.field,field);
 }
 assert.equal(scheduleIssue({fixed:{interval_minutes:1440,adaptive:null},other:{interval_minutes:null},dynamic:{interval_minutes:6,adaptive:{alert_minutes:5,recovery_count:20}}}),null);
 assert.equal(scheduleIssue({fixed:{interval_minutes:4}}).field,'interval_minutes');
});
test('cards display server cadence and per-model recovery independently',()=>{
 const a={interval_minutes:5,adaptive_status:{accelerated:true,streak:1,recovery_count:3,normal_minutes:30,alert_minutes:5}};
 const b={interval_minutes:30,adaptive_status:{...a.adaptive_status,accelerated:false,streak:0}};
 assert.match(liveCadence([a]),/5 分钟.*1\/3/);
 assert.match(liveCadence([b]),/常规 30 分钟/);
 assert.match(liveCadence([a,b]),/5.*30 分钟.*1 条/);
 assert.match(liveCadence([{interval_minutes:60,adaptive_status:null}]),/固定 60 分钟/);
});
test('search combines provider names, route slugs and model tokens, then replaces only the draft',()=>{
 const rows=['天枢-gpt','天枢-6.3','天枢-ultrafast','其他'].map((name,i)=>({provider_name:name,provider_id:'magpie:'+['tianshu','tianshu-astra','tianshu-ultrafast','other'][i],id:String(i),model:'gpt-6.3-astra',available:true}));
 rows.push({...rows[1],id:'4',model:'gpt-6.2-astra'},{...rows[1],id:'5',model:'gpt-6.3-sol'},{...rows[0],id:'offline',available:false});
 const matches=filterRoutes(rows,'  天枢  6.3  Astra  ');
 const saved=new Set(['3']);
 assert.deepEqual([...toggleSelection(new Set(),matches,true)],['0','1','2']);
 assert.deepEqual([...toggleSelection(saved,matches,true)],['3','0','1','2']);
 assert.deepEqual([...saved],['3']);
 assert.deepEqual(filterRoutes(rows,'tianshu-ultrafast gpt-6.3').map(r=>r.id),['2']);
});
test('a temporary Magpie catalog outage never silently clears saved automatic selections',()=>{
 const state={catalog:{providers:[]},settings:{interval_minutes:15,parallel_targets:4,provider_schedules:{}},targets:[
  {id:'p::model',provider_id:'p',provider_name:'P',model:'model',enabled:true,auto_enabled:true},
  {id:'p::manual',provider_id:'p',provider_name:'P',model:'manual',enabled:true,auto_enabled:false}
 ]};
 const draft=draftFrom(state);
 assert.deepEqual([...draft.ids],['p::model']);
 assert.equal(planRoutes(state).find(r=>r.id==='p::model').available,false);
 const cleared=toggleSelection(draft.ids,planRoutes(state),false);
 assert.equal(cleared.size,0,'unavailable saved selections can still be explicitly cleared');
});
test('filtered selection preserves models outside the filter and supports partial channels',()=>{
 const rows=[{id:'a',provider_name:'One',model:'GPT',protocol:'chat'},{id:'b',provider_name:'One',model:'Claude',protocol:'messages'}];
 const visible=filterRoutes(rows,'gpt','all');
 assert.deepEqual(visible.map(r=>r.id),['a']);
 const selected=toggleSelection(new Set(['b']),visible,true);
 assert.deepEqual([...selected].sort(),['a','b']);
 assert.equal(selectionState(selected,rows),'all');
 const next=toggleSelection(selected,visible,false);
 assert.deepEqual([...next],['b']);
 assert.equal(selectionState(next,rows),'partial');
 assert.equal(selectionState(next,[]),'none');
});
test('current catalog has selectable new routes and retains unavailable old selections',()=>{
 const state={catalog:{providers:[{id:'p',name:'P',active:true,models:[{model:'new',protocol:'chat'}]}]},targets:[
  {id:'old::m',provider_id:'old',provider_name:'Old',model:'m',enabled:true,auto_enabled:true}
 ]};
 const rows=planRoutes(state);
 assert.equal(rows.find(r=>r.id==='p::new').available,true);
 assert.equal(rows.find(r=>r.id==='p::new').saved,false);
 assert.equal(rows.find(r=>r.id==='old::m').available,false);
 assert.equal(filterRoutes(rows,'','messages').length,0);
});
test('custom providers remain selectable alongside offline Magpie history',()=>{
 const state={catalog:{router_ready:true,magpie_ready:false,providers:[{id:'custom:demo',name:'Local',active:true,models:[{model:'same',protocol:'chat'}]}]},targets:[
  {id:'magpie:legacy::same',provider_id:'magpie:legacy',provider_name:'Legacy',model:'same',enabled:true,auto_enabled:true}
 ]};
 const rows=planRoutes(state);
 assert.deepEqual([...toggleSelection(new Set(),rows,true)],['custom:demo::same']);
 assert.equal(rows.find(r=>r.id==='magpie:legacy::same').available,false);
 assert.equal(filterRoutes(rows,'local same','chat').length,1);
});
