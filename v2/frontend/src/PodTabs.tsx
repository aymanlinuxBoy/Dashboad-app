import { useId, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Box, FileCode2, RefreshCw } from 'lucide-react'
import { inspect, type PodTarget } from './podClient'
import { Overview, Environment, Specification, PodMetrics, type Inspection } from './PodInspection'
import type { PodView } from './snapshot'
import ResourceYaml from './ResourceYaml'

type Events = {
  updatedAt: string
  events: {
    last: string | null; reason: string | null; message: string | null
    type: string | null; count: number
  }[]
}

function PodEvents({ target }: { target: PodTarget }) {
  const query = useQuery({ queryKey: ['pod-events', target], queryFn: () => inspect<Events>(target, 'events'), retry: false })
  const [warningsOnly, setWarningsOnly] = useState(false)
  const data = query.data
  const events = data?.events ?? []
  const warnings = events.filter(e => e.type === 'Warning')
  const visible = warningsOnly ? warnings : events
  const error = query.error?.message
  return <div className="pod-events">
    <div className="pod-events-toolbar">
      <span>{data ? 'Updated ' + new Date(data.updatedAt).toLocaleTimeString() : 'Pod events'}</span>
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

const labels: Record<PodView, string> = { details: 'Details', metrics: 'Metrics', spec: 'Spec', environment: 'Environment', events: 'Events', logs: 'Logs' }

export default function PodTabs({ target, view, onChange, children }: {
  target: PodTarget; view: PodView; onChange: (view: PodView) => void; children?: ReactNode
}) {
  const id = useId()
  const [yaml, setYaml] = useState(false)
  const query = useQuery({ queryKey: ['pod-inspect', target], queryFn: () => inspect<Inspection>(target, 'details'), retry: false })
  const tabs = (Object.keys(labels) as PodView[]).filter(v => children || v !== 'logs')
  const data = query.isError ? undefined : query.data
  const current = { ...target, uid: data?.uid ?? target.uid }
  return <div className="pi">
    {children && <div className="pi-identity">
      <div><Box size={18}/><strong>{target.pod}</strong>
        {data && <span className={'status '+(data.status === 'Running' ? 'healthy' : data.status === 'Failed' ? 'critical' : 'info')}>{data.status}</span>}
      </div>
      <button onClick={() => setYaml(true)}><FileCode2 size={15}/>View YAML</button>
    </div>}
    <div className="pi-meta">{target.cluster} / {target.namespace}
      {data && <> · {data.node || 'Unscheduled'} · {data.ready} ready · {data.containers.reduce((n,c) => n+(c.restarts ?? 0),0)} restarts</>}
    </div>
    <div className="pod-tabs" role="tablist" aria-label="Pod views">
      {tabs.map((tab, i) => <button key={tab} role="tab" id={id+'-'+tab} aria-selected={view === tab}
        aria-controls={id+'-panel'} tabIndex={view === tab ? 0 : -1}
        onClick={() => onChange(tab)} onKeyDown={e => {
          if (!['ArrowLeft','ArrowRight','Home','End'].includes(e.key)) return
          e.preventDefault()
          const next = e.key === 'Home' ? 0 : e.key === 'End' ? tabs.length-1 :
            (i + (e.key === 'ArrowLeft' ? -1 : 1) + tabs.length) % tabs.length
          document.getElementById(id+'-'+tabs[next])?.focus()
          onChange(tabs[next])
        }}>{labels[tab]}</button>)}
    </div>
    <div role="tabpanel" tabIndex={0} id={id+'-panel'} aria-labelledby={id+'-'+view}>
      {query.isPending && <p role="status">Loading pod details…</p>}
      {query.error && <p role="alert">{query.error.message} <button onClick={() => query.refetch()}>Retry</button></p>}
      {view === 'logs' && children}
      {data && view === 'events' && <PodEvents target={current}/>}
      {data && view === 'details' && <Overview data={data}/>}
      {data && view === 'spec' && <Specification data={data}/>}
      {data && view === 'environment' && <Environment data={data}/>}
      {data && view === 'metrics' && <PodMetrics target={current} data={data}/>}
    </div>
    {yaml && <ResourceYaml target={{ cluster: target.cluster, namespace: target.namespace,
      resource: 'pods', kind: 'Pod', name: target.pod, uid: current.uid || '' }} close={() => setYaml(false)}/>}
  </div>
}
