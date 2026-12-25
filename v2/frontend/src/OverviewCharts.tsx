import { useCapabilities } from './capabilities'
import { useId, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { sendJson, type QueryResult } from './api'
import { Clock3, Server } from 'lucide-react'
import type { NodeInfo } from './snapshot'

export type Series = { t?: string | number; v: number | null }[]
function time(t: string | number | undefined) {
  if (t == null) return ''
  const raw = typeof t === 'string' && /^\d+$/.test(t) ? Number(t) : t
  const date = new Date(typeof raw === 'number' && raw < 1e12 ? raw*1000 : raw)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',hour12:false})
}

export type ProjectQuota = {
  GPU_QUOTA?: Series
  GPU_ALLOCATION?: Series
  current?: { GPU_QUOTA?: number; GPU_ALLOCATION?: number }
  department?: string | null
  error?: string
}

export function ProjectValue({ row, metric }: { row?: ProjectQuota; metric: 'GPU_QUOTA' | 'GPU_ALLOCATION' }) {
  const latest = row?.[metric]?.findLast(p => p.v != null)?.v
  if (latest != null) return latest
  const current = row?.current?.[metric]
  return current == null ? '—' : <span>{current} <small className="muted">Kubernetes</small></span>
}

export function Utilization({ series: history = [], loading }: { series?: Series; loading: boolean }) {
  const { gpu, runai } = useCapabilities()
  const fallback = gpu && !loading && !history.some(p => p.v != null)
  const dcgm = useQuery({
    queryKey: ['dcgm-history', 'downstream'],
    enabled: fallback,
    queryFn: () => sendJson<QueryResult>('POST', '/api/query', {
      datasource: 'cluster-downstream', expr: 'avg(DCGM_FI_DEV_GPU_UTIL)', minutes: 60, step: 300,
    }),
  })
  const series: Series = fallback ? (dcgm.data?.series[0]?.points ?? []).map(([t, v]) => ({ t, v })) : history
  const [hover, setHover] = useState<number | null>(null)
  const id = useId()
  const last = series.findLastIndex(p => p.v != null)
  const index = hover ?? last
  const current = series[index]
  const x = (i: number) => series.length === 1 ? 50 : i * 100 / (series.length - 1)
  const max = Math.max(100, ...series.map(p => p.v ?? 0))
  const y = (v: number) => 100 - v * 100 / max
  // Split at nulls so missing observations never appear as a drop to zero.
  const segments: { start: number; end: number; points: string }[] = []
  series.forEach(({ v }, i) => {
    if (v == null) return
    const prev = segments.at(-1)
    const point = x(i)+','+y(v)
    if (prev && prev.end === i-1) {
      prev.points += ' '+point
      prev.end = i
    } else segments.push({start:i, end:i, points:point})
  })
  const ticks = series.map((_,i) => i).filter(i => i % Math.ceil(series.length/6) === 0 && i < series.length-1)
  if (!gpu && !runai) return null
  return <section className="surface utilization">
    <div className="panel-heading"><h3>GPU utilization</h3><span className="time-range"><Clock3 size={14}/>Last hour</span></div>
    {fallback && <small className="muted">{runai && 'Run:ai history unavailable · '}Downstream DCGM device average</small>}
    {fallback && dcgm.isError && <p role="alert">{dcgm.error.message}</p>}
    {last < 0 ? <p className="empty">{loading || (fallback && dcgm.isPending) ? 'Loading utilization…' : 'No utilization samples for this hour.'}</p> :
      <><div className="reading"><b>{current?.v == null ? '—' : Number(current.v.toFixed(1))+'%'}</b>
        <span>{hover == null ? 'Latest sample' : 'Sample'} {time(current?.t)}</span></div>
        <div className="plot" onPointerMove={e => {
          const rect = e.currentTarget.getBoundingClientRect()
          setHover(Math.round(Math.max(0,Math.min(1,(e.clientX-rect.left)/rect.width))*(series.length-1)))
        }} onPointerLeave={() => setHover(null)}>
          {[0,1,2,3,4].map(i => <span className="gridline" key={i} style={{bottom:i*25+'%'}}><span>{Math.round(i*max/4)}%</span></span>)}
          <svg viewBox="0 0 100 100" preserveAspectRatio="none" role="img" aria-label={'GPU utilization, last hour. '+series.map(p => time(p.t)+' '+(p.v ?? 'missing')).join(', ')}>
            <defs><linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" stopColor="currentColor" stopOpacity=".26"/><stop offset="1" stopColor="currentColor" stopOpacity=".02"/>
            </linearGradient></defs>
            {segments.map(s => <g key={s.start}>
              <polygon points={x(s.start)+',100 '+s.points+' '+x(s.end)+',100'} fill={'url(#'+id+')'}/>
              <polyline points={s.points} fill="none" vectorEffect="non-scaling-stroke" stroke="currentColor" strokeWidth="2.4" strokeLinejoin="round"/>
            </g>)}
          </svg>
          {series.map(({v},i) => v != null && <i key={i} className={i===index ? 'point highlighted' : 'point'} style={{top:y(v)+'%',left:x(i)+'%'}}/>)}
          {[...ticks,series.length-1].map(i => <small style={{left:x(i)+'%'}} key={i}>{time(series[i].t)}</small>)}
        </div></>}
  </section>
}

export function WorkloadChart({ phases, loading, pods = false }: { phases?: string[]; loading: boolean; pods?: boolean }) {
  const groups = [['Running','var(--green)'],['Pending','var(--amber)'],['Failed','var(--red)'],['Completed','var(--blue)'],['Other','var(--neutral)']]
  const totals = groups.map(() => 0)
  for (const phase of phases ?? []) {
    const index = groups.findIndex(([name]) => name === phase)
    totals[index < 0 ? 4 : index]++
  }
  const total = phases?.length
  let offset = 0
  return <section className="surface distribution">
    <div className="panel-heading"><h3>{pods ? 'Pod status' : 'Workload status'}</h3><span className="muted">{pods ? 'Kubernetes' : 'Run:ai'}</span></div>
    {total == null ? <p className="empty">{pods ? (loading ? 'Loading pods…' : 'Pods unavailable.')
      : (loading ? 'Loading workloads…' : 'Workloads unavailable.')}</p> :
      <div className="distribution-body">
        <div className="donut"><svg viewBox="0 0 116 116" aria-hidden="true">
          <circle cx="58" cy="58" r="49" stroke="var(--chip)"/>
          {totals.map((n,i) => {
            if (!n) return null
            const start = offset
            offset += n*100/total
            return <circle key={i} cx="58" cy="58" r="49" pathLength="100" stroke={groups[i][1]} strokeDasharray={Math.max(0.15,offset-start-(n===total ? 0 : 0.55))+' 100'} strokeDashoffset={-start}/>
          })}
        </svg><div><b>{total}</b><span>Total</span></div></div>
        <div className="key">{groups.map(([label,color],i) => (i<4 || totals[i]>0) && <div key={label}>
          <i style={{background:color}}/>{label}<strong>{totals[i]}</strong>
        </div>)}</div>
      </div>}
  </section>
}

export function Usage({ value, color }: { value: number | null; color: string }) {
  return value == null ? '—' : <span className="usage"><span><i style={{width:Math.min(100,Math.max(value,0))+'%',background:color}}/></span>{Math.round(value)}%</span>
}
export function NodeUsage({ nodes, loading, podsAvailable = true }: { nodes?: NodeInfo[]; loading: boolean; podsAvailable?: boolean }) {
  return <section className="surface node-usage">
    <div className="panel-heading"><h3>Node utilization</h3><span className="muted">{nodes ? nodes.length+' nodes' : 'Downstream'}</span></div>
    {nodes?.length ? <div className="table-wrap"><table><thead><tr>
      <th>Node</th><th>CPU</th><th>Memory</th><th>Pods</th></tr></thead><tbody>
      {nodes.map(n => <tr key={n.name}>
        <td><span className="node-name"><Server size={15}/>{n.name}</span></td>
        <td><Usage value={n.cpuPct} color="var(--blue)"/></td><td><Usage value={n.memPct} color="var(--violet)"/></td>
        <td>{podsAvailable ? n.pods : '—'} <span className="muted">/ {n.maxPods || '—'}</span></td>
      </tr>)}
    </tbody></table></div> : <p className="empty">{loading ? 'Loading nodes…' : 'No node data available.'}</p>}
  </section>
}
