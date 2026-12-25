import assert from 'node:assert/strict'
import test from 'node:test'
import { workspace } from './workspace.mjs'

function snapshot() {
  return {enabled_count:4, counts:{}, events:[], running_count:0, catalog:{router_ready:true, providers:[]},
    targets:['d','a','b','c'].map(id => ({id:id+'::model', provider_id:id, provider_name:id, model:'model', enabled:true, auto_enabled:id !== 'd'})),
    banks:{modeltrace:{models:['model'],commit:'primary'}, 'lm-detector':{models:['model'],commit:'secondary'}},
    settings:{auto_enabled:true, interval_minutes:5, parallel_targets:4, bank_auto:{modeltrace:true, 'lm-detector':true},
      provider_schedules:{a:{interval_minutes:30,adaptive:{alert_minutes:5,recovery_count:3}},b:{interval_minutes:60},archived:{auto_enabled:false}}}}
}
async function page(t, onSave = async () => ({})) {
  const calls = []
  const env = await workspace(snapshot(), (path, body) => {
    if (path !== '/api/settings') throw new Error('Unexpected request: '+path)
    calls.push(JSON.parse(JSON.stringify(body)))
    return onSave(body)
  })
  const {document, window, settle, click} = env
  t.after(env.close)
  const el = selector => document.querySelector('#settings-form '+selector)
  const tab = name => el('#settings-tab-'+name)
  const row = id => '[data-schedule-provider="'+id+'"] '
  const modes = id => [...el(row(id)+'.schedule-modes').querySelectorAll('button')]
  const field = async (selector, value) => {
    const input = el(selector)
    input.value = value
    input.dispatchEvent(new window.Event('input',{bubbles:true}))
    await settle()
  }
  const send = async (event, detail) => {
    window.dispatchEvent(new window.CustomEvent('ledger:'+event,{detail}))
    await settle()
  }
  await send('view','settings')
  return { ...env, calls, el, row, modes, field, tab, send, save:() => click(el('#settings-save')) }
}

test('Settings: navigation, channel shortcut and first invalid field in a hidden panel', async t => {
  const {window,document,el,send,tab,field,click,save,calls,row,settle} = await page(t)
  const bridge = el('#app-update-panel')
  assert.ok(bridge?.hidden)
  let leaves = 0
  window.addEventListener('ledger:leave-update', () => leaves++)
  assert.equal(tab('general').getAttribute('aria-selected'),'true')
  tab('general').dispatchEvent(new window.KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true}))
  await settle()
  assert.equal(document.activeElement,tab('channels'))
  tab('channels').dispatchEvent(new window.KeyboardEvent('keydown',{key:'Home',bubbles:true}))
  await settle()
  assert.equal(document.activeElement,tab('general'))
  await field('#interval','47')
  await send('settings',{tab:'channels',provider:'c'})
  assert.equal(document.activeElement,el(row('c')+'input'))
  assert.equal(tab('channels').tabIndex,0)
  assert.equal(tab('general').tabIndex,-1)
  assert.equal(tab('channels').getAttribute('aria-selected'),'true')
  assert.equal(el(row('c')+'input').placeholder,'47')
  assert.match(el(row('c')+'.schedule-editor').textContent,/沿用默认/)
  assert.doesNotMatch(el(row('b')+'.schedule-editor').textContent,/沿用默认/)
  await click(tab('about'))
  assert.equal(el('#app-update-panel'),bridge)
  await send('view','overview')
  assert.equal(leaves,1)
  await send('view','settings')
  await send('settings',{tab:'about'})
  await click(tab('general'))
  assert.equal(leaves,2)
  assert.equal(el('#interval').value,'47')
  await field('#interval','2')
  await field('#parallel-targets','9')
  await click(tab('channels'))
  await field(row('b')+'input','3')
  await click(tab('banks'))
  await save()
  assert.equal(document.activeElement,el('#interval'))
  assert.equal(tab('general').getAttribute('aria-selected'),'true')
  await field('#interval','40')
  await field('#parallel-targets','8')
  await save()
  assert.equal(document.activeElement,el(row('b')+'input'))
  assert.equal(calls.length,0)
  await click(el('#settings-discard'))
  assert.equal(el('#interval').value,'5')
  assert.equal(el(row('b')+'input').value,'60')
})

test('Settings: complete draft submitted from About, retry retains fields and unrelated bank switches', async t => {
  let offline = true
  const {el,field,click,tab,save,calls,row} = await page(t,async () => { if (offline) throw new Error('save offline') })
  await field('#interval','47')
  await field('#parallel-targets','3')
  await click(el('#auto-enabled'))
  await click(tab('channels'))
  await click(el(row('c')+'[role=switch]'))
  await field(row('c')+'input','90')
  await click(tab('banks'))
  await click(el('#bank-auto-lm-detector'))
  assert.ok(el('[data-action=bank-check][data-bank-source=modeltrace]'))
  assert.ok(el('[data-action=bank-rollback][data-bank-source=modeltrace]').disabled)
  await click(tab('about'))
  await save()
  assert.match(el('#settings-error').textContent,/save offline/)
  assert.equal(el('#interval').value,'47')
  assert.equal(el('#settings-save').disabled,false)
  offline = false
  await save()
  assert.equal(calls.length,2)
  assert.deepEqual(calls[0],calls[1])
  assert.deepEqual(calls[1],{expected_plan:['a::model','b::model','c::model'],expected_schedules:snapshot().settings.provider_schedules,
    expected_settings:{interval_minutes:5,parallel_targets:4,auto_enabled:true,bank_auto:{'lm-detector':true}},
    interval_minutes:47,parallel_targets:3,auto_enabled:false,bank_auto:{'lm-detector':false},
    provider_schedules:{c:{auto_enabled:false,interval_minutes:90}}})
  assert.equal(el('#settings-save').disabled,true)
})

test('Settings: policy round-trip and guarded patch keep concurrent plan and unrelated switches intact', async t => {
  const {el,click,tab,send,field,row,modes,save,calls} = await page(t)
  await click(tab('channels'))
  assert.equal(el('[data-schedule-provider]').dataset.scheduleProvider,'a')
  const fields = () => [...el(row('c')+'.schedule-editor').querySelectorAll('input')]
  await click(modes('c')[1])
  assert.equal(fields()[0].value,'30')
  assert.equal(fields()[0].required,true)
  assert.equal(fields()[1].max,'29')
  assert.equal(fields()[1].disabled,false)
  assert.equal(fields()[2].disabled,false)
  await click(modes('c')[0])
  assert.equal(fields()[0].value,'')
  assert.equal(el('#settings-save').disabled,true,'previewing dynamic should not dirty inherited policy')
  await click(modes('c')[1])
  await field(row('c')+'input','45')
  assert.equal(fields()[1].max,'44')
  await field(row('c')+'input[aria-label*=异常]','7')
  await field(row('c')+'input[aria-label*=恢复]','4')
  await click(modes('a')[0])
  assert.equal(el(row('a')+'input').required,false)
  assert.equal(el(row('a')+'input[aria-label*=异常]'),null)
  const changed = snapshot()
  changed.settings.provider_schedules.b.interval_minutes = 90
  Object.assign(changed.settings,{auto_enabled:false,interval_minutes:15,parallel_targets:6,bank_auto:{modeltrace:false}})
  changed.targets = []
  await send('state',changed)
  await click(tab('about'))
  await save()
  assert.deepEqual(calls[0],{expected_plan:['a::model','b::model','c::model'],expected_schedules:snapshot().settings.provider_schedules,
    provider_schedules:{a:{auto_enabled:true,interval_minutes:30,adaptive:null},c:{auto_enabled:true,interval_minutes:45,adaptive:{alert_minutes:7,recovery_count:4}}}})
  const updated = snapshot()
  updated.settings.interval_minutes = 61
  await send('state',updated)
  assert.equal(el('#interval').value,'61','clean form should follow external edits')
})

test('Settings: click feedback defaults on, supports discard, guarded save and external changes', async t => {
  const {el,click,save,calls,send} = await page(t)
  const sound = el('#sound-enabled')
  assert.equal(sound?.getAttribute('aria-checked'),'true')
  await click(sound)
  assert.equal(sound.getAttribute('aria-checked'),'false')
  await click(el('#settings-discard'))
  assert.equal(sound.getAttribute('aria-checked'),'true')
  await click(sound)
  await save()
  assert.deepEqual(calls[0],{sound_enabled:false,expected_settings:{sound_enabled:true}})
  const newer = snapshot()
  newer.settings.sound_enabled = false
  await send('state',newer)
  assert.equal(sound.getAttribute('aria-checked'),'false')
  await click(sound)
  await send('state',snapshot())
  assert.match(el('#settings-error').textContent,/点击音效/)
  assert.equal(el('#settings-save').disabled,true)
})

test('Settings: reverting the final edited field catches up with an intervening snapshot', async t => {
  const {el,field,send} = await page(t)
  await field('#interval','39')
  const current = snapshot()
  current.settings.parallel_targets = 6
  await send('state',current)
  assert.equal(el('#interval').value,'39')
  await field('#interval','5')
  assert.equal(el('#parallel-targets').value,'6')
  assert.equal(el('#settings-save').disabled,true)
})

test('Settings: repeat submits cannot duplicate a pending write', async t => {
  const pending = Promise.withResolvers()
  const {el, field, calls, save, settle} = await page(t,() => pending.promise)
  await field('#interval','36')
  await save()
  assert.equal(el('#settings-save').disabled,true)
  assert.equal(el('#interval').disabled,true)
  await save()
  assert.equal(calls.length,1)
  assert.deepEqual(calls[0].expected_settings,{interval_minutes:5})
  pending.resolve({...snapshot().settings, interval_minutes:36})
  await settle()
  assert.equal(el('#settings-save').disabled,true)
  assert.equal(el('#interval').disabled,false)
  assert.equal(el('#interval').value,'36')
})

test('Settings: conflicting edits across pages preserve the draft and require reloading before save', async t => {
  const {el,field,send,click,tab,save,calls,window,settle} = await page(t)
  await field('#interval','45')
  await field('#parallel-targets','3')
  await click(el('#auto-enabled'))
  await click(tab('banks'))
  await click(el('#bank-auto-lm-detector'))
  await send('view','automation')
  const newer = snapshot()
  Object.assign(newer.settings,{interval_minutes:60,parallel_targets:8,auto_enabled:false,bank_auto:{'lm-detector':false}})
  await send('state',newer)
  await send('view','settings')
  assert.equal(el('#interval').value,'45')
  assert.equal(el('#parallel-targets').value,'3')
  assert.equal(el('#settings-save').disabled,true)
  for (const name of ['默认检测间隔','并行检测数量','自动检测总开关','LM Detector','重载']) {
    assert.ok(el('#settings-error').textContent.includes(name),name)
  }
  await save()
  el('#settings-save').form.dispatchEvent(new window.Event('submit',{cancelable:true}))
  await settle()
  assert.equal(calls.length,0)
  await click(el('#settings-discard'))
  assert.equal(el('#interval').value,'60')
  assert.equal(el('#parallel-targets').value,'8')
  assert.equal(el('#settings-error'),null)
  await click(el('#bank-auto-lm-detector'))
  await save()
  assert.deepEqual(calls[0].expected_settings,{bank_auto:{'lm-detector':false}})
})

test('Settings: unrelated concurrent changes do not block a granular update', async t => {
  const {el,field,send,click,tab,save,calls} = await page(t)
  await field('#interval','45')
  await click(tab('banks'))
  await click(el('#bank-auto-modeltrace'))
  const newer = snapshot()
  Object.assign(newer.settings,{parallel_targets:7,auto_enabled:false,bank_auto:{'lm-detector':false}})
  await send('state',newer)
  assert.equal(el('#settings-save').disabled,false)
  await save()
  assert.deepEqual(calls[0].expected_settings,{interval_minutes:5,bank_auto:{modeltrace:true}})
  assert.deepEqual(calls[0].bank_auto,{modeltrace:false})
  assert.equal('parallel_targets' in calls[0],false)
  assert.equal('auto_enabled' in calls[0],false)
})
