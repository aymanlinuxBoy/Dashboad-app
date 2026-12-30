import { useCapabilities } from '../capabilities'
import { useState } from 'react'
import { Boxes } from 'lucide-react'
import { MetricsTable } from '../shared/MetricsTable'
import { useMetrics } from '../runai/runaiQueries'
import { useNodeReadiness } from './useNodeReadiness'
import NodeInventory from './NodeInventoryTable'
import NodeAlertForm from './NodeAlertForm'

export default function Nodes() {
  const { environment, cluster, rules } = useCapabilities()
  const metrics = useMetrics()
  const inventory = metrics.data?.sections.gpuNodes
  const inventoryError = metrics.error?.message || metrics.data?.errors.gpuNodes
  const { snapshot, statusFor } = useNodeReadiness()
  const [selected, setSelected] = useState<string | null>(null)
  function readyCount(type: string) {
    const states = inventory?.nodes.filter(n => n.gpuType === type).map(n => statusFor(n.name)) ?? []
    if (states.includes('Loading…')) return 'Loading…'
    if (states.includes('Unknown')) return '—'
    return states.filter(status => status === 'Ready').length
  }
  return <section className="panel">
    <header>
      <div className="node-name"><h2>Nodes</h2>
        <span className="context-label"><Boxes size={14}/>{environment?.clusters[cluster] || snapshot.data?.context || 'downstream'}</span>
      </div>
      {snapshot.data && <span className="updated">Kubernetes · Updated {new Date(snapshot.data.updatedAt).toLocaleTimeString()} · Auto-refresh 30s</span>}
    </header>
    <NodeInventory snapshot={snapshot} onAlert={rules ? setSelected : undefined}/>
    {selected && <NodeAlertForm key={selected} node={selected} onClose={() => setSelected(null)} />}
    {metrics.isLoading && <p className="muted" role="status">Loading Run:ai GPU inventory…</p>}
    {inventoryError && <p className="banner" role="status">
      Run:ai GPU inventory {inventory ? 'may be stale' : 'is unavailable'}. {inventoryError}
    </p>}
    {inventory && <details className="node-pools">
      <summary>Run:ai GPU inventory and node pools</summary>
      <h3>GPU nodes by type</h3>
      <MetricsTable title="GPU nodes by type" headers={['GPU type','Nodes','Ready','GPUs','GPU memory (GiB)']}
        rows={inventory.byType.map(t => ({ key: t.gpuType, cells: [t.gpuType,t.nodes,readyCount(t.gpuType),t.gpus,t.gpuMemoryGiB] }))} />
      <h3>Node pools</h3>
      <MetricsTable title="Run:ai node pools" headers={['Node','Kubernetes readiness','Node pool','GPU type','GPUs','GPU memory (GiB)']}
        rows={inventory.nodes.map(n => ({ key: n.name, cells: [n.name,statusFor(n.name),n.nodePool,n.gpuType,n.gpuCount,n.gpuMemoryGiB] }))} />
    </details>}
  </section>
}
