import { useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { inspect, type PodTarget } from './podClient'
import './PodInspection.css'

type Pairs = Record<string, string | number | boolean>
type Variable = { name: string; source: string; reference?: string; key?: string; optional?: boolean
  fieldPath?: string; resource?: string; containerName?: string; divisor?: string }
type Container = {
  name: string; role: string; image: string; imagePullPolicy?: string; workingDir?: string
  state: string; ready: boolean | null; restarts: number | null
  current: { reason?: string; exitCode?: number; startedAt?: string; finishedAt?: string }
  last: { reason?: string; exitCode?: number; finishedAt?: string }
  environment: Variable[]; resources: { requests?: Pairs; limits?: Pairs }
  mounts: { name: string; mountPath: string; readOnly?: boolean; subPath?: string }[]
  ports: { name?: string; containerPort: number; hostPort?: number; protocol: string }[]
  probes: { name: string; method: string; port?: string; periodSeconds?: number; timeoutSeconds?: number
    failureThreshold?: number; initialDelaySeconds?: number }[]
  security: Pairs
}
export type Inspection = {
  uid: string; node?: string; status: string; phase?: string; ready: string; podIP?: string; hostIP?: string
  created: string; startTime?: string; owners: string[]; qosClass?: string; labels: Pairs
  containers: Container[]; conditions: { type: string; status: string; reason?: string; lastTransitionTime?: string }[]
  scheduling: Pairs; nodeSelector: Pairs; tolerations: { key?: string; operator: string; effect?: string; value?: string; tolerationSeconds?: number }[]
  volumes: { name: string; type: string; reference?: string }[]
}

const when = (v?: string) => v ? new Date(v).toLocaleString() : '—'
const human = (text: string) => text.replace(/([a-z])([A-Z])/g, '$1 $2').replace(/^./, c => c.toUpperCase())
function Fields({ data }: { data: Record<string, ReactNode> }) {
  return <div className="pi-fields">{Object.entries(data).map(([name, value]) =>
    <div key={name}><span>{name}</span><div>{typeof value === 'boolean' ? String(value) : value ?? '—'}</div></div>)}</div>
}
function Settings({ data }: { data: Pairs }) {
  return <Fields data={Object.fromEntries(Object.entries(data).map(([k,v]) => [human(k),v]))}/>
}

export function Overview({ data }: { data: Inspection }) {
  return <>
    <Fields data={{ 'Pod IP': data.podIP, 'Host IP': data.hostIP, Owner: data.owners.join(', ') || 'None',
      'Quality of service': data.qosClass, Created: when(data.created), Started: when(data.startTime), UID: data.uid }}/>
    <h3>Containers</h3>
    {data.containers.map(c => <article className="pi-box" key={c.name}>
      <header><strong>{c.name}</strong><span className={'status '+(c.ready ? 'healthy' : c.current.exitCode === 0 ? 'info' : 'warn')}>
        {c.current.reason || c.state}</span></header>
      <div>{c.image}</div>
      <small>{c.role} · {c.ready == null ? 'Readiness unknown' : c.ready ? 'Ready' : 'Not ready'} · {c.restarts ?? '—'} restarts</small>
      {c.current.startedAt && <small>Started {when(c.current.startedAt)}</small>}
      {c.current.exitCode != null && <small>Exit code {c.current.exitCode} · {when(c.current.finishedAt)}</small>}
      {c.last.finishedAt && <small>Last exit {c.last.exitCode} · {c.last.reason} · {when(c.last.finishedAt)}</small>}
    </article>)}
    <h3>Conditions</h3>
    {data.conditions.length ? data.conditions.map(c => <div className="pi-line" key={c.type}>
      <div>{c.type}<small>{c.reason}</small></div>
      <span className={'status '+(c.status === 'True' ? 'healthy' : 'info')}>{c.status}</span>
      <small>{when(c.lastTransitionTime)}</small>
    </div>) : <p>No conditions reported.</p>}
    <h3>Labels</h3>
    {Object.keys(data.labels).length ? <Fields data={data.labels}/> : <p>No labels.</p>}
  </>
}

export function Specification({ data }: { data: Inspection }) {
  return <>
    <h3>Scheduling and identity</h3>
    <Settings data={data.scheduling}/>
    {!!Object.keys(data.nodeSelector).length && <><h3>Node selector</h3><Fields data={data.nodeSelector}/></>}
    {!!data.tolerations.length && <><h3>Tolerations</h3>{data.tolerations.map((t,i) =>
      <div className="pi-line" key={i}>{[t.key || 'All keys', t.operator, t.value, t.effect, t.tolerationSeconds != null && t.tolerationSeconds+'s'].filter(Boolean).join(' · ')}</div>)}</>}
    <h3>Volumes</h3>
    {data.volumes.length ? <Fields data={Object.fromEntries(data.volumes.map(v =>
      [v.name, [v.type, v.reference].filter(Boolean).join(' · ')]))}/> : <p>No volumes.</p>}
    {data.containers.map(c => <article className="pi-box" key={c.name}>
      <header><strong>{c.name}</strong><small>{c.role}</small></header>
      <Fields data={{ Image: c.image, 'Pull policy': c.imagePullPolicy, 'Working directory': c.workingDir || 'Image default' }}/>
      <h3>Resources</h3>
      <Resources container={c}/>
      {!!c.ports.length && <><h3>Ports</h3>{c.ports.map((p,i) => <div key={i}>
        {p.name} {p.containerPort}/{p.protocol}{p.hostPort && ' · Host '+p.hostPort}</div>)}</>}
      {!!c.mounts.length && <><h3>Volume mounts</h3>{c.mounts.map(m =>
        <div className="pi-line" key={m.mountPath}><code>{m.mountPath}</code>{m.name}{m.subPath && ' / '+m.subPath}
          {m.readOnly && <small>Read only</small>}</div>)}</>}
      {!!c.probes.length && <><h3>Health probes</h3>{c.probes.map(p => <div className="pi-line" key={p.name}>
        <strong>{human(p.name)}</strong>{p.method} {p.port}
        <small>Delay {p.initialDelaySeconds ?? 0}s · Every {p.periodSeconds ?? 10}s · Timeout {p.timeoutSeconds ?? 1}s · Failure threshold {p.failureThreshold ?? 3}</small>
      </div>)}</>}
      {!!Object.keys(c.security).length && <><h3>Security context</h3><Settings data={c.security}/></>}
    </article>)}
  </>
}

function Resources({ container: c }: { container: Container }) {
  const { requests, limits } = c.resources
  const keys = Object.keys({ ...requests, ...limits })
  return keys.length ? <div className="table-wrap"><table aria-label={'Resources for '+c.name}>
    <thead><tr><th>Resource</th><th>Request</th><th>Limit</th></tr></thead><tbody>
      {keys.map(k => <tr key={k}><td>{k}</td><td>{requests?.[k] ?? '—'}</td><td>{limits?.[k] ?? '—'}</td></tr>)}
    </tbody></table></div> : <p className="muted">No requests or limits set.</p>
}

const sources: Record<string, string> = { literal: 'Literal · masked', secretKeyRef: 'Secret', configMapKeyRef: 'ConfigMap',
  secretRef: 'All keys from Secret', configMapRef: 'All keys from ConfigMap', fieldRef: 'Pod field', resourceFieldRef: 'Resource' }
export function Environment({ data }: { data: Inspection }) {
  const [term, setTerm] = useState('')
  return <>
    <input type="search" placeholder="Find a variable or reference…" aria-label="Filter environment" value={term} onChange={e => setTerm(e.target.value)}/>
    <p className="muted">Declared variables only. Literal values are masked. Secret and ConfigMap references are shown without reading their contents.</p>
    {data.containers.map(c => {
      const rows = c.environment.filter(v => [sources[v.source], ...Object.values(v)].join(' ').toLowerCase().includes(term.trim().toLowerCase()))
      return <article className="pi-box" key={c.name}>
        <header><strong>{c.name}</strong><small>{rows.length} entries</small></header>
        {rows.map((v,i) => <div className="pi-line" key={i}>
          <div><code>{v.name}</code><small>{[v.reference, v.key, v.fieldPath, v.containerName, v.resource, v.divisor].filter(Boolean).join(' / ')}</small></div>
          <span>{sources[v.source] ?? v.source}{v.optional && ' · Optional'}</span>
        </div>)}
        {!rows.length && <p>{term ? 'No matches.' : 'No environment variables declared.'}</p>}
      </article>
    })}
  </>
}

type Series = [number, number][]
type Usage = { timestamp: string; containers: Record<string, {cpu?: number; memory?: number}> }
type Metrics = { start: number; end: number; errors: string[]; usage?: Usage; cpu?: Series; memory?: Series; receive?: Series; transmit?: Series }
const format = (v: number | undefined, unit: string) => v == null ? '—' : v.toLocaleString(undefined, {maximumFractionDigits: 3}) + ' ' + unit
function Chart({ name, unit, points = [], end }: { name: string; unit: string; points?: Series; end: number }) {
  const high = Math.max(0, ...points.map(p => p[1]))
  const last = points.at(-1)
  const x = (t: number) => (t - end + 1800) / 6
  const y = (v: number) => 73 - 68 * v / (high || 1)
  const line = points.map(([t,v],i) => (i && t - points[i-1][0] <= 45 ? 'L' : 'M') + x(t)+' '+y(v)).join(' ')
  return <article className="pi-box">
    <header>{name}<strong>{format(last && end-last[0] <= 60 ? last[1] : undefined, unit)}</strong></header>
    {last ? <>
      <svg role="img" aria-label={name+' over 30 minutes'} viewBox="0 0 300 78">
        {[5,39,73].map(h => <path key={h} d={'M0 '+h+' H300'} stroke="var(--border)"/>)}
        <path d={line} stroke="currentColor" fill="none" strokeWidth="1.8" strokeLinejoin="round"/>
        {points.map(([t,v]) => <circle key={t} cx={x(t)} cy={y(v)} r="1.2" fill="currentColor">
          <title>{new Date(t*1000).toLocaleTimeString()} · {format(v,unit)}</title></circle>)}
      </svg>
      <small>Peak {format(high,unit)} · Last point {new Date(last[0]*1000).toLocaleTimeString()}</small>
    </> : <p className="muted">No samples available</p>}
  </article>
}

export function PodMetrics({ target, data }: { target: PodTarget; data: Inspection }) {
  const query = useQuery({ queryKey: ['pod-metrics', target], queryFn: () => inspect<Metrics>(target, 'metrics'), retry: false })
  if (query.isPending) return <p role="status">Loading pod metrics…</p>
  if (query.error) return <p role="alert">{query.error.message}</p>
  const m = query.data
  return <>
    <p className="muted">Prometheus · Last 30 minutes · CPU and network rates use two-minute averages.</p>
    {!!m.errors.length && <p role="status" className="banner">Unavailable measurements · {m.errors.join(', ')}</p>}
    <div className="pi-charts">
      <Chart name="CPU" unit="mCPU" points={m.cpu} end={m.end}/>
      <Chart name="Memory working set" unit="MiB" points={m.memory} end={m.end}/>
      <Chart name="Network in" unit="KiB/s" points={m.receive} end={m.end}/>
      <Chart name="Network out" unit="KiB/s" points={m.transmit} end={m.end}/>
    </div>
    <h3>Container usage</h3>
    <p className="muted">{m.usage ? 'Metrics Server · '+when(m.usage.timestamp) : 'No current Metrics Server sample.'}</p>
    {data.containers.map(c => {
      const u = m.usage?.containers[c.name]
      return <article className="pi-box" key={c.name}><header><strong>{c.name}</strong>
        <span>CPU {format(u?.cpu,'mCPU')} · Memory {format(u?.memory,'MiB')}</span></header>
        <Resources container={c}/></article>
    })}
  </>
}
