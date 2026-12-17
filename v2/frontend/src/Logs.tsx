import { ArrowLeft, Box, Boxes, Search, ScanSearch, Server } from 'lucide-react'
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { getJson, type Cluster, type NamespaceResponse } from './api'

type PodCount = { namespace: string; pod: string; lines: number; errors: number }
type Line = { time: string; namespace: string; pod: string; level: string; message: string }
type LogResult = { updatedAt: string; windowMinutes: number; lines: Line[]; pods: PodCount[] }
type Analysis = {
  sampleLines: number; problemLines: number; hotspots: PodCount[]
  findings: { severity: string; title: string; count: number; pods: string[]; sample: string; recommendation: string }[]
  ai: { enabled: boolean; text?: string; error?: string; model?: string }
}
type PodDetail = {
  node: string; phase: string; restarts: number
  containers: { name: string; state: string; reason?: string; ready: boolean; restarts: number }[]
  eventsError: string | null
  events: { last: string | null; reason: string; message: string }[]
}

function Insights({ params }: { params: Record<string, string> }) {
  const result = useQuery({
    queryKey: ['log-insights', params],
    queryFn: () => getJson<Analysis>('/api/log-insights', { ...params, limit: '500' }),
    enabled: false, refetchInterval: false, retry: false,
  })
  const report = result.data
  return <section className="insights">
    <button disabled={result.isFetching} onClick={() => result.refetch()}><ScanSearch size={16}/>{result.isFetching ? 'Analyzing…' : 'Analyze last hour'}</button>
    {result.isError && <p role="alert">{result.error.message}</p>}
    {report && <>
      <p>{report.problemLines} warnings or errors in {report.sampleLines} sampled lines.</p>
      {report.findings.map((f, i) => <article key={i}><h4>{f.severity} · {f.title} ({f.count})</h4>
        <p>{f.sample}</p><p>{f.pods.join(', ')}</p><p>{f.recommendation}</p></article>)}
      {report.hotspots.length > 0 && <p>Most errors: {report.hotspots.map(p => p.namespace + '/' + p.pod + ' (' + p.errors + ')').join(', ')}</p>}
      {report.ai.enabled && <p style={{whiteSpace:'pre-wrap'}}>AI review · {report.ai.model} {report.ai.error || report.ai.text}</p>}
    </>}
  </section>
}

function restarts(count: number) {
  return count + (count === 1 ? ' restart' : ' restarts')
}

function PodInfo({ cluster, namespace, pod }: { cluster: Cluster; namespace: string; pod: string }) {
  const query = useQuery({ queryKey: ['pod', cluster, namespace, pod],
    queryFn: () => getJson<PodDetail>('/api/pod', { cluster, namespace, name: pod }) })
  const data = query.data
  return <section className="pod-info">
    <div className="panel-heading"><h3><Box size={17}/>{pod}</h3>
      {data && <span className={'status '+(data.phase === 'Running' ? 'healthy' : data.phase === 'Failed' ? 'critical' : 'info')}>{data.phase}</span>}
    </div>
    {query.isPending && <p>Loading pod details…</p>}
    {query.isError && <p role="alert">{query.error.message}</p>}
    {data && <>
      <div className="pod-meta"><span><Boxes size={15}/>{namespace}</span><span><Server size={15}/>{data.node || 'Unscheduled'}</span>
        <span>{restarts(data.restarts)}</span></div>
      {data.containers.map(c => <div className="container-line" key={c.name}>
        <strong>{c.name}</strong><span className={'status '+(c.ready ? 'healthy' : 'warn')}>{c.ready ? 'Ready' : 'Not ready'}</span>
        <span>{c.state}{c.reason && ' · '+c.reason}</span><span>{restarts(c.restarts)}</span>
      </div>)}
      {data.eventsError && <p className="banner" role="status">{data.eventsError}</p>}
      {data.events.length > 0 ? <details open><summary>Recent events ({data.events.length})</summary>
        <div className="event-list">{data.events.map((e,i) => <p key={i}>
          <time>{e.last && new Date(e.last).toLocaleString()}</time> <strong>{e.reason}</strong> · {e.message}</p>)}</div>
      </details> : !data.eventsError && <p>No recent events.</p>}
    </>}
  </section>
}

export default function Logs({ initialPod }: { initialPod?: {namespace: string; pod: string; cluster: Cluster} | null }) {
  const [cluster, setCluster] = useState<Cluster>(initialPod?.cluster ?? 'downstream')
  const [namespace, setNamespace] = useState(initialPod?.namespace ?? '__all__')
  const [selected, setSelected] = useState<Pick<PodCount, 'namespace' | 'pod'> | null>(initialPod ?? null)
  const [minutes, setMinutes] = useState('5')
  const [draft, setDraft] = useState('')
  const [q, setQ] = useState('')
  const namespaces = useQuery({ queryKey: ['namespaces', cluster],
    queryFn: () => getJson<NamespaceResponse>('/api/namespaces', { cluster }) })
  const ns = selected?.namespace ?? namespace
  const params = { cluster, namespace: ns, exact: ns === '__all__' ? '0' : '1', q }
  const logs = useQuery({ queryKey: ['logs', params, minutes, selected?.pod], retry: false, staleTime: 20_000,
    queryFn: () => getJson<LogResult>('/api/logs', { ...params, minutes, limit: selected || ns === '__all__' ? '300' : '1000',
      ...(selected ? { pod: selected.pod } : {}) }) })
  const data = logs.data
  // Per-namespace totals from the pods list. Loki returns only the newest lines for the query,
  // so these are recent-activity counts for the sampled lines, not full volume.
  const namespaceTotals = data && !selected && ns === '__all__'
    ? Object.values(data.pods.reduce<Record<string, { namespace: string; pods: number; lines: number; errors: number }>>((acc, p) => {
        const t = acc[p.namespace] ?? { namespace: p.namespace, pods: 0, lines: 0, errors: 0 }
        t.pods += 1; t.lines += p.lines; t.errors += p.errors
        acc[p.namespace] = t
        return acc
      }, {})).sort((a, b) => b.errors - a.errors || b.lines - a.lines)
    : []
  return <section className="panel logs"><h2>Logs</h2>
    <form className="controls" onSubmit={e => { e.preventDefault(); if (draft.trim() === q) void logs.refetch(); else setQ(draft.trim()) }}>
      <label>Cluster <select value={cluster} onChange={e => { setSelected(null); setNamespace('__all__'); setCluster(e.target.value as Cluster) }}>
        <option value="downstream">GPU cluster (downstream)</option><option value="upstream">Control plane (upstream)</option>
      </select></label>
      <label>Namespace <select value={ns} onChange={e => { setSelected(null); setNamespace(e.target.value) }}>
        <option value="__all__">All namespaces</option>
        {[...new Set([...(namespaces.data?.namespaces ?? []),ns])].filter(n => n !== '__all__').map(n => <option key={n}>{n}</option>)}
      </select></label>
      <label>Log window <select value={minutes} onChange={e => setMinutes(e.target.value)}>
        {[5, 15, 60].map(n => <option key={n} value={n}>Last {n} minutes</option>)}
      </select></label>
      <label>Search log text <input placeholder="Filter messages…" type="search" value={draft} maxLength={200} onChange={e => setDraft(e.target.value)} /></label>
      <button className="primary-action" type="submit"><Search size={15}/>{draft.trim() === q ? 'Refresh logs' : 'Search'}</button>
    </form>
    {namespaces.isError && <p role="alert">Namespace list unavailable: {namespaces.error.message}</p>}
    {selected ? <><button className="link" onClick={() => setSelected(null)}><ArrowLeft size={15}/>Back to pod list</button>
      <PodInfo cluster={cluster} namespace={selected.namespace} pod={selected.pod} /></> : <Insights params={params} />}
    {logs.isPending && <p>Loading logs…</p>}
    {logs.isError && <p role="alert">{logs.error.message}</p>}
    {data && <>
      <p>Last {data.windowMinutes} minutes · Refreshed {new Date(data.updatedAt).toLocaleString()}</p>
      {namespaceTotals.length > 0 && <div className="table-wrap"><table aria-label="Namespaces with matching lines">
        <caption>Namespaces in {cluster}, from the newest log lines returned. Counts show recent activity, not totals. Select a namespace to view its lines.</caption>
        <thead><tr><th>Namespace</th><th>Pods</th><th>Sampled lines</th><th>Errors</th></tr></thead>
        <tbody>{namespaceTotals.map(n => <tr key={n.namespace}><td><button onClick={() => { setSelected(null); setNamespace(n.namespace) }}>{n.namespace}</button></td>
          <td>{n.pods}</td><td>{n.lines}</td><td>{n.errors}</td></tr>)}</tbody>
      </table></div>}
      {!selected && data.pods.length > 0 && <div className="table-wrap"><table aria-label="Pods with matching lines">
        <thead><tr><th>Namespace</th><th>Pod</th><th>Sampled lines</th><th>Errors</th></tr></thead>
        <tbody>{data.pods.map(p => <tr key={p.namespace+'/'+p.pod}><td>{p.namespace}</td>
          <td><button onClick={() => setSelected(p)}>{p.pod}</button></td><td>{p.lines}</td><td>{p.errors}</td></tr>)}</tbody>
      </table></div>}
      {data.lines.length === 0 ? <p>No matching log lines.</p> : <div className="table-wrap log-lines"><table aria-label="Log lines">
        <thead><tr><th>Time (UTC)</th><th>Namespace / pod</th><th>Level</th><th>Message</th></tr></thead>
        <tbody>{data.lines.slice(0, selected ? 300 : 200).map((l,i) => <tr key={i}><td>{l.time}</td><td>{l.namespace}/{l.pod}</td>
          <td><span className={`status ${['FATAL','ERROR'].includes(l.level) ? 'critical' : l.level === 'WARN' ? 'warn' : 'info'}`}>{l.level}</span></td><td style={{whiteSpace:'pre-wrap', overflowWrap:'anywhere'}}>{l.message}</td></tr>)}</tbody>
      </table></div>}
    </>}
  </section>
}
