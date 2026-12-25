<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { ButtonBase, Sparkline } from 'beui-vue'
import { Activity, ArrowUpRight, Check, ChevronDown, CircleHelp, CircleX, Clock3, Layers, TriangleAlert, WifiOff, Timer, Zap } from 'lucide-vue-next'
import SpeedCompare from './SpeedCompare.vue'
import Cadence, { nextRunText } from './Cadence.vue'

interface GroupHistory {
  id: string
  observations: number
  changes: number
  unavailable: number
  schedule: string
}
interface Timeline { groups: GroupHistory[]; provider: string; loading: boolean }
const props = defineProps<{ state: any }>()
const timeline = shallowRef<Timeline | undefined>(window.ledger?.getTimeline())
const expanded = ref(false)
const maxCards = 6
const icons: Record<string, typeof Check> = {
  consistent: Check, mismatch: TriangleAlert, failed: CircleX, interrupted: CircleX,
  insufficient: TriangleAlert, offline: WifiOff, queued: Clock3, running: Activity,
  stale: Clock3, pending: Clock3,
}
function syncTimeline(event: Event) {
  timeline.value = (event as CustomEvent<Timeline>).detail
}
onMounted(() => {
  window.addEventListener('ledger:timeline', syncTimeline)
  timeline.value = window.ledger?.getTimeline()
})
onBeforeUnmount(() => window.removeEventListener('ledger:timeline', syncTimeline))
function select(id: string) { window.ledger.selectTimeline(id) }

// The preview follows the latest result, independently of the timeline's zoom.
// Never connect scores across a model/configuration or scoring-engine change.
function recentScores(target: any): (number | null)[] {
  const history = (target.recent_observations ?? []).filter((o: any) => !['queued', 'running'].includes(o.state))
  const end = history.at(-1)
  if (!end || end.state !== 'complete' || end.config_revision !== target.config_revision) return []
  const values: (number | null)[] = []
  const context = JSON.stringify(end.probe_context)
  for (let i = history.length - 1; i >= 0 && values.length < 24; i--) {
    const row = history[i]
    if (row.config_revision !== end.config_revision || row.bank_source !== end.bank_source ||
        JSON.stringify(row.probe_context) !== context || (row.bank_commit && row.bank_commit !== end.bank_commit)) break
    const p = row.probability
    values.push(row.state === 'complete' && row.candidate && Number.isFinite(p) && p >= 0 && p <= 1 ? p : null)
  }
  return values.filter(p => p !== null).length >= 2 ? values.reverse() : []
}
const formatScore = (value: number) => (value * 100).toFixed(2) + '%'
const messages = {range: '从 {first} 到 {last}', missing:'暂无数据', up:'上升 {percent}%', down:'下降 {percent}%'}

function groupStatus(targets: any[], offline: number) {
  if (offline) return { signal: 'offline', label: offline + ' 条不可用' }
  const running = targets.filter(t => t.active_run).length
  if (running) return { signal: 'running', label: running + ' 条检测中' }
  const count = (signal: string) => targets.filter(t => t.signal === signal).length
  const mismatched = count('mismatch')
  if (mismatched) return { signal: 'mismatch', label: mismatched + ' 条疑似不一致' }
  const failed = count('failed') + count('interrupted')
  if (failed) return { signal: 'failed', label: failed + ' 条失败' }
  const pending = targets.length - count('consistent')
  return pending ? { signal: 'uncertain', label: pending + ' 条待确认' } : { signal: 'consistent', label: '全部一致' }
}

function singleResult(t: any, offline: number) {
  const run = t.active_run
  // A changed configuration or fingerprint bank invalidates the previous result.
  const valid = t.latest?.state === 'complete' && ['consistent', 'mismatch', 'uncertain', 'unlisted', 'stale'].includes(t.signal)
  const result = valid ? t.latest.result : null
  const candidate = result?.prediction_name || result?.prediction
  const rejected = ['reject', 'not_model'].includes(result?.decision)
  const prefix = t.signal === 'stale' ? '已过期' : rejected ? '未采纳' : run || offline ? '上轮' : ''
  const waiting = t.signal === 'pending' ? (run ? '等待本轮结果' : '等待新观测') : t.signal_label
  return {
    signal: offline ? 'offline' : run?.state || t.signal,
    label: offline ? '线路不可用' : run ? (run.state === 'queued' ? '排队中' : '检测中 ' + run.progress + '/3') : t.signal_label,
    prefix: candidate ? prefix : '',
    value: candidate || (run || offline ? waiting : t.model),
    score: candidate && result.probability != null ? (result.probability * 100).toFixed(2) + '%' : '',
  }
}

// Keep live summaries visible when the global timer is paused or history is loading.
const groups = computed(() => {
  const state = props.state
  const scheduled = new Map<string, any[]>()
  const providers = new Map<string, any>(state?.catalog.providers.map((p: any) => [p.id,p]))
  for (const t of state?.targets || []) {
    if (!t.enabled || t.auto_enabled === false || state.settings.provider_schedules?.[t.provider_id]?.auto_enabled === false) continue
    if (!scheduled.has(t.provider_id)) scheduled.set(t.provider_id, [])
    const provider = providers.get(t.provider_id)
    const offline = !state.catalog.router_ready || !provider?.active || !provider.models.some((m: any) => m.model === t.model)
    scheduled.get(t.provider_id)!.push({...t,offline})
  }
  return [...scheduled]
})
const hasRoutes = computed(() => props.state?.catalog.providers.some((p: any) => p.active && p.models.length))
const cards = computed(() => {
  const data = timeline.value
  const visible = expanded.value ? groups.value : groups.value.slice(0, maxCards)
  if (!expanded.value) {
    const selected = groups.value.findIndex(([id]) => id === data?.provider)
    if (selected >= maxCards) visible[maxCards - 1] = groups.value[selected]
  }
  return visible.map(([id, targets]) => {
    const name = targets[0].provider_name
    const history = data?.groups.find(g => g.id === id)
    const offline = targets.filter(t => t.offline).length
    const stats = history ? history.unavailable ? '历史暂不可用' : history.observations + ' 次观测 · ' + history.changes + ' 次可靠切换' : ''
    const timing = targets.length === 1 ? nextRunText(targets, !!offline) : ''
    const result = targets.length === 1 ? singleResult(targets[0], offline) : {
      ...groupStatus(targets, offline), prefix: '', value: targets.length + ' 个模型',
      score: !history ? '' : history.unavailable ? '历史不完整' : history.changes + ' 次可靠切换',
    }
    const series = targets.length === 1 && result.score ? recentScores(targets[0]) : []
    const trend = series.length ? '最近 ' + series.length + ' 轮首位候选匹配概率' : ''
    const title = ['定位 ' + name + ' 的时间线', stats, timing || history?.schedule, trend].filter(Boolean).join(' · ')
    const performance = targets.length === 1 ? window.LedgerSpeed.current(targets[0]) : null
    const speed = targets.length === 1 ? window.LedgerSpeed.format(performance) : null
    return { id, name, targets, offline, title, series, trend, speed, selected: id === data?.provider, ...result }
  })
})
</script>

<template>
  <div v-if="!cards.length" class="channel-overview-empty" role="status">
    <template v-if="!state || timeline?.loading">正在读取自动检测计划与观测…</template>
    <template v-else-if="hasRoutes">
      还没有自动检测计划。
      <ButtonBase variant="ghost" size="sm" class="text-button" data-action="automation">
        选择渠道和模型 <ArrowUpRight :size="14" aria-hidden="true" />
      </ButtonBase>
    </template>
    <template v-else>
      启动本机 Magpie，或直接连接自己的模型接口。
      <ButtonBase variant="ghost" size="sm" class="text-button" data-action="provider-add">
        添加供应商 <ArrowUpRight :size="14" aria-hidden="true" />
      </ButtonBase>
    </template>
  </div>
  <div v-else class="compare-channels">
    <div id="compare-grid" class="compare-grid" :data-count="cards.length">
      <ButtonBase v-for="card in cards" :key="card.id" variant="outline" :press-scale="0.99"
        class="channel-card" :class="{ 'is-selected': card.selected }" :aria-pressed="card.selected"
        :title="card.title" :data-signal="card.signal" @click="select(card.id)">
        <span class="channel-body">
          <span class="compare-name"><Layers :size="17" aria-hidden="true" /><strong>{{ card.name }}</strong></span>
          <span class="compare-badge" :class="'status-' + card.signal">
            <component :is="icons[card.signal] || CircleHelp" :size="14" aria-hidden="true" />{{ card.label }}
          </span>
          <span class="compare-result">
            <span class="result-identity">
              <span v-if="card.score && card.targets.length === 1" class="compare-score">{{ card.score }}</span>
              <span class="candidate-name"><small v-if="card.prefix">{{ card.prefix }} </small>{{ card.value }}</span>
              <small v-if="card.targets.length > 1 && card.score">{{ card.score }}</small>
            </span>
            <Sparkline v-if="card.series.length" :data="card.series" :label="card.trend" :messages="messages"
              :format-value="formatScore" variant="area" color="var(--wave)" :height="36" :stroke-width="1.8" />
          </span>
          <span v-if="card.speed" class="channel-speed" title="首字：收到第一段正文的耗时。输出：每秒生成 token 数，≈ 表示估算。检测结束后显示本轮中位数。">
            <span><Timer aria-hidden="true" :size="14" />首字 <b>{{ card.speed.latency }}</b></span>
            <span><Zap aria-hidden="true" :size="14" />输出 <b>{{ card.speed.speed }}</b></span>
          </span>
          <Cadence :targets="card.targets" :offline="!!card.offline" />
        </span>
      </ButtonBase>
    </div>
    <SpeedCompare :targets="groups.flatMap(group=>group[1])" />
    <ButtonBase v-if="groups.length > maxCards" class="compare-toggle" variant="ghost" size="sm"
      aria-controls="compare-grid" :aria-expanded="expanded" @click="expanded = !expanded">
      {{ expanded ? '收起渠道' : '展开全部 ' + groups.length + ' 个渠道' }}
      <ChevronDown :size="15" aria-hidden="true" />
    </ButtonBase>
  </div>
</template>
