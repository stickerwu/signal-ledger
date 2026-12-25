<script setup lang="ts">
import { computed, ref } from 'vue'
import { ButtonBase } from 'beui-vue'
import { ChevronDown, Gauge, ArrowDownWideNarrow } from 'lucide-vue-next'

const props = defineProps<{targets:any[]}>()
const open = ref(false)
const order = ref<'ttft_ms'|'tokens_per_second'>('ttft_ms')
const byModel = computed(() => {
  const groups = new Map<string, any[]>()
  for (const t of props.targets) {
    const model = t.model
    if (!groups.has(model)) groups.set(model, [])
    const sample = window.LedgerSpeed.current(t)
    const metric = sample?.[order.value]
    const rank = typeof metric === 'number' && Number.isFinite(metric) && metric >= 0
      ? order.value === 'ttft_ms' ? metric : -metric : Infinity
    const status = t.offline ? '线路不可用' : t.active_run ? (t.active_run.state === 'queued' ? '排队中' : '检测中') : t.signal_label
    groups.get(model)!.push({t, status, rank, ...window.LedgerSpeed.format(sample)})
  }
  for (const rows of groups.values()) rows.sort((a,b) => a.rank-b.rank)
  return [...groups]
})
</script>
<template>
  <section class="speed-compare">
    <ButtonBase class="speed-toggle" variant="ghost" size="sm" :aria-expanded="open" aria-controls="speed-comparison" @click="open=!open">
      <Gauge :size="15" aria-hidden="true" />速度对比<ChevronDown :size="14" aria-hidden="true" />
    </ButtonBase>
    <div id="speed-comparison" v-show="open">
      <div class="speed-options">
        <span>按请求模型分组 · 检测中显示当前采样，结束后取本轮中位数。≈ 表示估算。</span>
        <div role="group" aria-label="渠道速度排序">
          <ButtonBase variant="ghost" size="sm" :aria-pressed="order==='ttft_ms'" @click="order='ttft_ms'">首字最快</ButtonBase>
          <ButtonBase variant="ghost" size="sm" :aria-pressed="order==='tokens_per_second'" @click="order='tokens_per_second'">输出最快</ButtonBase>
        </div>
      </div>
      <div class="speed-list" v-for="[model,rows] in byModel" :key="model">
        <div class="speed-fields"><strong>{{ model }}</strong><span>指纹状态</span>
          <span :class="{sorted:order==='ttft_ms'}">首字耗时<ArrowDownWideNarrow v-if="order==='ttft_ms'" :size="13" /></span>
          <span :class="{sorted:order==='tokens_per_second'}">输出速度<ArrowDownWideNarrow v-if="order==='tokens_per_second'" :size="13" /></span>
        </div>
        <div class="speed-fields" v-for="r in rows" :key="r.t.id">
          <strong>{{ r.t.provider_name }}</strong><span>{{ r.status }}</span>
          <span :class="{sorted:order==='ttft_ms'}">{{ r.latency }}</span>
          <span :class="{sorted:order==='tokens_per_second'}">{{ r.speed }}</span>
        </div>
      </div>
    </div>
  </section>
</template>
