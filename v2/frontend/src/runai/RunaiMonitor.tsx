import { MetricsTable } from '../shared/MetricsTable'
import { workloadDuration } from './workloadDuration'
import { useGpu } from '../gpu/useGpu'
import { Cpu, Layers3, Server, Zap } from 'lucide-react'
import { useMetrics, useWorkloads } from './runaiQueries'
import RunaiWarnings from './RunaiWarnings'
import { Utilization, WorkloadChart, ProjectValue } from '../overview/OverviewCharts'

function PhaseBadge({ phase }: { phase: string }) {
  const cls = phase === 'Running' ? 'healthy' : phase === 'Pending' ? 'warn' : phase === 'Failed' ? 'critical' : 'info'
  return <span className={'status ' + cls}>{phase}</span>
}

function SummaryCard({ icon: Icon, color, label, value, sub }: {
  icon: typeof Cpu; color: string; label: string; value: string | number | null; sub?: string
}) {
  return <button className="surface summary-card" disabled>
    <span className={'metric-icon ' + color}><Icon size={18} /></span>
    <div className="summary-number">{value ?? '—'}</div>
    <span className="summary-sub">{label}</span>
    {sub && <span className="summary-sub">{sub}</span>}
  </button>
}

export default function RunaiMonitor() {
  const metrics = useMetrics('all')
  const workloads = useWorkloads()
  const gpu = useGpu()

  const sections = metrics.data?.sections
  const records = workloads.data?.workloads ?? []
  const gpuNodes = sections?.gpuNodes
  const projectQuota = sections?.projectQuota ?? {}

  // Derived counts
  const totalGpus = gpuNodes?.byType.reduce((s, t) => s + t.gpus, 0) ?? null
  const readyGpus = gpuNodes?.nodes.reduce((s, n) => s + (n.status === 'Ready' ? n.gpuCount : 0), 0) ?? null
  const runningWorkloads = records.filter(w => w.phase === 'Running').length
  const pendingWorkloads = records.filter(w => w.phase === 'Pending').length
  const projectCount = Object.keys(projectQuota).length

  return <div className="overview runai-monitor">

    {/* Title */}
    <div className="overview-title">
      <h1>Run:ai</h1>
      {sections?.cluster && (
        <span className="context-label">
          <Layers3 size={14} />{sections.cluster.name} · {sections.cluster.version}
        </span>
      )}
      {metrics.data && <span className="updated">Refreshed {new Date(metrics.data.updatedAt).toLocaleString()}</span>}
    </div>

    {/* Errors / loading */}
    <RunaiWarnings query={metrics} workloadError={workloads.error?.message}/>

    {metrics.isEnabled && <>
    {/* Summary cards */}
    <div className="summary-grid" style={{ marginBottom: 16 }}>
      <SummaryCard icon={Cpu}    color="blue"   label="Total GPUs"       value={totalGpus} />
      <SummaryCard icon={Zap}    color="green"  label="Ready-node GPUs"  value={readyGpus} />
      <SummaryCard icon={Layers3} color="violet" label="Running workloads" value={workloads.data ? runningWorkloads : null} />
      <SummaryCard icon={Server} color="amber"  label="Pending workloads" value={workloads.data ? pendingWorkloads : null} />
    </div>

    {/* Charts row */}
    <div className="overview-grid" style={{ marginBottom: 16 }}>
      <Utilization series={sections?.clusterUtilization?.GPU_UTILIZATION} loading={metrics.isPending} />
      <WorkloadChart phases={workloads.data?.workloads.map(w => w.phase)} loading={workloads.isPending} />
    </div>

    {/* Workloads table */}
    <section className="panel">
      <div className="panel-heading">
        <h3>Workloads</h3>
        {workloads.data && <span className="muted">{records.length} total</span>}
      </div>
      {workloads.isPending && <p>Loading workloads…</p>}
      {workloads.isError && <p role="status">{workloads.data ? 'Showing the last successful workload list.' : 'Workload list unavailable.'}</p>}
      {workloads.data && <MetricsTable
        title="Run:ai workloads"
        headers={['Workload', 'Project', 'Phase', 'GPUs requested', 'Duration']}
        rows={records.map(w => ({
          key: w.id,
          cells: [w.name, w.projectName, <PhaseBadge key="phase" phase={w.phase} />, w.gpuRequested, workloadDuration(w)],
        }))}
      />}
    </section>

    {/* GPU Node Pools */}
    <section className="panel">
      <h3>GPU node pools</h3>
      {metrics.isPending && <p>Loading node pools…</p>}
      {gpuNodes ? <MetricsTable
        title="GPU node pools"
        headers={['GPU type', 'Nodes', 'Ready nodes', 'GPUs', 'GPU memory (GiB)']}
        rows={gpuNodes.byType.map(t => ({
          key: t.gpuType,
          cells: [t.gpuType, t.nodes, t.readyNodes, t.gpus, t.gpuMemoryGiB],
        }))}
      /> : !metrics.isPending && <p className="muted">No node pool data.</p>}

      {gpuNodes && <>
        <h3 style={{ marginTop: 20 }}>Node inventory</h3>
        <MetricsTable
          title="GPU node inventory"
          headers={['Node', 'Status', 'Node pool', 'GPU type', 'GPUs', 'GPU memory (GiB)']}
          rows={gpuNodes.nodes.map(n => ({
            key: n.name,
            cells: [
              n.name,
              <span key="s" className={'status ' + (n.status === 'Ready' ? 'healthy' : 'critical')}>{n.status}</span>,
              n.nodePool, n.gpuType, n.gpuCount, n.gpuMemoryGiB,
            ],
          }))}
        />
      </>}
    </section>

    </>}
    {/* Per-device GPU metrics */}
    {gpu.isEnabled && <section className="panel">
      <div className="panel-heading">
        <h3>GPU devices</h3>
        {gpu.data && <span className="muted">avg {gpu.data.avgUtilPct ?? '—'}% utilization · {gpu.data.devices.length} devices</span>}
      </div>
      {gpu.isPending && <p>Loading GPU devices…</p>}
      {gpu.isError && <p className="error" role="alert">{gpu.error.message}</p>}
      {Object.entries(gpu.data?.errors ?? {}).map(([source, message]) =>
        <p key={source} role="status">{source}: {message}</p>)}
      {gpu.data && <MetricsTable
        title="GPU devices"
        headers={['Node', 'GPU', 'Model', 'Utilization', 'Used MiB', 'Total MiB', 'Pod']}
        rows={gpu.data.devices.map(d => ({
          key: JSON.stringify([d.node, d.gpu]),
          cells: [
            d.node, d.gpu, d.model,
            d.utilPct !== null ? <span key="u" className="usage">
              <span><i style={{ width: Math.min(100, d.utilPct) + '%', background: 'var(--blue)', display: 'block', height: '100%', borderRadius: 4 }} /></span>
              {d.utilPct}%
            </span> : null,
            d.fbUsedMiB,
            d.fbUsedMiB != null && d.fbFreeMiB != null ? d.fbUsedMiB + d.fbFreeMiB : null,
            [d.namespace, d.pod].filter(Boolean).join(' / ') || null,
          ],
        }))}
      />}
    </section>}

    {/* Project quota */}
    {Object.keys(projectQuota).length > 0 && <section className="panel">
      <div className="panel-heading">
        <h3>Project GPU quota</h3>
        <span className="muted">{projectCount} projects</span>
      </div>
      <MetricsTable
        title="Project GPU quota"
        headers={['Project', 'Department', 'GPU quota', 'Allocated GPUs']}
        rows={Object.entries(projectQuota).map(([project, q]) => {
          return {
            key: project,
            cells: [project, q.department ?? '—', q.error ?? <ProjectValue key="GPU_QUOTA" row={q} metric="GPU_QUOTA" />, <ProjectValue key="GPU_ALLOCATION" row={q} metric="GPU_ALLOCATION" />],
          }
        })}
      />
    </section>}

  </div>
}
