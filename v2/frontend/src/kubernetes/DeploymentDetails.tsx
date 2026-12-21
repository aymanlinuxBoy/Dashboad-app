import { useMemo, useState, type ReactNode } from 'react'
import { RefreshCw } from 'lucide-react'
import type { Cluster } from '../api'
import type { OpenPod } from '../snapshot'
import { deploymentPods } from './deploymentPods'
import { age, resourceKey, type Resource } from './resourceModel'
import { useResourceList } from './resourceQueries'
import ResourceEvents from './ResourceEvents'
import ResourceStatus from './ResourceStatus'
import ResourceTabs from './ResourceTabs'

type Props = { item: Resource; cluster: Cluster; onPod: OpenPod }
type View = 'details' | 'events'

export default function DeploymentDetails({ item, cluster, onPod, children }: Props & { children: ReactNode }) {
  const [view, setView] = useState<View>('details')
  return <ResourceTabs<View> title="Deployment views" tabs={['details', 'events']}
    labels={{ details: 'Overview', events: 'Events' }} view={view} onChange={setView}>
    {view === 'details' && <>
      <DeploymentPods item={item} cluster={cluster} onPod={onPod}/>
      {children}
    </>}
    {view === 'events' && (item.uid
      ? <ResourceEvents kind="deployment" target={{ cluster, namespace: item.namespace, name: item.name, uid: item.uid }}/>
      : <p role="alert">Deployment UID unavailable. Refresh the resource list.</p>)}
  </ResourceTabs>
}

function DeploymentPods({ item, cluster, onPod }: Props) {
  const sets = useResourceList(cluster, 'replicasets.apps', item.namespace, { retry: false })
  const pods = useResourceList(cluster, 'pods', item.namespace, { retry: false })
  const complete = sets.complete && pods.complete
  const children = useMemo(() => complete ? deploymentPods(item, sets.data ?? [], pods.data ?? []) : [],
    [complete, item, sets.data, pods.data])
  const [filter, setFilter] = useState('')
  const matches = children.filter(({ pod, owner }) =>
    [pod.name, owner, pod.details.Node, pod.status].join(' ').toLowerCase().includes(filter.trim().toLowerCase()))
  const error = sets.error || pods.error
  return <section className="rb-owned" aria-label="Deployment pods">
    <header><strong>Pods {complete && item.uid && '· '+children.length}</strong>
      <button className="icon" aria-label="Refresh deployment pods" disabled={sets.isFetching || pods.isFetching}
        onClick={() => { void sets.refetch(); void pods.refetch() }}><RefreshCw size={14}/></button></header>
    {error ? <p role="alert">Unable to list {sets.error ? 'ReplicaSets' : 'pods'}. {error.message}</p>
      : !item.uid ? <p>Deployment UID unavailable.</p>
      : !complete ? <p role="status">Loading pods…</p>
      : !children.length ? <p>{item.details.Desired === 0 ? 'Scaled to zero replicas.' : 'No pods owned by this Deployment.'}</p>
      : <>
        {(children.length > 5 || filter) && <input type="search" value={filter} aria-label="Filter deployment pods"
          placeholder="Pod, node, ReplicaSet or status…" onChange={e => setFilter(e.target.value)}/>}
        {!matches.length && <p>No matching pods.</p>}
        <div className="rb-owned-list">{matches.map(({ pod, owner }) => <button className="rb-owned-pod" key={resourceKey(pod)}
          onClick={() => onPod(pod.namespace, pod.name, cluster, 'details', pod.uid ?? undefined)}>
          <strong>{pod.name}</strong>
          <span><ResourceStatus value={pod.status}/>{pod.ready} ready · {pod.details.Restarts} restarts · {age(pod.created)}</span>
          <small>{pod.details.Node ?? 'Unscheduled'} · ReplicaSet {owner}</small>
        </button>)}</div>
      </>}
  </section>
}
