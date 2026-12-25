<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { ButtonBase, Checkbox, Input, Loader, Select } from 'beui-vue'
import { ArrowUpRight, CheckCircle2, ChevronLeft, ChevronRight, History, Play, RefreshCw, RotateCcw, Search, X } from 'lucide-vue-next'
import { filterRoutes, selectionState, toggleSelection } from './selection.mjs'
import { TEMPORARY_LIMIT, formatMatch, isRunning, reconcileRuns, submitTemporary, temporaryIssue, temporaryRoutes } from './temporary.mjs'

type Route = {id:string; provider_id:string; provider_name:string; model:string; protocol:string; available:boolean}
type Run = Omit<Route, 'protocol' | 'available'> & {
  target_id:string; state:string; started_at:number; progress:number; source?:string; signal?:string; error?:string
  candidate?:string; candidate_label?:string; probability?:number; performance?:SpeedSample
}
type Snapshot = {
  targets:{id:string; provider_id:string; provider_name:string; model:string; active_run?:Omit<Run, 'provider_id' | 'provider_name' | 'model'>}[]
  catalog:{router_ready:boolean}; settings:{parallel_targets:number}; disconnected?:boolean
}
const ledger = () => window.ledger
const speed = window.LedgerSpeed.format
function message(error:unknown, fallback:string) {
  return error && typeof error === 'object' && 'message' in error && typeof error.message === 'string' ? error.message : fallback
}
const props = defineProps<{state:Snapshot|null; active:boolean}>()
const protocols:Record<string,string> = {messages:'Messages', responses:'Responses', chat:'Chat Completions'}
const signals:Record<string,string> = {queued:'排队中',running:'检测中',consistent:'与预期一致',mismatch:'疑似不一致',uncertain:'结果不确定',
  unlisted:'模型未收录',insufficient:'样本不足',interrupted:'已中断',failed:'检测失败',complete:'已完成'}
const date = new Intl.DateTimeFormat('zh-CN', {timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'})
const query = ref(''), provider = ref('all'), selectedOnly = ref(false)
const selected = shallowRef(new Set<string>())
const submitting = ref(false), submitError = ref(''), stale = ref(false)
const routes = computed<Route[]>(() => temporaryRoutes(props.state))
const routeIndex = computed(() => new Map(routes.value.map(r => [r.id,r])))
const providers = computed(() => {
  const options = new Map<string,{name:string; count:number}>()
  for (const r of routes.value) {
    const current = options.get(r.provider_id) || {name:r.provider_name, count:0}
    current.count++
    options.set(r.provider_id,current)
  }
  if (provider.value !== 'all' && !options.has(provider.value)) options.set(provider.value,{name:'渠道不可用',count:0})
  return [{value:'all',label:'全部渠道 · '+routes.value.length}, ...Array.from(options, ([value,o]) => ({value,label:o.name+' · '+o.count}))]
})
const visible = computed<Route[]>(() => filterRoutes(routes.value,query.value).filter((r:Route) =>
  (provider.value === 'all' || r.provider_id === provider.value) && (!selectedOnly.value || selected.value.has(r.id))))
const hiddenCount = computed(() => selected.value.size - visible.value.filter(r => selected.value.has(r.id)).length)
const selectable = computed(() => visible.value.filter(r => r.available))
const selection = computed(() => selectionState(selected.value,selectable.value))
const rejected = computed(() => [...selected.value].filter(id => !routeIndex.value.get(id)?.available))
const channelCount = computed(() => new Set([...selected.value].map(id => routeIndex.value.get(id)?.provider_id).filter(Boolean)).size)
const offline = computed(() => stale.value || props.state?.disconnected || !props.state?.catalog?.router_ready)
const issue = computed(() => temporaryIssue(selected.value,routes.value))
const locked = computed(() => submitting.value || !!offline.value)
const list = ref<HTMLElement>()
watch([provider,query,selectedOnly], () => { if (list.value) list.value.scrollTop=0 })
function choose(rows:Route[], on:boolean) {
  if (locked.value) return
  const next = toggleSelection(selected.value,rows,on) as Set<string>
  if (next.size > TEMPORARY_LIMIT) { submitError.value = '每轮最多选择 '+TEMPORARY_LIMIT+' 条线路，请缩小筛选范围'; return }
  selected.value = next
  if (!next.size) selectedOnly.value = false
  submitError.value = ''
}
function clear(unavailable = false) {
  if (submitting.value) return
  selected.value = unavailable ? new Set([...selected.value].filter(id => routeIndex.value.get(id)?.available)) : new Set()
  if (!selected.value.size) selectedOnly.value = false
  submitError.value = ''
}
function filterProvider(id = 'all') {
  provider.value = id
  query.value = ''
  selectedOnly.value = false
}
function showSelection() {
  filterProvider()
  selectedOnly.value = selected.value.size > 0
}
function quickFilter(event:Event) {
  const detail = (event as CustomEvent).detail
  filterProvider(detail?.provider || detail?.providerId || 'all')
  historyView.value = false
}

const batch = shallowRef<Run[]>([]), skipped = ref(0)
const pending = computed(() => batch.value.filter(isRunning).length)
const progress = computed(() => batch.value.reduce((sum,r) => sum + (r.progress || 0),0))
const disabled = computed(() => !props.active || locked.value || !!issue.value || pending.value > 0)
const historyView = ref(false), historyBusy = ref(false), historyError = ref('')
const historyRows = shallowRef<Run[]>([]), total = ref(0), page = ref(0), pageSize = 12
const rows = computed(() => historyView.value ? historyRows.value : batch.value)
const pages = computed(() => Math.max(1,Math.ceil(total.value / pageSize)))
let historyRequest = 0
async function loadHistory(index=page.value) {
  if (!props.active) return
  const sequence = ++historyRequest
  historyBusy.value = true
  historyError.value = ''
  try {
    const data = await ledger().api('/api/temporary/history?limit='+pageSize+'&offset='+index*pageSize)
    if (sequence !== historyRequest) return
    if (!Array.isArray(data?.items) || !Number.isInteger(data.total)) throw new Error('历史记录格式异常')
    total.value = data.total
    page.value = index
    historyRows.value = reconcileRuns(data.items,props.state?.targets || [])
  } catch(e) {
    if (sequence === historyRequest) historyError.value = message(e,'未能读取临时检测历史')
  } finally {
    if (sequence === historyRequest) historyBusy.value = false
  }
}
function openHistory() {
  historyView.value = true
  void loadHistory(0)
}
function addFromHistory(row:Run) {
  const route = routeIndex.value.get(row.target_id)
  if (!route?.available || locked.value) return
  choose([route],true)
  showSelection()
  historyView.value = false
}
async function submit() {
  if (disabled.value) return
  submitting.value = true
  submitError.value = ''
  try {
    const response = await submitTemporary(ledger().api,selected.value,routes.value)
    const started:Run[] = response.started || []
    skipped.value = response.skipped?.length || 0
    if (!started.length) { submitError.value = '这些线路已在检测中，请稍后重试'; return }
    batch.value = started.map(run => ({...routeIndex.value.get(run.target_id),...run,state:run.state || 'queued',progress:run.progress || 0}))
    historyView.value = false
    ledger().toast('已开始临时检测，共 '+started.length+' 条线路')
    void loadHistory(0)
  } catch(e) {
    submitError.value = message(e,'提交失败，请稍后重试')
  } finally {
    submitting.value = false
    void Promise.resolve(ledger().refresh()).catch(() => { stale.value = true })
  }
}

let expiry:number | undefined
watch(() => props.state, state => {
  if (!state) return
  stale.value = false
  window.clearTimeout(expiry)
  expiry = window.setTimeout(() => { stale.value = true },15000)
  const targets = state.targets || []
  if (!batch.value.length && !submitting.value) {
    batch.value = targets.flatMap(t => t.active_run?.source === 'temporary' ?
      [{provider_id:t.provider_id, provider_name:t.provider_name, model:t.model, ...t.active_run}] : [])
  }
  if (pending.value) batch.value = reconcileRuns(batch.value,targets)
  if (historyRows.value.some(isRunning)) historyRows.value = reconcileRuns(historyRows.value,targets)
}, {immediate:true})
watch(() => props.active, active => {
  if (active) void loadHistory()
  else { ++historyRequest; historyBusy.value = false }
}, {immediate:true})
// The shell preserves the last good snapshot while reconnecting.
let connectionObserver:MutationObserver | undefined
function refreshActive() { if (props.active) void loadHistory() }
onMounted(() => {
  window.addEventListener('ledger:refresh',refreshActive)
  window.addEventListener('ledger:temporary',quickFilter)
  const banner = document.getElementById('offline-banner')
  if (banner) {
    const check = () => { if (!banner.classList.contains('hidden')) stale.value = true }
    check()
    connectionObserver = new MutationObserver(check)
    connectionObserver.observe(banner,{attributes:true,attributeFilter:['class']})
  }
})
onBeforeUnmount(() => {
  window.removeEventListener('ledger:refresh',refreshActive)
  window.removeEventListener('ledger:temporary',quickFilter)
  connectionObserver?.disconnect()
  window.clearTimeout(expiry)
  ++historyRequest
})
</script>

<template>
  <section v-show="active" class="tmp-page" aria-labelledby="tmp-title">
    <div class="tmp-head">
      <div><h1 id="tmp-title">临时检测</h1><p>选择模型，单次运行。结果保存在本机，自动检测计划保持不变。</p></div>
      <div class="tmp-tabs" role="group" aria-label="临时检测视图">
        <ButtonBase variant="ghost" size="sm" :aria-pressed="!historyView" @click="historyView=false">
          <Loader v-if="pending" :size="14" />{{ pending ? '检测中 · '+pending : '单次检测' }}
        </ButtonBase>
        <ButtonBase variant="ghost" size="sm" :aria-pressed="historyView" @click="openHistory">
          <History :size="15" />检测历史 <span>{{ total }}</span>
        </ButtonBase>
      </div>
    </div>
    <div v-show="!historyView" class="tmp-work">
      <div class="tmp-card tmp-models">
        <div class="tmp-row">
          <h2>选择模型 <span>{{ visible.length }} 条线路</span></h2>
          <ButtonBase size="sm" variant="ghost" :disabled="!selected.size || submitting" @click="clear()">清空选择</ButtonBase>
        </div>
        <div class="tmp-filters">
          <Input v-model="query" type="search" placeholder="搜索模型或渠道" aria-label="搜索临时检测模型或渠道" class="tmp-query">
            <template #leftIcon><Search :size="16" /></template>
          </Input>
          <Select v-model="provider" :options="providers" label="临时检测渠道" class="tmp-provider" />
        </div>
        <div class="tmp-row tmp-bulk">
          <Checkbox label="全选当前结果" :model-value="selection==='all'" :indeterminate="selection==='partial'"
            :disabled="locked || !selectable.length" @update:model-value="choose(selectable,$event)" />
          <Checkbox v-model="selectedOnly" :label="'只看已选 · '+selected.size" :disabled="!selected.size" />
        </div>
        <div ref="list" class="tmp-list" role="group" aria-label="可选模型">
          <div v-if="offline" class="tmp-empty" role="status">
            {{ !state ? '正在读取模型目录…' : stale || state.disconnected ? '本机连接未更新，请刷新后再试' : '暂无可用线路，请检查 Magpie 或添加供应商' }}
            <ButtonBase variant="outline" size="sm" @click="ledger().refresh()"><RefreshCw :size="14" />刷新目录</ButtonBase>
          </div>
          <div v-else-if="!visible.length" class="tmp-empty">没有符合条件的模型
            <ButtonBase size="sm" variant="outline" @click="filterProvider()">重置筛选</ButtonBase>
          </div>
          <Checkbox v-for="r in offline ? [] : visible" :key="r.id" class="tmp-route" :class="{'tmp-selected':selected.has(r.id)}"
            :data-route="r.id" :model-value="selected.has(r.id)" :disabled="submitting || (!r.available && !selected.has(r.id))"
            :aria-label="r.provider_name+' · '+r.model" @update:model-value="choose([r],$event)">
            <span class="tmp-identity"><strong>{{ r.model }}</strong><small>{{ r.provider_name }}</small></span>
            <span class="tmp-protocol">{{ r.available ? protocols[r.protocol] || r.protocol : '检测中' }}</span>
          </Checkbox>
        </div>
      </div>
      <aside class="tmp-card tmp-config" aria-label="本轮检测配置">
        <h2>运行设置</h2>
        <dl>
          <div><dt>已选线路</dt><dd>{{ channelCount }} 个渠道 · {{ selected.size }} 条</dd></div>
          <div><dt>每条线路</dt><dd>3 次采样</dd></div>
          <div><dt>并行上限</dt><dd>{{ state?.settings?.parallel_targets ?? '—' }} 条线路</dd></div>
          <div><dt>检测频率</dt><dd>仅本轮</dd></div>
        </dl>
        <p>沿用各线路的协议与评分设置。离开本页后仍会继续检测。</p>
        <ButtonBase v-if="!offline && hiddenCount" class="tmp-hidden-count" variant="ghost" size="sm" @click="showSelection">
          有 {{ hiddenCount }} 条已选线路不在当前筛选内，查看全部
        </ButtonBase>
        <div v-if="!offline && !pending && rejected.length" class="tmp-notice" role="status">
          {{ issue }}<ButtonBase size="sm" variant="ghost" :disabled="submitting" @click="clear(true)"><X :size="14" />移除 {{ rejected.length }} 条</ButtonBase>
        </div>
        <p v-if="submitError" class="tmp-error" role="alert">{{ submitError }}</p>
        <div class="tmp-start">
          <span>预计请求 <strong>{{ selected.size * 3 }}</strong> 次</span>
          <ButtonBase class="tmp-submit" :disabled="disabled" @click="submit">
            <Loader v-if="submitting || pending" :size="15" /><Play v-else :size="15" />{{ submitting ? '提交中' : pending ? '检测中' : '开始检测' }}
          </ButtonBase>
        </div>
      </aside>
    </div>
    <section v-if="historyView || batch.length" class="tmp-card tmp-results" aria-labelledby="tmp-result-title">
      <div class="tmp-row">
        <h2 id="tmp-result-title">{{ historyView ? '临时检测历史' : pending ? '本轮进度' : '本轮结果' }}</h2>
        <ButtonBase v-if="historyView" variant="ghost" size="sm" :disabled="historyBusy" @click="loadHistory()">
          <RefreshCw :size="14" />刷新记录
        </ButtonBase>
        <span v-else class="tmp-totals" role="status">
          <CheckCircle2 v-if="!pending" :size="15" />已结束 {{ batch.length - pending }}/{{ batch.length }} 条 · {{ progress }}/{{ batch.length * 3 }} 次采样
        </span>
      </div>
      <p v-if="historyView" class="tmp-subline">{{ total }} 次线路检测 · 按开始时间倒序排列（北京时间）</p>
      <p v-else-if="skipped" class="tmp-subline">已跳过 {{ skipped }} 条正在检测的线路</p>
      <p v-if="historyView && historyError" class="tmp-error" role="alert">{{ historyError }}</p>
      <div v-if="!rows.length && !historyError" class="tmp-empty">{{ historyBusy ? '正在读取历史…' : '临时检测完成后，可在这里回查候选和探针' }}</div>
      <div v-for="r in rows" :key="r.id" class="tmp-result" :data-record="r.id">
        <span class="tmp-identity"><strong>{{ r.provider_name }} / {{ r.model }}</strong>
          <small v-if="r.started_at != null">{{ date.format(r.started_at * 1000) }}</small>
          <small v-if="r.performance || isRunning(r)" class="tmp-speed">{{ speed(r.performance).text }}</small>
        </span>
        <span class="tmp-signal" :data-signal="r.signal || r.state">{{ signals[r.signal || r.state] || '等待结果' }}</span>
        <span v-if="isRunning(r)" class="tmp-progress">
          <progress max="3" :value="r.progress || 0" :aria-label="r.provider_name+' '+r.model+' 采样进度'" />{{ r.progress || 0 }}/3
        </span>
        <span v-else class="tmp-match">
          <small v-if="r.candidate_label || r.candidate">最相近</small>{{ r.error || formatMatch(r) }}
        </span>
        <div class="tmp-actions">
          <ButtonBase v-if="historyView && !isRunning(r)" size="sm" variant="ghost" :disabled="locked || !routeIndex.get(r.target_id)?.available"
            :aria-label="'重新选择 '+r.provider_name+' '+r.model" @click="addFromHistory(r)"><RotateCcw :size="13" />重选</ButtonBase>
          <ButtonBase v-if="!isRunning(r)" size="sm" variant="outline" data-action="open-probe" :data-id="r.target_id" :data-run="r.id"
            :aria-label="'查看 '+r.provider_name+' '+r.model+' 的探针'">探针<ArrowUpRight :size="14" /></ButtonBase>
        </div>
      </div>
      <div v-if="historyView && pages > 1" class="tmp-pager">
        <ButtonBase size="sm" variant="outline" :disabled="!page || historyBusy" @click="loadHistory(page-1)"><ChevronLeft :size="14" />上一页</ButtonBase>
        <span>{{ page+1 }} / {{ pages }}</span>
        <ButtonBase size="sm" variant="outline" :disabled="page >= pages-1 || historyBusy" @click="loadHistory(page+1)">下一页<ChevronRight :size="14" /></ButtonBase>
      </div>
    </section>
  </section>
</template>
