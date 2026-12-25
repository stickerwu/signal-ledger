import assert from 'node:assert/strict'
import test from 'node:test'
import { workspace } from './workspace.mjs'

const target = {id:'magpie:a::gpt-6-astra', provider_name:'A', provider_id:'magpie:a',model:'gpt-6-astra',
  enabled:true,effort:'xhigh',fingerprint_source:'lm-detector',expected_model:'gpt-6.1-sol',manual_expectation:true}
const settings = {auto_enabled:true,interval_minutes:30,parallel_targets:2,provider_schedules:{}}
const state = {settings,targets:[target],counts:{},events:[],enabled_count:1,running_count:0,catalog:{router_ready:true,providers:[{name:'A', id:'magpie:a', active:true,
  models:[{model:target.model,protocol:'responses',efforts:['high','xhigh']}]}]},
  banks:{'lm-detector':{models:['gpt-6-astra','gemini-4-carbon'],aliases:{'gpt-6.1-sol':'gpt-6-astra'},model_labels:{'gpt-6-astra':'gpt-6-astra/6.1-sol'}}}}
async function mount(t) {
  const calls=[]
  const app=await workspace(state,async(path,body)=>{calls.push([path,JSON.parse(JSON.stringify(body))]);return {}})
  t.after(app.close)
  const {window,document,settle}=app
  const emit=async(name,detail)=>{window.dispatchEvent(new window.CustomEvent('ledger:'+name,{detail}));await settle()}
  const find=s=>document.querySelector(s)
  return {...app,calls,emit,find}
}

test('Route settings keep a manual alias and send only edited fields guarded by the original values',async t=>{
  const {find,emit,click,document,window,settle,calls}=await mount(t)
  assert.equal(document.querySelector('dialog,[role=dialog]'),null)
  await emit('view','history');await emit('target',target.id)
  const form=find('#target-editor form')
  assert.match(form.textContent,/不能区分/)
  const combo=form.querySelector('input[role=combobox]')
  assert.match(combo.value,/gpt-6.1-sol/)
  combo.focus();combo.value='gemini';combo.dispatchEvent(new window.Event('input',{bubbles:true}));await settle()
  assert.match(document.body.textContent,/gemini-4-carbon/)
  combo.dispatchEvent(new window.KeyboardEvent('keydown',{key:'Escape',bubbles:true}))
  await click(form.querySelector('[role=switch]'))
  await click(form.querySelector('[type=submit]'))
  assert.deepEqual(calls,[['/api/targets/'+encodeURIComponent(target.id),{expected_target:{enabled:true,effort:'xhigh',expected_model:'gpt-6.1-sol',fingerprint_source:'lm-detector'},enabled:false}]])
})

test('Leaving a page preserves drafts but an external edit blocks stale writes',async t=>{
  const {find,emit,click,window,calls}=await mount(t)
  await emit('view','history');await emit('target',target.id)
  await emit('view','automation')
  const input=find('#automation-view input[type=number]')
  input.value='45';input.dispatchEvent(new window.Event('input',{bubbles:true}))
  await emit('view','settings')
  assert.equal(find('nav [aria-current=page]').dataset.action,'settings')
  await emit('state',{...state,targets:[{...target,enabled:false}],settings:{...settings,interval_minutes:60}})
  await emit('view','automation')
  assert.equal(find('#automation-view input[type=number]').value,'45')
  assert.equal(find('.plan-actions button:last-of-type').disabled,true)
  await emit('view','history')
  assert.match(find('#target-editor [role=alert]').textContent,/已在其他页面修改/)
  assert.equal(find('#target-editor [type=submit]').disabled,true)
  await click(find('#target-editor [type=submit]'))
  assert.deepEqual(calls,[])
})
