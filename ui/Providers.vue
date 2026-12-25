<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { ButtonBase, Input, Select } from 'beui-vue'
import {
  AlertCircle, Cable, Check, ChevronDown, KeyRound, Monitor, Pencil, Plus,
  RefreshCw, Search, Server, Trash2, Zap,
} from 'lucide-vue-next'
import { magpieDirectory, modelIds, protocols, providerDraft, providerPayload, providerReader } from './providers.mjs'

type Provider = NonNullable<Parameters<typeof providerDraft>[0]>
type Route = { id: string; name: string; active: boolean; models: { model: string; protocol: string }[] }
type Snapshot = { catalog?: { providers?: Route[]; magpie_ready?: boolean; endpoint?: string } }
const props = defineProps<{ state?: Snapshot | null; active: boolean }>()
const reader = providerReader((path: string) => window.ledger.api(path))
const rows = shallowRef<Provider[]>([])
const magpie = ref<{ ready: boolean; port: number } | null>(null)
const loading = ref(false), busy = ref(false), loaded = ref(false)
const listError = ref(''), editError = ref(''), removeError = ref('')
const draft = ref<ReturnType<typeof providerDraft> | null>(null)
const original = shallowRef<Provider | null>(null), removing = shallowRef<Provider | null>(null)
const editor = ref<HTMLFormElement | null>(null), page = ref<HTMLElement | null>(null)
const expanded = ref(false), search = ref('')
const connected = computed(() => props.state?.catalog?.magpie_ready ?? magpie.value?.ready)
const routes = computed<Route[]>(() => connected.value ? magpieDirectory(props.state) : [])
const modelCount = computed(() => routes.value.reduce((sum, row) => sum + row.models.length, 0))
const filtered = computed(() => {
  const query = search.value.toLowerCase().trim()
  if (!query) return routes.value
  return routes.value.map(row => row.name.toLowerCase().includes(query) ? row : {
    ...row, models: row.models.filter(m => m.model.toLowerCase().includes(query)),
  }).filter(row => row.models.length)
})
const count = computed(() => modelIds(draft.value?.models || '').length)
const selectedProtocol = computed(() => protocols.find(option => option.value === draft.value?.protocol))
const protocolName = (value: string) => protocols.find(p => p.value === value)?.label ?? value
const locked = computed(() => busy.value || !!draft.value || !!removing.value)

async function load() {
  loading.value = true
  try {
    const result = await reader.load()
    if (!result) return
    rows.value = result.providers
    magpie.value = { ready: result.magpie_ready, port: result.magpie_port }
    loaded.value = true
    listError.value = ''
    loading.value = false
  } catch {
    listError.value = '无法读取供应商列表，请刷新重试。'
    loading.value = false
  }
}

async function refreshDirectory() {
  const [, snapshot] = await Promise.allSettled([load(), window.ledger.refresh()])
  if (snapshot.status === 'rejected') window.ledger.toast('模型目录刷新失败，请稍后重试。', true)
}

function focus(selector: string) {
  void nextTick(() => {
    if (props.active) page.value?.querySelector<HTMLElement>(selector)?.focus()
  })
}

function edit(row: Provider | null = null) {
  if (busy.value || removing.value) return
  if (!draft.value) {
    original.value = row
    draft.value = providerDraft(row)
    editError.value = ''
  }
  focus('#provider-name')
}

function add() { edit() }
function cancel() {
  const id = original.value?.id || removing.value?.id
  original.value = draft.value = removing.value = null
  editError.value = removeError.value = ''
  void nextTick(() => {
    if (!props.active) return
    const editButton = Array.from(page.value?.querySelectorAll<HTMLElement>('[data-edit-id]') || []).find(b => b.dataset.editId === id)
    const target = editButton || page.value?.querySelector<HTMLElement>('#providers-add')
    target?.focus()
  })
}

function confirmRemove(row: Provider) {
  if (locked.value) return
  removing.value = row
  removeError.value = ''
  focus('#providers-keep')
}

async function commit(remove = false) {
  if (busy.value || loading.value || (remove ? !removing.value : !draft.value)) return
  const error = remove ? removeError : editError
  error.value = ''
  const previous = remove ? removing.value : original.value
  if (previous && JSON.stringify(rows.value.find(item => item.id === previous.id)) !== JSON.stringify(previous)) {
    error.value = '供应商已发生变化，请取消操作并重新选择。'
    return
  }
  let body: { id?: string; api_key?: string }
  try {
    const key = editor.value?.querySelector<HTMLInputElement>('#provider-key')?.value || ''
    body = remove ? { id: previous!.id } : providerPayload(draft.value!, key, previous)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '请检查供应商信息。'
    return
  }
  busy.value = true
  reader.invalidate()
  try {
    await window.ledger.api(remove ? '/api/providers/delete' : '/api/providers', body)
  } catch (e) {
    const message = (e as { message?: unknown } | null)?.message
    error.value = typeof message === 'string' && message && !(body.api_key && message.includes(body.api_key))
      ? message : '操作未完成，请稍后重试。'
    busy.value = false
    return
  } finally {
    delete body.api_key
  }
  if (remove) rows.value = rows.value.filter(row => row.id !== previous!.id)
  draft.value = null
  removing.value = null
  original.value = null
  window.ledger.toast(remove ? '供应商已移除，检测历史已保留。' : '供应商已保存，可前往临时检测或自动检测选择模型。')
  try { await refreshDirectory() } finally { busy.value = false }
  focus('#providers-add')
}

function available(id: string) {
  return props.state?.catalog?.providers?.some(p => p.id === id && p.active && p.models.length)
}

watch(() => props.active, active => {
  if (active) {
    if (!busy.value) void load()
  } else {
    reader.invalidate()
    loading.value = false
    if (!busy.value) removing.value = null
  }
})
function refreshActive() { if (props.active && !busy.value) void load() }
onMounted(() => {
  window.addEventListener('ledger:refresh',refreshActive)
  window.addEventListener('ledger:provider-add', add)
  if (props.active) void load()
})
onBeforeUnmount(() => {
  window.removeEventListener('ledger:refresh',refreshActive)
  reader.invalidate()
  window.removeEventListener('ledger:provider-add', add)
})
</script>

<template>
  <section v-show="active" ref="page" class="providers-page" aria-labelledby="providers-title">
    <div class="pp-top">
      <div>
        <h1 id="providers-title">供应商</h1>
        <p>默认读取本机 Magpie。也可以添加独立接口，在临时检测和自动检测中使用。</p>
      </div>
      <div class="pp-actions">
        <ButtonBase size="sm" variant="outline" :disabled="loading || busy || !!removing" @click="refreshDirectory">
          <RefreshCw :size="15" :class="{ 'pp-spin': loading }" />{{ loading ? '刷新中' : '刷新' }}
        </ButtonBase>
        <ButtonBase v-if="!draft" id="providers-add" size="sm" :disabled="locked" @click="add">
          <Plus :size="16" />添加供应商
        </ButtonBase>
      </div>
    </div>
    <p v-if="listError" class="pp-error" role="alert"><AlertCircle :size="16" />{{ listError }}</p>

    <form v-if="draft" ref="editor" class="pp-panel pp-form" autocomplete="off" :aria-busy="busy" @submit.prevent="commit()">
      <div class="pp-heading">
        <span class="pp-icon"><Server :size="18" /></span>
        <div><h2>{{ original ? '编辑供应商' : '添加供应商' }}</h2><p>保存配置后手动选择模型，不会自动发起检测。</p></div>
      </div>
      <div class="pp-fields">
        <Input id="provider-name" v-model="draft.name" label="供应商名称" required maxlength="80"
          placeholder="例如：本地推理服务" :disabled="busy" />
        <div class="pp-protocol" role="group" aria-labelledby="provider-protocol-label">
          <span id="provider-protocol-label">接口协议</span>
          <Select v-model="draft.protocol" label="接口协议" :options="protocols" :disabled="busy" />
        </div>
        <div>
          <Input id="provider-url" v-model="draft.base_url" label="基础地址（Base URL）" type="url" required maxlength="1024"
            :spellcheck="false" autocapitalize="none" placeholder="https://api.example.com/v1" aria-describedby="provider-url-note" :disabled="busy" />
          <p id="provider-url-note">远程接口使用 HTTPS，自动补齐 /v1{{ selectedProtocol?.path }}。</p>
        </div>
        <div>
          <Input id="provider-key" label="API 密钥" type="password" autocomplete="new-password" maxlength="4096"
            :spellcheck="false" autocapitalize="none" aria-describedby="provider-key-note" :disabled="busy"
            :placeholder="original?.has_key ? '已设置，留空沿用原密钥' : '无需认证时可留空'">
            <template #leftIcon><KeyRound :size="15" /></template>
          </Input>
          <p id="provider-key-note">{{ original?.has_key ? '更换接口地址时，请重新输入密钥。' : '密钥仅保存在本机，不会写入检测历史。' }}</p>
        </div>
        <div class="pp-model-input">
          <label for="provider-models">模型 ID <span>每行一个，自动去重</span><span>{{ count }} / 100</span></label>
          <textarea id="provider-models" v-model="draft.models" :disabled="busy" required rows="4" :spellcheck="false"
            autocapitalize="none" placeholder="gpt-6.3-astra&#10;gpt-6.2-sol"></textarea>
        </div>
      </div>
      <div class="pp-form-end">
        <p v-if="editError" class="pp-error" role="alert"><AlertCircle :size="16" />{{ editError }}</p>
        <div class="pp-actions">
          <ButtonBase size="sm" variant="outline" :disabled="busy" @click="cancel">取消</ButtonBase>
          <ButtonBase size="sm" type="submit" :disabled="busy || loading"><Check :size="15" />{{ busy ? '保存中…' : '保存供应商' }}</ButtonBase>
        </div>
      </div>
    </form>

    <section class="pp-panel" aria-labelledby="providers-local">
      <div class="pp-local">
        <span class="pp-icon"><Monitor :size="18" /></span>
        <div class="pp-intro">
          <div class="pp-title">
            <h2 id="providers-local">本机 Magpie</h2>
            <span class="pp-state" :class="{ 'is-live': connected }" role="status">
              {{ connected ? '已连接' : connected === false ? '未连接' : loading ? '读取中' : '暂不可用' }}
            </span>
          </div>
          <p><span v-if="magpie?.port">127.0.0.1:{{ magpie.port }} · </span><template v-if="connected">{{ routes.length }} 个渠道 · {{ modelCount }} 条模型路线</template>
            <template v-else-if="connected === false">启动 Magpie 后刷新目录。自定义接口仍可独立使用。</template></p>
        </div>
        <ButtonBase v-if="connected" variant="ghost" size="sm" :aria-expanded="expanded" aria-controls="provider-magpie-directory" @click="expanded = !expanded">
          {{ expanded ? '收起目录' : '查看目录' }}<ChevronDown :size="15" :class="{ 'pp-up': expanded }" />
        </ButtonBase>
      </div>
      <div v-show="expanded && connected" id="provider-magpie-directory">
        <div class="pp-search">
          <Input v-model="search" type="search" aria-label="搜索 Magpie 渠道或模型" placeholder="搜索渠道或模型">
            <template #leftIcon><Search :size="15" /></template>
          </Input>
          <span>只读目录 · 请在 Magpie 中管理</span>
        </div>
        <p v-if="!filtered.length" class="pp-empty-text">{{ search.trim() ? '没有匹配的渠道或模型' : '暂无可用模型' }}</p>
        <article v-for="row in filtered" :key="row.id" class="pp-route">
          <strong>{{ row.name }}</strong>
          <ul class="pp-tags">
            <li v-for="model in row.models" :key="model.model" :title="protocolName(model.protocol)">{{ model.model }}</li>
          </ul>
          <ButtonBase size="sm" variant="ghost" :aria-label="'临时检测 ' + row.name" :disabled="locked || !row.models.length"
            data-action="temporary" :data-provider="row.id"><Zap :size="14" />临时检测</ButtonBase>
        </article>
      </div>
    </section>

    <section class="pp-panel" aria-labelledby="providers-custom" :aria-busy="loading">
      <div class="pp-heading">
        <span class="pp-icon"><Cable :size="19" /></span>
        <h2 id="providers-custom">自定义供应商</h2>
        <span v-if="loaded" class="pp-count">{{ rows.length }}</span>
      </div>
      <p v-if="!loaded" class="pp-empty-text">{{ loading ? '正在读取供应商…' : '暂时无法显示供应商' }}</p>
      <div v-else-if="!rows.length" class="pp-empty">
        <Server :size="24" />
        <h3>还没有自定义供应商</h3>
        <p>填写接口基础地址和模型 ID，即可直接连接云端或本机模型。</p>
        <ButtonBase v-if="!draft" size="sm" variant="outline" :disabled="busy" @click="add"><Plus :size="15" />添加第一个供应商</ButtonBase>
      </div>
      <article v-for="row in rows" :key="row.id" class="pp-custom" :class="{ 'is-edit': original?.id === row.id }">
        <div class="pp-row">
          <div class="pp-intro">
            <div class="pp-title"><h3>{{ row.name }}</h3><span class="pp-protocol-tag">{{ protocolName(row.protocol) }}</span></div>
            <p>{{ row.base_url }}</p>
          </div>
          <div class="pp-info"><KeyRound :size="14" />{{ row.has_key ? '已设密钥' : '免密钥' }}</div>
          <div v-if="removing?.id !== row.id" class="pp-actions">
            <ButtonBase variant="outline" size="sm" :disabled="locked || !available(row.id)" :aria-label="'临时检测 ' + row.name"
              :title="available(row.id) ? '选择该供应商的模型' : '模型目录尚未同步，请刷新'"
              data-action="temporary" :data-provider="row.id"><Zap :size="14" />临时检测</ButtonBase>
            <ButtonBase variant="ghost" size="sm" :disabled="locked" :data-edit-id="row.id" :aria-label="'编辑 ' + row.name" @click="edit(row)"><Pencil :size="14" />编辑</ButtonBase>
            <ButtonBase variant="ghost" size="sm" class="pp-remove" :disabled="locked" :aria-label="'移除 ' + row.name" @click="confirmRemove(row)"><Trash2 :size="14" />移除</ButtonBase>
          </div>
        </div>
        <details class="pp-models">
          <summary>{{ row.models.length }} 个模型 <ChevronDown :size="14" /></summary>
          <ul class="pp-tags"><li v-for="model in row.models" :key="model">{{ model }}</li></ul>
        </details>
        <div v-if="removing?.id === row.id" class="pp-confirm" role="group" aria-labelledby="providers-delete-name">
          <div>
            <strong id="providers-delete-name">确认移除 {{ row.name }}？</strong>
            <p>此操作将清除本机配置和密钥，已记录的检测历史会保留。</p>
            <p v-if="removeError" class="pp-error" role="alert"><AlertCircle :size="16" />{{ removeError }}</p>
          </div>
          <div class="pp-actions">
            <ButtonBase id="providers-keep" variant="outline" size="sm" :disabled="busy" @click="cancel">取消</ButtonBase>
            <ButtonBase class="pp-danger" size="sm" :disabled="busy || loading" @click="commit(true)">{{ busy ? '正在移除…' : '确认移除' }}</ButtonBase>
          </div>
        </div>
      </article>
    </section>
  </section>
</template>
