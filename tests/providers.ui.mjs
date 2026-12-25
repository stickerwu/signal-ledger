import test from 'node:test'
import assert from 'node:assert/strict'
import { workspace } from './workspace.mjs'

const saved = {
  id: 'custom:demo', name: 'Demo <supplier>', models: ['alpha'],
  protocol: 'chat', base_url: 'https://example.org/v1', has_key: true,
}

async function mount(t, api) {
  const state = {
    settings: { auto_enabled: false, interval_minutes: 30, parallel_targets: 2, provider_schedules: {} },
    catalog: { magpie_ready: false, router_ready: true, providers: [
      { id: saved.id, active: true, name: saved.name, models: [{ model: 'alpha', protocol: 'chat' }] },
    ] },
    targets: [], events: [],
  }
  const app = await workspace(state, api)
  t.after(() => app.close())
  const { window, document, settle } = app
  const view = async page => {
    window.dispatchEvent(new window.CustomEvent('ledger:view', { detail: page }))
    await settle()
  }
  const find = selector => document.querySelector('.providers-page ' + selector)
  const fill = (field, value) => {
    const input = find('#provider-' + field)
    input.value = value
    input.dispatchEvent(new window.Event('input', { bubbles: true }))
  }
  const submit = () => find('form').dispatchEvent(new window.Event('submit', { bubbles: true, cancelable: true }))
  await view('providers')
  return { ...app, view, find, fill, submit }
}

test('provider page: edit without revealing a key, retain draft on navigation, confirm deletion inline', async t => {
  const posts = []
  let rows = [saved]
  const { click, view, find, fill, settle, submit } = await mount(t, async (path, body) => {
    if (body) {
      posts.push([path, JSON.parse(JSON.stringify(body))])
      if (path === '/api/providers/delete') rows = []
      else rows = [{ ...saved, models: [...body.models] }]
      return { ok: true }
    }
    assert.equal(path, '/api/providers')
    return { providers: rows, magpie_port: 3425, magpie_ready: false }
  })
  assert.equal(find('.pp-state').textContent.trim(), '未连接')
  assert.equal(find('.pp-custom h3').textContent, saved.name)
  assert.equal(find('.pp-custom [data-action="temporary"]').dataset.provider, saved.id)
  assert.equal(find('.pp-custom [data-action="temporary"]').disabled, false)
  assert.equal(find('supplier'), null)
  assert.equal(find('dialog'), null)
  await click(find('[data-edit-id]'))
  assert.equal(find('#provider-key').type, 'password')
  assert.equal(find('#provider-key').value, '')
  fill('models', 'alpha\nbeta\n beta\n')
  await view('overview')
  await view('providers')
  assert.match(find('#provider-models').value, /beta/)
  fill('url', 'https://other.example/v1')
  submit()
  await settle()
  assert.match(find('[role="alert"]').textContent, /重新输入密钥/)
  assert.equal(posts.length, 0)
  fill('url', saved.base_url)
  await click(find('button[type="submit"]'))
  assert.deepEqual(posts, [['/api/providers', { id: saved.id, name: saved.name,
    base_url: saved.base_url, protocol: 'chat', models: ['alpha','beta'] }]])
  assert.equal(find('form'), null)
  assert.match(find('.pp-models summary').textContent, /2 个模型/)
  await click(find('.pp-remove'))
  assert.match(find('.pp-confirm').textContent, /检测历史会保留/)
  await click(find('#providers-keep'))
  assert.equal(posts.length, 1)
  await click(find('.pp-remove'))
  await click(find('.pp-danger'))
  assert.deepEqual(posts[1], ['/api/providers/delete', { id: saved.id }])
  assert.ok(find('.pp-empty'))
})

test('provider page: add shortcut, failure preserves input, duplicate submit issues one retry and clears the key', async t => {
  const posts = []
  let reads = 0
  const { click, window, find, fill, settle, submit } = await mount(t, async (path, body) => {
    assert.equal(path, '/api/providers')
    if (!body) {
      reads++
      return { providers: [], magpie_port: 3425, magpie_ready: false }
    }
    posts.push(JSON.parse(JSON.stringify(body)))
    if (posts.length === 1) throw new Error('暂时无法保存')
    return { ok: true }
  })
  const initialReads = reads
  window.dispatchEvent(new window.CustomEvent('ledger:provider-add'))
  await settle()
  fill('name', 'Local')
  fill('url', 'http://127.0.0.1:4000')
  fill('models', 'alpha')
  fill('key', 'sample-only')
  submit()
  await settle()
  assert.equal(find('#provider-name').value, 'Local')
  assert.match(find('[role="alert"]').textContent, /暂时无法保存/)
  assert.equal(reads, initialReads)
  submit()
  submit()
  await settle()
  assert.equal(posts.length, 2)
  assert.deepEqual(posts[1], { name: 'Local', base_url: 'http://127.0.0.1:4000',
    models: ['alpha'], protocol: 'responses', api_key: 'sample-only' })
  assert.equal(reads, initialReads + 1)
  assert.equal(find('#provider-key'), null)
  await click(find('#providers-add'))
  assert.equal(find('#provider-key').value, '')
})

test('Magpie directory is read-only, searchable and separate from custom providers', async t => {
  const { click, window, find, settle } = await mount(t, async (path, body) => {
    assert.equal(path, '/api/providers')
    assert.equal(body, undefined)
    return { providers: [saved], magpie_port: 3425, magpie_ready: true }
  })
  const state = window.ledger.getState()
  const route = { id: 'magpie:local', name: '本机渠道', active: true,
    models: [{ model: 'alpha', protocol: 'chat' }, { model: 'beta', protocol: 'responses' }] }
  window.dispatchEvent(new window.CustomEvent('ledger:state', { detail: { ...state,
    catalog: { ...state.catalog, magpie_ready: true, providers: [route, ...state.catalog.providers] } } }))
  await settle()
  await click(find('[aria-controls="provider-magpie-directory"]'))
  assert.equal(find('.pp-route [data-action="temporary"]').dataset.provider, route.id)
  assert.equal(find('#provider-magpie-directory [data-edit-id]'), null)
  assert.equal(find('.pp-route').querySelectorAll('li').length, 2)
  const query = find('.pp-search input')
  query.value = 'beta'
  query.dispatchEvent(new window.Event('input', { bubbles: true }))
  await settle()
  assert.equal(find('.pp-route').querySelectorAll('li').length, 1)
  assert.equal(find('.pp-route li').textContent, 'beta')
  assert.equal(find('.pp-custom h3').textContent, saved.name)
})
