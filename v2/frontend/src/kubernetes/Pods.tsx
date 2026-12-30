import { useCapabilities } from '../capabilities'
import ClusterOptions from '../shared/ClusterOptions'
import { useState } from 'react'
import { Activity, Box, ScrollText, Search } from 'lucide-react'
import type { Cluster } from '../api'

import { useSnapshot, type OpenPod } from './snapshot'

export default function Pods({ onPod }: { onPod: OpenPod }) {
  const { logs, cluster: active, localPicker } = useCapabilities()
  const [cluster, setCluster] = useState<Cluster>(active)
  const [namespace, setNamespace] = useState('')
  const [search, setSearch] = useState('')
  const [phase, setPhase] = useState('')
  const [page, setPage] = useState(0)
  const { data, isPending, error } = useSnapshot(cluster)
  const pods = data?.allPods ?? []
  const filtered = pods.filter(p => (!namespace || namespace === p.namespace) && (!phase || phase === (p.phase || 'Unknown'))
    && [p.name, p.node, p.namespace].some(s => s?.toLowerCase().includes(search.trim().toLowerCase())))
  const size = 50
  const lastPage = Math.max(0, Math.ceil(filtered.length / size) - 1)
  const current = Math.min(page, lastPage)
  return <section className="panel">
    <h2>Pods</h2>
    <div className="controls" onChange={() => setPage(0)}>
      {localPicker && <label>Cluster<select value={cluster} onChange={e => {
        setCluster(e.target.value as Cluster); setNamespace(''); setPhase(''); setSearch('')
      }}><ClusterOptions/></select></label>}
      <label>Namespace<select value={namespace} onChange={e => setNamespace(e.target.value)}>
        <option value="">All namespaces</option>
        {[...new Set([...pods.map(p => p.namespace), namespace])].filter(Boolean).sort().map(n => <option key={n}>{n}</option>)}
      </select></label>
      <label>Phase<select value={phase} onChange={e => setPhase(e.target.value)}>
        <option value="">All phases</option>
        {[...new Set([...pods.map(p => p.phase || 'Unknown'), phase])].filter(Boolean).sort().map(n => <option key={n}>{n}</option>)}
      </select></label>
      <label className="filter">Search<span><Search size={15}/><input type="search" value={search} placeholder="Pod, node or namespace" onChange={e => setSearch(e.target.value)}/></span></label>
    </div>
    {isPending ? <p role="status">Loading pods…</p> : error || data?.errors.pods ?
      <p role="alert">{error?.message || data?.errors.pods}</p> : <>
      <div className="panel-heading"><strong>{filtered.length} pods</strong>
        {lastPage > 0 && <div className="pager"><button disabled={!current} onClick={() => setPage(current-1)}>Previous</button>
          {current+1} / {lastPage+1}<button disabled={current === lastPage} onClick={() => setPage(current+1)}>Next</button></div>}
      </div>
      <div className="table-wrap"><table aria-label="Cluster pods"><thead><tr>
        {['Pod','Namespace','Phase','Restarts','Node',''].map(h => <th key={h}>{h}</th>)}
      </tr></thead><tbody>
        {filtered.slice(current*size, (current+1)*size).map(p => <tr key={p.namespace+'/'+p.name}>
          <td><button className="link" onClick={() => onPod(p.namespace,p.name,cluster)}><Box size={15}/>{p.name}</button></td>
          <td>{p.namespace}</td><td><span className={'status '+(p.phase === 'Running' ? 'healthy' : p.phase === 'Failed' ? 'critical' : p.phase === 'Pending' ? 'warn' : 'info')}>{p.phase || 'Unknown'}</span></td>
          <td>{p.restarts}</td><td>{p.node || '—'}</td>
          <td><div className="pod-actions">
            <button onClick={() => onPod(p.namespace,p.name,cluster,'events')}><Activity size={14}/>Events</button>
            {logs && <button onClick={() => onPod(p.namespace,p.name,cluster,'logs')}><ScrollText size={14}/>Logs</button>}
          </div></td>
        </tr>)}
        {!filtered.length && <tr><td colSpan={6}>No pods match this selection.</td></tr>}
      </tbody></table></div>
    </>}
  </section>
}
