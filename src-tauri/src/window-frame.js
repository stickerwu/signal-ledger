// Installed by Windows only on the bundled startup page and this dashboard.
// WebView2 reads the synchronous return value: 0 pending, true ready, false failed.
((ticket, url) => {
  if (location.href !== url || window !== window.top || !window.__TAURI_INTERNALS__?.invoke) return false;
  if (window.__ledgerFrame?.ticket >= ticket) return false;
  window.__ledgerFrame?.dispose(window.__ledgerFrame.ticket);
  const controls = document.getElementById('window-controls');
  const zones = document.querySelectorAll('.window-drag-zone');
  if (!controls || !zones.length || controls.childElementCount) return false;

  const invoke = async (command, args) => window.__TAURI_INTERNALS__.invoke('plugin:window|' + command, args);
  const root = document.documentElement;
  // A bundled Tauri page hashes its inline styles. Use the same constructed
  // stylesheet in both WebView2 documents, without adding inline CSP sources.
  const style = new CSSStyleSheet();
  style.replaceSync(`
    [data-native-frame="windows"] .window-drag-zone { user-select:none }
    [data-native-frame="windows"] #window-controls {
      display:flex; flex:0 0 138px; width:138px; height:46px; gap:0;
      align-self:flex-start; margin:0; padding:0; user-select:none;
    }
    #window-controls > button {
      display:grid; place-items:center; box-sizing:border-box;
      flex:0 0 46px; width:46px; height:46px; min-width:0; margin:0; padding:0;
      color:#272832; border:0; border-radius:0; background:transparent;
      box-shadow:none; cursor:default; transform:none;
    }
    #window-controls > button:hover { background:rgba(26,27,41,.065) }
    #window-controls > button:active { background:rgba(26,27,41,.11) }
    #window-controls > button:last-child:hover { color:white; background:#c42b1c }
    #window-controls > button:last-child:active { background:#a82519 }
    #window-controls > button:focus-visible { outline:2px solid currentColor; outline-offset:-4px }
    #window-controls svg { display:block; width:12px; height:12px; pointer-events:none }
  `);
  const dash = 'M1 6.5H11';
  const square = 'M1.5 1.5H10.5V10.5H1.5Z';
  const restore = 'M3.5 3.5V1.5H10.5V8.5H8.5 M1.5 3.5H8.5V10.5H1.5Z';
  const cross = 'M1 1L11 11M11 1L1 11';
  let maximized, revision = 0, failed = false;
  const active = () => window.__ledgerFrame?.ticket === ticket;
  function dispose(id) {
    if (id !== ticket || !active()) return;
    delete window.__ledgerFrame;
    delete root.dataset.nativeFrame;
    zones.forEach(zone => zone.removeAttribute('data-tauri-drag-region'));
    controls.hidden = true;
    controls.replaceChildren();
    document.adoptedStyleSheets = document.adoptedStyleSheets.filter(sheet => sheet !== style);
    window.removeEventListener('resize', syncMaximized);
  }
  const fallback = async () => {
    if (!active() || failed) return;
    failed = true;
    // Rust handles injection and startup failures. After successful startup,
    // keep the controls until Windows has restored a working native caption.
    if (maximized === undefined) return;
    try {
      await invoke('set_decorations', { value: true });
      dispose(ticket);
    } catch {
      console.warn('无法恢复系统标题栏。可用 Alt+F4 关闭窗口。');
    }
  };
  function icon(button, label, path) {
    button.title = label;
    button.setAttribute('aria-label', label);
    button.innerHTML = '<svg viewBox="0 0 12 12" fill="none" stroke="currentColor" aria-hidden="true"><path d="' + path + '"/></svg>';
  }
  function control(command, label, path) {
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.windowAction = command;
    icon(button, label, path);
    button.addEventListener('click', () => invoke(command).catch(fallback));
    controls.appendChild(button);
    return button;
  }

  function visible(button) {
    const rect = button.getBoundingClientRect();
    const css = getComputedStyle(button);
    return button.matches('button[aria-label]:enabled') && !!button.querySelector('svg path') &&
      button.checkVisibility?.({ checkOpacity: true, checkVisibilityCSS: true }) !== false &&
      rect.width >= 32 && rect.height >= 32 && rect.left >= 0 && rect.top >= 0 &&
      rect.right <= innerWidth + 1 && rect.bottom <= innerHeight + 1 &&
      css.visibility === 'visible' && css.pointerEvents !== 'none' && Number(css.opacity) > 0;
  }
  function status(id) {
    if (id !== ticket || !active() || failed || location.href !== url) return false;
    if (maximized === undefined) return 0;
    return root.dataset.nativeFrame === 'windows' && !controls.hidden &&
      controls.dataset.tauriDragRegion === 'false' && controls.childElementCount === 3 &&
      [...controls.children].every(visible) && [...zones].some(zone =>
        zone.dataset.tauriDragRegion === 'deep' && zone.offsetWidth && zone.offsetHeight);
  }
  window.__ledgerFrame = { ticket, status, dispose };
  document.adoptedStyleSheets = [...document.adoptedStyleSheets, style];
  control('minimize', '最小化', dash);
  const toggle = control('internal_toggle_maximize', '最大化', square);
  control('close', '关闭窗口', cross);
  controls.hidden = false;
  controls.setAttribute('role', 'group');
  controls.setAttribute('aria-label', '窗口控制');
  controls.setAttribute('data-tauri-drag-region', 'false');
  // Tauri's deep drag regions handle double clicks and skip interactive descendants.
  zones.forEach(zone => zone.setAttribute('data-tauri-drag-region', 'deep'));
  root.dataset.nativeFrame = 'windows';
  async function syncMaximized() {
    const current = ++revision;
    const next = await invoke('is_maximized').catch(() => null);
    if (!active() || current !== revision) return;
    if (typeof next !== 'boolean') return fallback();
    if (next === maximized) return;
    maximized = next;
    icon(toggle, next ? '还原' : '最大化', next ? restore : square);
  }
  window.addEventListener('resize', syncMaximized);
  syncMaximized().catch(fallback);
  return status(ticket);
})
