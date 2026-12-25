const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');
const script = fs.readFileSync(path.join(__dirname, '../web/assets/app-update.js'), 'utf8');
const flushed = () => new Promise(resolve => setImmediate(resolve));
const idle = {version:'1.0.0', auto:true, source:'auto', state:'idle', message:'', can_install:false};
const available = {...idle, state:'available', latest:'1.1.0', notes:'<b>内容</b>',
  resolved_source:'github', can_install:true, last_checked:1700000000};

// Mock only the desktop update IPC and the read-only current-run check. No network.
function harness(desktop = true) {
  const nodes = new Map(), calls = [], timers = new Map(), visits = [];
  const mock = {status:idle, count:0, statusRead:async () => ({running_count:mock.count})};
  function node(id) {
    if (nodes.has(id)) return nodes.get(id);
    const handlers = {};
    const el = {hidden:['trigger','panel'].includes(id), dataset:{}, textContent:'',
      addEventListener(type, fn) { handlers[type] = fn; },
      emit(type = 'click', event = {}) { return handlers[type]?.({target:el, ...event}); },
      setAttribute(name, value) { this[name] = String(value); },
      removeAttribute(name) { delete this[name]; }, focus() {}, scrollIntoView() {}};
    nodes.set(id, el);
    return el;
  }
  const win = node('window');
  win.ledger = {getState:() => ({running_count:mock.count}), api:pathname => {
    assert.equal(pathname,'/api/state'); return mock.statusRead();
  }};
  if (desktop) win.__TAURI_INTERNALS__ = {invoke:async (cmd,args) => {
    calls.push([cmd,args && {...args}]);
    if (mock.onCall) return mock.onCall(cmd,args);
    return mock.status;
  }};
  vm.runInNewContext(script, {window:win, document:{getElementById:id => node(id.replace(/^app-update-/,''))},
    openSettings:() => visits.push('settings'), setSettingsTab:id => visits.push(id),
    setTimeout:(fn,ms) => { timers.set(fn,ms); return fn; }, clearTimeout:fn => timers.delete(fn)});
  async function poll() {
    assert.equal(timers.size,1,'there must be only one status poll');
    const fn = timers.keys().next().value;
    timers.delete(fn); fn(); await flushed();
  }
  function running(count) {
    mock.count = count; win.emit('ledger:state',{detail:{running_count:count}});
  }
  return {mock,node,calls,visits,running,poll};
}

async function run() {
  const browser = harness(false);
  assert.equal(browser.node('panel').hidden,true);
  assert.equal(browser.node('trigger').hidden,true);
  const {mock,node,calls,visits,running,poll} = harness();
  await flushed();
  assert.deepEqual(calls.map(c=>c[0]), ['app_update_status']);
  assert.equal(node('panel').hidden,false);
  assert.equal(node('trigger').hidden,true);
  assert.match(node('version').textContent,/1[.]0[.]0/);
  assert.doesNotMatch(node('panel').innerHTML,/<form|<button(?! type="button")/i);

  mock.status = {...idle,source:'gitee'};
  node('gitee').emit(); await flushed();
  assert.deepEqual(calls.at(-1),['app_update_settings',{source:'gitee',auto:true}]);
  assert.equal(node('gitee')['aria-pressed'],'true');
  mock.onCall = async () => { throw new Error('internal message'); };
  node('auto').checked = false; node('auto').emit('change'); await flushed();
  assert.deepEqual(calls.at(-1),['app_update_settings',{source:'gitee',auto:false}]);
  assert.equal(node('auto').checked,true,'failed save restores the last persisted setting');
  assert.doesNotMatch(node('message').textContent,/internal message/);
  let oldRead;
  mock.onCall = (cmd,args) => cmd === 'app_update_status' ? new Promise(resolve => { oldRead = resolve; }) : {...idle,...args};
  await poll();
  node('github').emit(); await flushed();
  oldRead(available); await flushed();
  assert.equal(node('github')['aria-pressed'],'true','a delayed poll cannot revert a source change');
  assert.equal(node('trigger').hidden,true);
  mock.onCall = null;

  mock.status = {...idle,state:'checking'};
  node('check').emit(); node('check').emit(); await flushed();
  assert.equal(calls.filter(c=>c[0]==='app_update_check').length,1);
  assert.equal(node('check').disabled,true);
  mock.status = available; await poll();
  assert.equal(node('trigger').hidden,false);
  assert.equal(node('trigger').textContent,'更新 1.1.0');
  assert.equal(node('notes').textContent,available.notes);
  node('trigger').emit(); assert.deepEqual(visits,['settings','about']);
  let finishRead;
  mock.statusRead = () => new Promise(resolve => { finishRead = resolve; });
  node('install').emit(); node('confirm').emit();
  node('settings-dialog').emit('close');
  finishRead({running_count:0}); await flushed();
  assert.equal(calls.some(c=>c[0]==='app_update_install'),false,'close cancels pending confirmation');
  node('install').emit(); assert.equal(node('confirmation').hidden,false);
  running(1); node('confirm').emit(); await flushed();
  assert.equal(node('confirmation').hidden,true,'a busy monitor revokes confirmation');
  assert.equal(node('install').disabled,true);
  running(0); mock.statusRead = async () => ({running_count:1});
  node('install').emit(); node('confirm').emit(); await flushed();
  assert.equal(calls.filter(c=>c[0]==='app_update_install').length,0,'check once more immediately before installation');
  running(0); mock.statusRead = async () => ({running_count:0});
  mock.status = {...available,state:'downloading',progress:35};
  node('install').emit(); node('confirm').emit(); node('confirm').emit(); await flushed();
  assert.deepEqual(calls.filter(c=>c[0]==='app_update_install'),[['app_update_install',{version:'1.1.0'}]]);
  assert.equal(node('progress').value,35);
  mock.status = {...mock.status,progress:null}; await poll();
  assert.equal(node('progress').value,undefined,'an unknown download total cannot retain the previous percentage');
  mock.status = {...idle,state:'error',message:'签名校验未通过'}; await poll();
  assert.equal(node('check').disabled,false);
  assert.match(node('message').textContent,/签名校验/);
  assert.match(node('check').textContent,/重试/);
  assert.equal(node('trigger').hidden,true);
  mock.status = {...available,can_install:false,message:'当前为便携版。'};
  node('check').emit(); await flushed();
  assert.equal(node('install').hidden,true,'portable builds offer no in-place installation');
  assert.match(node('message').textContent,/便携版/);
  console.log('Desktop update UI: browser isolation, preferences, polling, confirmation and detection guard passed');
}
run().catch(error=>{ console.error(error); process.exitCode=1; });
