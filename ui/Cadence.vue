<script lang="ts">
const clock = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})

export function nextRunText(targets: readonly any[], offline = false) {
  if (offline) return ''
  const next = targets.filter(t => t.auto_scheduled && !t.active_run && t.next_at).map(t => t.next_at)
  return next.length ? '下次 ' + clock.format(Math.min(...next) * 1000) : ''
}
</script>

<script setup lang="ts">
import { computed } from 'vue'
import { liveCadence } from './selection.mjs'

const props = defineProps<{ targets: readonly any[]; offline?: boolean }>()
const automatic = computed(() => props.targets.some(t => t.auto_scheduled))
const accelerated = computed(() => props.targets.some(t => t.adaptive_status?.accelerated))
const next = computed(() => nextRunText(props.targets, props.offline))
</script>

<template>
  <span v-if="targets.length" class="live-cadence">
    <template v-if="automatic">
      <span :class="{ 'is-accelerated': accelerated }">{{ liveCadence(targets) }}</span>
      <span v-if="next">{{ next }}</span>
    </template>
    <template v-else>自动检测已暂停</template>
  </span>
</template>
