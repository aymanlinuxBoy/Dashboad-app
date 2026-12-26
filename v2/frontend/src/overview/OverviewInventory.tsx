import { useState, type ReactNode, type Ref } from 'react'
import { Box, Cpu, Folder, Layers3, Search } from 'lucide-react'
import { ProjectValue } from './OverviewCharts'
import { readiness } from '../nodes/nodeInventory'
import type { Inventory, View } from './clusterInventory'
import './OverviewInventory.css'

const views = {
  jobs: { title: 'GPU workloads', icon: Cpu },
  nodes: { title: 'GPU nodes', icon: Layers3 },
  projects: { title: 'Projects & quotas', icon: Folder },
  allPods: { title: 'All pods', icon: Box },
}

export type Selection = { view: View; project?: string }
type Props = {
  data: Inventory
  selection: Selection
  select: (next: Selection) => void
  onPod: (namespace: string, name: string) => void
  runai: boolean
  quotaLoaded: boolean
  showGpu: boolean
  loading: Record<View, boolean>
}
const batch = 25

function status(phase: string) {
  const tone = ['Ready','Running'].includes(phase) ? 'healthy' : ['NotReady','Failed'].includes(phase)
    ? 'critical' : phase === 'Pending' ? 'warn' : 'info'
  return <span className={'status ' + tone}>{phase}</span>
}

function InventoryList({ data, selection, select, onPod, runai, loading }: Props) {
  const { view } = selection
  const [search, setSearch] = useState('')
  const [project, setProject] = useState(selection.project ?? '')
  const [phase, setPhase] = useState('')
  const [limit, setLimit] = useState(batch)
  const needle = search.trim().toLowerCase()
  const matches = (...values: (string | null | undefined)[]) =>
    !needle || values.some(value => value?.toLowerCase().includes(needle))
  function podLink(p: { namespace: string; name: string }) {
    return <button className="link" type="button" title={p.namespace + '/' + p.name}
      onClick={() => onPod(p.namespace, p.name)}>{p.name}</button>
  }
  function table<T>(columns: string[], rows: T[], key: (item: T) => string, cells: (item: T) => ReactNode[]) {
    if (!rows.length) return <p className="empty" role="status">{needle || phase || project
      ? 'No matches for these filters.' : 'No records returned.'}</p>
    return <>
      <div className="table-wrap" key={JSON.stringify([search, project, phase])}>
        <table aria-label={views[view].title}>
          <thead><tr>{columns.map(name => <th scope="col" key={name}>{name}</th>)}</tr></thead>
          <tbody>{rows.slice(0, limit).map(item => <tr key={key(item)}>
            {cells(item).map((cell, i) => <td key={columns[i]}>{cell ?? '—'}</td>)}
          </tr>)}</tbody>
        </table>
      </div>
      {rows.length > limit && <button className="link" onClick={() => setLimit(limit + batch)}>
        Show more · {limit} of {rows.length}
      </button>}
    </>
  }

  function renderList() {
    switch (view) {
      case 'jobs':
        return data.jobs && table(['Workload','Status','Project','GPU request','Node','Pod'],
          data.jobs.filter(job => (!project || project === job.projectName) && (!phase || job.phase === phase)
            && (matches(job.name, job.projectName, job.phase) || job.pods.some(p => matches(p.node, p.namespace, p.name)))),
          job => job.id, job => [job.name, status(job.phase), job.projectName, job.gpuRequested,
            job.pods.length ? job.pods.map(p => <div key={p.namespace+'/'+p.name}>{p.node ?? '—'}</div>) : null,
            job.pods.length ? job.pods.map(p => <div key={p.namespace+'/'+p.name}>{podLink(p)}</div>) : null])
      case 'nodes':
        return data.nodes && table(['Node','Readiness','GPU type','Allocatable GPUs', ...(runai ? ['Run:ai GPUs','GPU memory (GiB)','Node pool'] : [])],
          data.nodes.filter(n => matches(n.name, n.kube?.gpuProduct, n.runai?.gpuType, n.runai?.nodePool)),
          n => n.name, n => [n.name, status(n.kube ? readiness(n.kube) : 'Unknown'),
            n.kube?.gpuProduct ?? n.runai?.gpuType, n.kube?.gpus,
            ...(runai ? [n.runai?.gpuCount, n.runai?.gpuMemoryGiB, n.runai?.nodePool] : [])])
      case 'projects':
        return data.projects && table(['Project','Department','GPU quota','GPUs allocated','GPU workloads','Running','Pending','All workloads'],
          data.projects.filter(p => matches(p.name, p.quota?.department)),
          p => p.name, p => [p.name, p.quota?.department, p.quota?.error ?? <ProjectValue key="quota" row={p.quota} metric="GPU_QUOTA"/>,
            <ProjectValue key="allocated" row={p.quota} metric="GPU_ALLOCATION"/>,
            data.jobs && (p.gpuWorkloads ? <button className="link" aria-label={'GPU workloads in ' + p.name}
              onClick={() => select({ view: 'jobs', project: p.name })}>{p.gpuWorkloads}</button> : 0),
            data.jobs && p.running, data.jobs && p.pending, data.jobs && p.total])
      case 'allPods':
        return data.allPods && table(['Pod','Namespace','Status','Node','Restarts'],
          data.allPods.filter(p => matches(p.name, p.namespace, p.phase, p.node)), p => p.namespace+'/'+p.name,
          p => [podLink(p), p.namespace, status(p.phase ?? 'Unknown'), p.node, p.restarts])
    }
  }

  if (!data[view]) return <p className="empty" role="status">{loading[view] ? 'Loading…' : 'Data unavailable.'}</p>
  return <>
    <div className="inventory-filters">
      <label><Search size={15}/><input type="search" aria-label={'Search ' + views[view].title}
        placeholder="Search…" value={search} onChange={e => { setSearch(e.target.value); setLimit(batch) }}/></label>
      {view === 'jobs' && <>
        <select aria-label="Filter GPU workloads by project" value={project} onChange={e => { setProject(e.target.value); setLimit(batch) }}>
          <option value="">All projects</option>
          {data.projects?.map(p => <option key={p.name}>{p.name}</option>)}
        </select>
        <select aria-label="Filter GPU workloads by status" value={phase} onChange={e => { setPhase(e.target.value); setLimit(batch) }}>
          <option value="">All statuses</option>
          {[...new Set(data.jobs?.map(job => job.phase))].map(value => <option key={value}>{value}</option>)}
        </select>
      </>}
      {view === 'projects' && <span className="muted">A dash means the value was unavailable.</span>}
    </div>
    {renderList()}
  </>
}

export default function OverviewInventory(props: Props & { ref: Ref<HTMLElement> }) {
  const { selection, select, runai, data } = props
  const visible: View[] = runai ? ['jobs','nodes','projects','allPods'] : props.showGpu ? ['allPods','nodes'] : ['allPods']
  return <section ref={props.ref} tabIndex={-1} className="surface overview-inventory" aria-label="Cluster inventory">
    <div role="group" aria-label="Inventory lists" className="inventory-switch">
      {visible.map(view => {
        const { icon: Icon, title } = views[view]
        return <button type="button" aria-pressed={selection.view === view} key={view}
          onClick={() => select({ view })}><Icon size={16}/>{title}
          {view !== 'projects' || props.quotaLoaded ? <span>{data[view]?.length ?? '—'}</span> : null}</button>
      })}
    </div>
    <InventoryList key={JSON.stringify(selection)} {...props}/>
  </section>
}
