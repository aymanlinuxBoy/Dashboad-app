import type { ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { getJson } from '../api'
import { useCapabilities } from '../capabilities'
import ClusterSummary from './ClusterSummary'

type Metrics = {
  errors: string[]
  capabilities: string[]
  metrics: { metric: string; target: string; value: number; time: number }[]
}
const filters = {
  overview: /.*/,
  jobs: /^slurm_(jobs|queue)/,
  partitions: /^slurm_partition/,
  nodes: /^(CPU |Memory )/,
  gpu: /^GPU /,
  storage: /^Root disk /,
  network: /^Network /,
}
type View = keyof typeof filters

export function ExporterMetrics({ view }: { view: View }) {
  const { cluster, clusters, environment, target } = useCapabilities()
  const { data, isPending, error } = useQuery({
    queryKey: ['platform-metrics', cluster],
    queryFn: ({ signal }) => getJson<Metrics>('/api/platform-metrics', { cluster }, signal),
    staleTime: 20_000,
  })
  const rows = data?.metrics.filter(row => filters[view].test(row.metric))
  return <section className="overview">
    <div className="overview-title"><h1>{environment?.clusters[cluster]}</h1>
      <span className="context-label">{target?.platform} · {target?.environment}</span>
      <span className="updated">Prometheus · Auto-refresh 30s</span></div>
    {view === 'overview' && clusters.length > 1 && <ClusterSummary/>}
    {isPending && <p role="status">Reading exporter metrics…</p>}
    {error && <p role="alert">{error.message}</p>}
    {data?.errors.map(message => <p role="status" className="banner" key={message}>{message}</p>)}
    {rows && (rows.length === 0 ? <p className="muted">No current readings for this view.</p> :
      <div className="surface table-wrap"><table aria-label="Exporter metrics">
        <thead><tr><th>Metric</th><th>Target</th><th>Value</th><th>Evaluated</th></tr></thead>
        <tbody>{rows.map(({ metric, target: label, time, value }, index) => <tr key={index}>
          <td>{metric}</td><td>{label}</td><td><strong>{value.toLocaleString(undefined, { maximumFractionDigits: 2 })}</strong></td>
          <td>{new Date(time * 1000).toLocaleTimeString()}</td>
        </tr>)}</tbody></table></div>)}
  </section>
}

export default function PlatformMetrics({ view, children }: { view: View; children: ReactNode }) {
  return useCapabilities().exporter ? <ExporterMetrics view={view}/> : children
}
