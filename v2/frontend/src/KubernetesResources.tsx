import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { getJson, type Cluster, type Severity, type WhWorkload, type WorkloadHealth } from './api'

import type { OpenPod } from './snapshot'

type StatusKey = 'down' | 'critical' | 'warn'

const STATUS_CARDS: Record<StatusKey, { label: string; sub: string; test: (w: WhWorkload) => boolean }> = {
  down: {
    label: 'Workloads down',
    sub: 'desired > 0, 0 ready',
    test: (w) => w.desired > 0 && w.current === 0,
  },
  critical: {
    label: 'Critical pod issues',
    sub: 'crash loops, image errors, OOM',
    test: (w) => w.severity === 'critical' || w.pods.some((p) => p.severity === 'critical'),
  },
  warn: {
    label: 'Pod warnings',
    sub: 'not ready or restarting',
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
  const [namespace, setNamespace] = useState('')
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState<StatusKey | ''>('')
  const [expanded, setExpanded] = useState<Set<string>>(new Set())

  const health = useQuery({
    queryKey: ['workloads-health', cluster],
    queryFn: () => getJson<WorkloadHealth>('/api/workloads-health', { cluster }),
  })

  const header = (
      <header>
        <h2>Kubernetes workloads</h2>
        <label>
          Cluster{' '}
          <select value={cluster} onChange={(e) => { clearFilters(); setExpanded(new Set()); setCluster(e.target.value as Cluster) }}>
            <option value="downstream">GPU cluster (downstream)</option>
            <option value="upstream">Control plane (upstream)</option>
          </select>
        </label>
      </header>
  )
  if (health.isPending) return <section className="panel">{header}<p role="status">Loading workload data…</p></section>
  if (health.isError) return <section className="panel">{header}<p className="error">{health.error.message}</p></section>

  const data = health.data
  // A namespace that is no longer configured is ignored, as on the current page.
  const activeNs = data.namespaces.includes(namespace) ? namespace : ''
  const inNamespace = data.workloads.filter((w) => !activeNs || w.namespace === activeNs)
  const term = search.trim().toLowerCase()
  const visible = inNamespace.filter(w => (!status || STATUS_CARDS[status].test(w))
    && (!term || w.name.toLowerCase().includes(term) || w.kind.toLowerCase().includes(term)
      || w.pods.some(p => p.name.toLowerCase().includes(term))))

  const filterParts: string[] = []
  if (search) filterParts.push(search)
  if (activeNs) filterParts.push(`namespace ${activeNs}`)
  if (status) filterParts.push(STATUS_CARDS[status].label.toLowerCase())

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
    <section className="panel">
      {header}

      <p className="muted">Last refresh: {new Date(data.updatedAt).toLocaleString()}</p>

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
        <label>Filter resources<input type="search" placeholder="Workload, kind or pod" value={search} onChange={e => setSearch(e.target.value)}/></label>
        <span className="muted">{filterParts.length ? `Showing: ${filterParts.join(' · ')}` : ''}</span>
        {filterParts.length > 0 && (
          <button type="button" onClick={clearFilters}>
            Clear filters
          </button>
        )}
      </div>

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Namespace / Pod</th>
              <th>Kind</th>
              <th>Name / Node</th>
              <th>Desired</th>
              <th>Current</th>
              <th>Updated / Restarts</th>
              <th>Rollout / Phase</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {visible.length === 0 && (
              <tr>
                <td colSpan={8}>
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
                  onPod={(ns, pod) => onPod(ns, pod, cluster)}
                  open={open}
                  onToggle={() => toggleRow(key)}
                />
              )
            })}
          </tbody>
        </table>
      </div>

      {data.warnings.length > 0 && (
        <div className="reported">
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

      {messages.length > 0 && <p className="muted">{messages.join(' · ')}</p>}
    </section>
  )
}

function WorkloadRows({ workload: w, open, onToggle, onPod }: { onPod: OpenPod; workload: WhWorkload; open: boolean; onToggle: () => void }) {
  return (
    <>
      <tr
        className="clickable"
        aria-expanded={open} tabIndex={0}
        onClick={onToggle}
        onKeyDown={(e) => {
          if (e.key === 'Enter') onToggle()
        }}
      >
        <td>
          {open ? '▾ ' : '▸ '}
          {w.namespace}
        </td>
        <td>{w.kind}</td>
        <td>{w.name}</td>
        <td>{w.desired}</td>
        <td>{w.current}</td>
        <td>{w.updated}</td>
        <td>{w.rollout ?? '—'}</td>
        <td>
          <SeverityBadge severity={w.severity} />
        </td>
      </tr>
      {open &&
        (w.pods.length === 0 ? (
          <tr>
            <td colSpan={8} className="muted">
              No pods matched this workload's selector.
            </td>
          </tr>
        ) : (
          w.pods.map((p) => (
            <tr key={p.namespace + '/' + p.name} title={p.reasons.join(', ') || undefined}>
              <td>↳ <button className="link" onClick={() => onPod(p.namespace,p.name)}>{p.name}</button></td>
              <td>Pod</td>
              <td>{p.node ?? '—'}</td>
              <td />
              <td />
              <td>{p.restarts}</td>
              <td>{p.phase ?? '—'}</td>
              <td>{p.severity ? <SeverityBadge severity={p.severity} /> : null}</td>
            </tr>
          ))
        ))}
    </>
  )
}
