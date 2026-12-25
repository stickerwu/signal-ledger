// Earlier WebKit versions support <dialog> but do not implement HTML popovers.
if (!('showPopover' in HTMLElement.prototype)) {
  const menu = document.getElementById('compare-tools');
  const trigger = document.querySelector('.compare-tools-trigger');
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
