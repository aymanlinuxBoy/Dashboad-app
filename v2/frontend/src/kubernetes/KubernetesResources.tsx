import { useState } from 'react'
import { Activity, Boxes, Layers } from 'lucide-react'
import type { Cluster, WhWorkload } from '../api'
import type { OpenPod } from '../snapshot'
import type { ResourceTarget } from './resourceModel'
import ResourceBrowser from './ResourceBrowser'
import WorkloadHealthPanel from './WorkloadHealthPanel'

export default function KubernetesResources({ onPod }: { onPod: OpenPod }) {
  const [cluster, setCluster] = useState<Cluster>('downstream')
  const [view, setView] = useState<'browse' | 'health'>('browse')
  const [target, setTarget] = useState<ResourceTarget | null>(null)

  function inspect(w: WhWorkload) {
    setTarget({ id: w.kind.toLowerCase() + 's.apps', namespace: w.namespace, name: w.name })
    setView('browse')
  }

  return <section className="kube-panel">
    <header className="resource-header">
      <h2>Kubernetes resources</h2>
      <div className="resource-views" role="group" aria-label="Kubernetes view">
        <button aria-pressed={view === 'browse'} onClick={() => setView('browse')}><Boxes size={15} />Browse</button>
        <button aria-pressed={view === 'health'} onClick={() => { setView('health'); setTarget(null) }}>
          <Activity size={15} />Workload health
        </button>
      </div>
      <label className="rb-control cluster-picker">
        <Layers size={16} />
        <select value={cluster} aria-label="Cluster" onChange={e => {
          setTarget(null)
          setCluster(e.target.value as Cluster)
        }}>
          <option value="downstream">Downstream · GPU</option>
          <option value="upstream">Upstream · Control plane</option>
        </select>
      </label>
    </header>
    {view === 'browse' && <ResourceBrowser key={cluster} cluster={cluster} onPod={onPod} target={target} />}
    {/* Keep filters and expanded rows when inspecting a workload. Reset them on cluster changes. */}
    <WorkloadHealthPanel key={'health-'+cluster} cluster={cluster} active={view === 'health'}
      onInspect={inspect} onPod={onPod} />
  </section>
}
