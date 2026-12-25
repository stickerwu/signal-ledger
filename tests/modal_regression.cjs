const vm=require('node:vm'),fs=require('node:fs'),assert=require('node:assert/strict'),path=require('node:path');
const elements=new Map(),handlers=new Map();
function element(id){
 if(!elements.has(id))elements.set(id,{id,innerHTML:'',textContent:'',value:'',checked:false,dataset:{},style:{},scrollTop:25,hidden:false,attributes:{},
  classList:{add(){},remove(){},toggle(){}},setAttribute(k,v){this.attributes[k]=v},getAttribute(k){return this.attributes[k]},
  addEventListener(name,fn){handlers.set(id+':'+name,fn)},querySelector(){return null},querySelectorAll(){return []},
  focus(){this.focused=true},scrollIntoView(){this.scrolled=true},showModal(){this.open=true},close(){this.open=false}});
 return elements.get(id);
}
const names=['general','channels','banks','about'];
const tabs=names.map(name=>Object.assign(element('settings-tab-'+name),{dataset:{settingsTab:name}}));
const panels=names.map(name=>Object.assign(element('settings-panel-'+name),{dataset:{settingsPanel:name}}));
function scheduleRow(id,minutes='',automatic=true,adaptive=null){
 const row={dataset:{scheduleProvider:id}};
 const parts={auto:{checked:automatic},interval:{value:minutes},inherit:{},alert:{value:String(adaptive?.alert_minutes??5)},recovery:{value:String(adaptive?.recovery_count??3)}};
 for(const name of ['fixed','dynamic']){
  const control=element(id+'-'+name);control.dataset.scheduleMode=name;
  control.setAttribute('aria-pressed',String((name==='dynamic')===!!adaptive));
  control.closest=selector=>selector==='[data-schedule-provider]'?row:control;
  parts[name]=control;
 }
 for(const field of [parts.alert,parts.recovery]){field.parentElement={hidden:!adaptive};field.disabled=!adaptive;}
 row.querySelector=s=>s.includes('schedule-mode')?(s.includes('dynamic')?parts.dynamic:parts.fixed):parts[s.match(/data-channel-(\w+)/)[1]];
 row.querySelectorAll=()=>[parts.fixed,parts.dynamic];
 return Object.assign(row,parts);
}
const context=vm.createContext({console,URL,Blob,structuredClone,setTimeout,clearTimeout,setInterval(){},fetch:()=>new Promise(()=>{}),
 document:{activeElement:{focus(){}},body:{style:{}},getElementById:element,querySelector:()=>({content:'test-token'}),
  querySelectorAll:s=>s==='[data-settings-tab]'?tabs:s==='[data-settings-panel]'?panels:[],addEventListener(){}}});
vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/assets/timeline-core.js'),'utf8'),context);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/app.js'),'utf8'),context);
async function main(){
 element('interval').value='47';
 vm.runInContext("setSettingsTab('channels')",context);
 assert.deepEqual(panels.map(p=>p.hidden),[true,false,true,true]);
 assert.equal(tabs[1].attributes['aria-selected'],'true');
 assert.equal(tabs[1].tabIndex,0);
 assert.equal(tabs[0].tabIndex,-1);
 vm.runInContext("setSettingsTab('banks');setSettingsTab('general')",context);
 assert.equal(element('interval').value,'47','switching tabs erased an unsaved field');
 const blank=scheduleRow('blank'),inherited=blank.inherit,intervalInput=blank.interval;
 element('channel-schedules').querySelectorAll=()=>[blank];
 vm.runInContext("setSettingsTab('channels')",context);
 assert.equal(inherited.textContent,'默认：47 分钟');
 intervalInput.value='90';
 vm.runInContext("setSettingsTab('channels')",context);
 assert.equal(inherited.hidden,true,'explicit channel interval must not show inherited default');
 element('channel-schedules').querySelectorAll=()=>[];
 const invalid=element('bank-invalid');invalid.closest=()=>panels[2];
 handlers.get('settings-form:invalid')({target:invalid});
 assert.equal(panels[2].hidden,false,'invalid hidden field must reveal its panel');
 const anotherInvalid=element('channel-invalid');anotherInvalid.closest=()=>panels[1];
 handlers.get('settings-form:invalid')({target:anotherInvalid});
 assert.equal(panels[2].hidden,false,'multiple invalid fields must leave the first invalid field visible for browser focus');
 await Promise.resolve();
 context.fixture={settings:{auto_enabled:true,interval_minutes:15,parallel_targets:4,bank_auto:{modeltrace:true,'lm-detector':true},provider_schedules:{}},targets:[],bank:{models:[]},banks:{modeltrace:{models:[]},'lm-detector':{models:[]}}};
 vm.runInContext("state=fixture;openSettings('test-channel')",context);
 assert.equal(panels[1].hidden,false,'channel shortcut must open the channel tab');
 vm.runInContext('openSettings()',context);
 assert.equal(panels[0].hidden,false,'normal open must start with general settings');
 element('interval').value='47';element('parallel-targets').value='3';
 element('auto-enabled').checked=false;element('bank-auto-lm-detector').checked=false;
 const row=scheduleRow('test-channel','90',false);
 element('channel-schedules').querySelectorAll=()=>[row];
 context.calls=[];
 vm.runInContext("api=async(path,body)=>{calls.push({path,body});return {}};refresh=async()=>{};setSettingsTab('about')",context);
 await handlers.get('settings-form:submit')({preventDefault(){}});
 const saved=JSON.parse(JSON.stringify(context.calls[0]));
 assert.equal(saved.path,'/api/settings');
 assert.deepEqual(saved.body.expected_plan,[],'settings must guard the plan shown when editing started');
 assert.equal(saved.body.interval_minutes,47);
 assert.equal(saved.body.parallel_targets,3);
 assert.equal(saved.body.auto_enabled,false,'explicit pause must be applied');
 assert.equal(saved.body.bank_auto['lm-detector'],false);
 assert.deepEqual(saved.body.bank_auto,{'lm-detector':false},'do not overwrite unrelated bank switches');
 assert.deepEqual(saved.body.provider_schedules['test-channel'],{auto_enabled:false,interval_minutes:90});
 assert.equal(element('settings-dialog').open,false);
 // A failed save retains every draft field and keeps the modal open for retry.
 element('settings-dialog').open=true;
 vm.runInContext("api=async()=>{throw new Error('save offline')} ",context);
 await handlers.get('settings-form:submit')({preventDefault(){}});
 assert.equal(element('settings-dialog').open,true);
 assert.equal(element('interval').value,'47');
 assert.match(element('settings-error').textContent,/save offline/);
 // A polling refresh must not replace the plan/schedules used for conflict checks.
 const schedules={a:{interval_minutes:30,adaptive:{alert_minutes:5,recovery_count:3}},b:{interval_minutes:60},archived:{auto_enabled:false}};
 context.fixture.settings.provider_schedules=structuredClone(schedules);
 context.fixture.targets=['d','a','b','c'].map(key=>({id:key+'::model',provider_id:key,provider_name:key,enabled:true,auto_enabled:key!=='d'}));
 element('interval').value='5';context.fixture.settings.interval_minutes=5;
 element('channel-schedules').querySelectorAll=()=>[];
 vm.runInContext("api=async(path,body)=>{calls.push({path,body});return {}};openSettings()",context);
 const markup=element('channel-schedules').innerHTML;
 assert.match(markup,/data-schedule-mode="dynamic"/);
 assert.ok(markup.indexOf('data-schedule-provider="a"')<markup.indexOf('data-schedule-provider="d"'),'selected channels must come first');
 const a=scheduleRow('a','30',true,schedules.a.adaptive),b=scheduleRow('b','60'),c=scheduleRow('c');
 element('channel-schedules').querySelectorAll=()=>[a,b,c];
 vm.runInContext("setSettingsTab('channels')",context);
 const mode=target=>handlers.get('channel-schedules:click')({target});
 mode(c.dynamic);
 assert.equal(c.interval.value,'30');assert.equal(c.alert.max,'29');assert.equal(c.alert.disabled,false);
 assert.equal(c.recovery.parentElement.hidden,false);assert.equal(c.interval.required,true);
 mode(c.fixed);
 assert.equal(c.interval.value,'','previewing dynamic and switching back should not replace inherited minutes');
 assert.deepEqual(JSON.parse(JSON.stringify(vm.runInContext('changedChannelSchedules()',context))),{});
 mode(c.dynamic);
 c.interval.value='45';c.alert.value='7';c.recovery.value='4';
 handlers.get('channel-schedules:input')({target:c.interval});
 assert.equal(c.alert.max,'44');
 mode(a.fixed);
 assert.equal(a.alert.disabled,true);assert.equal(a.recovery.disabled,true);assert.equal(a.interval.required,false);
 context.fixture.settings.provider_schedules.b.interval_minutes=90;
 Object.assign(context.fixture.settings,{auto_enabled:false,interval_minutes:15,parallel_targets:6,bank_auto:{modeltrace:false}});
 context.fixture.targets=[];
 vm.runInContext("setSettingsTab('about')",context);
 await handlers.get('settings-form:submit')({preventDefault(){}});
 const updated=JSON.parse(JSON.stringify(context.calls.at(-1).body));
 assert.deepEqual(updated.expected_schedules,schedules);
 assert.deepEqual(updated.expected_plan,['a::model','b::model','c::model']);
 assert.equal('auto_enabled' in updated,false,'saving a channel must not undo a concurrent global pause');
 assert.deepEqual(Object.keys(updated).sort(),['expected_plan','expected_schedules','provider_schedules'],'unchanged global fields must be omitted even after refresh');
 assert.deepEqual(updated.provider_schedules,{a:{auto_enabled:true,interval_minutes:30,adaptive:null},c:{auto_enabled:true,interval_minutes:45,adaptive:{alert_minutes:7,recovery_count:4}}},'only explicitly edited channels should be patched');
 vm.runInContext('clearTimeout(toastTimer)',context);
 console.log('Modal regressions passed: tabs, drafts, invalid panels, channel shortcut, complete save, retry and adaptive schedules');
}
main().catch(e=>{console.error(e);process.exitCode=1});
