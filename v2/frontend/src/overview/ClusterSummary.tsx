import { ChevronDown } from 'lucide-react'
import { useState } from 'react'
import { useQueries } from '@tanstack/react-query'
import { isExporter, useCapabilities } from '../capabilities'
import { snapshotOptions } from '../kubernetes/snapshot'
import { clusterCounts, clusterTotals } from './clusterCounts'

function Inventory() {
  const { clusters: all, cluster, targets, selectCluster, environment } = useCapabilities()
  const clusters = all.filter(id => !isExporter(targets[id]))
  const exporters = all.filter(id => isExporter(targets[id]))
  const results = useQueries({ queries: clusters.map(snapshotOptions) })
  const rows = results.map(query => clusterCounts(query.isError ? undefined : query.data))
  const totals = clusterTotals(rows)
  const pending = results.some(q => q.isPending)
  const incomplete = totals.nodes == null || totals.pods == null
  function cells(row: typeof totals) {
    return <>
      <td data-field="Ready nodes">{row.nodes == null ? '—' : row.ready + ' / ' + row.nodes}</td>
      <td data-field="Pods">{row.pods ?? '—'}</td><td data-field="Allocatable GPUs">{row.gpus ?? '—'}</td>
    </>
  }
  return <div className="table-wrap cluster-inventory">
    <table aria-label="All clusters inventory">
      <thead><tr><th>Cluster</th><th>Ready nodes</th><th>Pods</th><th>Allocatable GPUs</th><th>Inventory</th></tr></thead>
      <tbody>{clusters.map((id, i) => {
        const query = results[i]
        const row = rows[i]
        const label = environment?.clusters[id] ?? id
        return <tr key={id}>
          <th scope="row">{id === cluster ? <strong>{label} · Selected</strong> :
            <button className="link" onClick={() => selectCluster?.(id)}>{label}</button>}</th>
          {cells(row)}
          <td data-field="Inventory">{query.isPending ? 'Loading…' : query.isError ? <span className="status warn">Unavailable</span> :
            row.nodes == null || row.pods == null ? <span className="status warn">Partial</span> :
              new Date(query.data.updatedAt).toLocaleTimeString()}</td>
        </tr>
      })}
      {exporters.map(id => <tr key={id}>
        <th scope="row"><button className="link" onClick={() => selectCluster?.(id)}>{environment?.clusters[id]}</button></th>
        <td colSpan={4}>{targets[id].platform} · Exporter metrics</td>
      </tr>)}</tbody>
      {clusters.length > 0 && <tfoot><tr><th scope="row">{exporters.length ? 'Kubernetes total' : 'Total'}</th>{cells(totals)}
        <td data-field="Inventory" role="status">{pending ? 'Loading…' : incomplete ? 'Incomplete' : 'Complete'}</td></tr></tfoot>}
    </table>
  </div>
}

export default function ClusterSummary() {
  const [expanded, setExpanded] = useState(false)
  const { clusters } = useCapabilities()
  return <details className="surface breakdown" onToggle={e => setExpanded(e.currentTarget.open)}>
    <summary>All clusters ({clusters.length})<ChevronDown size={16}/></summary>
    {expanded && <Inventory/>}
  </details>
}
