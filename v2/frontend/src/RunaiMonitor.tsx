import { type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Cpu, Layers3, Server, Zap } from 'lucide-react'
import { getJson } from './api'
import { Utilization, WorkloadChart, type Series } from './OverviewCharts'

// ── Types ────────────────────────────────────────────────────────────────────

type Value = number | null

type Metrics = {
  updatedAt: string
  errors: Record<string, string>
  sections: {
    cluster?: { name: string; version: string }
    clusterUtilization?: { GPU_UTILIZATION?: Series }
    workloads?: { IDLE_ALLOCATED_GPUS?: Value }
    gpuNodes?: {
      byType: { gpuType: string; nodes: number; readyNodes: number; gpus: number; gpuMemoryGiB: Value }[]
      nodes: { name: string; status: string; nodePool: string | null; gpuType: string; gpuCount: number; gpuMemoryGiB: Value }[]
    }
    projectQuota?: Record<string, {
      gpuQuota?: number | null
      department?: string | null
      ALLOCATED_GPUS?: Series
      GPU_UTILIZATION?: Series
      GPU_MEMORY_UTILIZATION?: Series
      error?: string
    }>
  }
}

type Workload = {
  id: string; name: string; projectName: string; phase: string
  gpuRequested: Value; runningSeconds: Value; pendingSeconds: Value
}

type Device = {
  node: string | null; gpu: string | null; model: string | null
  utilPct: number | null; fbUsedMiB: number | null; fbFreeMiB: number | null
  namespace: string | null; pod: string | null
}

type GpuReport = { updatedAt: string; devices: Device[]; avgUtilPct: number | null; errors: Record<string, string> }

// ── Helpers ──────────────────────────────────────────────────────────────────

const latest = (s?: Series) => s?.findLast(p => p.v != null)?.v ?? null

function elapsed(w: Workload) {
  const secs = w.runningSeconds ?? w.pendingSeconds
  if (secs == null) return '—'
  const h = Math.floor(secs / 3600)
  const m = Math.floor((secs % 3600) / 60)
  return (w.runningSeconds == null ? 'P ' : '') + h + 'h ' + m + 'm'
}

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

function Table({ title, headers, rows }: {
  title: string
  headers: string[]
  rows: { key: string; cells: (string | number | null | ReactNode)[] }[]
}) {
  return <div className="table-wrap"><table aria-label={title}><thead><tr>
    {headers.map(h => <th scope="col" key={h}>{h}</th>)}
  </tr></thead><tbody>
    {rows.map(row => <tr key={row.key}>
      {row.cells.map((v, i) => <td key={headers[i]}>{v ?? '—'}</td>)}
    </tr>)}
    {!rows.length && <tr><td colSpan={headers.length}>No records.</td></tr>}
  </tbody></table></div>
}

// ── Hooks ────────────────────────────────────────────────────────────────────

function useMetrics() {
  return useQuery({ queryKey: ['metrics'], queryFn: () => getJson<Metrics>('/api/metrics'), staleTime: 25_000 })
}

function useWorkloads() {
  return useQuery({ queryKey: ['workloads'], queryFn: () => getJson<{ workloads: Workload[] }>('/api/workloads'), staleTime: 25_000 })
}

function useGpu() {
  return useQuery({ queryKey: ['gpu'], queryFn: () => getJson<GpuReport>('/api/gpu'), staleTime: 25_000 })
}

// ── Main component ───────────────────────────────────────────────────────────

export default function RunaiMonitor() {
  const metrics = useMetrics()
  const workloads = useWorkloads()
  const gpu = useGpu()

  const sections = metrics.data?.sections
  const records = workloads.data?.workloads ?? []
  const gpuNodes = sections?.gpuNodes
  const projectQuota = sections?.projectQuota ?? {}

  // Derived counts
  const totalGpus = gpuNodes?.byType.reduce((s, t) => s + t.gpus, 0) ?? null
  const readyGpus = gpuNodes?.byType.reduce((s, t) => s + t.readyNodes * Math.round(t.gpus / (t.nodes || 1)), 0) ?? null
  const runningWorkloads = records.filter(w => w.phase === 'Running').length
  const pendingWorkloads = records.filter(w => w.phase === 'Pending').length
  const projectCount = Object.keys(projectQuota).length

  const warnings = Object.entries(metrics.data?.errors ?? {})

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
    {metrics.isPending && <p>Loading Run:ai data…</p>}
    {metrics.isError && <p className="error" role="alert">{metrics.error.message}</p>}
    {warnings.length > 0 && <details className="metrics-warnings panel" style={{ marginBottom: 16 }}>
      <summary>Some metrics unavailable ({warnings.length})</summary>
      <ul>{warnings.map(([k, v]) => <li key={k}><strong>{k}</strong>: {v}</li>)}</ul>
    </details>}

    {/* Summary cards */}
    <div className="summary-grid" style={{ marginBottom: 16 }}>
      <SummaryCard icon={Cpu}    color="blue"   label="Total GPUs"       value={totalGpus} />
      <SummaryCard icon={Zap}    color="green"  label="Ready-node GPUs"  value={readyGpus} />
      <SummaryCard icon={Layers3} color="violet" label="Running workloads" value={runningWorkloads || null} />
      <SummaryCard icon={Server} color="amber"  label="Pending workloads" value={pendingWorkloads || null} />
    </div>

    {/* Charts row */}
    <div className="overview-grid" style={{ marginBottom: 16 }}>
      <Utilization series={sections?.clusterUtilization?.GPU_UTILIZATION} loading={metrics.isPending} />
      <WorkloadChart phases={records.map(w => w.phase)} loading={workloads.isPending} />
    </div>

    {/* Workloads table */}
    <section className="panel">
      <div className="panel-heading">
        <h3>Workloads</h3>
        <span className="muted">{records.length} total</span>
      </div>
      {workloads.isPending && <p>Loading workloads…</p>}
      {workloads.isError && <p className="error" role="alert">{workloads.error.message}</p>}
      {!workloads.isPending && <Table
        title="Run:ai workloads"
        headers={['Workload', 'Project', 'Phase', 'GPUs requested', 'Duration']}
        rows={records.map(w => ({
          key: w.id,
          cells: [w.name, w.projectName, <PhaseBadge key="phase" phase={w.phase} />, w.gpuRequested, elapsed(w)],
        }))}
      />}
    </section>

    {/* GPU Node Pools */}
    <section className="panel">
      <h3>GPU node pools</h3>
      {metrics.isPending && <p>Loading node pools…</p>}
      {gpuNodes ? <Table
        title="GPU node pools"
        headers={['GPU type', 'Nodes', 'Ready nodes', 'GPUs', 'GPU memory (GiB)']}
        rows={gpuNodes.byType.map(t => ({
          key: t.gpuType,
          cells: [t.gpuType, t.nodes, t.readyNodes, t.gpus, t.gpuMemoryGiB],
        }))}
      /> : !metrics.isPending && <p className="muted">No node pool data.</p>}

      {gpuNodes && <>
        <h3 style={{ marginTop: 20 }}>Node inventory</h3>
        <Table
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

    {/* Per-device GPU metrics */}
    <section className="panel">
      <div className="panel-heading">
        <h3>GPU devices</h3>
        {gpu.data && <span className="muted">avg {gpu.data.avgUtilPct ?? '—'}% utilization · {gpu.data.devices.length} devices</span>}
      </div>
      {gpu.isPending && <p>Loading GPU devices…</p>}
      {gpu.isError && <p className="error" role="alert">{gpu.error.message}</p>}
      {gpu.data && <Table
        title="GPU devices"
        headers={['Node', 'GPU', 'Model', 'Utilization', 'Used MiB', 'Total MiB', 'Pod']}
        rows={gpu.data.devices.map((d, i) => ({
          key: String(i),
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
    </section>

    {/* Project quota */}
    {Object.keys(projectQuota).length > 0 && <section className="panel">
      <div className="panel-heading">
        <h3>Project GPU quota</h3>
        <span className="muted">{projectCount} projects</span>
      </div>
      <Table
        title="Project GPU quota"
        headers={['Project', 'Department', 'GPU quota', 'Allocated GPUs', 'Avg GPU util (1h)', 'Avg GPU mem util (1h)']}
        rows={Object.entries(projectQuota).map(([project, q]) => {
          const quota = q.gpuQuota ?? null
          const alloc = latest(q.ALLOCATED_GPUS)
          const util = latest(q.GPU_UTILIZATION)
          const memUtil = latest(q.GPU_MEMORY_UTILIZATION)
          return {
            key: project,
            cells: [
              project,
              q.department ?? '—',
              quota,
              alloc,
              util != null ? (util * 100).toFixed(1) + '%' : null,
              memUtil != null ? (memUtil * 100).toFixed(1) + '%' : null,
            ],
          }
        })}
      />
    </section>}

  </div>
}
