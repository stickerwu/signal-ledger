<script setup lang="ts">
import {computed, nextTick, onUnmounted, ref} from 'vue'
import {ButtonBase, Combobox, Select, Switch} from 'beui-vue'

const props = defineProps<{state:any}>()
const root = ref<HTMLElement>()
const mode = ref<'add'|'edit'|''>('')
const id = ref(''), provider = ref(''), model = ref(''), bankId = ref(''), expected = ref(''), effort = ref('')
const enabled = ref(false), busy = ref(false), error = ref('')
function config(t:any) {
  return {enabled:t.enabled, effort:t.effort, expected_model:t.expected_model || t.model, fingerprint_source:t.fingerprint_source || 'modeltrace'}
}
const original = ref<ReturnType<typeof config>>()
const conflict = computed(()=>mode.value==='edit' && (!target.value || JSON.stringify(original.value)!==JSON.stringify(config(target.value))))
const patch = computed(()=>{
  const draft = {enabled:enabled.value,effort:effort.value,expected_model:expected.value || model.value,fingerprint_source:bankId.value}
  return Object.fromEntries(Object.entries(draft).filter(([k,v])=>original.value?.[k as keyof typeof draft]!==v))
})
const providers = computed(()=>props.state?.catalog?.providers.filter((p:any)=>p.active && p.models.length) || [])
const providerOptions = computed(()=>providers.value.map((p:any)=>({label:p.name,value:p.id})))
const models = computed(()=>providers.value.find((p:any)=>p.id===provider.value)?.models ?? [])
const modelOptions = computed(()=>models.value.map((m:any)=>({label:m.model,value:m.model,detail:m.protocol,disabled:props.state.targets.some((t:any)=>t.model===m.model && t.provider_id===provider.value)})))
const target = computed(()=>props.state?.targets.find((t:any)=>t.id===id.value))
const efforts = computed(()=>{
  const levels = ['low','medium','high','xhigh','max','ultra']
  const offered = models.value.find((m:any)=>m.model===model.value)?.efforts
  const available = levels.filter(v=>offered?.includes(v))
  return (available.length?[...new Set<string>([...available,target.value?.effort].filter(Boolean))]:levels)
    .map(value=>({value,label:value+(available.length&&!available.includes(value)?'（使用最近可用档位）':'')}))
})
const banks = computed(()=> props.state?.banks || {modeltrace:props.state?.bank})
const bank = computed(()=>banks.value[bankId.value])
const bankOptions = computed(()=>Object.keys(banks.value).map(value=>({value,label:(value==='modeltrace'?'ModelTrace':'LM Detector')+' · '+banks.value[value]?.models.length+' 类'})))
const choices = computed(()=>{
  const b = bank.value, aliases = b?.aliases || {}
  const options = new Set<string>([...b?.models||[], ...Object.keys(aliases)])
  if(expected.value) options.add(expected.value)
  return [{value:'',label:'按请求模型（'+model.value+'）'}, ...[...options].map(value=>{
    const key = aliases[value] || value, label = b?.model_labels?.[key] || value
    return {value,label:label+(value!==label?'（'+value+'）':'')+(!b?.models.includes(key)?' · 未收录':'')}
  })]
})
const note = computed(()=>{
  const b=bank.value, name=expected.value || model.value, key=b?.aliases?.[name] || name
  if(expected.value && !b?.models.includes(key)) return '当前指纹库未收录手动预期，请改选其他候选或按请求模型比对。'
  return Object.values(b?.aliases || {}).includes(key)?'此库将 '+(b.model_labels?.[key] || key)+' 归为一组，不能区分组内型号。':'切换来源后需等待新结果。修改预期不影响已有记录。'
})
function pick(value:string) {
  provider.value=value
  model.value=modelOptions.value.find((m:any)=>!m.disabled)?.value || ''
}
function open(e:Event) {
  if(busy.value) return
  id.value=(e as CustomEvent).detail || ''
  error.value=''
  const t=target.value
  if(t) {
    original.value=config(t)
    mode.value='edit';enabled.value=t.enabled;provider.value=t.provider_id;model.value=t.model
    bankId.value=t.fingerprint_source || 'modeltrace';effort.value=t.effort
    expected.value=t.manual_expectation?t.expected_model:''
  } else {
    mode.value='add';pick(providers.value[0]?.id || '')
  }
  nextTick(()=> { root.value?.focus({preventScroll:true}); root.value?.scrollIntoView({block:'start'}) })
}
window.addEventListener('ledger:target',open)
onUnmounted(()=>window.removeEventListener('ledger:target',open))
const valid = computed(()=>mode.value==='add'?modelOptions.value.some((m:any)=>!m.disabled && m.value===model.value):target.value && bank.value && (!expected.value || bank.value.models.includes(bank.value.aliases?.[expected.value] || expected.value)))
async function save(){
  if(busy.value || !valid.value || conflict.value) return
  busy.value=true; error.value=''
  try {
    if(mode.value==='add') await window.ledger.api('/api/targets',{provider_id:provider.value,model:model.value})
    else if(Object.keys(patch.value).length) await window.ledger.api('/api/targets/'+encodeURIComponent(id.value),{expected_target:original.value,...patch.value})
    else {mode.value='';return}
    window.ledger.toast(mode.value==='add'?'已添加手动线路':'线路设置已保存')
    mode.value='';await window.ledger.refresh()
  } catch(err) {error.value=(err as Error).message}
  finally {busy.value=false}
}
</script>
<template>
  <form v-if="mode" ref="root" tabindex="-1" class="editor-card" @submit.prevent="save">
    <h2>{{mode==='add'?'添加手动线路':target?.provider_name+' · '+ model}}</h2>
    <fieldset :disabled="busy" :inert="busy">
    <div v-if="mode==='add'" class="editor-fields">
      <div>供应商<Select :model-value="provider" :options="providerOptions" label="选择供应商" @update:model-value="pick"/></div>
      <div>模型<Select v-model="model" :options="modelOptions" label="选择模型" placeholder="该渠道的模型均已添加"/></div>
    </div>
    <div v-else class="editor-fields">
      <div>指纹来源<Select v-model="bankId" :options="bankOptions" label="指纹来源" /></div>
      <div>推理档位<Select v-model="effort" :options="efforts" label="推理档位"/></div>
      <div>比对预期<Combobox v-model="expected" :options="choices" label="比对预期" placeholder="按请求模型比对" empty="没有匹配候选" /></div>
      <Switch v-model:checked="enabled" label="启用线路"/>
    </div>
    </fieldset>
    <p>{{mode==='add'?'已添加的模型不可重复选择。新线路仅用于手动检测，可在「自动检测」中加入计划。':note}}</p>
    <p v-if="conflict" role="alert">该线路已在其他页面修改。请取消本次编辑后重新打开。</p>
    <p v-if="error" role="alert">{{error}}</p>
    <footer><ButtonBase variant="ghost" :disabled="busy" @click="mode=''">取消</ButtonBase><ButtonBase type="submit" :disabled="busy||!valid||conflict">{{mode==='add'?'添加线路':'保存设置'}}</ButtonBase></footer>
  </form>
</template>
