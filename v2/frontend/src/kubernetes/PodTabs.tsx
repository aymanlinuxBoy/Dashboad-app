import { useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Box, FileCode2 } from 'lucide-react'
import { inspect, type PodTarget } from './podClient'
import { Overview, Environment, Specification, PodMetrics, type Inspection } from './PodInspection'
import type { PodView } from '../snapshot'
import ResourceEvents from './ResourceEvents'
import ResourceTabs from './ResourceTabs'
import ResourceYaml from './ResourceYaml'

const labels: Record<PodView, string> = { details: 'Details', metrics: 'Metrics', spec: 'Spec', environment: 'Environment', events: 'Events', logs: 'Logs' }

export default function PodTabs({ target, view, onChange, children }: {
  target: PodTarget; view: PodView; onChange: (view: PodView) => void; children?: ReactNode
}) {
  const [yaml, setYaml] = useState(false)
  const query = useQuery({ queryKey: ['pod-inspect', target], queryFn: () => inspect<Inspection>(target, 'details'), retry: false })
  const tabs = (Object.keys(labels) as PodView[]).filter(v => children || v !== 'logs')
  const data = query.isError ? undefined : query.data
  const current = { ...target, uid: data?.uid ?? target.uid }
  return <div className="pi">
    {children && <div className="pi-identity">
      <div><Box size={18}/><strong>{target.pod}</strong>
        {data && <span className={'status '+(data.status === 'Running' ? 'healthy' : data.status === 'Failed' ? 'critical' : 'info')}>{data.status}</span>}
      </div>
      <button onClick={() => setYaml(true)}><FileCode2 size={15}/>View YAML</button>
    </div>}
    <div className="pi-meta">{target.cluster} / {target.namespace}
      {data && <> · {data.node || 'Unscheduled'} · {data.ready} ready · {data.containers.reduce((n,c) => n+(c.restarts ?? 0),0)} restarts</>}
    </div>
    <ResourceTabs title="Pod views" tabs={tabs} labels={labels} view={view} onChange={onChange}>
      {query.isPending && <p role="status">Loading pod details…</p>}
      {query.error && <p role="alert">{query.error.message} <button onClick={() => query.refetch()}>Retry</button></p>}
      {view === 'logs' && children}
      {data && view === 'events' && <ResourceEvents kind="pod" target={{
        cluster: target.cluster, namespace: target.namespace, name: target.pod, uid: current.uid || '',
      }}/>}
      {data && view === 'details' && <Overview data={data}/>}
      {data && view === 'spec' && <Specification data={data}/>}
      {data && view === 'environment' && <Environment data={data}/>}
      {data && view === 'metrics' && <PodMetrics target={current} data={data}/>}
    </ResourceTabs>
    {yaml && <ResourceYaml target={{ cluster: target.cluster, namespace: target.namespace,
      resource: 'pods', kind: 'Pod', name: target.pod, uid: current.uid || '' }} close={() => setYaml(false)}/>}
  </div>
}
