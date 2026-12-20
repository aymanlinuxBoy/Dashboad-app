import { useId, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Activity, Box, Boxes, List, RefreshCw, ScrollText, Server } from 'lucide-react'
import { getJson, type Cluster } from './api'

type PodTarget = { cluster: Cluster; namespace: string; pod: string; uid?: string }
type PodDetail = {
  node: string | null; phase: string; restarts: number
  containers: { name: string; state: string; reason?: string; ready: boolean; restarts: number }[]
  updatedAt: string
  eventsError: string | null
  events: {
    last: string | null; reason: string | null; message: string | null
    type: string | null; count: number
  }[]
}

function restarts(count: number) {
  return count + (count === 1 ? ' restart' : ' restarts')
}

function PodInfo({ target, data }: { target: PodTarget; data?: PodDetail }) {
  const { cluster, namespace, pod } = target
  return <section className="pod-info">
    <div className="panel-heading"><h3><Box size={17}/>{pod}</h3>
      {data && <span className={'status '+(data.phase === 'Running' ? 'healthy' : data.phase === 'Failed' ? 'critical' : 'info')}>{data.phase}</span>}
    </div>
    <div className="pod-meta"><span><Boxes size={15}/>{cluster} / {namespace}</span>
      {data && <><span><Server size={15}/>{data.node || 'Unscheduled'}</span>
        <span>{restarts(data.restarts)}</span></>}</div>
    {data?.containers.map(c => <div className="container-line" key={c.name}>
      <strong>{c.name}</strong><span className={'status '+(c.ready ? 'healthy' : 'warn')}>{c.ready ? 'Ready' : 'Not ready'}</span>
      <span>{c.state}{c.reason && ' · '+c.reason}</span><span>{restarts(c.restarts)}</span>
    </div>)}
  </section>
}

function usePodDetail({ cluster, namespace, pod, uid }: PodTarget, enabled: boolean) {
  return useQuery({
    queryKey: ['pod', cluster, namespace, pod, uid],
    queryFn: () => getJson<PodDetail>('/api/pod', { cluster, namespace, name: pod }),
    enabled,
  })
}

function PodEvents({ query }: { query: ReturnType<typeof usePodDetail> }) {
  const [warningsOnly, setWarningsOnly] = useState(false)
  const data = query.data
  const events = data?.events ?? []
  const warnings = events.filter(e => e.type === 'Warning')
  const visible = warningsOnly ? warnings : events
  const error = query.error?.message || data?.eventsError
  return <div className="pod-events">
    <div className="pod-events-toolbar">
      <span>{data && !data.eventsError ? 'Updated ' + new Date(data.updatedAt).toLocaleTimeString() : 'Pod events'}</span>
      <button disabled={query.isFetching} onClick={() => query.refetch()} aria-label="Refresh pod events">
        <RefreshCw size={14} className={query.isFetching ? 'spin' : ''} />Refresh
      </button>
    </div>
    {query.isPending && <p role="status">Loading pod events…</p>}
    {error && <p role="alert" className="banner">{error} {query.isError && data && 'Showing the previous result.'}</p>}
    {events.length > 0 ? <>
      <div className="pod-events-toolbar">
        <span>{events.length === 20 ? 'Latest 20 events' : events.length + (events.length === 1 ? ' event' : ' events')}</span>
        <label><input type="checkbox" checked={warningsOnly} onChange={e => setWarningsOnly(e.target.checked)} />
          Warnings only ({warnings.length})</label>
      </div>
      {!visible.length ? <p>No warnings in recent events.</p> :
        <ol aria-label="Recent pod events">{visible.map((e, i) => <li key={i}>
          <div>
            <span className={'status ' + (e.type === 'Warning' ? 'warn' : 'info')}>{e.type || 'Unknown'}</span>
            <strong>{e.reason || 'Unknown reason'}</strong>
            {e.count > 1 && <span title="Occurrences">×{e.count}</span>}
            {e.last && <time dateTime={e.last}>{new Date(e.last).toLocaleString()}</time>}
          </div>
          {e.message && <p>{e.message}</p>}
        </li>)}</ol>}
    </> : data && !error && <p>No recent Kubernetes events for this pod.</p>}
  </div>
}

export default function PodTabs({ target, primary, eventsOpen, onChange, children }: {
  target: PodTarget; primary: 'Details' | 'Logs'; eventsOpen: boolean
  onChange: (eventsOpen: boolean) => void; children: ReactNode
}) {
  const id = useId()
  const query = usePodDetail(target, primary === 'Logs' || eventsOpen)
  const tabs = [primary, 'Events']
  return <>
    {primary === 'Logs' && <PodInfo target={target} data={query.data} />}
    <div className="pod-tabs" role="tablist" aria-label="Pod views">
      {tabs.map((label, i) => {
        const active = eventsOpen === (i === 1)
        const Icon = i === 1 ? Activity : primary === 'Logs' ? ScrollText : List
        return <button key={label} role="tab" id={id + '-tab-' + i} aria-selected={active}
          aria-controls={id + '-panel-' + i} tabIndex={active ? 0 : -1}
          onClick={() => onChange(i === 1)} onKeyDown={e => {
            if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return
            e.preventDefault()
            const next = e.key === 'Home' ? 0 : e.key === 'End' ? 1 : 1 - i
            document.getElementById(id + '-tab-' + next)?.focus()
            onChange(next === 1)
          }}><Icon size={15} />{label}</button>
      })}
    </div>
    <div role="tabpanel" tabIndex={0} hidden={eventsOpen} id={id + '-panel-0'} aria-labelledby={id + '-tab-0'}>
      {!eventsOpen && primary === 'Logs' && query.isPending && <p role="status">Loading pod details…</p>}
      {!eventsOpen && primary === 'Logs' && query.isError && <p role="alert">{query.error.message}</p>}
      {!eventsOpen && children}
    </div>
    <div role="tabpanel" tabIndex={0} hidden={!eventsOpen} id={id + '-panel-1'} aria-labelledby={id + '-tab-1'}>
      {eventsOpen && <PodEvents query={query} />}
    </div>
  </>
}
