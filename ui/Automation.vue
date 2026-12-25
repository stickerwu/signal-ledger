<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, shallowRef, toRaw, watch } from 'vue'
import { ButtonBase, Checkbox, Input, Select, Switch } from 'beui-vue'
import { ChevronDown, CircleHelp, RotateCcw, Save, Search } from 'lucide-vue-next'
import { draftFrom, filterRoutes, planRoutes, scheduleIssue, selectionState, toggleSelection } from './selection.mjs'
import Cadence from './Cadence.vue'
import ScheduleEditor from './ScheduleEditor.vue'

type Plan = ReturnType<typeof draftFrom>
type Schedule = Plan['schedules'][string]
type Route = {
  id: string; provider_id: string; provider_name: string; model: string; protocol: string
  available: boolean; saved: boolean; enabled?: boolean; auto_enabled?: boolean
}
const props = defineProps<{state: any; active: boolean}>()
const ledger = () => (window as typeof window & {ledger: {
  api(path: string, body: unknown): Promise<unknown>
  refresh(): Promise<void>
  toast(message: string): void
}}).ledger
const protocols: Record<string,string> = {responses: 'Responses', messages: 'Messages', chat: 'Chat Completions'}
const options = [{value:'all', label:'全部接口'}, ...Object.entries(protocols).map(([value,label]) => ({value,label}))]
const query = ref(''), protocol = ref('all'), onlyChosen = ref(false)
const busy = ref<'save' | 'toggle' | null>(null), error = ref('')
const expanded = reactive(new Map<string,boolean>())
const previous = new Map<string,Schedule>()
const draft = shallowRef<Plan>({ids:new Set(), schedules:{}, interval:30, parallel:1})
const baseline = shallowRef(draft.value)
const expectedIds = shallowRef<string[]>([])
const snapshot = computed<Plan | null>(() => {
  if (!props.state) return null
  const {targets, settings} = props.state
  // draftFrom clones the schedules. Vue proxies themselves cannot be structured-cloned.
  return draftFrom({targets, settings:{...settings, provider_schedules:toRaw(settings.provider_schedules)}})
})
function signature(plan: Plan) {
  return JSON.stringify([[...plan.ids].sort(), plan.interval, plan.parallel, Object.entries(plan.schedules).sort()])
}
const savedKey = computed(() => signature(baseline.value))
const serverKey = computed(() => snapshot.value && signature(snapshot.value))
const dirty = computed(() => signature(draft.value) !== savedKey.value)
const conflict = computed(() => dirty.value && !busy.value && !!snapshot.value && serverKey.value !== savedKey.value)
const conflictFields = computed(() => {
  const changed = []
  if (snapshot.value?.interval !== baseline.value.interval) changed.push('默认间隔')
  if (snapshot.value?.parallel !== baseline.value.parallel) changed.push('并行检测数量')
  return changed.join('和') || '检测计划'
})
function reset() {
  if (busy.value || !snapshot.value) return
  const plan = snapshot.value
  // Capture both concurrency guards from the same snapshot, including offline targets.
  const targets: Route[] = [...props.state.targets]
  expectedIds.value = targets.filter(t => plan.ids.has(t.id) && plan.schedules[t.provider_id]?.auto_enabled !== false).map(t => t.id)
  draft.value = baseline.value = plan
  previous.clear()
  error.value = ''
}
watch([serverKey, dirty], () => {
  if (!dirty.value && serverKey.value !== savedKey.value) reset()
}, {immediate:true})
function beforeUnload(event: BeforeUnloadEvent) {
  if (dirty.value) { event.preventDefault(); event.returnValue = '' }
}
onMounted(() => window.addEventListener('beforeunload', beforeUnload))
onBeforeUnmount(() => window.removeEventListener('beforeunload', beforeUnload))

const routes = computed<Route[]>(() => props.state ? planRoutes(props.state) : [])
const available = computed(() => routes.value.filter(r => r.available))
const chosen = computed(() => available.value.filter(r => draft.value.ids.has(r.id)))
const offlineCount = computed(() => draft.value.ids.size - chosen.value.length)
// An unsaved provider can disappear while a draft is open. Neither its route
// nor its new schedule is accepted by the server once it leaves the catalog.
const orphanPolicies = computed(() => {
  const known = new Set(props.state.catalog.providers.map((p: {id:string}) => p.id))
  for (const row of routes.value) known.add(row.provider_id)
  return Object.keys(draft.value.schedules).filter(id => !known.has(id) && !baseline.value.schedules[id])
})
const paused = computed(() => chosen.value.filter(r => draft.value.schedules[r.provider_id]?.auto_enabled === false))
const effective = computed(() => chosen.value.filter(r => draft.value.schedules[r.provider_id]?.auto_enabled !== false))
const channelCount = computed(() => new Set(effective.value.map(r => r.provider_id)).size)
const visible = computed<Route[]>(() => filterRoutes(routes.value, query.value, protocol.value)
  .filter((r: Route) => (!onlyChosen.value && r.available) || draft.value.ids.has(r.id)))
const selectable = computed(() => visible.value.filter(r => r.available))
const selection = computed(() => selectionState(draft.value.ids, selectable.value))
const filtered = computed(() => !!query.value.trim() || protocol.value !== 'all' || onlyChosen.value)
watch([query,protocol,onlyChosen], () => expanded.clear(), {flush:'sync'})
const groups = computed(() => {
  const byChannel = new Map<string,Route[]>()
  const saved = new Set<string>()
  for (const row of routes.value) if (baseline.value.ids.has(row.id)) saved.add(row.provider_id)
  for (const row of visible.value) {
    if (!byChannel.has(row.provider_id)) byChannel.set(row.provider_id, [])
    byChannel.get(row.provider_id)!.push(row)
  }
  return [...byChannel].map(([id,items]) => {
    const provider = props.state.catalog.providers.find((p: {id:string}) => p.id === id)
    const all = available.value.filter(r => r.provider_id === id)
    const matches = items.filter(r => r.available)
    const count = all.filter(r => draft.value.ids.has(r.id)).length
    const config = draft.value.schedules[id] || {}
    return {id, name:items[0].provider_name, items, matches, count, total:all.length, config,
      source:id.startsWith('custom:') ? '自定义供应商' : provider?.dynamic ? '由 Magpie 分配渠道' : '',
      open:expanded.get(id) ?? (filtered.value || !saved.size || saved.has(id) || count > 0),
      selection:selectionState(draft.value.ids, matches)}
  }).sort((a,b) => Number(saved.has(b.id)) - Number(saved.has(a.id)))
})
function patch(values: Partial<Plan>) {
  if (busy.value) return
  draft.value = {...draft.value, ...values}
  error.value = ''
}
function select(rows: Route[], checked: boolean, replace = false) {
  patch({ids:toggleSelection(replace ? new Set() : draft.value.ids, rows, checked)})
}
function removeOffline() {
  const schedules = {...draft.value.schedules}
  for (const id of orphanPolicies.value) {
    delete schedules[id]
    previous.delete(id)
  }
  patch({ids:new Set(chosen.value.map(r => r.id)), schedules})
}
function schedule(id: string, values: Schedule) {
  const old = draft.value.schedules[id]
  if (values.adaptive === null && old?.adaptive) previous.set(id, old)
  patch({schedules:{...draft.value.schedules, [id]:{...old, ...values}}})
}
function resumeSelected() {
  const schedules = {...draft.value.schedules}
  for (const {provider_id:id} of paused.value) schedules[id] = {...schedules[id], auto_enabled:true}
  patch({schedules})
}
const issue = computed(() => scheduleIssue(draft.value.schedules))
const issueRoute = computed(() => issue.value && routes.value.find(r =>
  r.provider_id === issue.value?.id && (r.available || draft.value.ids.has(r.id))))
function resetPolicy(id: string) {
  const schedules = {...draft.value.schedules}
  if (baseline.value.schedules[id]) schedules[id] = baseline.value.schedules[id]
  else delete schedules[id]
  previous.delete(id)
  patch({schedules})
}
async function revealIssue() {
  if (!issue.value) return
  const id = issue.value.id
  query.value = ''
  protocol.value = 'all'
  onlyChosen.value = false
  expanded.set(id,true)
  await nextTick()
  const input = document.querySelector<HTMLInputElement>('.automation-page .schedule-editor input[aria-invalid=true]')
  input?.scrollIntoView({block:'center'})
  input?.focus({preventScroll:true})
}
const invalidInterval = computed(() => !Number.isInteger(draft.value.interval) || draft.value.interval < 5 || draft.value.interval > 1440)
const invalidParallel = computed(() => !Number.isInteger(draft.value.parallel) || draft.value.parallel < 1 || draft.value.parallel > 8)
const canSave = computed(() => dirty.value && !busy.value && !conflict.value && !offlineCount.value && !orphanPolicies.value.length &&
  !invalidInterval.value && !invalidParallel.value && !issue.value)
const enabled = computed(() => !!props.state?.settings.auto_enabled)
const canToggle = computed(() => !busy.value && (enabled.value || (!dirty.value && effective.value.length > 0 && !offlineCount.value)))
const globalHint = computed(() => {
  if (enabled.value) return '按已保存的计划运行。暂停后，当前轮仍会完成。'
  if (dirty.value) return '请先保存修改，再开启自动检测。'
  if (offlineCount.value) return '有已选线路离线，移除或恢复后可开启。'
  return effective.value.length ? '当前已暂停，保存计划不会自动开启。' : '请先选择模型，开启渠道并保存计划。'
})
// Save the draft atomically. Pausing the scheduler is a separate action and
// must not write unsaved selections, policies or default intervals.
async function submit(operation: 'toggle' | 'save') {
  const save = operation === 'save'
  if (!props.state || !(save ? canSave.value : canToggle.value)) return
  busy.value = operation
  error.value = ''
  const plan = draft.value
  const currentEnabled = enabled.value
  const start = !currentEnabled
  const guards = {expected_plan:expectedIds.value, expected_schedules:baseline.value.schedules}
  try {
    if (save) {
      const scheduled = effective.value.map(r => r.id)
      await ledger().api('/api/automation', {...guards,
        expected_settings:{interval_minutes:baseline.value.interval, parallel_targets:baseline.value.parallel},
        target_ids:[...plan.ids], interval_minutes:plan.interval,
        parallel_targets:plan.parallel, provider_schedules:plan.schedules})
      expectedIds.value = scheduled
      baseline.value = plan
      previous.clear()
    } else {
      await ledger().api('/api/settings', {auto_enabled:start, expected_settings:{auto_enabled:currentEnabled}, ...(start ? guards : {})})
    }
    await ledger().refresh()
    await nextTick()
    ledger().toast(save ? '自动检测计划已保存，总开关状态保持不变' : start ? '已按保存的计划开启自动检测' : '已暂停自动检测，当前轮继续完成')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '操作未完成，请稍后重试。'
  } finally {
    busy.value = null
    if (!save && !dirty.value && serverKey.value !== savedKey.value) reset()
  }
}
</script>

<template>
  <section v-if="active && !state" class="plan-loading" role="status">正在读取可用线路…</section>
  <section v-else-if="active" class="automation-workspace automation-page" aria-labelledby="plan-title">
    <header class="plan-heading">
      <div>
        <h1 id="plan-title">自动检测计划</h1>
        <p role="status">已选 {{ draft.ids.size }} 条 · {{ channelCount }} 个渠道的 {{ effective.length }} 条线路参与计划 · 每轮最多 {{ effective.length * 3 }} 次请求</p>
      </div>
      <div class="plan-actions">
        <span class="plan-save-state" :class="{'is-dirty':dirty}" role="status">{{ dirty ? '未保存' : '已保存' }}</span>
        <ButtonBase v-if="dirty" variant="outline" size="sm" :disabled="!!busy" @click="reset"><RotateCcw :size="14" />撤销修改</ButtonBase>
        <ButtonBase size="sm" :disabled="!canSave" @click="submit('save')"><Save :size="15" />{{ busy === 'save' ? '正在保存…' : '保存检测计划' }}</ButtonBase>
      </div>
    </header>
    <div class="plan-defaults">
      <div class="plan-master">
        <Switch :checked="enabled" :disabled="!canToggle" aria-label="自动检测总开关" @update:checked="submit('toggle')" />
        <div><b>{{ enabled ? '自动检测已开启' : '自动检测已暂停' }}</b><small>{{ globalHint }}</small></div>
      </div>
      <span class="plan-number">默认间隔
        <Input type="number" inputmode="numeric" required min="5" max="1440" :disabled="!!busy" aria-label="默认检测间隔分钟"
          :model-value="String(draft.interval || '')" :error="invalidInterval" @update:model-value="patch({interval:Number($event)})" />分钟
      </span>
      <span class="plan-number">并行检测
        <Input type="number" inputmode="numeric" required min="1" max="8" :disabled="!!busy" aria-label="计划并行检测数量"
          :model-value="String(draft.parallel || '')" :error="invalidParallel" @update:model-value="patch({parallel:Number($event)})" />条
      </span>
      <details class="plan-policy-note">
        <summary><CircleHelp :size="14" />策略说明</summary>
        每条线路每轮顺序发送 3 条探针，从该轮结束后开始计时。固定间隔留空时沿用默认间隔。
        动态策略仅统计自动检测：一次可靠的疑似不一致会缩短间隔，连续一致达到设定次数后恢复。失败和不确定会打断连续计数，不触发加速。
      </details>
    </div>
    <p v-if="conflict" class="plan-error" role="alert">其他页面已修改{{ conflictFields }}。当前草稿已保留，请撤销修改后重新核对。</p>
    <p v-if="invalidInterval || invalidParallel" class="plan-error" role="alert">默认间隔应为 5 至 1440 分钟，并行检测数量应为 1 至 8 条，均需填写整数。</p>
    <p v-if="issue" id="plan-policy-error" class="plan-error" role="alert">
      {{ issueRoute?.provider_name || issue.id }} · {{ issue.message }}
      <ButtonBase variant="ghost" size="sm" :disabled="!!busy" @click="issueRoute ? revealIssue() : resetPolicy(issue.id)">
        {{ issueRoute ? '定位并修改' : '撤销此离线渠道的策略修改' }}
      </ButtonBase>
    </p>
    <p v-if="paused.length" class="plan-error plan-notice" role="status">
      {{ paused.length }} 条已选线路的渠道定时已关闭，将不参与自动检测。
      <ButtonBase variant="ghost" size="sm" :disabled="!!busy" @click="resumeSelected">开启所选渠道</ButtonBase>
    </p>
    <p v-if="offlineCount || orphanPolicies.length" class="plan-error" role="alert">
      <span v-if="offlineCount">{{ offlineCount }} 条已选线路暂不可用。移除选择会保留历史。</span>
      <span v-if="orphanPolicies.length">{{ orphanPolicies.length }} 个新增渠道已离线，移除时会撤销其策略修改。</span>
      <ButtonBase variant="ghost" size="sm" :disabled="!!busy" @click="removeOffline">移除离线选择</ButtonBase>
    </p>
    <p v-if="error" class="plan-error" role="alert">{{ error }}</p>

    <div class="plan-controls">
      <Input v-model="query" type="search" class="plan-query" placeholder="搜索渠道名或模型 ID" aria-label="搜索自动检测渠道或模型">
        <template #leftIcon><Search :size="16" /></template>
      </Input>
      <Select v-model="protocol" class="plan-protocol" label="按接口筛选模型" :options="options" />
      <Checkbox v-model="onlyChosen" class="plan-only" label="只看已选" />
    </div>
    <div class="plan-selection-bar">
      <div>
        <Checkbox aria-label="选择当前筛选的全部模型" :model-value="selection === 'all'" :indeterminate="selection === 'partial'"
          :disabled="!!busy || !selectable.length" @update:model-value="select(selectable, $event)" />
        <span role="status">匹配 {{ selectable.length }} 条可用线路</span>
      </div>
      <div>
        <ButtonBase size="sm" variant="ghost" :disabled="!!busy || !selectable.length || selection === 'all'" @click="select(selectable, true)">追加匹配</ButtonBase>
        <ButtonBase size="sm" variant="ghost" :disabled="!!busy || !selectable.length || onlyChosen" title="用匹配的可用线路替换当前选择，保存后生效" @click="select(selectable, true, true)">仅选匹配</ButtonBase>
        <ButtonBase size="sm" variant="ghost" :disabled="!!busy || !visible.some(r => draft.ids.has(r.id))" @click="select(visible, false)">取消匹配</ButtonBase>
      </div>
    </div>
    <div class="plan-channel-list" :aria-busy="!!busy">
      <section v-for="group in groups" :key="group.id" class="plan-channel">
        <header>
          <Checkbox :aria-label="'选择渠道 ' + group.name + ' 当前筛选的模型'" :model-value="group.selection === 'all'"
            :indeterminate="group.selection === 'partial'" :disabled="!!busy || !group.matches.length"
            @update:model-value="select(group.matches, $event)" />
          <ButtonBase variant="ghost" class="channel-expander" :press-scale="1" :aria-expanded="group.open"
            :aria-label="(group.open ? '折叠' : '展开') + '渠道 ' + group.name" @click="expanded.set(group.id, !group.open)">
            <ChevronDown :size="15" :class="{rotated:!group.open}" />
            <b>{{ group.name }}</b>
            <small>{{ group.count }} / {{ group.total }} 已选择{{ group.source ? ' · ' + group.source : '' }}</small>
          </ButtonBase>
          <div class="plan-channel-policy">
            <span v-if="group.count && !group.open">{{ group.config.adaptive ? '动态' : '固定' }} · {{ group.config.interval_minutes ?? draft.interval }} 分钟</span>
            <Switch :aria-label="group.name + ' 定时计划'" label="定时" :checked="group.count > 0 && group.config.auto_enabled !== false"
              :disabled="!!busy || !group.count || !group.matches.length" @update:checked="schedule(group.id, {auto_enabled:$event})" />
          </div>
        </header>
        <template v-if="group.open">
          <ScheduleEditor v-if="group.count || issue?.id === group.id" :name="group.name" :config="group.config"
            :previous="previous.get(group.id) || baseline.schedules[group.id]" :interval="draft.interval" :disabled="!!busy"
            :issue="issue?.id === group.id ? issue : null" @change="schedule(group.id, $event)" />
          <div class="plan-model-grid">
            <Checkbox v-for="r in group.items" :key="r.id" class="plan-model" :class="{chosen:draft.ids.has(r.id), unavailable:!r.available}"
              :aria-label="'自动检测 ' + group.name + ' / ' + r.model" :model-value="draft.ids.has(r.id)" :disabled="!!busy || (!r.available && !draft.ids.has(r.id))"
              @update:model-value="select([r], $event)">
              <b>{{ r.model }}</b>
              <small>{{ r.available ? protocols[r.protocol] || '目录接口' : '当前不可用 · 保留历史' }}{{ !r.saved && draft.ids.has(r.id) ? ' · 保存后添加' : '' }}</small>
              <span v-if="r.available && r.enabled && r.auto_enabled !== false && draft.ids.has(r.id)" class="plan-current">当前：<Cadence :targets="[r]" /></span>
            </Checkbox>
          </div>
        </template>
      </section>
      <div v-if="!groups.length" class="plan-empty">
        <Search :size="22" />
        <template v-if="available.length">
          <b>{{ onlyChosen && !draft.ids.size ? '尚未选择模型' : '没有匹配的模型' }}</b>
          <ButtonBase variant="outline" size="sm" @click="query = ''; protocol = 'all'; onlyChosen = false">清除筛选</ButtonBase>
        </template>
        <template v-else>
          <b>暂无可用的模型</b><span>可以启动本机 Magpie，或手动添加供应商。</span>
          <ButtonBase variant="outline" size="sm" data-action="provider-add">添加供应商</ButtonBase>
        </template>
      </div>
    </div>
    <p class="plan-bottom-note">取消选择会保留历史记录，仍可临时检测。</p>
  </section>
</template>
