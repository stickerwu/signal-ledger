export const TEMPORARY_LIMIT = 100
export const isRunning = row => row.state === 'queued' || row.state === 'running'

// A temporary selection comes from the live catalog, including unscheduled models.
export function temporaryRoutes(state) {
  if (!state?.catalog?.router_ready) return []
  const targets = new Map((state.targets || []).map(t => [t.id, t]))
  const routes = new Map()
  for (const p of state.catalog.providers || []) {
    if (!p.active) continue
    for (const m of p.models || []) {
      if (!m?.model) continue
      const id = p.id + '::' + m.model
      const target = targets.get(id)
      routes.set(id, {id, provider_id:p.id, provider_name:p.name || p.id, model:m.model,
        protocol:m.protocol, available:!target?.active_run})
    }
  }
  return [...routes.values()]
}

export function temporaryIssue(selection, routes) {
  if (!selection.size) return '请选择至少一条线路'
  if (selection.size > TEMPORARY_LIMIT) return '每轮最多选择 ' + TEMPORARY_LIMIT + ' 条线路'
  const chosen = routes.filter(r => selection.has(r.id))
  if (chosen.length !== selection.size) return '部分已选线路已下线，请移除后重试'
  if (chosen.some(r => !r.available)) return '部分线路正在检测，请等待完成或移除忙碌线路'
  return ''
}

export async function submitTemporary(api, selection, routes) {
  const issue = temporaryIssue(selection, routes)
  if (issue) throw new Error(issue)
  return api('/api/run', {target_id:'temporary', target_ids:[...selection]})
}

// Never show the next automatic round as the result of this one-off request.
export function reconcileRuns(rows, targets) {
  const byId = new Map(targets.map(t => [t.id, t]))
  return rows.map(row => {
    if (!isRunning(row)) return row
    const t = byId.get(row.target_id)
    if (!t) return row
    const run = [t.active_run, t.latest, ...(t.recent_observations || [])].find(item => item?.id === row.id)
    if (!run || (isRunning(run) && ((run.progress ?? 0) < row.progress || (row.state === 'running' && run.state === 'queued')))) return row
    return {...row, state:run.state, signal:run.signal, error:run.error, finished_at:run.finished_at,
      progress:run.progress ?? (run.state === 'complete' ? 3 : row.progress),
      candidate:run.candidate ?? run.result?.prediction,
      candidate_label:run.candidate_label ?? (run.fingerprint_source === 'lm-detector' ? run.result?.prediction_name : null),
      performance:run.performance, probability:run.probability ?? run.result?.probability}
  })
}

export function formatMatch(row) {
  const candidate = row.candidate_label || row.candidate
  if (!candidate) return '—'
  return candidate + (Number.isFinite(row.probability) ? ' · ' + (row.probability * 100).toFixed(2) + '%' : '')
}
