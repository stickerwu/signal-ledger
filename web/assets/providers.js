'use strict';
// The editor keeps only non-secret provider metadata. Keys exist in the password field until submission or dismissal.
const LedgerProviders=(()=>{
 const dialog=$('providers-dialog'),form=$('providers-form'),editor=$('providers-editor');
 const paths={responses:'/responses',chat:'/chat/completions',messages:'/messages'};
 let page='list',selection=null,protocol='responses',rows=[],busy=false,generation=0;
 function error(text=''){
  $('providers-error').textContent=text;
  $('providers-error').hidden=!text;
 }
 function busyState(value){
  busy=value;
  form.setAttribute('aria-busy',String(value));
  for(const button of form.querySelectorAll('button'))button.disabled=value;
  editor.disabled=value||page!=='edit';
  $('providers-save').textContent=value?'正在保存…':'保存供应商';
  $('providers-remove').textContent=value?'正在移除…':'确认移除';
 }
 function protocolChoice(next){
  protocol=next;
  for(const option of editor.querySelectorAll('[data-protocol]'))option.setAttribute('aria-pressed',String(option.dataset.protocol===next));
  $('provider-url-note').textContent=`只填基础地址，系统会补齐 /v1${paths[next]}。远程接口需使用 HTTPS。`;
 }
 function show(next,row=null){
  generation++;page=next;selection=row;form.reset();error();
  const list=next==='list',editing=next==='edit';
  $('providers-title').textContent=list?'供应商':editing?(row?'编辑供应商':'添加供应商'):'移除供应商';
  $('providers-hint').textContent=list?'默认读取本机 Magpie，也可以直接连接自己的模型接口。':editing?'保存后可在临时检测和自动检测中选择模型。保存不会发起检测。':'确认要移除以下供应商吗？';
  $('providers-list').hidden=!list;
  editor.hidden=!editing;editor.disabled=!editing;
  $('providers-delete').hidden=next!=='delete';
  $('providers-add').hidden=!list;$('providers-save').hidden=!editing;
  $('providers-remove').hidden=next!=='delete';
  $('providers-back').textContent=list?'完成':'取消';
  dialog.querySelector('.dialog-body').scrollTop=0;
  if(editing){
   $('provider-name').value=row?.name||'';$('provider-url').value=row?.base_url||'';
   $('provider-models').value=row?.models.join('\n')||'';
   $('provider-key').value='';
   $('provider-key').placeholder=row?.has_key?'已保存，留空沿用原密钥':'无需认证时可留空';
   $('provider-key-note').textContent=row?.has_key?'更换接口地址时，请重新输入密钥。':'密钥仅保存在本机，不会写入检测记录。';
   protocolChoice(row?.protocol||'responses');
   $('provider-name').focus();
  }else if(!list){
   $('providers-delete-name').textContent=`${row.name} · ${row.models.length} 个模型`;
   $('providers-back').focus();
  }
 }
 function providerRow(row){
  const id=escapeHtml(row.id),name=escapeHtml(row.name);
  const action=(op,text)=>`<button type="button" class="text-button" data-provider-op="${op}" data-provider="${id}" aria-label="${text} ${name}">${text}</button>`;
  return `<article class="provider-row"><div class="provider-identity"><strong>${name}</strong><span>${escapeHtml(protocolNames[row.protocol])}</span></div>
   <p>${escapeHtml(row.base_url)}</p>
   <div class="provider-row-tools"><span>${row.models.length} 个模型 · ${row.has_key?'已设密钥':'免密钥'}</span>
    <div>${action('temporary','临时检测')}${action('edit','编辑')}${action('delete','移除')}</div></div></article>`;
 }
 async function list(message=''){
  show('list');const request=generation;
  rows=[];$('providers-total').textContent='';$('providers-magpie-port').textContent='';
  $('providers-magpie-state').textContent='读取中…';$('providers-magpie-state').dataset.ready='false';
  $('providers-items').textContent='正在读取供应商…';
  try{
   const data=await api('/api/providers');
   if(request!==generation)return;
   rows=data.providers;
   $('providers-magpie-port').textContent='127.0.0.1:'+data.magpie_port;
   $('providers-magpie-state').textContent=data.magpie_ready?'已连接':'未连接';
   $('providers-magpie-state').dataset.ready=String(data.magpie_ready);
   $('providers-total').textContent=String(rows.length);
   const result=message?`<p class="provider-feedback" role="status">${escapeHtml(message)}</p>`:'';
   $('providers-items').innerHTML=result+(rows.length?rows.map(providerRow).join(''):'<div class="provider-empty"><b>还没有自定义供应商</b><span>添加接口地址和模型 ID 后，Magpie 离线时也能直接检测。</span></div>');
  }catch(e){
   if(request!==generation)return;
   $('providers-magpie-state').textContent='暂不可用';$('providers-items').textContent='';
   error((message?message+' ':'')+'无法读取供应商列表，请刷新重试。');
  }
 }
 async function commit(remove=false){
  if(busy||page!==(remove?'delete':'edit'))return;
  const body=selection?{id:selection.id}:{};
  if(!remove){
   body.name=$('provider-name').value.trim();body.base_url=$('provider-url').value.trim();body.protocol=protocol;
   body.models=[...new Set($('provider-models').value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean))];
   if(!body.models.length){error('请填写至少一个模型 ID。');$('provider-models').focus();return;}
   if($('provider-key').value.trim())body.api_key=$('provider-key').value.trim();
  }
  busyState(true);error();
  try{
   await api(remove?'/api/providers/delete':'/api/providers',body);
  }catch(e){error(e.message);return;}
  finally{delete body.api_key;busyState(false);}
  const done=remove?'供应商已移除，历史记录已保留。':'供应商已保存，可选择模型开始检测。';
  await Promise.all([list(done),refresh()]);
 }
 function open(add=false){
  if(dialog.open)return;
  openDialog('providers-dialog');
  if(add){show('edit');return;}
  return list();
 }
 form.addEventListener('submit',e=>{e.preventDefault();return commit();});
 dialog.addEventListener('cancel',e=>{if(busy)e.preventDefault();});
 dialog.addEventListener('close',()=>{generation++;form.reset();rows=[];selection=null;});
 dialog.addEventListener('click',e=>{
  const button=e.target.closest('button');if(!button||busy)return;
  const {providerOp:op,provider,protocol:choice}=button.dataset;
  if(choice&&page==='edit'){protocolChoice(choice);return;}
  if(op==='close'||(op==='back'&&page==='list')){dialog.close();return;}
  if(op==='reload'||op==='back')return list();
  if(op==='remove')return commit(true);
  if(page!=='list')return;
  if(op==='add'){show('edit');return;}
  const row=rows.find(r=>r.id===provider);if(!row)return;
  if(op==='delete'||op==='edit'){show(op,row);return;}
  if(op==='temporary'){
   if(!catalogTemporaryRoutes().some(route=>route.providerId===row.id)){error('当前模型目录没有该供应商，请刷新后重试。');return;}
   dialog.close();openTemporary(row.id);
  }
 });
 return {open};
})();
