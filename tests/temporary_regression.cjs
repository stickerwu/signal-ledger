const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
const assert=require('node:assert/strict');

const elements=new Map();
const documentListeners={};
function makeElement(id){
  const handlers={};
  const element={
    id,innerHTML:'',textContent:'',value:'',checked:false,disabled:false,hidden:false,open:false,
    dataset:{},style:{},
    classList:{add(){},remove(){},toggle(){}},
    setAttribute(name,value){this[name]=value;},
    addEventListener(name,fn){(handlers[name]??=[]).push(fn);},
    dispatch(name,event={}){return Promise.all((handlers[name]||[]).map(fn=>fn(event)));},
    querySelector(){return makeElement(id+'-child');},
    querySelectorAll(){return [];},
    showModal(){this.open=true;},
    close(){this.open=false;},
    focus(){},
    scrollIntoView(){}
  };
  element.handlers=handlers;
  return element;
}
function element(id){if(!elements.has(id))elements.set(id,makeElement(id));return elements.get(id);}
const pendingFetch=()=>new Promise(()=>{});
const context=vm.createContext({
  console,URL,Blob,MouseEvent:function(){},setTimeout,clearTimeout,setInterval(){},
  fetch:pendingFetch,
  document:{
    activeElement:{focus(){}},body:{style:{}},
    getElementById:element,
    querySelector:()=>({content:'test-token'}),
    querySelectorAll:()=>[],
    addEventListener:(name,fn)=>(documentListeners[name]??=[]).push(fn)
  }
});
vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/app.js'),'utf8'),context);

const fixture={
  catalog:{router_ready:true,providers:[
    {id:'magpie:oneapi',name:'OneAPI',active:true,models:[{model:'gpt-6-astra',protocol:'responses'}]},
    {id:'magpie:tianshu',name:'天枢',active:true,models:[{model:'gpt-6.3-astra',protocol:'responses'}]},
    {id:'magpie:off',name:'已停用',active:false,models:[{model:'gpt-6-astra',protocol:'responses'}]}
  ]},
  targets:[],settings:{auto_enabled:true,interval_minutes:15},banks:{},events:[],enabled_count:0
};
vm.runInContext('state='+JSON.stringify(fixture)+'; disconnected=false; refresh=async()=>{}',context);
async function main(){
  const click=documentListeners.click[0];
  await click({target:{closest:()=>({dataset:{action:'temporary'}})}});
  assert.equal(element('temporary-dialog').open,true,'temporary entry opens the dialog');
  assert.match(element('temporary-route-list').innerHTML,/OneAPI/);
  assert.match(element('temporary-provider-menu').innerHTML,/全部渠道/,'custom filter lists the all-channels option');
  assert.match(element('temporary-provider-menu').innerHTML,/OneAPI/,'custom filter lists providers');
  assert.match(element('temporary-provider-menu').innerHTML,/2 条路线/,'all-channels option shows route count');
  assert.match(element('temporary-provider-menu').innerHTML,/1 条路线/,'provider options show route counts');
  assert.doesNotMatch(element('temporary-route-list').innerHTML,/已停用/,'inactive providers are excluded');
  assert.equal(element('temporary-submit').disabled,true,'empty selection disables submit');

  const providerTrigger=element('temporary-provider-trigger');
  const providerMenu=element('temporary-provider-menu');
  const options=['all','magpie:oneapi','magpie:tianshu'].map(id=>({
    dataset:{providerFilter:id},focus(){this.focused=true;},click(){providerMenu.dispatch('click',{target:{closest:()=>this}});}
  }));
  providerMenu.querySelectorAll=()=>options;
  providerMenu.querySelector=()=>options.find(option=>option.dataset.providerFilter===context.temporaryProvider)||options[0];
  providerTrigger.dispatch('click');
  assert.equal(providerMenu.hidden,false,'channel menu opens');
  assert.equal(providerTrigger['aria-expanded'],'true','trigger announces expanded state');
  await providerMenu.dispatch('keydown',{key:'End',target:{closest:()=>options[0]},preventDefault(){this.prevented=true;}});
  assert.equal(options[2].focused,true,'End moves focus to last channel');
  await providerMenu.dispatch('keydown',{key:'Escape',target:{closest:()=>options[2]},preventDefault(){this.prevented=true;}});
  assert.equal(providerMenu.hidden,true,'Escape closes channel menu');
  assert.equal(providerTrigger['aria-expanded'],'false','closed menu updates expanded state');
  providerTrigger.dispatch('click');
  options[1].click();
  assert.equal(providerMenu.hidden,true,'choosing a channel closes the menu');
  assert.equal(providerTrigger['aria-expanded'],'false','selection updates expanded state');
  assert.equal(element('temporary-provider-label').textContent,'OneAPI','chosen channel is reflected in the trigger');
  assert.doesNotMatch(element('temporary-route-list').innerHTML,/gpt-6\.3-astra/,'choosing a channel filters the visible routes');
  await documentListeners.pointerdown[0]({target:{closest:()=>null}});
  assert.equal(providerMenu.hidden,true,'outside pointer interaction closes the menu');

  const routeElement=element('temporary-route-list');
  await routeElement.dispatch('change',{target:{closest:()=>({dataset:{tempRoute:'magpie:oneapi::gpt-6-astra'},checked:true})}});
  assert.match(element('temporary-summary').textContent,/已选 1 个模型 · 预计 3 条探针/);
  assert.equal(element('temporary-submit').disabled,false);

  let requests=[];
  context.fetch=async(url,options)=>{
    requests.push({url,options});
    return {ok:true,json:async()=>({started:[{id:'temporary-run',target_id:'magpie:oneapi::gpt-6-astra'}],skipped:[]})};
  };
  await element('temporary-form').dispatch('submit',{preventDefault(){}});
  assert.deepEqual(requests.map(r=>r.url),['/api/run']);
  assert.deepEqual(JSON.parse(requests[0].options.body),{target_id:'temporary',target_ids:['magpie:oneapi::gpt-6-astra']});
  assert.equal(element('temporary-dialog').open,true,'successful temporary run keeps the dialog open for progress');
  assert.equal(element('temporary-submit').disabled,true,'submitted selection cannot be duplicated');
  assert.equal(element('temporary-progress').hidden,false,'submission reveals live progress');
  assert.match(element('temporary-progress-count').textContent,/0\/1 条路线/);

  vm.runInContext('openTemporary()',context);
  await element('temporary-route-list').dispatch('change',{target:{closest:()=>({dataset:{tempRoute:'magpie:tianshu::gpt-6.3-astra'},checked:true})}});
  context.fetch=async()=>({ok:false,json:async()=>({error:'Magpie 路由列表已变化，请重新选择'})});
  await element('temporary-form').dispatch('submit',{preventDefault(){}});
  assert.equal(element('temporary-dialog').open,true,'failed temporary run keeps the dialog open');
  assert.match(element('temporary-error').textContent,/路由列表已变化/);
  assert.match(element('temporary-summary').textContent,/已选 1 个模型/,'failed temporary run keeps the selection');
  vm.runInContext("state.catalog={magpie_ready:false,router_ready:true,providers:[{id:'custom:a',name:'Local',active:true,models:[{model:'new-model',protocol:'chat'}]},{id:'custom:b',name:'Other',active:true,models:[{model:'different',protocol:'responses'}]}]};openTemporary('custom:a')",context);
  assert.equal(element('temporary-provider-label').textContent,'Local');
  assert.match(element('temporary-route-list').innerHTML,/new-model/);
  assert.doesNotMatch(element('temporary-route-list').innerHTML,/different/,'preselected provider scopes the visible model list');
  assert.equal(element('temporary-submit').disabled,true,'opening from provider list does not authorize any probe');
  assert.equal(requests.length,1);
  vm.runInContext('state.catalog={magpie_ready:false,router_ready:false,providers:[]};openTemporary()',context);
  assert.match(element('temporary-route-list').innerHTML,/添加供应商/);
  console.log('Temporary flow regressions passed: live routes, payload, no-plan submit, failure retention');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
