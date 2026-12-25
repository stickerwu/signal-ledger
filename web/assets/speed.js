// One formatter for the static history views and the live Vue workspace.
globalThis.LedgerSpeed = (() => {
  const value = n => Number.isFinite(n) && n >= 0 ? n : null;
  function format(performance) {
    const ms = value(performance?.ttft_ms), rate = value(performance?.tokens_per_second);
    const latency = ms === null ? '—' : ms < 1000 ? Math.round(ms)+' ms' : (ms/1000).toFixed(2)+' s';
    const speed = rate === null ? '—' : (performance.estimated ? '≈' : '')+rate.toFixed(1)+' tok/s';
    return {latency, speed, text:'首字 '+latency+' · 输出 '+speed};
  }
  function current(t) {
    if (t.offline) return null;
    if (t.active_run) return t.active_run.performance;
    return t.latest?.state==='complete' && !['pending','stale'].includes(t.signal) ? t.latest.performance : null;
  }
  return {format, current};
})();
