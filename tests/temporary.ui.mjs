import test from 'node:test'
import assert from 'node:assert/strict'
import { workspace } from './workspace.mjs'

const a = 'magpie:left::astra', b = 'custom:right::sol'
const catalog = {router_ready:true, providers:[
  {id:'magpie:left', name:'Left', active:true, models:[{model:'astra', protocol:'responses'}]},
  {id:'custom:right', name:'Right', active:true, models:[{model:'sol', protocol:'chat'}]},
  {id:'custom:off', name:'Inactive', active:false, models:[{model:'other', protocol:'messages'}]},
]}
const run = {id:'r1', target_id:a, provider_id:'magpie:left', provider_name:'Left', model:'astra', source:'temporary',
  state:'queued', started_at:1700000000, progress:0}
const done = {...run, state:'complete', signal:'uncertain', progress:3, candidate:'model-a', probability:.47}
const history = {items:[],total:0}

async function mount(t,api) {
  const app=await workspace({catalog},api)
  t.after(app.close)
  const {window,document,settle}=app
  const emit=async(type,detail)=>{window.dispatchEvent(new window.CustomEvent('ledger:'+type,{detail})); await settle()}
  const state=changes=>emit('state',{...window.ledger.getState(),...changes})
  await emit('view','temporary')
  const root=document.querySelector('.tmp-page')
  const find=selector=>root.querySelector(selector)
  const toggle=id=>find('[data-route="'+id+'"] [role=checkbox]')
  const search=async value=>{
    const input=find('.tmp-query input')
    input.value=value
    input.dispatchEvent(new window.Event('input',{bubbles:true}))
    await settle()
  }
  return {...app,root,find,toggle,search,state,emit}
}

test('temporary: beui channel picker, text filter, cross-channel selection and exact one-off payload',async t=>{
  const posts=[]
  let accept
  const {find,click,toggle,search,settle,state,root}=await mount(t,async (path,body)=>{
    if (!body) return history
    posts.push([path,structuredClone(body)])
    return new Promise(resolve=>{accept=resolve})
  })
  const start=find('.tmp-submit')
  assert.equal(start.disabled,true)
  assert.doesNotMatch(root.textContent,/Inactive/)
  const menu=find('.tmp-provider .be-select-trigger')
  assert.match(menu.textContent,/全部渠道 · 2/)
  await click(toggle(a))
  await click(menu)
  assert.equal(menu.getAttribute('aria-expanded'),'true')
  const right=find('[role=option][data-listbox-id="custom:right"]')
  assert.match(right.textContent,/Right · 1/)
  await click(right)
  assert.equal(menu.getAttribute('aria-expanded'),'false')
  assert.equal(toggle(a),null)
  assert.match(find('.tmp-hidden-count').textContent,/1 条已选线路/)
  await search('not-a-match')
  assert.equal(toggle(b),null)
  await search('sol')
  await click(toggle(b))
  assert.match(find('.tmp-config').textContent,/2 个渠道 · 2 条/)
  assert.match(find('.tmp-start').textContent,/预计请求 6 次/)
  start.click(); start.click()
  await settle()
  assert.deepEqual(posts,[['/api/run',{target_id:'temporary',target_ids:[a,b]}]])
  assert.equal(start.disabled,true)
  accept({started:[run],skipped:[b]})
  await settle()
  assert.match(find('.tmp-results').textContent,/已跳过 1 条/)
  assert.match(find('.tmp-result').textContent,/排队中/)
  assert.equal(start.disabled,true)
  const target={id:a,model:'astra',provider_id:'magpie:left',provider_name:'Left'}
  await state({targets:[{...target,active_run:{...run,state:'running',progress:2}}]})
  assert.match(find('.tmp-result').textContent,/2\/3/)
  await click(start)
  assert.equal(posts.length,1)
  await state({targets:[{...target,latest:{...done,result:{prediction:'model-a',probability:.47}}}]})
  assert.match(find('.tmp-result').textContent,/model-a · 47.00%/)
  assert.match(find('.tmp-result').textContent,/结果不确定/)
  assert.equal(find('[data-action=open-probe]').dataset.run,run.id)
  assert.equal(find('[data-action=open-probe]').dataset.id,a)
})

test('temporary: route shortcut never submits, failures retain selection, disconnect prevents accidental submit',async t=>{
  let count=0
  const {find,click,toggle,state,emit,document,settle}=await mount(t,async (_path,body)=>{
    if (!body) return history
    count++
    throw new Error('模型目录已变化')
  })
  await state({catalog:{...catalog,magpie_ready:false}})
  await emit('temporary',{provider:'custom:right'})
  assert.equal(toggle(a),null)
  assert.equal(find('.tmp-submit').disabled,true)
  assert.equal(count,0)
  await click(toggle(b))
  await click(find('.tmp-submit'))
  assert.equal(count,1)
  assert.match(find('[role=alert]').textContent,/目录已变化/)
  assert.equal(toggle(b).getAttribute('aria-checked'),'true')
  await state({catalog:{router_ready:false,providers:[]}})
  assert.match(find('.tmp-list').textContent,/添加供应商/)
  assert.equal(find('.tmp-submit').disabled,true)
  await state({catalog})
  assert.equal(toggle(b).getAttribute('aria-checked'),'true')
  document.getElementById('offline-banner').classList.remove('hidden')
  await settle()
  assert.equal(find('.tmp-submit').disabled,true,'a stale online snapshot cannot authorize a post')
  await click(find('.tmp-submit'))
  assert.equal(count,1)
})

test('temporary: pages through its own history and reselects without requests for details or reruns',async t=>{
  const requests=[]
  const {find,click,toggle}=await mount(t,async (path,body)=>{
    requests.push([path,body])
    return {total:13,items:[{...done,id:path.endsWith('offset=12') ? 'older' : 'newer'}]}
  })
  await click(find('.tmp-tabs button:last-child'))
  assert.equal(find('.tmp-result').dataset.record,'newer')
  await click(find('.tmp-pager button:last-child'))
  assert.equal(find('[data-action=open-probe]').dataset.run,'older')
  await click(find('.tmp-actions button:first-child'))
  assert.equal(toggle(a).getAttribute('aria-checked'),'true')
  assert.ok(requests.every(([path,body])=>path.startsWith('/api/temporary/history?') && !body))
})

test('temporary: late history and failed refresh preserve the newest usable results',async t=>{
  let first, n=0
  const {find,click,settle}=await mount(t,async ()=>{
    if (++n===1) return new Promise(resolve=>{first=resolve})
    if (n===2) return {total:1,items:[done]}
    throw new Error('历史暂不可用')
  })
  await click(find('.tmp-tabs button:last-child'))
  first({total:1,items:[{...done,id:'old'}]})
  await settle()
  assert.equal(find('[data-action=open-probe]').dataset.run,done.id)
  await click(find('.tmp-results .tmp-row button'))
  assert.equal(find('[data-action=open-probe]').dataset.run,done.id)
  assert.match(find('.tmp-results [role=alert]').textContent,/历史暂不可用/)
})
