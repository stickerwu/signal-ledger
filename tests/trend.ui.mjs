import test from 'node:test'
import assert from 'node:assert/strict'
import { workspace } from './workspace.mjs'

const good = {state:'complete', probability:.92, bank_commit:'v2', config_revision:2, candidate:'a'}
const target = {id:'p::a', provider_id:'p',provider_name:'P',model:'a',enabled:true,auto_enabled:true,
  config_revision:2,signal:'consistent',signal_label:'与预期一致',latest:{state:'complete',result:{prediction:'a',probability:.92}},
  recent_observations:[{...good,probability:.02,config_revision:1},{...good,bank_commit:'v1',probability:.01},
    {...good,probability:.77},{state:'failed',config_revision:2},good,{state:'running'}]}
const catalog = {router_ready:true,providers:[{id:'p',active:true,models:[{model:'a'},{model:'b'}]}]}

test('Channel preview compares recent completed observations from the same configuration and bank only',async t=>{
  const app=await workspace({catalog,targets:[target]},async()=>assert.fail('No new request expected'))
  t.after(app.close)
  const card=()=>app.document.querySelector('.channel-card')
  const summary=()=>card().querySelector('[data-slot=sparkline] svg')?.getAttribute('aria-label')
  assert.match(summary(), /最近 3 轮.*77.*92/)
  assert.equal(card().querySelectorAll('button').length,0)
  for (const targets of [[target,{...target,id:'p::b',model:'b'}],[{...target,signal:'pending'}],[{...target,recent_observations:[good]}]]) {
    app.window.dispatchEvent(new app.window.CustomEvent('ledger:state',{detail:{...app.window.ledger.getState(),targets}}))
    await app.settle()
    assert.equal(summary(),undefined)
  }
})

test('Speed comparison sorts within models; a live estimate replaces, then yields to, saved results',async t=>{
  const a={...target,latest:{...target.latest,performance:{ttft_ms:1200,tokens_per_second:93.1}}}
  const b={...target,id:'q::a',provider_id:'q',provider_name:'Q',active_run:{state:'running',progress:1,performance:{ttft_ms:95,tokens_per_second:66,estimated:true,live:true}}}
  const c={...target,id:'p::b',model:'b'}
  const app=await workspace({catalog:{...catalog,providers:[...catalog.providers,{...catalog.providers[0],id:'q'}]},targets:[a,b,c]},async()=>assert.fail())
  t.after(app.close)
  const {window,document,settle,click}=app
  const get=s=>document.querySelector(s)
  assert.match(get('[data-signal=running] .channel-speed').textContent,/95 ms.*≈66.0 tok/)
  await click(get('.speed-toggle'))
  assert.equal(get('#channel-summary').style.display,'none')
  assert.notEqual(get('#speed-comparison').style.display,'none')
  assert.equal(document.querySelectorAll('.speed-list').length,2)
  const first=()=>get('.speed-list .speed-fields:nth-child(2)').textContent
  assert.match(first(),/^Q.*95 ms/)
  let chosen
  window.ledger.selectTimeline=(provider, id)=>{ chosen=[provider,id] }
  await click(get('.speed-list .speed-fields:nth-child(2)'))
  assert.deepEqual(chosen,['q','q::a'])
  window.dispatchEvent(new window.CustomEvent('ledger:timeline',{detail:{provider:'q',groups:[]}}))
  await settle()
  assert.equal(get('.speed-list .speed-fields:nth-child(2)').getAttribute('aria-pressed'),'true')
  await click(get('.speed-options button:last-child'))
  assert.match(first(),/^P.*1.20 s.*93.1 tok/)
  assert.equal(get('.speed-list .speed-fields:nth-child(3)').getAttribute('aria-pressed'),'true')
  assert.equal(get('.speed-list .speed-fields:nth-child(3)').dataset.signal,'running')
  const changed={...b,active_run:null,latest:{...target.latest,performance:{ttft_ms:102,tokens_per_second:102.55}}}
  window.dispatchEvent(new window.CustomEvent('ledger:state',{detail:{...window.ledger.getState(),targets:[a,changed,c]}}))
  await settle()
  assert.match(first(),/^Q.*102 ms/)
  assert.doesNotMatch(first(),/≈/)
  assert.match(get('.speed-list:last-of-type').textContent,/^b.*—.*—/)
  for (const update of [{catalog}, {targets:[a,{...changed,signal:'stale',signal_label:'结果已过期'},c]}]) {
    window.dispatchEvent(new window.CustomEvent('ledger:state',{detail:{...window.ledger.getState(),
      catalog:{...catalog,providers:[...catalog.providers,{...catalog.providers[0],id:'q'}]},...update}}))
    await settle()
    assert.match(first(),/^P/)
    assert.match(get('.speed-list .speed-fields:nth-child(3)').textContent,/Q(线路不可用|结果已过期)—.*—/)
  }
  await click(get('.channel-views button:first-child'))
  assert.notEqual(get('#channel-summary').style.display,'none')
  assert.equal(get('#speed-comparison').style.display,'none')
  await click(get('.speed-toggle'))
  assert.equal(get('.speed-options button:last-child').getAttribute('aria-pressed'),'true')
})
