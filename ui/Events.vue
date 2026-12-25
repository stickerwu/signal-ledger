<script setup lang="ts">
import { computed, ref } from 'vue'
import { ButtonBase, Switch } from 'beui-vue'
import { ArrowUpRight, CircleAlert, CircleCheck, ShieldCheck } from 'lucide-vue-next'

const props = defineProps<{state:any}>()
const filter = ref('all')
const archived = ref(false)
const time = new Intl.DateTimeFormat('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',timeZone:'Asia/Shanghai',hour12:false})
const events = computed(()=> {
  const targets = new Map<string,any>(props.state?.targets?.map((t:any)=>[t.id,t]))
  return (props.state?.events || []).map((event:any)=>({...event,target:targets.get(event.target_id)}))
    .filter((e:any)=>archived.value || e.target?.enabled)
    .sort((a:any,b:any)=>b.created_at-a.created_at || b.id-a.id)
})
const categories = computed(()=> [
  {value:'all',label:'全部 '+events.value.length},
  {value:'mismatch',label:'异常 '+events.value.filter((e:any)=>e.kind==='mismatch').length},
  {value:'recovery',label:'恢复 '+events.value.filter((e:any)=>e.kind==='recovery').length}
])
const visible = computed(()=>events.value.filter((e:any)=>filter.value==='all' || e.kind===filter.value))
</script>
<template>
  <header class="page-intro"><div><h1>异常与恢复</h1><p>连续两轮可靠结果与预期不一致时记录异常。最近 100 条记录按北京时间排列。</p></div></header>
  <section class="log-card">
    <header class="log-tools">
      <div class="event-categories" role="group" aria-label="记录类型">
        <ButtonBase v-for="item in categories" :key="item.value" variant="ghost" size="sm"
          :aria-pressed="item.value===filter" @click="filter=item.value">{{ item.label }}</ButtonBase>
      </div>
      <Switch v-model:checked="archived" label="包含已暂停线路" />
    </header>
    <article v-for="e in visible" :key="e.id" class="log-row" :class="e.kind">
      <span class="log-icon"><CircleCheck v-if="e.kind==='recovery'" :size="18"/><CircleAlert v-else :size="18"/></span>
      <div><strong>{{ e.message }}</strong><p>{{ e.target?.provider_name || '已归档线路' }} · {{ time.format(e.created_at*1000) }}</p></div>
      <ButtonBase v-if="e.target" variant="ghost" size="sm" :data-action="e.run_id?'open-probe':'history'" :data-id="e.target_id" :data-run="e.run_id">{{e.run_id?'查看探针':'查看历史'}} <ArrowUpRight :size="15"/></ButtonBase>
    </article>
    <div v-if="!visible.length" class="log-empty"><ShieldCheck :size="30"/><b>{{ !state?'正在读取记录…':filter==='all'?'暂无异常与恢复记录':'没有符合筛选条件的记录' }}</b><span>每次检测的候选与匹配概率可在「线路与历史」中查看。</span></div>
  </section>
</template>
