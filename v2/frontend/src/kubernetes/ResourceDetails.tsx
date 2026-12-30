import { useCapabilities } from '../capabilities'
import { useState } from 'react'
import { AlignLeft, Box, FileCode2 } from 'lucide-react'
import type { Cluster } from '../api'
import type { OpenPod, PodView } from './snapshot'
import type { Collection, Resource } from './resourceModel'
import DeploymentDetails from './DeploymentDetails'
import PodTabs from './PodTabs'
import ResourceStatus from './ResourceStatus'

function ResourceFields({ item }: { item: Resource }) {
  const fields = {
    Namespace: item.namespace,
    Created: item.created && new Date(item.created).toLocaleString(),
    Owner: item.owners.join(', '), ...item.details, UID: item.uid,
  }
  return <>
    <h4>Details</h4>
    <dl>{Object.entries(fields).map(([name, value]) => value != null && value !== '' &&
      <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
    {item.conditions.length > 0 && <>
      <h4>Conditions</h4>
      <dl>{item.conditions.map((c, i) => <div key={i}>
        <dt>{c.type}</dt>
        <dd>{[c.status, c.reason].filter(Boolean).join(' · ')}
          {c.lastTransitionTime && <small>{new Date(c.lastTransitionTime).toLocaleString()}</small>}
        </dd>
      </div>)}</dl>
    </>}
  </>
}

export default function ResourceDetails({ item, type, onPod, yaml, cluster }: {
  item: Resource; type: Collection; onPod: OpenPod; yaml: () => void; cluster: Cluster
}) {
  const { logs } = useCapabilities()
  const [view, setView] = useState<PodView>('details')
  return <>
    <div className="rb-identity">
      <div><Box size={16} />{type.kind}<span>{type.version}</span></div>
      <h3>{item.name}</h3>
      <div className="rb-vitals">
        <ResourceStatus value={item.status} />
        {item.ready && <span>{item.ready} ready</span>}
      </div>
      <div className="rb-actions">
        <button className="rb-view-yaml" onClick={yaml}><FileCode2 size={15} />View YAML</button>
        {logs && type.id === 'pods' && <button onClick={() => onPod(item.namespace, item.name, cluster, 'logs', item.uid ?? undefined)}>
          <AlignLeft size={15}/>Pod logs</button>}
        {type.id === 'pods' && <button onClick={() => onPod(item.namespace, item.name, cluster, view, item.uid ?? undefined)}>Expand</button>}
      </div>
    </div>
    {type.id === 'deployments.apps' ? (
      <DeploymentDetails item={item} cluster={cluster} onPod={onPod}>
        <ResourceFields item={item}/>
      </DeploymentDetails>
    ) : type.id === 'pods' ? (
      <PodTabs target={{ cluster, namespace: item.namespace, pod: item.name, uid: item.uid ?? undefined }}
        view={view} onChange={setView}/>
    ) : <ResourceFields item={item}/>}
  </>
}
