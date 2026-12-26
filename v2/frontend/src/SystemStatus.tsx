import { useQuery } from '@tanstack/react-query'
import { getJson, type CollectorJob, type CollectorStatus } from './api'

// Shows whether the backend answers and how each background job is doing.
// A job is "stale" when its last success is older than three of its intervals while the collector is active.

type JobState = 'ok' | 'error' | 'waiting' | 'stale' | 'idle'

function jobState(job: CollectorJob, active: boolean, now: number): JobState {
  if (job.active === false) return 'idle'
  if (job.lastError) return 'error'
  if (job.lastOkAt == null) return 'waiting'
  if (active && now - job.lastOkAt * 1000 > 3 * job.intervalSeconds * 1000) return 'stale'
  return 'ok'
}

const LABELS: Record<JobState, { text: string; cls: string }> = {
  ok: { text: 'OK', cls: 'healthy' },
  error: { text: 'Failing', cls: 'critical' },
  waiting: { text: 'Waiting for first refresh', cls: 'info' },
  idle: { text: 'Idle', cls: 'info' },
  stale: { text: 'Stale', cls: 'warn' },
}

export default function SystemStatus() {
  const status = useQuery({
    queryKey: ['collector'],
    queryFn: () => getJson<CollectorStatus>('/api/collector'),
  })

  if (status.isPending) return <section className="panel"><h2>System status</h2><p role="status">Checking the backend…</p></section>
  if (status.isError) {
    return (
      <section className="panel">
        <h2>System status</h2>
        <p className="error">The backend is not answering: {status.error.message}</p>
        <p className="muted">Check that the backend is running (python -m api) and that the dev proxy points at it.</p>
      </section>
    )
  }

  const data = status.data
  if (!data.enabled) {
    return (
      <section className="panel">
        <h2>System status</h2>
        <p>The backend answers, but its background collector is turned off (--no-collector).</p>
      </section>
    )
  }

  const jobs = data.jobs ?? []
  const active = data.active ?? false
  const now = status.dataUpdatedAt
  const rows = jobs.map((job) => ({ job, state: jobState(job, active, now) }))
  const count = (s: JobState) => rows.filter((r) => r.state === s).length

  return (
    <section className="panel">
      <header>
        <h2>System status</h2>
        <span className="muted">Backend reachable · refreshed {new Date(now).toLocaleTimeString()}</span>
      </header>

      <p>
        Collector {active ? 'active' : 'idle'}. Only recently viewed data and configured log preloads refresh in the background.
        {data.idleSeconds != null && ` Each view goes idle after ${Math.round(data.idleSeconds / 60)} minutes without a request.`}
      </p>

      <div className="cards">
        <div className="card" data-tone={count('ok') ? 'ok' : undefined}>
          <span className="label">Jobs OK</span>
          <span className="number">{count('ok')}</span>
        </div>
        <div className="card" data-tone={count('error') ? 'critical' : undefined}>
          <span className="label">Failing</span>
          <span className="number">{count('error')}</span>
        </div>
        <div className="card" data-tone={count('waiting') + count('stale') ? 'warning' : undefined}>
          <span className="label">Waiting or stale</span>
          <span className="number">{count('waiting') + count('stale')}</span>
        </div>
      </div>

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Job</th>
              <th>Every</th>
              <th>Last success</th>
              <th>Status</th>
              <th>Error type</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ job, state }) => (
              <tr key={job.name}>
                <td>{job.name}</td>
                <td>{job.intervalSeconds} s</td>
                <td>{job.lastOkAt ? new Date(job.lastOkAt * 1000).toLocaleTimeString() : '—'}</td>
                <td>
                  <span className={`status ${LABELS[state].cls}`}>{LABELS[state].text}</span>
                </td>
                <td>{job.lastError ?? '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
