import ClusterSummary from './ClusterSummary'
import AlertmanagerAlerts from './AlertmanagerAlerts'
import { useNodeReadiness } from '../nodes/useNodeReadiness'
import { MetricsTable } from '../shared/MetricsTable'
import { workloadDuration } from '../runai/workloadDuration'
import { useMemo, useRef, useState } from 'react'
import { useWorkloadHealth } from '../kubernetes/useWorkloadHealth'
import { overviewHealth } from './overviewHealth'
import { useCapabilities } from '../capabilities'
import { AlertTriangle, Boxes, CheckCircle2, ChevronDown, ChevronRight, CircleAlert, Cpu, Layers3, Server } from 'lucide-react'
import { NodeUsage, Utilization, WorkloadChart } from './OverviewCharts'
import { useMetrics, useWorkloads } from '../runai/runaiQueries'
import RunaiWarnings from '../runai/RunaiWarnings'
import OverviewInventory, { type Selection } from './OverviewInventory'
import { clusterInventory } from './clusterInventory'

const cardTones: Record<string, string> = {
  'Ready nodes': 'ok', 'GPUs up': 'ok', 'Running workloads': 'ok',
  'NotReady nodes': 'critical', 'GPUs down': 'critical', 'Failed workloads': 'critical',
  'Unknown nodes': 'warning', 'GPUs unknown': 'warning', 'Pending workloads': 'warning',
}

export default function Overview({ onPod }: { onPod: (namespace: string, pod: string) => void }) {
  const metrics = useMetrics()
  const workloads = useWorkloads()
  const showPods = !metrics.isEnabled || workloads.isError
  const [chosen, select] = useState<Selection>()
  const selection: Selection = chosen ?? { view: showPods ? 'allPods' : 'jobs' }
  const projects = useMetrics('all', selection.view === 'projects')
  const quota = projects.data?.sections.projectQuota
  const [project,setProject] = useState('')
  const [open,setOpen] = useState<string[]>([])
  const { snapshot, statusFor } = useNodeReadiness()
  const sections = metrics.data?.sections
  const nodes = sections?.nodes
  const records = workloads.isError ? undefined : workloads.data?.workloads
  const count = (phase: string) => records?.filter(w => w.phase === phase).length
  const clusterNodes = snapshot.isError || snapshot.data?.errors.nodes ? undefined : snapshot.data?.nodes
  const clusterPods = snapshot.isError || snapshot.data?.errors.pods ? undefined : snapshot.data
  const runaiInventory = metrics.isEnabled && !metrics.isError && !metrics.data?.errors.gpuNodes
    ? sections?.gpuNodes?.nodes : undefined
  const data = useMemo(() => clusterInventory({
    records, quota, kubeNodes: clusterNodes, runaiNodes: runaiInventory,
    pods: clusterPods?.pods, allPods: clusterPods?.allPods,
  }), [records, runaiInventory, quota, clusterNodes, clusterPods])
  const lists = useRef<HTMLElement>(null)
  function openList(view: Selection['view']) {
    select({ view })
    lists.current?.focus({ preventScroll: true })
    lists.current?.scrollIntoView({ block: 'start' })
  }
  const inventory = runaiInventory ?? clusterNodes?.map(node => ({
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
  const { gpu, environment, target: activeTarget, cluster, alertmanager, dynamic, clusters } = useCapabilities()
  const health = useWorkloadHealth(cluster)
  const { failures, warnings, coverage } = overviewHealth({
    notReady: nodeGroups['NotReady nodes'], unknown: nodeGroups['Unknown nodes'],
    records, health: health.data, healthFailed: health.isError,
    nodesFailed: snapshot.isError || Boolean(snapshot.data?.errors.nodes),
    workloadsFailed: workloads.isError,
  })
  const showGpu = gpu || metrics.isEnabled || (dynamic && gpuCounts.total > 0)
  const checking = snapshot.isPending || health.isPending || workloads.isLoading
  const cards = [
    ['Total nodes', nodeGroups['Total nodes']?.length],
    ['Ready nodes', nodeGroups['Ready nodes']?.length],
    ['NotReady nodes', nodeGroups['NotReady nodes']?.length],
    ['Unknown nodes', nodeGroups['Unknown nodes']?.length],
    ...(showGpu ? [
      ['Total GPUs',inventory ? gpuCounts.total : nodes?.TOTAL_GPUS],
      ['GPUs up',classified ? gpuCounts.up : null],['GPUs down',classified ? gpuCounts.down : null],
      ...(classified && gpuCounts.unknown ? [['GPUs unknown',gpuCounts.unknown] as const] : []),
    ] as const : []),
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
      return <MetricsTable title={selected} headers={['Node', 'Kubernetes readiness', 'Roles']}
        rows={group.map(n => ({ key: n.name, cells: [n.name, statusFor(n.name), n.roles.join(', ') || '—'] }))} />
    }
    if (selected.endsWith('workloads')) {
      if (!records) return <p>{workloads.error?.message ?? 'Loading workloads…'}</p>
      const rows = records.filter(w => selected === 'Loaded workloads' || selected === w.phase + ' workloads')
      return <MetricsTable title={selected} headers={['Workload','Project','Phase','GPU request','Running / pending for']}
        rows={rows.map(w => ({ key: w.id, cells: [w.name,w.projectName,w.phase,w.gpuRequested,workloadDuration(w)] }))} />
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
        <MetricsTable title={selected} headers={['Metric','Count']} rows={rows.map(([label,value]) => ({ key: String(label), cells: [label,value] }))} />
        {metrics.data?.errors[section] && <p role="status">{metrics.data.errors[section]}</p>}</>
    }
    if (!inventory) return <p>{metrics.data?.errors.gpuNodes ?? metrics.error?.message ?? 'Waiting for GPU inventory…'}</p>
    if (selected !== 'Total GPUs' && snapshot.isPending) return <p>Loading node readiness…</p>
    const target = {'GPUs up':'Ready','GPUs down':'NotReady','GPUs unknown':'Unknown'} as const
    const matches = inventory.filter(n => n.gpuCount > 0 && (selected === 'Total GPUs' || statusFor(n.name) === target[selected as keyof typeof target]))
    return <><p>{runaiInventory ? 'Run:ai devices' : 'Kubernetes allocatable GPUs'} by host and Kubernetes readiness</p>
      <MetricsTable title={selected} headers={['Node','GPU type','GPUs','Host readiness']}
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
    ...(showGpu ? [{ icon: Cpu, color: 'violet', title: !runaiInventory && clusterNodes ? 'Allocatable GPUs' : 'GPUs', target: { dialog: 'Total GPUs' },
      count: inventory ? gpuCounts.total : nodes?.TOTAL_GPUS,
      value: runaiInventory ? nodes?.ALLOCATED_GPUS : classified ? gpuCounts.up : null,
      description: runaiInventory ? 'allocated' : 'on ready nodes' }] as const : []),
    ...(metrics.isEnabled ? [
      showPods ? { icon: Boxes, color: 'green', title: 'All pods', target: { list: 'allPods' as const }, count: data.allPods?.length,
        value: data.allPods?.filter(pod => pod.phase === 'Running').length, description: 'running' } :
      { icon: Boxes, color: 'green', title: 'GPU workloads', target: { list: 'jobs' as const }, count: data.jobs?.length,
        value: data.jobs?.filter(job => job.phase === 'Running').length, description: 'running' },
      { icon: Layers3, color: 'amber', title: 'GPU nodes', target: { list: 'nodes' }, count: data.nodes?.length,
        value: clusterNodes && data.nodes?.filter(n => statusFor(n.name) === 'Ready').length, description: 'ready' },
    ] as const : []),
  ] as const
  return <section className="overview">
    <div className="overview-title"><h1>Cluster overview</h1>
      <span className="context-label"><Boxes size={14}/>{activeTarget?.environment || environment?.name || sections?.cluster?.name || snapshot.data?.context || cluster}</span>
      <span className="muted">{sections?.cluster?.version}</span>
      <span className="updated">{timestamp && 'Updated '+new Date(timestamp).toLocaleTimeString()+' · '}Auto-refresh 30s</span>
    </div>
    {dynamic && clusters.length > 1 && <ClusterSummary/>}
    <RunaiWarnings query={metrics} workloadError={workloads.error?.message} projects={projects}/>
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
      {!showPods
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
    <OverviewInventory ref={lists} selection={selection} select={select} data={data} quotaLoaded={!!quota}
      runai={metrics.isEnabled} showGpu={showGpu} onPod={onPod} loading={{
        jobs: workloads.isLoading, nodes: snapshot.isPending || metrics.isLoading,
        projects: projects.isLoading || workloads.isLoading, allPods: snapshot.isPending,
      }}/>
    <details className="surface breakdown"><summary>Cluster metrics <ChevronDown size={16}/></summary>
      {showGpu && <p>GPU availability follows host readiness. Devices on hosts with no known status are counted as unknown.</p>}
      <div className="cards">{cards.map(([label,value]) => <button key={label} className="card card-button"
        data-tone={typeof value === 'number' && value > 0 ? cardTones[label] : undefined} aria-haspopup="dialog"
        onClick={() => show(label)}>
        <span className="label">{label}</span><span className="number">{value ?? '—'}</span>
      </button>)}</div>
    </details>
    {alertmanager && <div className="surface routed"><AlertmanagerAlerts /></div>}
    <dialog className="overview-detail" ref={dialog} aria-labelledby="overview-detail-title" onClose={() => setSelected(null)}>
      <header><h2 id="overview-detail-title">{selected} · {cards.find(([label]) => label === selected)?.[1] ?? (selected === 'GPUs unknown' ? 0 : '—')}</h2>
        <button onClick={() => dialog.current?.close()}>Close</button></header>
      {detail()}
    </dialog>
    {metrics.isEnabled && !showPods && <>
    <section className="surface workload-list"><div className="panel-heading"><h3>Workloads by status</h3><label>Project <select value={project} onChange={e => setProject(e.target.value)}>
      <option value="">All projects</option>{names.map(n => <option key={n}>{n}</option>)}</select></label></div>
    {records && !visible.length && <p>No workloads for this selection.</p>}

    {phases.map(phase => {
      const group = visible.filter(w => (w.phase || 'Unknown') === phase)
      const expanded = open.includes(phase)
      return <section key={phase}><button className="phase" aria-expanded={expanded} onClick={() => setOpen(prev => expanded ? prev.filter(v => v !== phase) : [...prev,phase])}>
        {expanded ? <ChevronDown size={15}/> : <ChevronRight size={15}/>}{phase} ({group.length})</button>
        {expanded && <MetricsTable title={phase+' workloads'} headers={['Workload','Project','GPU request','Running / pending for','Pod']}
          rows={group.map(w => {
            const matches = data.byWorkload.get(w.id)
            return { key: w.id, cells: [w.name,w.projectName,w.gpuRequested,workloadDuration(w),matches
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
