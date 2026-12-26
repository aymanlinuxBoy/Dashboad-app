import type { Workload } from './runaiQueries'

export function workloadDuration(w: Pick<Workload, 'runningSeconds' | 'pendingSeconds'>) {
  const seconds = w.runningSeconds ?? w.pendingSeconds
  if (seconds == null) return '—'
  return (w.runningSeconds == null ? 'Pending ' : '') + Math.floor(seconds / 3600) + ' h ' + Math.floor(seconds % 3600 / 60) + ' m'
}
