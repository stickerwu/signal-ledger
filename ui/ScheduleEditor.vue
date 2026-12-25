<script setup lang="ts">
import { ButtonBase, Input } from 'beui-vue'
import { draftFrom, scheduleIssue, setScheduleMode } from './selection.mjs'

type Schedule = ReturnType<typeof draftFrom>['schedules'][string]
const props = defineProps<{
  name: string
  config: Schedule
  previous?: Schedule
  interval: number
  disabled: boolean
  issue: ReturnType<typeof scheduleIssue>
}>()
const emit = defineEmits<{ change: [patch: Schedule] }>()

function setMode(dynamic: boolean) {
  if (dynamic !== !!props.config.adaptive) {
    emit('change', setScheduleMode(props.config, dynamic, props.interval, props.previous?.adaptive))
  }
}
function change(field: 'interval_minutes' | 'alert_minutes' | 'recovery_count', value: string) {
  const number = value === '' ? null : Number(value)
  if (field === 'interval_minutes') emit('change', {interval_minutes: number})
  else if (props.config.adaptive) emit('change', {adaptive: {...props.config.adaptive, [field]: number}})
}
</script>

<template>
  <div class="schedule-editor">
    <div class="schedule-modes" role="group" :aria-label="name + ' 检测策略'">
      <ButtonBase v-for="dynamic in [false, true]" :key="String(dynamic)" size="sm" variant="ghost"
        :disabled="disabled" :aria-pressed="!!config.adaptive === dynamic" @click="setMode(dynamic)">
        {{ dynamic ? '动态' : '固定' }}
      </ButtonBase>
    </div>
    <span class="plan-number">
      {{ config.adaptive ? '常规' : '间隔' }}
      <Input type="number" inputmode="numeric" :min="config.adaptive ? 6 : 5" max="1440"
        :disabled="disabled" :required="!!config.adaptive" :error="issue?.field === 'interval_minutes'"
        :aria-label="name + (config.adaptive ? ' 常规间隔分钟' : ' 检测间隔分钟')"
        :model-value="String(config.interval_minutes ?? '')" :placeholder="config.adaptive ? '' : String(interval || '')"
        @update:model-value="change('interval_minutes', $event)" />分钟
    </span>
    <template v-if="config.adaptive">
      <span class="plan-number">
        异常
        <Input type="number" inputmode="numeric" min="5" :max="Math.max(5, (config.interval_minutes ?? 1440) - 1)"
          :disabled="disabled" required :error="issue?.field === 'alert_minutes'" :aria-label="name + ' 异常间隔分钟'"
          :model-value="String(config.adaptive.alert_minutes ?? '')" @update:model-value="change('alert_minutes', $event)" />分钟
      </span>
      <span class="plan-number">
        连续一致
        <Input type="number" inputmode="numeric" min="1" max="20" required :disabled="disabled"
          :error="issue?.field === 'recovery_count'" :aria-label="name + ' 连续恢复次数'"
          :model-value="String(config.adaptive.recovery_count ?? '')" @update:model-value="change('recovery_count', $event)" />次恢复
      </span>
    </template>
    <span v-else-if="config.interval_minutes == null">沿用默认间隔</span>
    <span v-if="issue" class="schedule-error">{{ issue.message }}</span>
  </div>
</template>
