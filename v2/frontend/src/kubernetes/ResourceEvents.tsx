import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { RefreshCw } from 'lucide-react'
import { getJson, type Cluster } from '../api'

type Events = {
  updatedAt: string
  events: {
    last: string | null; reason: string | null; message: string | null
    type: string | null; count: number
  }[]
}

type EventTarget = { cluster: Cluster; namespace: string; name: string; uid: string }

export default function ResourceEvents({ kind, target }: {
  kind: 'pod' | 'deployment'; target: EventTarget
}) {
  const query = useQuery({
    queryKey: ['resource-events', kind, target],
    queryFn: () => kind === 'pod'
      ? getJson<Events>('/api/pod-inspect', { ...target, section: 'events' })
      : getJson<Events>('/api/deployment-events', target),
    retry: false,
  })
  const [warningsOnly, setWarningsOnly] = useState(false)
  const data = query.data
  const events = data?.events ?? []
  const warnings = events.filter(e => e.type === 'Warning')
  const visible = warningsOnly ? warnings : events
  const error = query.error?.message
  return <div className="pod-events">
    <div className="pod-events-toolbar">
      <span>{data ? 'Updated ' + new Date(data.updatedAt).toLocaleTimeString() : kind === 'pod' ? 'Pod events' : 'Deployment events'}</span>
      <button disabled={query.isFetching} onClick={() => query.refetch()} aria-label={'Refresh '+kind+' events'}>
        <RefreshCw size={14} className={query.isFetching ? 'spin' : ''} />Refresh
      </button>
    </div>
    {query.isPending && <p role="status">Loading {kind} events…</p>}
    {error && <p role="alert" className="banner">{error} {query.isError && data && 'Showing the previous result.'}</p>}
    {events.length > 0 ? <>
      <div className="pod-events-toolbar">
        <span>{events.length === 20 ? 'Latest 20 events' : events.length + (events.length === 1 ? ' event' : ' events')}</span>
        <label><input type="checkbox" checked={warningsOnly} onChange={e => setWarningsOnly(e.target.checked)} />
          Warnings only ({warnings.length})</label>
      </div>
      {!visible.length ? <p>No warnings in recent events.</p> :
        <ol aria-label={'Recent '+kind+' events'}>{visible.map((e, i) => <li key={i}>
          <div>
            <span className={'status ' + (e.type === 'Warning' ? 'warn' : 'info')}>{e.type || 'Unknown'}</span>
            <strong>{e.reason || 'Unknown reason'}</strong>
            {e.count > 1 && <span title="Occurrences">×{e.count}</span>}
            {e.last && <time dateTime={e.last}>{new Date(e.last).toLocaleString()}</time>}
          </div>
          {e.message && <p>{e.message}</p>}
        </li>)}</ol>}
    </> : data && !error && <p>No recent Kubernetes events for this {kind}.</p>}
  </div>
}
