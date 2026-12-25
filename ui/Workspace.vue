<script setup lang="ts">
import { computed, onUnmounted, ref, shallowRef } from 'vue'
import { AnimatedToastStack, ButtonBase, Select, useAnimatedToastStack } from 'beui-vue'
import { Activity, CalendarClock, Database, Download, History, Settings2, ShieldCheck, Zap } from 'lucide-vue-next'
import Automation from './Automation.vue'
import Temporary from './Temporary.vue'
import Providers from './Providers.vue'
import Settings from './Settings.vue'
import Metrics from './Metrics.vue'
import TimelineChannels from './TimelineChannels.vue'
import Events from './Events.vue'
import TargetEditor from './TargetEditor.vue'

const state = shallowRef(window.ledger.getState())
const page = ref(window.ledger.getView())
const {toasts, showToast, dismissToast, pause, resume} = useAnimatedToastStack({limit:4})
const groups = [
  {label:'观测', links:[{id:'overview', label:'模型观测', icon:Activity}, {id:'history', label:'线路与历史', icon:History}, {id:'events', label:'异常与恢复', icon:ShieldCheck}]},
  {label:'检测', links:[{id:'temporary', label:'临时检测', icon:Zap}, {id:'automation', label:'自动检测', icon:CalendarClock}, {id:'providers', label:'供应商', icon:Database}]}
]
const filters = [{value:'all',label:'全部状态'},{value:'consistent',label:'与预期一致'}, {value:'mismatch',label:'疑似不一致'}, {value:'unlisted',label:'模型未收录'}, {value:'problem',label:'失败 / 待判定'}]
const filter = ref('all')
const filterResults = window.ledger.filterResults
const events = computed(()=> {
  const enabled = new Set(state.value?.targets.filter((t:any)=>t.enabled).map((t:any)=>t.id))
  return state.value?.events?.filter((e:any)=>enabled.has(e.target_id)).length ?? 0
})
function onState(e:Event) { state.value = (e as CustomEvent).detail }
function onView(e:Event) { page.value = (e as CustomEvent).detail }
function notify(e:Event) {
  const {message, error} = (e as CustomEvent).detail
  showToast({title:message,status:error?'error':'success',duration:error?6500:3200})
}
const listeners = {'ledger:view':onView, 'ledger:state':onState, 'ledger:toast':notify}
for (const [type,fn] of Object.entries(listeners)) window.addEventListener(type, fn)
onUnmounted(()=> {for (const [type,fn] of Object.entries(listeners)) window.removeEventListener(type,fn)})
</script>

<template>
  <Teleport to="#nav-pages">
    <template v-for="group in groups" :key="group.label">
      <span class="nav-group-title">{{ group.label }}</span>
      <ButtonBase v-for="link in group.links" :key="link.id" variant="ghost" :press-scale=".985" :title="link.label"
        :aria-label="link.label" :data-action="link.id" :class="{selected:link.id===page}" :aria-current="link.id===page?'page':undefined">
        <component :is="link.icon" :size="17" :stroke-width="1.8" aria-hidden="true" />
        <span>{{ link.label }}</span><small v-if="link.id==='events' && events" id="event-count">{{ events }}</small>
      </ButtonBase>
    </template>
  </Teleport>
  <Teleport to="#nav-actions">
    <ButtonBase variant="ghost" data-action="export" title="导出全部历史" aria-label="导出全部历史"><Download :size="17"/><span>导出历史</span></ButtonBase>
    <ButtonBase variant="ghost" data-action="settings" title="系统设置" aria-label="系统设置" :aria-current="page==='settings'?'page':undefined" :class="{selected:page==='settings'}"><Settings2 :size="17"/><span>系统设置</span></ButtonBase>
  </Teleport>
  <Teleport to="#timeline-channels"><TimelineChannels :state="state" /></Teleport>
  <Teleport to="#metrics"><Metrics :state="state" /></Teleport>
  <Teleport to="#result-filter"><Select v-model="filter" :options="filters" label="筛选监测状态" @update:model-value="filterResults" /></Teleport>
  <Teleport to="#target-editor"><TargetEditor :state="state" /></Teleport>
  <Teleport to="#events-view"><Events :state="state" /></Teleport>
  <Teleport to="#temporary-view"><Temporary :state="state" :active="page==='temporary'" /></Teleport>
  <Teleport to="#automation-view"><Automation :state="state" :active="page==='automation'" /></Teleport>
  <Teleport to="#providers-view"><Providers :state="state" :active="page==='providers'" /></Teleport>
  <Teleport to="#settings-view"><Settings :state="state" :active="page==='settings'" /></Teleport>
  <AnimatedToastStack fixed :toasts="toasts" :labels="{dismiss:'关闭通知',region:'操作结果',more:'更多消息'}" @pause="pause" @resume="resume" @dismiss="dismissToast" />
</template>
