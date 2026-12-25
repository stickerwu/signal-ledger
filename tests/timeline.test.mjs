import {test} from 'node:test';
import assert from 'node:assert/strict';
await import('../web/assets/timeline-core.js');
const core=globalThis.LedgerTimeline;

test('provider selection stays focused and falls back when its channel leaves the plan',()=>{
 assert.equal(core.chooseProvider([{id:'a'},{id:'b'}],'b'),'b');
 assert.equal(core.chooseProvider([{id:'a'},{id:'b'}],'all'),'a');
 assert.equal(core.chooseProvider([{id:'a'}],'b'),'a');
 assert.equal(core.chooseProvider([],'a'),'');
});
test('large channels are paged with no missing or repeated model lanes',()=>{
 const rows=Array.from({length:19},(_,id)=>({id}));
 const all=[0,1,2,3].flatMap(p=>core.pageLanes(rows,p).items);
 assert.deepEqual(all,rows);
 assert.equal(core.pageLanes(rows,99).page,3);
 assert.equal(core.pageLanes(rows,-1).page,0);
 assert.equal(core.pageLanes([],5).pages,1);
});
test('dense samples retain mixed candidates, failure state and every original run',()=>{
 const rows=[{id:'later',started_at:800,reliable:true,candidate:'a'},
  {id:'a',started_at:100,reliable:true,candidate:'a'},
  {id:'b',started_at:101,reliable:true,candidate:'b'},
  {id:'fail',started_at:102,state:'failed'},
  {id:'outside',started_at:1100}];
 const copy=JSON.stringify(rows),clusters=core.clusterObservations(rows,0,1000,500);
 assert.equal(clusters.length,2);
 assert.equal(clusters[0].observations.length,3);
 assert.equal(clusters[0].mixed,true);
 assert.deepEqual(clusters.flatMap(c=>c.observations.map(o=>o.id)).sort(),['a','b','fail','later']);
 assert.equal(JSON.stringify(rows),copy);
 assert.equal(core.clusterObservations(rows,0,1000,50000).length,4,'zoom should separate close samples');
});
test('nearby marks across an arbitrary pixel boundary never overlap',()=>{
 const clusters=core.clusterObservations([{id:'a',started_at:23.8},{id:'b',started_at:24.2}],0,100,100);
 assert.equal(clusters.length,1,'neighboring observations were split by an invisible bucket edge');
 const dense=core.clusterObservations(Array.from({length:250},(_,id)=>({id,started_at:id*4})),0,1000,1000);
 for(let i=1;i<dense.length;i++)assert.ok(dense[i].stamp-dense[i-1].stamp>=24,'dense count markers overlap');
 assert.equal(dense.flatMap(c=>c.observations).length,250);
 assert.ok(dense.length>5,'a long series collapsed into one opaque group');
});

test('comparison lanes use the same boundaries, include the final endpoint and keep gaps empty',()=>{
 const rows=[{started_at:20,finished_at:40},{started_at:10},{started_at:9},
  {started_at:11,finished_at:20},{started_at:41}];
 const bins=core.timeBins(rows,10,40,3),empty=core.timeBins([],10,40,3);
 assert.deepEqual(bins.map(b=>[b.start,b.end]),[[10,20],[20,30],[30,40]]);
 assert.deepEqual(bins.map(b=>b.observations),[[rows[1]],[rows[3]],[rows[0]]]);
 assert.deepEqual(empty,bins.map(({start,end})=>({start,end,observations:[],counts:{}})));
 const offset=1798391111.374;
 const scale=core.timeBins([],offset,offset+86400,107);
 const channel=core.timeBins(scale.map(b=>({started_at:b.start})),offset,offset+86400,107);
 assert.ok(channel.every(b=>b.observations.length===1),'rounded epoch boundaries belong to their right-hand bin');
});

test('mixed intervals retain each original run in time order without counting work in progress',()=>{
 const rows=[{started_at:101,finished_at:106,state:'complete',signal:'consistent',reliable:true},
  {started_at:105,state:'interrupted'}, {started_at:104,state:'failed'},
  {started_at:102,state:'complete',signal:'mismatch',reliable:true},
  {started_at:101,state:'complete',signal:'unlisted',reliable:true},
  {started_at:103,state:'insufficient'}, {started_at:106,state:'complete',signal:'mismatch',reliable:false},
  {started_at:104,state:'running'}, {started_at:105,state:'queued'}];
 const snapshot=structuredClone(rows);
 const [mixed,gap]=core.timeBins(rows,100,120,2);
 assert.deepEqual(mixed.counts,{consistent:1,mismatch:1,uncertain:1,failed:2,unlisted:1,insufficient:1});
 assert.equal(mixed.observations.length,7);
 [4,3,5,2,1,0,6].forEach((i,j)=>assert.equal(mixed.observations[j],rows[i]));
 assert.deepEqual(gap.counts,{});
 assert.deepEqual(rows,snapshot);
 assert.equal(core.observationStatus({signal:'consistent',reliable:false}),'uncertain');
 assert.equal(core.observationStatus({signal:'unlisted',reliable:true}),'unlisted');
 assert.equal(core.observationStatus({state:'complete',signal:'insufficient'}),'insufficient');
 assert.equal(core.observationStatus({state:'failed',signal:'consistent',reliable:true}),'failed');
});

test('invalid chart ranges and invalid timestamps do not create misleading observations',()=>{
 for(const args of [[0,0,2],[1,0,2],[0,Infinity,2],[0,2,-2],[0,2,1.5],[0,2,Number.MAX_SAFE_INTEGER]]){
  assert.deepEqual(core.timeBins([],...args),[]);
 }
 const invalid=[null,{}, {started_at:NaN}, {started_at:'120'}, {finished_at:Infinity}];
 assert.deepEqual(core.timeBins(invalid,100,200,3),core.timeBins([],100,200,3));
});
