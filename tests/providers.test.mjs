import test from 'node:test'
import assert from 'node:assert/strict'
import { providerDraft, providerPayload, magpieDirectory, providerReader } from '../ui/providers.mjs'

const saved = {
  id: 'custom:test', name: '本地推理', protocol: 'chat', models: ['a', 'b'],
  base_url: 'http://127.0.0.1:9000/v1', has_key: true,
}

test('an existing provider keeps credentials out of its draft and omits a blank replacement', () => {
  const draft = providerDraft({ ...saved, api_key: 'never-return' })
  assert.deepEqual(draft, { name: saved.name, protocol: 'chat', base_url: saved.base_url, models: 'a\nb' })
  const body = providerPayload({ ...draft, models: ' a\r\n  b\n\na\nother/v1  ' }, '', saved)
  assert.deepEqual(body, { id: saved.id, name: saved.name, protocol: 'chat', base_url: saved.base_url, models: ['a','b','other/v1'] })
  draft.base_url = 'https://other.example/test'
  assert.throws(() => providerPayload(draft, '', saved), /重新输入密钥/)
  assert.equal(providerPayload(draft, 'replacement', saved).api_key, 'replacement')
})

test('a new local provider accepts no key and validates model IDs and base URL before posting', () => {
  const draft = { ...providerDraft(), name: ' 测试 ', base_url: 'http://localhost:9900', models: 'm' }
  assert.deepEqual(providerPayload(draft, ''), { name: '测试', base_url: draft.base_url, protocol: 'responses', models: ['m'] })
  for (const models of ['', 'one model','a::b', 'x'.repeat(201), Array.from({length:101},(_,i)=>i).join('\n')]) {
    assert.throws(() => providerPayload({ ...draft, models }, ''), /模型 ID/)
  }
  for (const base_url of ['http://remote.example','https://example.test?foo','https://example.test/v1/messages']) {
    assert.throws(() => providerPayload({ ...draft, base_url }, ''), /地址|HTTPS/)
  }
})

test('local Magpie directory excludes custom and inactive routes even when router_ready is true', () => {
  const rows = [{ id:'magpie:local',active:true,models:[{model:'m'}] }]
  const providers = [...rows, { ...rows[0], id:'custom:local' }, { ...rows[0],active:false }]
  assert.deepEqual(magpieDirectory(null), [])
  assert.deepEqual(magpieDirectory({catalog:{providers, router_ready:true, magpie_ready:false}}), [])
  assert.deepEqual(magpieDirectory({catalog:{providers, router_ready:true, magpie_ready:true}}), rows)
})

test('a slow provider list or late error cannot replace an updated list', async () => {
  const waiting = []
  const reader = providerReader(path => {
    assert.equal(path, '/api/providers')
    return new Promise((resolve, reject) => waiting.push({ resolve, reject }))
  })
  const first = reader.load(), second = reader.load()
  waiting[1].resolve({ providers:[saved], magpie_ready:false })
  assert.deepEqual((await second).providers, [saved])
  waiting[0].resolve({ providers:[] })
  assert.equal(await first, null)
  const third = reader.load()
  reader.invalidate()
  waiting[2].reject(new Error('stale'))
  assert.equal(await third, null)
})
