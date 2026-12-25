// Native-only: the dashboard in a browser has no update controls or polling.
(() => {
  'use strict';
  const bridge = window.__TAURI_INTERNALS__;
  if (typeof bridge?.invoke !== 'function') return;
  const el = name => document.getElementById('app-update-' + name);
  const panel = el('panel'), trigger = el('trigger');
  if (!panel || !trigger) return;
  panel.innerHTML = `
    <div class="app-update-heading">
      <h3>应用更新 <span id="app-update-version"></span></h3>
      <span id="app-update-last"></span>
    </div>
    <div class="app-update-box">
      <div class="app-update-row">
        <div class="app-update-status" role="status">
          <b id="app-update-message"></b>
          <progress id="app-update-progress" max="100" aria-label="下载与验证进度" hidden></progress>
        </div>
        <div class="app-update-actions">
          <button type="button" class="button small" id="app-update-check">检查更新</button>
          <button type="button" class="button small" id="app-update-install" aria-controls="app-update-confirmation" hidden>下载并安装</button>
        </div>
      </div>
      <details id="app-update-release" hidden><summary>版本说明</summary><p id="app-update-notes"></p></details>
      <p id="app-update-guard" role="status" hidden></p>
      <div id="app-update-confirmation" class="app-update-row" hidden>
        <p id="app-update-question"></p>
        <div class="app-update-actions">
          <button type="button" class="button small" id="app-update-cancel">取消</button>
          <button type="button" class="button small" id="app-update-confirm" aria-describedby="app-update-question">确认安装</button>
        </div>
      </div>
      <div class="app-update-row app-update-options">
        <label><input type="checkbox" id="app-update-auto">每天自动检查</label>
        <div role="group" aria-label="应用更新源" class="app-update-sources">
          <span>更新源</span>
          <button type="button" id="app-update-source-auto">自动</button>
          <button type="button" id="app-update-github">GitHub</button>
          <button type="button" id="app-update-gitee">Gitee</button>
        </div>
      </div>
      <small id="app-update-hint"></small>
    </div>`;
  panel.hidden = false;
  const sources = {auto:el('source-auto'), github:el('github'), gitee:el('gitee')};
  const polling = new Set(['checking','downloading','installing']);
  let status, pending, timer, sequence = 0, error = '', confirmation = null;
  let running = window.ledger?.getState()?.running_count;

  function render() {
    const s = status || {};
    const busy = polling.has(s.state) || !!pending;
    const available = s.state === 'available' && s.latest && s.latest !== s.version;
    const installable = available && s.can_install;
    const checking = s.state === 'checking' || pending === 'check';
    const downloading = s.state === 'downloading';
    const progress = downloading && Number.isFinite(s.progress) ? s.progress : null;
    if (!installable || confirmation !== s.latest || running !== 0) confirmation = null;
    trigger.hidden = !available;
    trigger.disabled = !window.ledger?.getState() || busy;
    if (available) trigger.textContent = '更新 ' + s.latest;
    el('version').textContent = s.version ? '当前版本 ' + s.version : '';
    el('last').textContent = s.last_checked ? '上次检查 ' + new Date(s.last_checked * 1000).toLocaleString('zh-CN',
      {month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hour12:false}) +
      (s.resolved_source ? ' · ' + sources[s.resolved_source].textContent : '') : '';
    panel.dataset.state = error ? 'error' : s.state || 'idle';
    const message = pending === 'install' ? '正在确认检测状态…' : available ? s.latest + ' · ' + s.message : s.message;
    el('message').textContent = error || (message || '正在读取版本信息…') + (progress === null ? '' : ' ' + progress + '%');
    el('progress').hidden = !downloading;
    if (progress === null) el('progress').removeAttribute('value');
    else el('progress').value = progress;
    el('check').textContent = checking ? '正在检查…' : s.state === 'error' || (!status && error) ? '重试' : '检查更新';
    el('check').disabled = busy || !!confirmation || (!status && !error);
    el('install').hidden = !installable || !!confirmation;
    el('install').disabled = busy || running !== 0;
    el('release').hidden = !available || !s.notes;
    el('notes').textContent = available ? s.notes || '' : '';
    el('guard').hidden = !installable || running === 0;
    el('guard').textContent = running > 0 ? '有 ' + running + ' 条线路正在检测，请在检测结束后安装。' : '等待本机检测状态同步后才能安装。';
    el('confirmation').hidden = !confirmation;
    el('confirm').disabled = busy || !confirmation;
    el('question').textContent = confirmation ? '安装 ' + confirmation + ' 后会重启应用，请先保存未提交的修改。' : '';
    if (pending !== 'settings') el('auto').checked = !!s.auto;
    el('auto').disabled = busy || !status || !!confirmation;
    for (const [source,button] of Object.entries(sources)) {
      button.disabled = el('auto').disabled;
      button.setAttribute('aria-pressed', String(source === s.source));
    }
    el('hint').textContent = pending === 'settings' ? '正在保存…' : '更新偏好即时保存。' +
      (s.source === 'auto' ? '自动模式优先使用 GitHub，连接失败时尝试 Gitee。' : '安装前会验证更新包签名。');
  }

  // A background read may finish after a manual operation. Only the newest
  // operation can change the displayed version or schedule another poll.
  async function request(operation = 'status', args) {
    if (pending || (operation !== 'status' && polling.has(status?.state))) return;
    const id = ++sequence;
    clearTimeout(timer);
    if (operation !== 'status') {
      pending = operation;
      error = '';
      render();
    }
    try {
      if (operation === 'install') {
        const fresh = await window.ledger.api('/api/state');
        if (fresh.running_count !== 0) running = fresh.running_count;
        if (running !== 0 || confirmation !== args.version) return;
        confirmation = null;
      }
      const result = await bridge.invoke('app_update_' + operation, args);
      if (id !== sequence) return;
      status = result;
      error = '';
    } catch {
      if (id !== sequence) return;
      confirmation = null;
      error = operation === 'settings' ? '更新偏好未保存，已恢复原设置。' :
        operation === 'install' ? '未能开始安装，请确认本机服务状态后重试。' : '无法读取应用更新状态，请重试。';
    } finally {
      if (id === sequence) {
        pending = null;
        render();
        timer = setTimeout(() => request(), error ? 10000 : polling.has(status?.state) ? 800 : 60000);
      }
    }
  }

  trigger.addEventListener('click', () => {
    if (trigger.disabled || trigger.hidden) return;
    openSettings();
    setSettingsTab('about', true);
  });
  el('auto').addEventListener('change', () => {
    if (!el('auto').disabled) request('settings', {auto:el('auto').checked, source:status.source});
  });
  for (const [source,button] of Object.entries(sources)) {
    button.addEventListener('click', () => {
      if (!button.disabled && source !== status.source) request('settings', {source, auto:status.auto});
    });
  }
  el('check').addEventListener('click', () => {
    if (!el('check').disabled) request(status ? 'check' : 'status');
  });
  el('install').addEventListener('click', () => {
    if (el('install').hidden || el('install').disabled) return;
    confirmation = status.latest;
    render();
    el('cancel').focus();
  });
  el('cancel').addEventListener('click', () => {
    confirmation = null;
    render();
    el('install').focus();
  });
  el('confirm').addEventListener('click', () => {
    if (confirmation && running === 0) request('install', {version:confirmation});
  });
  document.getElementById('settings-dialog').addEventListener('close', () => {
    if (confirmation) { confirmation = null; render(); }
  });
  window.addEventListener('ledger:state', ({detail}) => {
    if (running !== detail.running_count) { running = detail.running_count; render(); }
  });
  render();
  request();
})();
