import { useMemo, useRef, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { getJson, type WorkloadHealth } from './api'
import { AlertTriangle, Boxes, CheckCircle2, ChevronDown, ChevronRight, CircleAlert, Cpu, Layers3, Server } from 'lucide-react'
import { useSnapshot } from './snapshot'
import { readiness } from './nodeInventory'
import NodeInventory from './NodeInventoryTable'
import { NodeUsage, Utilization, WorkloadChart } from './OverviewCharts'
import { useMetrics, useWorkloads, type Workload } from './runaiQueries'
import RunaiWarnings from './RunaiWarnings'
import OverviewInventory, { type Selection } from './overview/OverviewInventory'
import { clusterInventory } from './overview/clusterInventory'
import NodeAlertForm from './NodeAlertForm'

const cardTones: Record<string, string> = {
  'Ready nodes': 'ok', 'GPUs up': 'ok', 'Running workloads': 'ok',
  'NotReady nodes': 'critical', 'GPUs down': 'critical', 'Failed workloads': 'critical',
  'Unknown nodes': 'warning', 'GPUs unknown': 'warning', 'Pending workloads': 'warning',
}

type RoutedAlert = {
  id: string; name: string; severity: string; state: string; namespace: string; resource: string; summary: string; startsAt: string
}
function AlertmanagerAlerts() {
  const query = useQuery({ queryKey: ['alertmanager'], queryFn: () => getJson<{ alerts: RoutedAlert[] }>('/api/alerts') })
  return <section><h3>Alertmanager</h3>
    {query.isPending && <p>Loading alerts…</p>}
    {query.error && <p role="alert">{query.error.message}</p>}
    {query.isSuccess && <details className="alert-group">
      <summary>{query.data.alerts.filter(a => a.state === 'active').length} active · {query.data.alerts.length} reported</summary>
      <Table title="Alertmanager alerts" headers={['Alert', 'Severity', 'State', 'Resource', 'Started', 'Summary']}
        rows={query.data.alerts.map(a => ({ key: a.id, cells: [a.name, a.severity, a.state,
          [a.namespace, a.resource].filter(Boolean).join('/') || '—', new Date(a.startsAt).toLocaleString(), a.summary || '—'] }))} />
    </details>}
  </section>
}
function Table({ title, headers, rows }: { title: string; headers: string[]; rows: { key: string; cells: ReactNode[] }[] }) {
  return <div className="table-wrap"><table aria-label={title}><thead><tr>
    {headers.map(h => <th key={h} scope="col">{h}</th>)}</tr></thead><tbody>
    {rows.map(row => <tr key={row.key}>{row.cells.map((v,i) => <td key={headers[i]}>{v ?? '—'}</td>)}</tr>)}
    {!rows.length && <tr><td colSpan={headers.length}>No records returned.</td></tr>}
  </tbody></table></div>
}
function useNodeReadiness() {
  const snapshot = useSnapshot('downstream')
  const statuses = new Map(snapshot.data?.nodes.map(node => [node.name, readiness(node)]))
  function statusFor(name: string) {
    if (snapshot.isPending) return 'Loading…'
    if (snapshot.isError || snapshot.data?.errors.nodes) return 'Unknown'
    return statuses.get(name) ?? 'Unknown'
  }
  return { snapshot, statusFor }
}
export function Nodes() {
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
        <span className="context-label"><Boxes size={14}/>{snapshot.data?.context || 'downstream'}</span>
      </div>
      {snapshot.data && <span className="updated">Kubernetes · Updated {new Date(snapshot.data.updatedAt).toLocaleTimeString()} · Auto-refresh 30s</span>}
    </header>
    <NodeInventory snapshot={snapshot} onAlert={setSelected}/>
    {selected && <NodeAlertForm key={selected} node={selected} onClose={() => setSelected(null)} />}
    {metrics.isLoading && <p className="muted" role="status">Loading Run:ai GPU inventory…</p>}
    {inventoryError && <p className="banner" role="status">
      Run:ai GPU inventory {inventory ? 'may be stale' : 'is unavailable'}. {inventoryError}
    </p>}
    {inventory && <details className="node-pools">
      <summary>Run:ai GPU inventory and node pools</summary>
      <h3>GPU nodes by type</h3>
      <Table title="GPU nodes by type" headers={['GPU type','Nodes','Ready','GPUs','GPU memory (GiB)']}
        rows={inventory.byType.map(t => ({ key: t.gpuType, cells: [t.gpuType,t.nodes,readyCount(t.gpuType),t.gpus,t.gpuMemoryGiB] }))} />
      <h3>Node pools</h3>
      <Table title="Run:ai node pools" headers={['Node','Kubernetes readiness','Node pool','GPU type','GPUs','GPU memory (GiB)']}
        rows={inventory.nodes.map(n => ({ key: n.name, cells: [n.name,statusFor(n.name),n.nodePool,n.gpuType,n.gpuCount,n.gpuMemoryGiB] }))} />
    </details>}
  </section>
}
function elapsed(w: Workload) {
  const seconds = w.runningSeconds ?? w.pendingSeconds
  if (seconds == null) return '—'
  return (w.runningSeconds == null ? 'Pending ' : '') + Math.floor(seconds / 3600) + ' h ' + Math.floor(seconds % 3600 / 60) + ' m'
}
export function Overview({ onPod }: { onPod: (namespace: string, pod: string) => void }) {
  const metrics = useMetrics()
  const workloads = useWorkloads()
  const [project,setProject] = useState('')
  const [open,setOpen] = useState<string[]>([])
  const { snapshot, statusFor } = useNodeReadiness()
  const sections = metrics.data?.sections
  const nodes = sections?.nodes
  const records = workloads.data?.workloads
  const count = (phase: string) => records?.filter(w => w.phase === phase).length
  const clusterNodes = snapshot.isError || snapshot.data?.errors.nodes ? undefined : snapshot.data?.nodes
  const clusterPods = snapshot.isError || snapshot.data?.errors.pods ? undefined : snapshot.data
  const data = useMemo(() => clusterInventory({
    records, quota: sections?.projectQuota, kubeNodes: clusterNodes, runaiNodes: sections?.gpuNodes?.nodes,
    pods: clusterPods?.pods, allPods: clusterPods?.allPods,
  }), [records, sections, clusterNodes, clusterPods])
  const [selection, select] = useState<Selection>({ view: metrics.isEnabled ? 'jobs' : 'allPods' })
  const lists = useRef<HTMLElement>(null)
  function openList(view: Selection['view']) {
    select({ view })
    lists.current?.focus({ preventScroll: true })
    lists.current?.scrollIntoView({ block: 'start' })
  }
  const inventory = metrics.isEnabled ? sections?.gpuNodes?.nodes : clusterNodes?.map(node => ({
    name: node.name, gpuCount: node.gpus, gpuType: node.gpuProduct,
  }))
  const gpuCounts = { total: 0, up: 0, down: 0, unknown: 0 }
  for (const node of inventory ?? []) {
    gpuCounts.total += node.gpuCount
    const status = statusFor(node.name)
    if (status === 'Ready') gpuCounts.up += node.gpuCount
    else if (status === 'NotReady') gpuCounts.down += node.gpuCount
    else gpuCounts.unknown += node.gpuCount
  }
  const classified = inventory && !snapshot.isPending
  const nodeGroups = {
    'Total nodes': clusterNodes,
    'Ready nodes': clusterNodes?.filter(n => statusFor(n.name) === 'Ready'),
    'NotReady nodes': clusterNodes?.filter(n => statusFor(n.name) === 'NotReady'),
    'Unknown nodes': clusterNodes?.filter(n => statusFor(n.name) === 'Unknown'),
  }
  const health = useQuery({
    queryKey: ['workloads-health', 'downstream'],
    queryFn: () => getJson<WorkloadHealth>('/api/workloads-health', { cluster: 'downstream' }),
  })
  type Finding = { namespace: string; pod: string; severity: string; reason: string }
  const failures: { resource: string; reason: string; findings?: Finding[] }[] = []
  const warnings: typeof failures = []
  const coverage: string[] = []
  for (const node of nodeGroups['NotReady nodes'] ?? []) failures.push({ resource: node.name, reason: 'Kubernetes node is NotReady' })
  for (const node of nodeGroups['Unknown nodes'] ?? []) warnings.push({ resource: node.name, reason: 'Kubernetes readiness unknown' })
  if (snapshot.isError || snapshot.data?.errors.nodes) coverage.push('Kubernetes node readiness')
  if (workloads.isError) coverage.push('Run:ai workload status')
  else for (const w of records ?? []) {
    if (w.phase === 'Failed') failures.push({ resource: w.projectName + '/' + w.name, reason: 'Run:ai workload failed' })
  }
  if (health.isError) coverage.push('Kubernetes workload health')
  else if (health.data) {
    const h = health.data
    if (h.configError) coverage.push(h.configError)
    if (h.notFound.length) coverage.push('Missing configured namespaces (' + h.notFound.length + '): ' + h.notFound.join(', '))
    for (const [source, message] of Object.entries(h.errors)) coverage.push(source + ': ' + message)
    const affected = new Map<string, { critical: boolean; summary: string; findings: Finding[] }>()
    for (const w of h.workloads) {
      const stalled = w.rollout === 'stalled'
      if (!stalled && w.current >= w.desired) continue
      const resource = w.namespace + '/' + w.name + ' (' + w.kind + ')'
      const replicas = w.current + ' of ' + w.desired + ' replicas ready'
      affected.set(resource, { critical: stalled || w.current === 0,
        summary: stalled ? 'Rollout stalled · ' + replicas : replicas, findings: [] })
    }
    for (const p of h.warnings) {
      if (p.severity !== 'critical' && p.severity !== 'warning') continue
      const resource = p.namespace + '/' + p.workload + ' (' + p.kind + ')'
      const group = affected.get(resource) ?? { critical: false, summary: '', findings: [] }
      if (p.severity === 'critical') group.critical = true
      group.findings.push({ namespace: p.namespace, pod: p.pod, severity: p.severity, reason: p.reasons.join(', ') })
      affected.set(resource, group)
    }
    for (const [resource, group] of affected) {
      const items = group.critical ? failures : warnings
      items.push({ resource, reason: group.summary, findings: group.findings })
    }
  }
  const checking = snapshot.isPending || health.isPending || workloads.isLoading
  const cards = [
    ['Total nodes', nodeGroups['Total nodes']?.length],
    ['Ready nodes', nodeGroups['Ready nodes']?.length],
    ['NotReady nodes', nodeGroups['NotReady nodes']?.length],
    ['Unknown nodes', nodeGroups['Unknown nodes']?.length],
    ['Total GPUs',inventory ? gpuCounts.total : nodes?.TOTAL_GPUS],
    ['GPUs up',classified ? gpuCounts.up : null],['GPUs down',classified ? gpuCounts.down : null],
    ...(classified && gpuCounts.unknown ? [['GPUs unknown',gpuCounts.unknown] as const] : []),
    ...(metrics.isEnabled ? [
      ['GPU nodes ready / total',(nodes?.READY_GPU_NODES ?? '—')+' / '+(nodes?.TOTAL_GPU_NODES ?? '—')],
      ['Free GPUs',nodes?.FREE_GPUS],['Allocated GPUs',nodes?.ALLOCATED_GPUS],
      ['Idle allocated GPUs',sections?.workloads?.IDLE_ALLOCATED_GPUS],['Running workloads',count('Running')],
      ['Pending workloads',count('Pending')],['Failed workloads',count('Failed')],['Loaded workloads',records?.length],
    ] as const : []),
  ] as const
  const [selected, setSelected] = useState<typeof cards[number][0] | null>(null)
  const dialog = useRef<HTMLDialogElement>(null)
  function detail() {
    if (!selected) return null
    if (selected === 'Total nodes' || selected === 'Ready nodes' || selected === 'NotReady nodes' || selected === 'Unknown nodes') {
      const group = nodeGroups[selected]
      if (!group) return <p>{snapshot.error?.message ?? snapshot.data?.errors.nodes ?? 'Loading Kubernetes nodes…'}</p>
      if (!group.length) return <p>No nodes in this group.</p>
      return <Table title={selected} headers={['Node', 'Kubernetes readiness', 'Roles']}
        rows={group.map(n => ({ key: n.name, cells: [n.name, statusFor(n.name), n.roles.join(', ') || '—'] }))} />
    }
    if (selected.endsWith('workloads')) {
      if (!records) return <p>{workloads.error?.message ?? 'Loading workloads…'}</p>
      const rows = records.filter(w => selected === 'Loaded workloads' || selected === w.phase + ' workloads')
      return <Table title={selected} headers={['Workload','Project','Phase','GPU request','Running / pending for']}
        rows={rows.map(w => ({ key: w.id, cells: [w.name,w.projectName,w.phase,w.gpuRequested,elapsed(w)] }))} />
    }
    if (selected === 'Free GPUs' || selected === 'Allocated GPUs' || selected === 'Idle allocated GPUs' || selected === 'GPU nodes ready / total') {
      const section = selected === 'Idle allocated GPUs' ? 'workloads' : 'nodes'
      const rows = selected === 'GPU nodes ready / total'
        ? [['Ready GPU nodes',nodes?.READY_GPU_NODES],['Total GPU nodes',nodes?.TOTAL_GPU_NODES]]
        : [['Total GPUs',nodes?.TOTAL_GPUS],['Free GPUs',nodes?.FREE_GPUS],['Allocated GPUs',nodes?.ALLOCATED_GPUS],
           ['Idle allocated GPUs',sections?.workloads?.IDLE_ALLOCATED_GPUS]]
      return <><p>Run:ai cluster telemetry</p>
        {selected === 'Free GPUs' && <p>GPU capacity that Run:ai reports as unallocated. A workload still needs to meet quota and scheduling requirements to use it.</p>}
        {selected === 'Allocated GPUs' && <p>GPU capacity assigned to workloads. An assigned GPU still counts here when its compute utilization is 0%.</p>}
        {selected === 'Idle allocated GPUs' && <p>GPUs that Run:ai reports as assigned to workloads and idle.</p>}
        <Table title={selected} headers={['Metric','Count']} rows={rows.map(([label,value]) => ({ key: String(label), cells: [label,value] }))} />
        {metrics.data?.errors[section] && <p role="status">{metrics.data.errors[section]}</p>}</>
    }
    if (!inventory) return <p>{metrics.data?.errors.gpuNodes ?? metrics.error?.message ?? 'Waiting for GPU inventory…'}</p>
    if (selected !== 'Total GPUs' && snapshot.isPending) return <p>Loading node readiness…</p>
    const target = {'GPUs up':'Ready','GPUs down':'NotReady','GPUs unknown':'Unknown'} as const
    const matches = inventory.filter(n => n.gpuCount > 0 && (selected === 'Total GPUs' || statusFor(n.name) === target[selected as keyof typeof target]))
    return <><p>{metrics.isEnabled ? 'Run:ai devices' : 'Kubernetes allocatable GPUs'} by host and Kubernetes readiness</p>
      <Table title={selected} headers={['Node','GPU type','GPUs','Host readiness']}
        rows={matches.map(n => ({ key:n.name, cells:[n.name,n.gpuType,n.gpuCount,statusFor(n.name)] }))} />
      {(snapshot.error || snapshot.data?.errors.nodes) && <p role="status">{snapshot.error?.message ?? snapshot.data?.errors.nodes}</p>}</>
  }
  const names = data.projects?.map(p => p.name) ?? []
  const visible = (records ?? []).filter(w => !project || w.projectName === project)
  const phases = [...new Set(visible.map(w => w.phase || 'Unknown'))]
  const buckets = sections?.workloads?.pendingBuckets
  const max = Math.max(1,...(buckets ?? []).map(b => b.count ?? 0))
  const issueCount = failures.length + warnings.length
  const alertTone = failures.length ? 'critical' : warnings.length || coverage.length ? 'warning' : checking ? 'pending' : 'ok'
  const timestamp = metrics.data?.updatedAt ?? snapshot.data?.updatedAt
  function show(label: typeof cards[number][0]) {
    setSelected(label)
    dialog.current?.showModal()
  }
  const summaries = [
    { icon: Server, color: 'blue', title: 'Nodes', target: { dialog: 'Total nodes' }, count: clusterNodes?.length,
      value: nodeGroups['Ready nodes']?.length, description: 'ready' },
    { icon: Cpu, color: 'violet', title: metrics.isEnabled ? 'GPUs' : 'Allocatable GPUs', target: { dialog: 'Total GPUs' },
      count: inventory ? gpuCounts.total : nodes?.TOTAL_GPUS,
      value: metrics.isEnabled ? nodes?.ALLOCATED_GPUS : classified ? gpuCounts.up : null,
      description: metrics.isEnabled ? 'allocated' : 'on ready nodes' },
    ...(metrics.isEnabled ? [
      { icon: Boxes, color: 'green', title: 'GPU workloads', target: { list: 'jobs' }, count: data.jobs?.length,
        value: data.jobs?.filter(job => job.phase === 'Running').length, description: 'running' },
      { icon: Layers3, color: 'amber', title: 'GPU nodes', target: { list: 'nodes' }, count: data.nodes?.length,
        value: clusterNodes && data.nodes?.filter(n => statusFor(n.name) === 'Ready').length, description: 'ready' },
    ] as const : []),
  ] as const
  return <section className="overview">
    <div className="overview-title"><h1>Cluster overview</h1>
      <span className="context-label"><Boxes size={14}/>{sections?.cluster?.name || snapshot.data?.context || 'downstream'}</span>
      <span className="muted">{sections?.cluster?.version}</span>
      <span className="updated">{timestamp && 'Updated '+new Date(timestamp).toLocaleTimeString()+' · '}Auto-refresh 30s</span>
    </div>
    <RunaiWarnings query={metrics}/>
    {workloads.error && <p role="alert">{workloads.error.message}</p>}
    {snapshot.error && <p role="alert">Kubernetes inventory: {snapshot.error.message}</p>}
    {Object.entries(snapshot.data?.errors ?? {}).map(([key,v]) => <p role="status" className="banner" key={key}>{key} · {v}</p>)}
    <div className="summary-grid">{summaries.map(({icon: Icon,color,title,target,count:n,value,description}) =>
      <button className="surface summary-card" key={title} aria-haspopup={'dialog' in target ? 'dialog' : undefined}
        onClick={() => 'list' in target ? openList(target.list) : show(target.dialog)}>
        <span className={'metric-icon '+color}><Icon size={20}/></span><span>{title}</span><ChevronRight size={15}/>
        <span className="summary-number">{n ?? '—'}</span><span className="summary-sub">{value ?? '—'} {description}</span>
      </button>)}
    </div>
    <div className="overview-grid">
      <Utilization series={sections?.clusterUtilization?.GPU_UTILIZATION} loading={metrics.isLoading}/>
      {metrics.isEnabled
        ? <WorkloadChart phases={records?.map(w => w.phase)} loading={workloads.isLoading}/>
        : <WorkloadChart pods phases={snapshot.isError || snapshot.data?.errors.pods ? undefined
            : snapshot.data?.allPods.map(p => p.phase === 'Succeeded' ? 'Completed' : p.phase ?? 'Unknown')}
            loading={snapshot.isPending}/>}
      <NodeUsage nodes={clusterNodes} loading={snapshot.isPending} podsAvailable={!snapshot.data?.errors.pods}/>
      <section className="surface attention" data-tone={alertTone}>
        <div className="panel-heading"><h3>Needs attention</h3><span className="issue-count">{issueCount}</span></div>
        {!issueCount && <p className="empty" role="status">{checking ? 'Checking nodes and workloads…' : coverage.length ? 'Alert checks incomplete' :
          <><CheckCircle2 size={21}/>No node or workload issues</>}</p>}
        <div className="issues">{[...failures, ...warnings].map(({resource,reason,findings},i) =>
          <div className="issue" key={resource + reason}>
            {i < failures.length ? <CircleAlert color="var(--err)" size={17} aria-label="Critical"/> : <AlertTriangle color="var(--warn)" size={17} aria-label="Warning"/>}
            <div><strong>{resource}</strong>{reason && <div>{reason}</div>}
            {findings?.map(f => <div key={f.pod}>{f.reason || f.severity} <button className="link" onClick={() => onPod(f.namespace,f.pod)}>{f.pod}</button></div>)}</div>
          </div>)}</div>
        {coverage.length > 0 && <div className="banner"><strong>Monitoring incomplete</strong>
          <ul>{coverage.map((message,i) => <li key={i}>{message}</li>)}</ul></div>}
      </section>
    </div>
    <OverviewInventory ref={lists} selection={selection} select={select} data={data}
      runai={metrics.isEnabled} onPod={onPod} loading={{
        jobs: workloads.isLoading, nodes: snapshot.isPending || metrics.isLoading,
        projects: metrics.isLoading || workloads.isLoading, allPods: snapshot.isPending,
      }}/>
    <details className="surface breakdown"><summary>Cluster metrics <ChevronDown size={16}/></summary>
      <p>GPU availability follows host readiness. Devices on hosts with no known status are counted as unknown.</p>
      <div className="cards">{cards.map(([label,value]) => <button key={label} className="card card-button"
        data-tone={typeof value === 'number' && value > 0 ? cardTones[label] : undefined} aria-haspopup="dialog"
        onClick={() => show(label)}>
        <span className="label">{label}</span><span className="number">{value ?? '—'}</span>
      </button>)}</div>
    </details>
    <div className="surface routed"><AlertmanagerAlerts /></div>
    <dialog className="overview-detail" ref={dialog} aria-labelledby="overview-detail-title" onClose={() => setSelected(null)}>
      <header><h2 id="overview-detail-title">{selected} · {cards.find(([label]) => label === selected)?.[1] ?? (selected === 'GPUs unknown' ? 0 : '—')}</h2>
        <button onClick={() => dialog.current?.close()}>Close</button></header>
      {detail()}
    </dialog>
    {metrics.isEnabled && <>
    <section className="surface workload-list"><div className="panel-heading"><h3>Workloads by status</h3><label>Project <select value={project} onChange={e => setProject(e.target.value)}>
      <option value="">All projects</option>{names.map(n => <option key={n}>{n}</option>)}</select></label></div>
    {records && !visible.length && <p>No workloads for this selection.</p>}

    {phases.map(phase => {
      const group = visible.filter(w => (w.phase || 'Unknown') === phase)
      const expanded = open.includes(phase)
      return <section key={phase}><button className="phase" aria-expanded={expanded} onClick={() => setOpen(prev => expanded ? prev.filter(v => v !== phase) : [...prev,phase])}>
        {expanded ? <ChevronDown size={15}/> : <ChevronRight size={15}/>}{phase} ({group.length})</button>
        {expanded && <Table title={phase+' workloads'} headers={['Workload','Project','GPU request','Running / pending for','Pod']}
          rows={group.map(w => {
            const matches = data.byWorkload.get(w.id)
            return { key: w.id, cells: [w.name,w.projectName,w.gpuRequested,elapsed(w),matches
              ? matches.map(pod => <div key={pod.namespace+'/'+pod.name}><button className="link" onClick={() => onPod(pod.namespace,pod.name)}>{pod.name}</button></div>) : snapshot.isPending ? 'Loading…' : '—'] }
          })} />}</section>
    })}
    </section><section className="surface"><h3>Pending workloads by pending time</h3>
    {buckets?.map(b => <p key={b.bucket}>{b.bucket} <meter aria-label={b.bucket} min={0} max={max} value={b.count ?? 0} /> {b.count ?? '—'}</p>)}
    {!buckets?.length && <p>{metrics.isLoading ? 'Loading pending times…' : 'No pending-time buckets returned.'}</p>}
    </section>
    </>}
  </section>
}
