import test from 'node:test'
import assert from 'node:assert/strict'
import { temporaryRoutes, submitTemporary, reconcileRuns, temporaryIssue, formatMatch } from '../ui/temporary.mjs'
import { filterRoutes, toggleSelection } from '../ui/selection.mjs'

const providers = ['a','b'].map(id => ({id, name: '渠道 '+id, active:true, models:[{model:'gpt-x'},{model:'gpt-x'}]}))
const state = {catalog:{router_ready:true, providers}, targets:[]}
const selected = new Set(['a::gpt-x','b::gpt-x'])

test('selection survives channel changes and sends only the chosen one-off routes', async () => {
  const routes=temporaryRoutes(state)
  assert.equal(routes.length, 2)
  const first=toggleSelection(new Set(),filterRoutes(routes,'a gpt-x'),true)
  const both=toggleSelection(first,filterRoutes(routes,'b gpt-x'),true)
  assert.deepEqual(both,selected)
  let sent
  await submitTemporary(async (...args)=>{sent=args},both,routes)
  assert.deepEqual(sent,['/api/run',{target_id:'temporary',target_ids:[...selected]}])
  assert.equal(first.size,1)
  assert.equal(state.targets.length,0)
})

test('never silently submits a subset, duplicate running target, offline or oversized batch',async()=>{
  const busy={...state,targets:[{id:'b::gpt-x',active_run:{state:'running'}}]}
  const offline={catalog:{router_ready:false,providers}}
  let called=0
  for(const routes of [temporaryRoutes(state).slice(1),temporaryRoutes(busy),temporaryRoutes(offline)]){
    await assert.rejects(submitTemporary(async()=>called++,selected,routes))
  }
  assert.equal(called,0)
  assert.match(temporaryIssue(new Set(Array.from({length:101},(_,i)=>String(i))),[]),/100/)
  assert.equal(selected.size,2)
})

test('reconcile exact run IDs without mixing automatic runs or reverting finished results',()=>{
  const row={id:'r1',target_id:'a::gpt-x',state:'queued',progress:0}
  const target={id:row.target_id,active_run:{id:'r1',state:'running',progress:2},latest:{id:'old',state:'complete',progress:3}}
  const live=reconcileRuns([row],[target])
  assert.equal(live[0].progress,2)
  const done=reconcileRuns(live,[{id:row.target_id,active_run:{id:'next',state:'running'},latest:target.latest,
    recent_observations:[{id:'r1',state:'complete',signal:'uncertain',candidate_label:'候选组',probability:0}]}])
  assert.equal(done[0].progress,3)
  assert.equal(formatMatch(done[0]),'候选组 · 0.00%')
  assert.equal(reconcileRuns(done,[target])[0].state,'complete')
  assert.equal(formatMatch({state:'failed',probability:null}),'—')
})

test('a refused submission preserves selection and propagates the service error',async()=>{
  await assert.rejects(submitTemporary(async()=>{throw new Error('目录已变化')},selected,temporaryRoutes(state)),/目录已变化/)
  assert.deepEqual([...selected],['a::gpt-x','b::gpt-x'])
})
