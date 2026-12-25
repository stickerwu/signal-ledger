<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, toRaw, watch } from 'vue'
import { ButtonBase, Input, Switch, Tabs, TabsList, TabsTrigger } from 'beui-vue'
import { ArrowUpRight, CircleHelp, Database, RefreshCw, RotateCcw, Save } from 'lucide-vue-next'
import ScheduleEditor from './ScheduleEditor.vue'
import { draftFrom, scheduleIssue } from './selection.mjs'
import { useClickSounds } from './sounds'

type Schedule = ReturnType<typeof draftFrom>['schedules'][string]
type Row = { id:string; name:string; selected:number; count:number }
type Bank = { name?:string; models:string[]; commit?:string; update?:{
  last_checked?:number; state?:string; message?:string; rollback_available?:boolean
} }
type Draft = {
  auto_enabled:boolean; interval_minutes:number; parallel_targets:number; sound_enabled:boolean
  bank_auto:Record<string,boolean>; provider_schedules:Record<string,Schedule>
}
const props = defineProps<{state:any; active:boolean}>()
const tabs = {general:'常规',channels:'渠道计划',banks:'指纹库',about:'关于与更新'}
type Tab = keyof typeof tabs
const tab = ref<Tab>('general')
const form = ref<HTMLFormElement>()
const saving = ref(false), error = ref('')
const remembered = new Map<string,{fixed?:number|null; dynamic?:Schedule}>()
const bankNames: Record<string,string> = {modeltrace:'ModelTrace', 'lm-detector':'LM Detector'}
const banks = computed<Record<string,Bank>>(() => props.state?.banks ?? (props.state?.bank ? {modeltrace:props.state.bank} : {}))
const checkedTime = new Intl.DateTimeFormat('zh-CN', {timeZone:'Asia/Shanghai', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hourCycle:'h23'})

// Freeze the plan and its concurrency guards together while any field is being edited.
function snapshot() {
  const settings = props.state.settings
  const rows = new Map<string,Row>()
  for (const t of props.state.targets) {
    const row = rows.get(t.provider_id) ?? {id:t.provider_id, name:t.provider_name, selected:0, count:0}
    if (t.enabled && t.auto_enabled !== false) row.selected++
    row.count++
    rows.set(row.id, row)
  }
  const values: Draft = {auto_enabled:settings.auto_enabled, interval_minutes:settings.interval_minutes, sound_enabled:settings.sound_enabled !== false,
    parallel_targets:settings.parallel_targets ?? 2, provider_schedules:structuredClone(toRaw(settings.provider_schedules ?? {})),
    bank_auto:Object.fromEntries(Object.keys(banks.value).map(id => [id,settings.bank_auto?.[id] !== false]))}
  const enabled = (r:Row) => r.selected > 0 && values.provider_schedules[r.id]?.auto_enabled !== false
  return {values, plan:window.ledger.planIds(), rows:[...rows.values()].sort((a,b) => Number(enabled(b))-Number(enabled(a)))}
}
const latest = computed(() => props.state ? snapshot() : null)
const serverKey = computed(() => JSON.stringify(latest.value))
const savedKey = ref('')
const baseline = shallowRef<ReturnType<typeof snapshot> | null>(null)
const draft = ref<Draft>({auto_enabled:false, interval_minutes:30, parallel_targets:2, sound_enabled:true, provider_schedules:{}, bank_auto:{}})
function reset() {
  if (!latest.value || saving.value) return
  savedKey.value = serverKey.value
  baseline.value = latest.value
  draft.value = structuredClone(latest.value.values)
  remembered.clear()
  error.value = ''
}
const changes = computed(() => {
  const saved = baseline.value?.values, patch:Partial<Draft> = {}
  if (!saved) return patch
  const values = draft.value
  if (saved.auto_enabled !== values.auto_enabled) patch.auto_enabled = values.auto_enabled
  if (saved.interval_minutes !== values.interval_minutes) patch.interval_minutes = values.interval_minutes
  if (saved.parallel_targets !== values.parallel_targets) patch.parallel_targets = values.parallel_targets
  if (saved.sound_enabled !== values.sound_enabled) patch.sound_enabled = values.sound_enabled
  for (const [id, auto] of Object.entries(values.bank_auto)) {
    if (saved.bank_auto[id] !== auto) (patch.bank_auto ??= {})[id] = auto
  }
  for (const [id, config] of Object.entries(values.provider_schedules)) {
    const old = saved.provider_schedules[id] ?? {}
    if ((old.auto_enabled !== false) === (config.auto_enabled !== false) &&
        (old.interval_minutes ?? null) === (config.interval_minutes ?? null) &&
        old.adaptive?.alert_minutes === config.adaptive?.alert_minutes &&
        old.adaptive?.recovery_count === config.adaptive?.recovery_count) continue
    const next:Schedule = {auto_enabled:config.auto_enabled !== false, interval_minutes:config.interval_minutes ?? null}
    if (config.adaptive || old.adaptive) next.adaptive = toRaw(config.adaptive) ?? null
    patch.provider_schedules ??= {}
    patch.provider_schedules[id] = next
  }
  return patch
})
const dirty = computed(() => Object.keys(changes.value).length > 0)
// The settings page stays mounted across navigation, so an unsaved change can be previewed anywhere.
useClickSounds(() => changes.value.sound_enabled ?? (dirty.value ? latest.value?.values : baseline.value?.values)?.sound_enabled ?? false)
const changedElsewhere = computed(() => dirty.value && serverKey.value !== savedKey.value)
// Guard only the fields this draft writes. The server compares the same original
// values under its settings lock, including changes made after the last poll.
const fieldGuard = computed(() => {
  const original = baseline.value?.values, current = latest.value?.values
  const expected:Record<string,boolean|number|Record<string,boolean>> = {}
  const conflicts:string[] = []
  if (original && current) {
    const names = {auto_enabled:'自动检测总开关', interval_minutes:'默认检测间隔', parallel_targets:'并行检测数量', sound_enabled:'点击音效'}
    for (const key of Object.keys(names) as (keyof typeof names)[]) {
      if (!(key in changes.value)) continue
      expected[key] = original[key]
      if (current[key] !== original[key]) conflicts.push(names[key])
    }
    const flags:Record<string,boolean> = {}
    for (const id of Object.keys(changes.value.bank_auto ?? {})) {
      flags[id] = original.bank_auto[id]
      if (current.bank_auto[id] !== flags[id]) conflicts.push((bankNames[id] ?? id)+' 自动更新')
    }
    if (Object.keys(flags).length) expected.bank_auto = flags
  }
  return {guard:Object.keys(expected).length ? {expected_settings:expected} : {}, conflicts}
})
watch([serverKey, dirty], ([key, edited]) => {
  if (!edited && key !== savedKey.value) reset()
}, {immediate:true})
function schedule(id:string, patch:Schedule) {
  const configs = draft.value.provider_schedules, old = configs[id] ?? {}
  const cache = remembered.get(id) ?? {}
  if ('adaptive' in patch && !!old.adaptive !== !!patch.adaptive) {
    if (patch.adaptive) {
      cache.fixed = old.interval_minutes ?? null
      if (cache.dynamic) patch.interval_minutes = cache.dynamic.interval_minutes
    } else {
      cache.dynamic = old
      if (cache.fixed !== undefined) patch.interval_minutes = cache.fixed
    }
    remembered.set(id, cache)
  }
  configs[id] = {...old,...patch}
}
const issue = computed(() => scheduleIssue(draft.value.provider_schedules))
const valid = (n:number,min:number,max:number) => Number.isInteger(n) && n >= min && n <= max
const intervalInvalid = computed(() => !valid(draft.value.interval_minutes,5,1440))
const parallelInvalid = computed(() => !valid(draft.value.parallel_targets,1,8))
async function save() {
  if (saving.value || !baseline.value || !latest.value || !dirty.value || fieldGuard.value.conflicts.length) return
  // Validate in document order and reveal the first invalid tab before moving focus.
  const invalid = form.value?.querySelector<HTMLInputElement>('input:invalid, input[aria-invalid=true]')
  if (invalid) {
    tab.value = invalid.closest<HTMLElement>('[data-settings-panel]')!.dataset.settingsPanel as Tab
    await nextTick()
    invalid.focus()
    return
  }
  if (intervalInvalid.value || parallelInvalid.value || issue.value) return
  error.value = ''
  saving.value = true
  const original = baseline.value
  try {
    const soundOnly = 'sound_enabled' in changes.value && Object.keys(changes.value).length === 1
    const planGuard = soundOnly ? {} : {expected_plan:original.plan, expected_schedules:original.values.provider_schedules}
    const result = await window.ledger.api('/api/settings', {...planGuard, ...fieldGuard.value.guard, ...changes.value})
    const before = props.state
    await window.ledger.refresh()
    await nextTick()
    // The POST returns the committed snapshot, even if the subsequent poll was interrupted.
    const saved:Draft = {...original.values, ...changes.value,
      bank_auto:{...original.values.bank_auto,...(result?.bank_auto ?? changes.value.bank_auto)},
      provider_schedules:result?.provider_schedules ?? {...original.values.provider_schedules,...changes.value.provider_schedules}}
    baseline.value = latest.value && props.state !== before ? latest.value : {...original, values:saved}
    savedKey.value = serverKey.value
    draft.value = structuredClone(baseline.value.values)
    remembered.clear()
    window.ledger.toast('检测设置已保存')
  } catch (e) {
    error.value = (e as Error)?.message || '设置未保存，请重试。'
  } finally { saving.value = false }
}
function select(name:string) {
  tab.value = Object.hasOwn(tabs,name) ? name as Tab : 'general'
}
async function jump(event:Event) {
  const {tab:name,provider} = (event as CustomEvent).detail ?? {}
  select(name)
  await nextTick()
  if (!props.active) return
  const row = provider && Array.from(form.value?.querySelectorAll<HTMLElement>('[data-schedule-provider]') ?? [])
    .find(r => r.dataset.scheduleProvider === provider)
  const field = row ? row.querySelector('input') : document.getElementById('settings-tab-'+tab.value)
  field?.focus({preventScroll:true})
  field?.scrollIntoView({block:'nearest'})
}
watch(() => props.active && tab.value === 'about', (visible,wasVisible) => {
  if (wasVisible && !visible) window.dispatchEvent(new CustomEvent('ledger:leave-update'))
})
function beforeUnload(event:BeforeUnloadEvent) {
  if (dirty.value) { event.preventDefault(); event.returnValue = '' }
}
onMounted(() => {
  window.addEventListener('ledger:settings',jump)
  window.addEventListener('beforeunload',beforeUnload)
})
onBeforeUnmount(() => {
  window.removeEventListener('ledger:settings',jump)
  window.removeEventListener('beforeunload',beforeUnload)
})
</script>

<template>
  <form v-show="active" id="settings-form" ref="form" class="settings-page" aria-labelledby="settings-title" novalidate @submit.prevent="save">
    <header class="prefs-heading">
      <div><h1 id="settings-title">系统设置</h1><p>管理检测频率、渠道策略与更新偏好。</p></div>
      <div class="prefs-actions">
        <span role="status" :class="{'is-dirty':dirty}">{{ !state ? '正在读取…' : dirty ? '未保存' : '已保存' }}</span>
        <ButtonBase v-if="dirty" id="settings-discard" variant="outline" size="sm" :disabled="saving" @click="reset"><RotateCcw :size="14" />{{ fieldGuard.conflicts.length ? '重载设置' : '撤销修改' }}</ButtonBase>
        <ButtonBase id="settings-save" type="submit" size="sm" :disabled="!dirty || saving || !state || !!fieldGuard.conflicts.length"><Save :size="15" />{{ saving ? '正在保存…' : '保存设置' }}</ButtonBase>
      </div>
    </header>
    <div v-show="!!state" class="prefs-card">
      <Tabs :model-value="tab" variant="underline" @value-change="select">
        <TabsList id="settings-tabs" aria-label="检测设置分类">
          <TabsTrigger v-for="(label,name) in tabs" :id="'settings-tab-'+name" :key="name" :value="name" :aria-controls="'settings-panel-'+name">{{ label }}</TabsTrigger>
        </TabsList>
      </Tabs>
      <p v-if="fieldGuard.conflicts.length && !saving" id="settings-error" role="alert">其他页面已修改{{ fieldGuard.conflicts.join('、') }}。草稿已保留，请重载设置后再编辑。重载会丢弃当前修改。</p>
      <p v-else-if="error" id="settings-error" role="alert">{{ error }}</p>
      <p v-else-if="changedElsewhere && !saving" class="prefs-warning" role="status">其他页面已修改计划或设置。草稿已保留，撤销修改可载入最新设置。</p>
      <section v-show="tab==='general'" id="settings-panel-general" data-settings-panel="general" role="tabpanel" aria-labelledby="settings-tab-general" tabindex="0">
        <div class="prefs-row">
          <div><label for="auto-enabled">自动检测总开关</label><p>按已保存的计划运行。暂停后，正在进行的检测仍会完成。</p></div>
          <Switch id="auto-enabled" v-model:checked="draft.auto_enabled" :disabled="saving" aria-label="启用已选择模型的自动检测" />
        </div>
        <div class="prefs-row">
          <div><label for="interval">默认检测间隔</label><p id="interval-help">5–1440 分钟，从每个模型上一轮结束后计时。已单独设定间隔的渠道除外。</p></div>
          <div class="prefs-value"><Input id="interval" type="number" inputmode="numeric" min="5" max="1440" required aria-describedby="interval-help"
            :disabled="saving" :model-value="String(draft.interval_minutes || '')" :error="intervalInvalid" @update:model-value="draft.interval_minutes = Number($event)" />分钟</div>
        </div>
        <div class="prefs-row">
          <div><label for="parallel-targets">并行检测数量</label><p id="parallel-help">允许 1–8 条线路同时检测，超出的线路依次排队。调低数量不会中断当前轮。</p></div>
          <div class="prefs-value"><Input id="parallel-targets" type="number" inputmode="numeric" min="1" max="8" required aria-describedby="parallel-help"
            :disabled="saving" :model-value="String(draft.parallel_targets || '')" :error="parallelInvalid" @update:model-value="draft.parallel_targets = Number($event)" />条</div>
        </div>
        <p class="prefs-note"><CircleHelp :size="15" />每条线路每轮按顺序发送 3 条探针。检测模型与各渠道策略可在自动检测页统一调整。</p>
        <div class="prefs-row">
          <div><label for="sound-enabled">点击音效</label><p id="sound-help">点击按钮或切换开关时播放轻音，后台检测保持静音。切换可试听，保存后记住偏好。</p></div>
          <Switch id="sound-enabled" v-model:checked="draft.sound_enabled" :disabled="saving" aria-label="点击音效" aria-describedby="sound-help" />
        </div>
      </section>
      <section v-show="tab==='channels'" id="settings-panel-channels" data-settings-panel="channels" role="tabpanel" aria-labelledby="settings-tab-channels" tabindex="0">
        <div class="prefs-row">
          <p>固定间隔留空时沿用默认值。动态策略对每个模型单独计数，可靠的疑似不一致会触发复检，连续一致达到设定次数后恢复。</p>
          <ButtonBase size="sm" variant="outline" data-action="automation">选择模型<ArrowUpRight :size="14" /></ButtonBase>
        </div>
        <div v-for="channel in baseline?.rows" :key="channel.id" class="prefs-channel" :data-schedule-provider="channel.id">
          <div class="prefs-row">
            <div><b>{{ channel.name }}</b><small>已选 {{ channel.selected }} / {{ channel.count }} 个模型</small></div>
            <Switch label="自动检测" :aria-label="channel.name + ' 自动检测'" :disabled="saving"
              :checked="draft.provider_schedules[channel.id]?.auto_enabled !== false" @update:checked="schedule(channel.id,{auto_enabled:$event})" />
          </div>
          <ScheduleEditor :name="channel.name" :config="draft.provider_schedules[channel.id] || {}" :interval="draft.interval_minutes"
            :previous="remembered.get(channel.id)?.dynamic" :disabled="saving" :issue="issue?.id === channel.id ? issue : null"
            @change="schedule(channel.id,$event)" />
        </div>
        <p v-if="!baseline?.rows.length" class="prefs-note">暂无渠道。先在自动检测页选择要观测的模型。</p>
      </section>
      <section v-show="tab==='banks'" id="settings-panel-banks" data-settings-panel="banks" role="tabpanel" aria-labelledby="settings-tab-banks" tabindex="0">
        <p class="prefs-note"><CircleHelp :size="15" />开启自动更新后，每 24 小时检查一次，只启用通过兼容性与评分校验的数据。开关需保存，手动检查和回退立即执行。</p>
        <div class="prefs-banks">
          <article v-for="(bank,id) in banks" :key="id" class="prefs-bank" :aria-label="(bank.name || bankNames[id])+' 指纹库'">
            <header><Database :size="16" /><h2>{{ bank.name || bankNames[id] }}</h2>
              <Switch :id="'bank-auto-'+id" v-model:checked="draft.bank_auto[id]" label="自动更新" :disabled="saving" :aria-label="'自动更新 '+bankNames[id]" />
            </header>
            <p>{{ bank.models.length }} 类<span v-if="bank.commit"> · 版本 {{ bank.commit.slice(0,7) }}</span></p>
            <p :class="{'is-error': bank.update?.state === 'error'}">{{ bank.update?.message || '尚未检查' }}<span v-if="bank.update?.last_checked"> · {{ checkedTime.format(bank.update.last_checked * 1000) }}</span></p>
            <footer>
              <ButtonBase data-action="bank-check" :data-bank-source="id" size="sm" variant="outline" :aria-label="'检查更新 '+bankNames[id]" :disabled="bank.update?.state==='checking'"><RefreshCw :size="14" />{{ bank.update?.state==='checking' ? '检查中…' : '检查更新' }}</ButtonBase>
              <ButtonBase data-action="bank-rollback" :data-bank-source="id" size="sm" variant="ghost" :aria-label="'回退 '+bankNames[id]" :disabled="bank.update?.state==='checking' || !bank.update?.rollback_available">回退上一版</ButtonBase>
            </footer>
          </article>
        </div>
      </section>
      <section v-show="tab==='about'" id="settings-panel-about" data-settings-panel="about" role="tabpanel" aria-labelledby="settings-tab-about" tabindex="0">
        <!-- Native update code owns this node, including its hidden state. Keep it mounted across tab changes. -->
        <div id="app-update-panel" hidden></div>
        <h2>如何理解观测结果</h2>
        <dl class="prefs-definitions">
          <div><dt>判定规则</dt><dd>3 条探针全部有效、指纹库采纳且候选概率达到 90% 才与预期比较。ModelTrace 额外估计库外概率。未收录时仅显示近似候选，分组候选不能区分组内型号。匹配度不能证明模型身份。</dd></div>
          <div><dt>异常与恢复</dt><dd>连续两轮可靠的疑似不一致会记录异常。固定策略在下次一致时恢复；动态策略在连续一致达到设定次数后恢复，失败或不确定会打断连续计数。</dd></div>
          <div><dt>运行条件</dt><dd>本机服务运行期间按计划检测。退出应用、电脑休眠或线路不可用时，检测可能中断。超过两倍检测间隔的旧结果标为过期。</dd></div>
        </dl>
      </section>
    </div>
  </form>
</template>
