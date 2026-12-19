import ResourceBrowser, { type ResourceTarget } from './ResourceBrowser'
import { Activity, Boxes, ChevronRight, Layers, Search } from 'lucide-react'
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { getJson, type Cluster, type Severity, type WhWorkload, type WorkloadHealth } from './api'

import type { OpenPod } from './snapshot'

type StatusKey = 'down' | 'critical' | 'warn'

const STATUS_CARDS: Record<StatusKey, { label: string; sub: string; test: (w: WhWorkload) => boolean }> = {
  down: {
    label: 'Workloads down',
    sub: 'No replicas ready',
    test: (w) => w.desired > 0 && w.current === 0,
  },
  critical: {
    label: 'Critical pod issues',
    sub: 'Crash loops, image errors or OOM',
    test: (w) => w.severity === 'critical' || w.pods.some((p) => p.severity === 'critical'),
  },
  warn: {
    label: 'Pod warnings',
    sub: 'Not ready or restarting',
    test: (w) => w.severity === 'warning' || w.pods.some((p) => p.severity === 'warning'),
  },
}

const BADGES: Record<string, { label: string; cls: string }> = {
  critical: { label: 'Critical', cls: 'critical' },
  warning: { label: 'Warning', cls: 'warn' },
  info: { label: 'Info', cls: 'info' },
}

// Anything without a severity (null) is shown as Healthy, as the current page does.
function SeverityBadge({ severity }: { severity: Severity }) {
  const badge = (severity && BADGES[severity]) || { label: 'Healthy', cls: 'healthy' }
  return <span className={`status ${badge.cls}`}>{badge.label}</span>
}

export default function KubernetesResources({ onPod }: { onPod: OpenPod }) {
  const [cluster, setCluster] = useState<Cluster>('downstream')
  const [view, setView] = useState<'browse' | 'health'>('browse')
  const [target, setTarget] = useState<ResourceTarget | null>(null)
  const [namespace, setNamespace] = useState('')
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState<StatusKey | ''>('')
  const [expanded, setExpanded] = useState<Set<string>>(new Set())

  const health = useQuery({
    queryKey: ['workloads-health', cluster],
    enabled: view === 'health',
    queryFn: () => getJson<WorkloadHealth>('/api/workloads-health', { cluster }),
  })

  function inspect(w: WhWorkload) {
    setTarget({ id: w.kind.toLowerCase() + 's.apps', namespace: w.namespace, name: w.name })
    setView('browse')
  }

  const header = (
    <header className="resource-header">
      <h2>Kubernetes resources</h2>
      <div className="resource-views" role="group" aria-label="Kubernetes view">
        <button aria-pressed={view === 'browse'} onClick={() => setView('browse')}><Boxes size={15} />Browse</button>
        <button aria-pressed={view === 'health'} onClick={() => { setView('health'); setTarget(null) }}>
          <Activity size={15} />Workload health
        </button>
      </div>
      <label className="rb-control cluster-picker">
        <Layers size={16} />
        <select value={cluster} aria-label="Cluster" onChange={e => {
          clearFilters()
          setExpanded(new Set())
          setTarget(null)
          setCluster(e.target.value as Cluster)
        }}>
          <option value="downstream">Downstream · GPU</option>
          <option value="upstream">Upstream · Control plane</option>
        </select>
      </label>
    </header>
  )
  if (view === 'browse') return <section className="kube-panel">{header}
    <ResourceBrowser key={cluster} cluster={cluster} onPod={onPod} target={target} />
  </section>
  if (health.isPending) return <section className="kube-panel">{header}<p role="status">Loading workload data…</p></section>
  if (health.isError) return <section className="kube-panel">{header}<p className="error">{health.error.message}</p></section>

  const data = health.data
  // A namespace that is no longer configured is ignored, as on the current page.
  const activeNs = data.namespaces.includes(namespace) ? namespace : ''
  const inNamespace = data.workloads.filter((w) => !activeNs || w.namespace === activeNs)
  const term = search.trim().toLowerCase()
  const visible = inNamespace.filter(w => (!status || STATUS_CARDS[status].test(w))
    && (!term || w.name.toLowerCase().includes(term) || w.kind.toLowerCase().includes(term)
      || w.pods.some(p => p.name.toLowerCase().includes(term))))

  const filtered = !!(term || activeNs || status)

  function toggleRow(key: string) {
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  function clearFilters() {
    setNamespace('')
    setSearch('')
    setStatus('')
  }

  const messages = [
    ...(data.notFound.length ? [`Not found, skipped: ${data.notFound.join(', ')}`] : []),
    ...Object.entries(data.errors).map(([name, text]) => `${name}: ${text}`),
  ]

  return (
    <section className="kube-panel">
      {header}

      <div className="panel-heading health-scope">
        <span>{data.workloads.length} workloads · {data.namespaces.length} configured namespaces</span>
        <span>Updated {new Date(data.updatedAt).toLocaleTimeString()}</span>
      </div>
      {messages.length > 0 && <details className="banner">
        <summary>Incomplete namespace coverage</summary>
        <ul>{messages.map(message => <li key={message}>{message}</li>)}</ul>
      </details>}

      {data.configError && (
        <div role="alert" className="banner">
          {data.configError}
        </div>
      )}

      <div className="cards">
        {(Object.keys(STATUS_CARDS) as StatusKey[]).map((key) => {
          const card = STATUS_CARDS[key]
          const count = inNamespace.filter(card.test).length
          const active = status === key
          return (
            <button
              key={key}
              type="button"
              className={`card card-button${active ? ' active' : ''}`}
              data-tone={count ? key === 'warn' ? 'warning' : 'critical' : undefined}
              aria-pressed={active}
              onClick={() => setStatus(active ? '' : key)}
            >
              <span className="label">{card.label}</span>
              <span className="number">{count}</span>
              <span className="sub">{card.sub}</span>
            </button>
          )
        })}
      </div>

      <div className="surface health-table">
        <div className="controls">
          <label>
            Namespace{' '}
            <select value={activeNs} onChange={(e) => setNamespace(e.target.value)}>
              <option value="">All namespaces</option>
              {[...data.namespaces].sort().map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          </label>
          <label className="filter">Filter resources
            <span><Search size={15} /><input type="search" placeholder="Workload, kind or pod" value={search} onChange={e => setSearch(e.target.value)}/></span>
          </label>
          <span className="muted">{visible.length} of {data.workloads.length} workloads</span>
          {filtered && (
            <button type="button" onClick={clearFilters}>
              Clear filters
            </button>
          )}
        </div>

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Workload / Pod</th>
                <th>Status</th>
                <th>Kind / Node</th>
                <th title="Ready / Desired">Ready</th>
                <th>Updated / Restarts</th>
                <th>Rollout / Phase</th>
              </tr>
            </thead>
            <tbody>
              {visible.length === 0 && (
                <tr>
                  <td colSpan={6}>
                    {inNamespace.length ? 'No workloads match this filter' : 'No workloads found in the configured namespaces'}
                  </td>
                </tr>
              )}
              {visible.map((w) => {
                const key = `${w.namespace}/${w.kind}/${w.name}`
                const open = expanded.has(key)
                return (
                  <WorkloadRows
                    key={key}
                    workload={w}
                    onInspect={() => inspect(w)}
                    onPod={(ns, pod) => onPod(ns, pod, cluster)}
                    open={open}
                    onToggle={() => toggleRow(key)}
                  />
                )
              })}
            </tbody>
          </table>
        </div>
      </div>
      {data.warnings.length > 0 && (
        <div className="surface reported">
          <h3>Reported pod warnings</h3>

          <ul>
            {data.warnings.map((warning) => (
              <li key={`${warning.namespace}/${warning.pod}`}>
                <SeverityBadge severity={warning.severity} /> {warning.namespace}/{warning.kind}/{warning.workload} · pod{' '}
                <button className="link" onClick={() => onPod(warning.namespace,warning.pod,cluster)}>{warning.pod}</button>
                {warning.reasons.length ? ` · ${warning.reasons.join(', ')}` : ''}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}

function WorkloadRows({ workload: w, open, onToggle, onInspect, onPod }: { onInspect: () => void; onPod: OpenPod; workload: WhWorkload; open: boolean; onToggle: () => void }) {
  return (
    <>
      <tr className="clickable" onClick={onToggle}>
        <td>
          <div className="health-name">
            <button className="health-toggle" aria-expanded={open} aria-label={`Pods for ${w.name} in ${w.namespace}`}
              onClick={e => { e.stopPropagation(); onToggle() }}>
              <ChevronRight size={16} />
            </button>
            <div>
              <small>{w.namespace}</small>
              <button className="link" title="Inspect in Browse"
                onClick={e => { e.stopPropagation(); onInspect() }}>{w.name}</button>
            </div>
          </div>
        </td>
        <td><SeverityBadge severity={w.severity} /></td>
        <td data-label="Kind">{w.kind}</td>
        <td data-label="Ready">{w.current} / {w.desired}</td>
        <td data-label="Updated">{w.updated}</td>
        <td data-label="Rollout">{w.rollout ?? '—'}</td>
      </tr>
      {open &&
        (w.pods.length === 0 ? (
          <tr>
            <td colSpan={6} className="muted">
              No pods matched this workload's selector.
            </td>
          </tr>
        ) : (
          w.pods.map((p) => (
            <tr className="health-pod" key={p.namespace + '/' + p.name}>
              <td>
                <button className="link" onClick={() => onPod(p.namespace,p.name)}>{p.name}</button>
                {p.reasons.length > 0 && <small>{p.reasons.join(', ')}</small>}
              </td>
              <td>{p.severity ? <SeverityBadge severity={p.severity} /> : '—'}</td>
              <td data-label="Node">{p.node ?? '—'}</td>
              <td data-label="Ready">—</td>
              <td data-label="Restarts">{p.restarts}</td>
              <td data-label="Phase">{p.phase ?? '—'}</td>
            </tr>
          ))
        ))}
    </>
  )
}
