// Earlier WebKit versions support <dialog> but do not implement HTML popovers.
if (!('showPopover' in HTMLElement.prototype)) {
  const menu = document.getElementById('compare-tools');
  const trigger = document.querySelector('[popovertarget="compare-tools"]');
  if (menu && trigger) {
    function show(open) {
      menu.hidden = !open;
      trigger.setAttribute('aria-expanded', String(open));
    }
    show(false);
    trigger.addEventListener('click', () => show(menu.hidden));
    document.addEventListener('click', e => {
      if ((!menu.contains(e.target) && !trigger.contains(e.target)) || e.target.closest('[popovertargetaction="hide"]')) show(false);
    });
    document.addEventListener('keydown', e => {
      if (!menu.hidden && e.key === 'Escape') {
        show(false);
        trigger.focus();
      }
    });
  }
}

// Narrow windows overlay navigation instead of squeezing the timeline.
(() => {
  const root = document.documentElement;
  const toggle = document.getElementById('sidebar-toggle');
  const nav = document.getElementById('workspace-nav');
  const phone = matchMedia('(max-width:760px)');
  const tablet = matchMedia('(max-width:1000px)');
  let compact;
  let drawer = false;
  try {
    const saved = localStorage.getItem('sidebar-compact');
    if (saved === 'true' || saved === 'false') compact = saved === 'true';
  } catch { /* session only */ }
  function render() {
    const expanded = phone.matches ? drawer : !(compact ?? tablet.matches);
    root.dataset.nav = expanded ? 'open' : 'compact';
    toggle.setAttribute('aria-expanded', String(expanded));
    toggle.title = expanded ? '收起侧栏' : '展开侧栏';
    toggle.setAttribute('aria-label', toggle.title);
  }
  function close(restoreFocus) {
    if (!drawer) return;
    drawer = false;
    render();
    if (restoreFocus) toggle.focus({preventScroll:true});
  }
  toggle.addEventListener('click', () => {
    if (phone.matches) drawer = !drawer;
    else {
      compact = root.dataset.nav === 'open';
      try { localStorage.setItem('sidebar-compact', JSON.stringify(compact)); } catch { /* session only */ }
    }
    render();
    if (drawer) nav.querySelector('[aria-current]')?.focus({preventScroll:true});
  });
  nav.addEventListener('click', e => { if (e.target.closest('button')) close(true); });
  function outside(e) {
    if (!nav.contains(e.target) && !toggle.contains(e.target)) close(false);
  }
  document.addEventListener('pointerdown', outside);
  document.addEventListener('focusin', outside);
  document.addEventListener('keydown', e => { if (e.key === 'Escape') close(true); });
  phone.addEventListener('change', () => { drawer = false; render(); });
  tablet.addEventListener('change', render);
  render();
})();
