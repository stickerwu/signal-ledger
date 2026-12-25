const vm=require('node:vm'),fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const nodes=new Map();
function node(id){
 if(nodes.has(id))return nodes.get(id);
 const listeners={};
 const item={id,hidden:false,value:'',disabled:false,dataset:{},textContent:'',innerHTML:'',open:false,
  addEventListener(type,listener){listeners[type]=listener;},
  emit(type,event={}){return listeners[type]?.({preventDefault(){},...event});},
  querySelectorAll(selector){return selector==='[data-protocol]'?protocols:[];},
  querySelector(){return node('body');},showModal(){this.open=true;},close(){this.open=false;this.emit('close');},
  reset(){for(const key of ['name','url','models','key'])node('provider-'+key).value='';},
  setAttribute(key,value){this[key]=value;},focus(){},scrollIntoView(){},reportValidity(){return true;}};
 nodes.set(id,item);return item;
}
const protocols=['responses','chat','messages'].map(protocol=>({dataset:{protocol},setAttribute(){}}));
const dialog=node('providers-dialog'),form=node('providers-form');
const saved={id:'custom:one',name:'Test <demo>',models:['alpha'],base_url:'https://example.org/v1',has_key:true,protocol:'chat'};
const snapshot={providers:[saved],magpie_port:3425,magpie_ready:false};
let reads=async()=>snapshot,posts=[],refreshes=0,fail=false;
const context=vm.createContext({URL,console,document:{getElementById:node},$:node,
 protocolNames:{chat:'Chat Completions',responses:'Responses',messages:'Messages'},
 escapeHtml:x=>String(x).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'),
 openDialog:id=>node(id).showModal(),toast(){},refresh:async()=>{refreshes++;},
 api:async(path,body)=>{if(!body)return reads();posts.push([path,JSON.parse(JSON.stringify(body))]);if(fail)throw new Error('暂时无法保存');return {ok:true};}});
const providers=vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/assets/providers.js'),'utf8')+'\nLedgerProviders',context);
function click(providerOp,provider=saved.id){return dialog.emit('click',{target:{closest:()=>({dataset:{providerOp,provider}})}});}
async function run(){
 const pending=[];reads=()=>new Promise(resolve=>pending.push(resolve));
 const first=providers.open();dialog.close();const second=providers.open();
 pending[1](snapshot);await second;pending[0]({...snapshot,providers:[]});await first;
 assert.match(node('providers-items').innerHTML,/Test &lt;demo&gt;/);
 assert.doesNotMatch(node('providers-items').innerHTML,/<demo>/);
 reads=async()=>snapshot;
 await click('edit');assert.equal(node('provider-key').value,'');
 node('provider-models').value='alpha\nbeta\n beta \n';
 await form.emit('submit');
 assert.deepEqual(posts,[['/api/providers',{id:'custom:one',name:saved.name,base_url:saved.base_url,protocol:'chat',models:['alpha','beta']}]]);
 assert.equal(refreshes,1);
 await click('delete');await click('back');assert.equal(posts.length,1,'back from delete cannot remove a supplier');
 await click('delete');await click('remove');assert.deepEqual(posts[1],['/api/providers/delete',{id:saved.id}]);
 fail=true;await click('add');node('provider-name').value='Second';node('provider-url').value='http://127.0.0.1:4000';
 node('provider-models').value='alpha';node('provider-key').value='test-value';
 await form.emit('submit');assert.equal(node('providers-editor').hidden,false);assert.equal(node('provider-name').value,'Second');
 assert.equal(node('providers-error').textContent,'暂时无法保存');
 fail=false;await Promise.all([form.emit('submit'),form.emit('submit')]);
 assert.equal(posts.length,4);assert.equal(posts.at(-1)[1].api_key,'test-value');
 assert.equal(node('provider-key').value,'','discard submitted secret immediately');
 assert.equal(refreshes,3,'failed saves cannot refresh away the form');
 console.log('Provider UI regressions passed: stale list, escaping, draft, secret, deletion, duplicate submit');
}
run().catch(error=>{console.error(error);process.exitCode=1;});
