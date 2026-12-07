import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { getJson, type Cluster } from './api'

type NodeTotals = {
  node: string
  instance: string | null
  uptimePct: number | null
  uptimeSeconds: number
  downtimeSeconds: number
  noDataSeconds: number
  reboots: number
}

type Report = {
  updatedAt: string
  window: { start: string; end: string; days: number }
  warning: string | null
  errors: Record<string, string>
  nodes: NodeTotals[]
}

// Only the fields this view needs from GET /api/kubernetes.
type KubeSnapshot = { nodes: { name: string; ready: boolean }[] }

type Tone = 'ok' | 'warning' | 'critical' | 'muted'
type Issue = { node: string; severity: 'critical' | 'warning'; text: string }

function duration(seconds: number) {
  const minutes = Math.round(seconds / 60)
  return Math.floor(minutes / 60) + ' h ' + minutes % 60 + ' m'
}

// Green at 99.5% and above, amber from 98%, red below that. No observed time is muted.
function toneFor(pct: number | null): Tone {
  if (pct === null) return 'muted'
  if (pct >= 99.5) return 'ok'
  if (pct >= 98) return 'warning'
  return 'critical'
}

// A ring of up (green) and down (red) shares. Shares are of observed time, the same basis as the
// uptime percentage, so a fully up node is a full green ring. With no observed time it is grey.
function UptimeRing({ up, label, center, size }: { up: number | null; label: string; center: string; size: string }) {
  const upPct = up === null ? 0 : Math.max(0, Math.min(100, up))
  const downPct = up === null ? 0 : 100 - upPct
  return (
    <div className="uptime-ring" style={{ width: size, height: size }}>
      <svg viewBox="0 0 36 36" role="img" aria-label={label}>
        <circle className="ring-track" cx="18" cy="18" r="15.9" pathLength={100} />
        {downPct > 0 && <circle className="ring-down" cx="18" cy="18" r="15.9" pathLength={100}
          strokeDasharray={`${downPct} ${100 - downPct}`} strokeDashoffset={-upPct} />}
        {upPct > 0 && <circle className="ring-up" cx="18" cy="18" r="15.9" pathLength={100}
          strokeDasharray={`${upPct} ${100 - upPct}`} />}
      </svg>
      <span className="uptime-ring-center" aria-hidden="true">{center}</span>
    </div>
  )
}

function Legend() {
  return <div className="avail-legend" aria-label="Colour key">
    <span><i style={{ background: 'var(--ok)' }} />Up</span>
    <span><i style={{ background: 'var(--err)' }} />Down</span>
    <span><i style={{ background: 'var(--chip)', border: '1px solid var(--border)' }} />No data</span>
  </div>
}

function ClusterAvailability({ cluster, days, level }: { cluster: Cluster; days: string; level: string }) {
  const query = useQuery({
    queryKey: ['availability', cluster, days, level],
    queryFn: async () => {
      const result = await getJson<Report | { error: string }>('/api/availability', { cluster, days, level })
      if ('error' in result) throw new Error(result.error)
      return result
    },
  })
  // Current node status comes from Kubernetes, because the availability report only covers the window.
  const kube = useQuery({
    queryKey: ['kubernetes', cluster],
    queryFn: () => getJson<KubeSnapshot>('/api/kubernetes', { cluster }),
  })

  const data = query.data
  const title = cluster === 'downstream' ? 'GPU cluster (downstream)' : 'Control plane (upstream)'
  const notReady = new Set((kube.data?.nodes ?? []).filter(n => !n.ready).map(n => n.name))

  // Cluster totals, over observed time only (the same basis as the uptime percentage).
  const totals = (data?.nodes ?? []).reduce((acc, n) => ({
    up: acc.up + n.uptimeSeconds, down: acc.down + n.downtimeSeconds, noData: acc.noData + n.noDataSeconds,
  }), { up: 0, down: 0, noData: 0 })
  const observedSeconds = totals.up + totals.down
  const clusterUp = observedSeconds ? 100 * totals.up / observedSeconds : null
  const reboots = data?.nodes.reduce((sum, n) => sum + n.reboots, 0) ?? 0

  // Attention list: nodes NotReady now, or whose window uptime is below the thresholds.
  const issues: Issue[] = []
  const matched = new Set<string>()
  for (const n of data?.nodes ?? []) {
    const down = notReady.has(n.node)
    if (down) matched.add(n.node)
    if (down) issues.push({ node: n.node, severity: 'critical', text: 'Down now (NotReady)' })
    else if (n.uptimePct !== null && n.uptimePct < 98)
      issues.push({ node: n.node, severity: 'critical', text: `uptime ${n.uptimePct}% over ${data?.window.days} days` })
    else if (n.uptimePct !== null && n.uptimePct < 99.5)
      issues.push({ node: n.node, severity: 'warning', text: `uptime ${n.uptimePct}% over ${data?.window.days} days` })
  }
  for (const name of notReady) {
    if (!matched.has(name)) issues.push({ node: name, severity: 'critical', text: 'Down now (NotReady)' })
  }
  const criticals = issues.filter(i => i.severity === 'critical')
  const warnings = issues.filter(i => i.severity === 'warning')

  return <section className="panel avail-cluster">
    <h2>{title}</h2>
    {query.isPending && <p role="status">Loading availability…</p>}
    {query.isError && <p className="error" role="alert">{query.error.message}</p>}
    {data && <>
      <p className="muted">{data.window.start.slice(0, 10)} to {data.window.end.slice(0, 10)} UTC · Refreshed {new Date(data.updatedAt).toLocaleString()}</p>
      {data.warning && <p role="status">{data.warning}</p>}
      {Object.entries(data.errors).map(([key, message]) => <p key={key} role="alert">{key}: {message}</p>)}
      {kube.isError && <p className="muted" role="status">Current node status unavailable: {kube.error.message}</p>}

      {criticals.length > 0 && <div className="avail-alert" data-severity="critical" role="alert">
        <strong>{criticals.length} node{criticals.length > 1 ? 's' : ''} need{criticals.length > 1 ? '' : 's'} attention</strong>
        <ul>{criticals.map(i => <li key={i.node}><b>{i.node}</b> · {i.text}</li>)}</ul>
      </div>}
      {criticals.length === 0 && warnings.length > 0 && <div className="avail-alert" data-severity="warning" role="status">
        <strong>{warnings.length} node{warnings.length > 1 ? 's are' : ' is'} below 99.5% uptime</strong>
        <ul>{warnings.map(i => <li key={i.node}><b>{i.node}</b> · {i.text}</li>)}</ul>
      </div>}

      <div className="avail-hero">
        <UptimeRing up={clusterUp} size="9rem"
          label={`Cluster uptime ${clusterUp === null ? 'unknown' : clusterUp.toFixed(2) + '%'}`}
          center={clusterUp === null ? '—' : clusterUp.toFixed(2) + '%'} />
        <div className="avail-stats">
          <div className="avail-stat" data-tone={toneFor(clusterUp)}>
            <span className="label">Uptime (observed time)</span>
            <span className="number">{clusterUp === null ? '—' : clusterUp.toFixed(2) + '%'}</span>
          </div>
          <div className="avail-stat"><span className="label">Nodes</span><span className="number">{data.nodes.length}</span></div>
          <div className="avail-stat"><span className="label">Total downtime</span><span className="number">{duration(totals.down)}</span></div>
          {level === 'vm' && <div className="avail-stat"><span className="label">Reboots</span><span className="number">{reboots}</span></div>}
        </div>
      </div>
      <Legend />

      {data.nodes.length === 0 ? <p>No node data returned.</p> : <>
        <div className="avail-grid">
          {data.nodes.map(n => {
            const down = notReady.has(n.node)
            const observed = n.uptimeSeconds + n.downtimeSeconds
            const upShare = observed ? 100 * n.uptimeSeconds / observed : null
            const tone: Tone = down ? 'critical' : toneFor(n.uptimePct)
            // A node that is NotReady now is shown as a fully red ring.
            const ringUp = down ? 0 : upShare
            const centre = down ? 'Down' : n.uptimePct === null ? '—' : n.uptimePct + '%'
            return <article key={n.instance ?? n.node} className="avail-node" data-tone={tone}>
              <UptimeRing up={ringUp} size="5rem"
                label={`${n.node}: ${down ? 'down now' : n.uptimePct === null ? 'no observed time' : n.uptimePct + '% uptime'}`}
                center={centre} />
              <div className="avail-node-body">
                <h3>{n.node}</h3>
                {down && <p className="avail-badge">Down now</p>}
                <p className="muted">Down {duration(n.downtimeSeconds)}</p>
                <p className="muted">No data {duration(n.noDataSeconds)}</p>
                {level === 'vm' && <p className="muted">Reboots {n.reboots}</p>}
              </div>
            </article>
          })}
        </div>

        <details className="avail-table">
          <summary>Show detailed table</summary>
          <div className="table-wrap"><table>
            <thead><tr><th>Node</th><th>Uptime</th><th>Up</th><th>Down</th><th>No data</th>{level === 'vm' && <th>Reboots</th>}</tr></thead>
            <tbody>{data.nodes.map(n => <tr key={n.instance ?? n.node}><th scope="row">{n.node}</th>
              <td>{n.uptimePct === null ? '—' : n.uptimePct + '%'}</td>
              <td>{duration(n.uptimeSeconds)}</td><td>{duration(n.downtimeSeconds)}</td><td>{duration(n.noDataSeconds)}</td>
              {level === 'vm' && <td>{n.reboots}</td>}</tr>)}</tbody>
          </table></div>
        </details>
      </>}
    </>}
  </section>
}

// Which clusters a panel shows. The dashboard tab shows both; a custom tab can show one.
export default function Availability({ clusters = ['downstream', 'upstream'] }: { clusters?: Cluster[] }) {
  const [days, setDays] = useState('30')
  const [level, setLevel] = useState('vm')
  return <>
    <section className="panel"><h2>Node availability</h2>
      <div className="controls"><label>Source <select value={level} onChange={e => setLevel(e.target.value)}>
        <option value="vm">VM level (node-exporter)</option><option value="kubernetes">Kubernetes Ready</option>
      </select></label>{' '}
      <label>Window <select value={days} onChange={e => setDays(e.target.value)}>
        {[7, 10, 30, 90].map(n => <option key={n} value={n}>Last {n} days</option>)}
      </select></label></div>
    </section>
    {clusters.map(cluster => <ClusterAvailability key={cluster} cluster={cluster} days={days} level={level} />)}
  </>
}
