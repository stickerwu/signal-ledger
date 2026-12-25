<script setup lang="ts">
import { computed } from 'vue'
import { NumberTicker } from 'beui-vue'
import { Activity, Clock3, Layers, Zap } from 'lucide-vue-next'

const props = defineProps<{ state: any }>()
const cards = computed(() => {
  const state = props.state
  if (!state) return []
  const { settings } = state
  const enabled = state.targets.filter((t: any) => t.enabled)
  const channels = new Set(enabled.map((t: any) => t.provider_id)).size
  const planned = enabled.filter((t: any) => t.auto_enabled !== false &&
    settings.provider_schedules?.[t.provider_id]?.auto_enabled !== false).length
  return [
    { label: '已启用线路', value: state.enabled_count, icon: Layers,
      caption: channels + ' 个渠道 · 含手动线路' },
    { label: '自动检测计划', value: planned, icon: Clock3,
      caption: settings.auto_enabled ? '自动运行 · ' + planned * 3 + ' 条探针 / 轮' : '总开关已暂停 · 选择已保留' },
    { label: '正在检测', value: state.executing_count ?? state.running_count, icon: Activity,
      caption: (state.queued_count ?? 0) + ' 个排队 · 并行上限 ' + settings.parallel_targets },
    { label: '疑似不一致', value: state.counts.mismatch ?? 0, icon: Zap,
      caption: '仅比较已收录的可靠指纹' },
  ]
})
</script>

<template>
  <div v-if="cards.length" class="stat-grid live-metrics">
    <div v-for="card in cards" :key="card.label" class="stat-card">
      <div class="stat-top">
        <span>{{ card.label }}</span>
        <component :is="card.icon" :size="17" aria-hidden="true" />
      </div>
      <strong><NumberTicker :value="card.value" :pad="2" :duration="0.32" :start-on-view="false" /></strong>
      <small>{{ card.caption }}</small>
    </div>
  </div>
</template>
