export const protocols = [
  { value: 'responses', label: 'Responses', path: '/responses' },
  { value: 'chat', label: 'Chat Completions', path: '/chat/completions' },
  { value: 'messages', label: 'Messages', path: '/messages' },
]

/** @typedef {{ id: string, name: string, base_url: string, protocol: string, models: string[], has_key: boolean }} Provider */

/** @param {Provider | null} [row] */
export function providerDraft(row) {
  return {
    name: row?.name ?? '', base_url: row?.base_url ?? '',
    protocol: row?.protocol ?? 'responses', models: row?.models.join('\n') ?? '',
  }
}

export function modelIds(text) {
  return [...new Set(text.split(/\r?\n/).map(line => line.trim()).filter(Boolean))]
}

function address(url) {
  let parsed
  try { parsed = new URL(url) } catch { throw new Error('请填写有效的接口基础地址。') }
  if (!/^https?:\/\//i.test(url) || !/^[!-~]{1,1024}$/.test(url) || /[?#@\\]/.test(url)) {
    throw new Error('接口地址不能包含账号、参数、片段或空格。')
  }
  const local = /^(localhost|127\.\d+\.\d+\.\d+|\[::1\])$/.test(parsed.hostname)
  if (parsed.protocol !== 'https:' && !local) throw new Error('远程接口必须使用 HTTPS。')
  const path = parsed.pathname.replace(/\/+$/, '')
  if (protocols.some(option => path.endsWith(option.path))) throw new Error('请只填写基础地址，去掉具体请求方法。')
  return parsed.origin + path + (path.endsWith('/v1') ? '' : '/v1')
}

/** @param {ReturnType<typeof providerDraft>} draft @param {string} secret @param {Provider | null} [original] */
export function providerPayload(draft, secret, original) {
  const name = draft.name.trim(), base_url = draft.base_url.trim(), protocol = draft.protocol
  if (!name || name.length > 80) throw new Error('请填写 1 至 80 个字符的供应商名称。')
  if (!protocols.some(p => p.value === protocol)) throw new Error('请选择接口协议。')
  const endpoint = address(base_url)
  const models = modelIds(draft.models)
  if (!models.length || models.length > 100) throw new Error('请填写 1 至 100 个模型 ID。')
  if (models.some(m => m.length > 200 || /\s|::/.test(m))) {
    throw new Error('模型 ID 最多 200 个字符，不能包含空白或双冒号。')
  }
  const key = secret.trim()
  if (!key && original?.has_key && address(original.base_url) !== endpoint) {
    throw new Error('更换接口地址时请重新输入密钥。')
  }
  return { ...(original ? { id: original.id } : {}), name, base_url, protocol, models, ...(key ? { api_key: key } : {}) }
}

export function magpieDirectory(state) {
  const catalog = state?.catalog
  if (!catalog || catalog.magpie_ready === false) return []
  return (catalog.providers || []).filter(row => row.active && row.id.startsWith('magpie:'))
}

// A newer read, a mutation or closing the page invalidates both a late result and a late error.
export function providerReader(api) {
  let generation = 0
  return {
    invalidate() { generation++ },
    async load() {
      const request = ++generation
      try {
        const data = await api('/api/providers')
        if (request !== generation) return null
        if (!Array.isArray(data?.providers)) throw new Error('供应商目录格式无效。')
        const providers = data.providers.map(({ id, name, protocol, base_url, has_key, models }) =>
          ({ id, name, protocol, base_url, has_key, models }))
        return { providers, magpie_ready: data.magpie_ready, magpie_port: data.magpie_port }
      } catch (error) {
        if (request !== generation) return null
        throw error
      }
    },
  }
}
