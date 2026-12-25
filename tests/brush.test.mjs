import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import '../web/assets/compare-brush.js';
const app = readFileSync(new URL('../web/app.js', import.meta.url), 'utf8');
const TimelineView = runInNewContext('(' + app.match(/class TimelineView[\s\S]*?\n}/)[0] + ')');

class Element {
  children = []; attrs = {}; events = {}; style = {}; bars = [];
  ownerDocument = {createElement: () => new Element()};
  setAttribute(k,v) { this.attrs[k] = String(v); }
  replaceChildren(...nodes) { this.children = nodes; }
  addEventListener(k,f) { this.events[k] = f; }
  emit(type,target,args={}) { this.events[type]({target,pointerId:1,button:0,preventDefault(){},...args}); }
  getBoundingClientRect() { return {left:0,width:648}; }
  setPointerCapture(id) { this.captured = id; }
  hasPointerCapture(id) { return this.captured === id; }
  releasePointerCapture() { this.captured = null; }
  focus() { this.focused = true; }
  getContext() { return {setTransform(){}, clearRect:()=>{this.bars=[];}, fillRect:(...args)=>this.bars.push(args)}; }
}
function setup() {
  const root = new Element(), view = new TimelineView(0,3600);
  const samples = [0,1200,1200,3600,NaN,-30,3601];
  let paints = 0;
  const brush = LedgerBrush.attach(root,()=>view,()=>{paints++;brush.render(samples);});
  brush.render(samples);
  const [chart,start,middle,end] = root.children;
  return {root,view,samples,brush,chart,start,middle,end,paints:()=>paints};
}

test('full range shrinks at either end, preserving the opposite anchor and 5 minute minimum',()=>{
  const {root,view,start,end,samples,brush} = setup();
  root.emit('pointerdown',start,{clientX:12,pointerType:'touch'});
  root.emit('pointermove',root,{clientX:212,pointerId:2});
  assert.equal(view.min,0);
  root.emit('pointermove',root,{clientX:212});
  assert.equal(view.min,1200);
  brush.render(samples);
  assert.equal(root.children[1],start);
  root.emit('pointerup',root,{clientX:212});
  root.emit('pointerdown',end,{clientX:636});
  root.emit('pointermove',root,{clientX:-100});
  assert.deepEqual([view.min,view.max],[1200,1500]);
  root.emit('pointercancel',root);
  root.emit('pointermove',root,{clientX:636});
  assert.equal(view.max,1500);
  assert.equal(start.attrs['aria-valuemax'],'1200');
  assert.equal(end.attrs['aria-valuemin'],'1500');
});

test('whole-window drag and keyboard navigation stay inside the domain',()=>{
  const {root,view,start,middle,end} = setup();
  const key=(part,key)=>root.emit('keydown',part,{key});
  key(start,'ArrowRight');
  assert.ok(view.min>0 && view.max===3600);
  key(end,'Home');
  assert.equal(view.span,300);
  root.emit('pointerdown',middle,{clientX:95});
  root.emit('pointermove',root,{clientX:-100});
  assert.deepEqual([view.min,view.max],[0,300]);
  root.emit('pointermove',root,{clientX:920});
  assert.deepEqual([view.min,view.max],[3300,3600]);
  root.emit('lostpointercapture',root);
  key(middle,'Home');key(end,'End');
  assert.equal(view.isFull,true);
  assert.match(start.attrs['aria-valuetext'],/08:00/);
});

test('only in-domain observations draw bars; reset cancels active drag and permits remount',()=>{
  const {root,chart,view,start,samples,brush,paints} = setup();
  assert.equal(chart.bars.length,3);
  root.emit('pointerdown',start,{clientX:12});
  brush.reset();
  root.emit('pointermove',root,{clientX:350});
  assert.equal(view.isFull,true);
  assert.equal(paints(),0);
  assert.equal(root.children.length,0);
  brush.render(samples);
  assert.equal(root.children.length,4);
});

test('tiny thirty-day selection stays draggable; changing periods releases the captured pointer',()=>{
  const {root,view,brush,start,middle,end} = setup();
  view.setDomain(0,30*86400,true);
  view.setWindow(15*86400,300);
  brush.render([]);
  assert.ok(parseFloat(middle.style.width)>=24);
  assert.ok(parseFloat(end.style.left)>=parseFloat(start.style.left)+48);
  root.emit('pointerdown',root,{clientX:648});
  assert.equal(view.max,30*86400);
  assert.equal(view.span,300);
  view.setDomain(0,86400,true);
  brush.render([]);
  assert.equal(root.captured,null);
  root.emit('pointermove',root,{clientX:100});
  assert.equal(view.isFull,true);
});
