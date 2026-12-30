import { Server } from 'lucide-react'
import { Usage } from '../overview/OverviewCharts'
import { nodeInventory } from './nodeInventory'
import type { useSnapshot } from '../kubernetes/snapshot'

export default function NodeInventory({ snapshot, onAlert }: {
  snapshot: ReturnType<typeof useSnapshot>
  onAlert?: (node: string) => void
}) {
  if (snapshot.isPending) return <p role="status">Loading Kubernetes nodes…</p>
  if (snapshot.isError) return <p role="alert">Kubernetes inventory unavailable. {snapshot.error.message}</p>
  const nodes = nodeInventory(snapshot.data)
  const { errors } = snapshot.data
  if (!nodes) return <p role="alert">Kubernetes nodes unavailable. {errors.nodes}</p>
  if (!nodes.length) return <p role="status">Kubernetes returned no nodes.</p>
  const ready = nodes.filter(n => n.readiness === 'Ready').length
  return <>
    <div className="panel-heading">
      <h3>Node inventory</h3>
      <span className={'status ' + (ready === nodes.length ? 'healthy' : 'warn')}>{ready} of {nodes.length} ready</span>
    </div>
    {errors.nodeMetrics && <p className="banner" role="status">CPU and memory usage unavailable. {errors.nodeMetrics}</p>}
    {errors.pods && <p className="banner" role="status">Pod counts unavailable. {errors.pods}</p>}
    <div className="table-wrap"><table aria-label="Node inventory">
      <thead><tr>
        <th>Node</th><th>Readiness</th><th>CPU</th><th>Memory</th><th>Pods</th><th>Allocatable GPUs</th>{onAlert && <th>Alerts</th>}
      </tr></thead>
      <tbody>{nodes.map(n => <tr key={n.name}>
        <td><span className="node-name"><Server size={15}/>{n.name}</span></td>
        <td><span className={'status ' + (n.readiness === 'Ready' ? 'healthy' : n.readiness === 'NotReady' ? 'critical' : 'info')}>
          {n.readiness}
        </span></td>
        <td><Usage value={n.cpuPct} color="var(--blue)"/></td>
        <td><Usage value={n.memPct} color="var(--violet)"/></td>
        <td>{n.pods ?? '—'} <span className="muted">/ {n.maxPods || '—'}</span></td>
        <td>{n.gpus ?? '—'}{n.gpuProduct && <span className="muted"> · {n.gpuProduct}</span>}</td>
        {onAlert && <td><button type="button" aria-label={'Set alerts for ' + n.name} onClick={() => onAlert(n.name)}>Set alert</button></td>}
      </tr>)}</tbody>
    </table></div>
  </>
}
