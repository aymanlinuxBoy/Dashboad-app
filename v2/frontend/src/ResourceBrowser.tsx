import { useEffect, useId, useRef, useState } from 'react'
import { skipToken, useQuery } from '@tanstack/react-query'
import {
  AlignLeft, ArrowLeft, ArrowUpDown, Box, Boxes, ChevronDown, Clock3, Database, FileCode2,
  Folder, Layers, ListFilter, Network, RefreshCw, Search, Server, Settings2, Shield, type LucideIcon,
} from 'lucide-react'
import { getJson, type Cluster, type NamespaceResponse } from './api'
import { deploymentPods } from './deploymentPods'
import type { OpenPod, PodView } from './snapshot'
import ResourceEvents from './ResourceEvents'
import ResourceTabs from './ResourceTabs'
import PodTabs from './PodTabs'
import ResourceYaml, { type ManifestTarget } from './ResourceYaml'
import './ResourceBrowser.css'

export type ResourceTarget = { id: string; namespace: string; name: string }
type Collection = { id: string; kind: string; plural: string; version: string; namespaced: boolean }
type Catalog = { resources: Collection[]; partial: boolean }
type Resource = {
  name: string; namespace: string; uid: string | null; created: string | null
  status: string; controllerUid?: string | null; ready?: string; owners: string[]; details: Record<string, string | number>
  conditions: { type?: string; status?: string; reason?: string; lastTransitionTime?: string }[]
}
type Page = { items: Resource[]; next: string }
type SortField = 'name' | 'namespace' | 'status' | 'created'

const groups = {
  Cluster: ['nodes','namespaces','events','componentstatuses'],
  Workloads: ['pods','deployments.apps','daemonsets.apps','statefulsets.apps','replicasets.apps','jobs.batch','cronjobs.batch','replicationcontrollers','horizontalpodautoscalers.autoscaling','poddisruptionbudgets.policy'],
  Network: ['services','endpoints','endpointslices.discovery.k8s.io','ingresses.networking.k8s.io','ingressclasses.networking.k8s.io','networkpolicies.networking.k8s.io'],
  Storage: ['persistentvolumeclaims','persistentvolumes','storageclasses.storage.k8s.io','volumeattachments.storage.k8s.io','csidrivers.storage.k8s.io','csinodes.storage.k8s.io'],
  Configuration: ['configmaps','secrets','resourcequotas','limitranges','serviceaccounts'],
  Access: ['roles.rbac.authorization.k8s.io','rolebindings.rbac.authorization.k8s.io','clusterroles.rbac.authorization.k8s.io','clusterrolebindings.rbac.authorization.k8s.io']
}

const icons: Record<string, LucideIcon> = {
  Cluster: Server, Workloads: Boxes, Network, Storage: Database, Configuration: Settings2, Access: Shield,
}

function age(created: string | null) {
  if (!created) return '—'
  const seconds = Math.max(0, (Date.now()-Date.parse(created))/1000)
  for (const [unit, size] of [['d',86400],['h',3600],['m',60],['s',1]] as const) {
    if (seconds >= size || (size === 1 && Number.isFinite(seconds))) return Math.floor(seconds/size)+unit
  }
  return '—'
}
function label(type: Collection) {
  if (type.plural.startsWith(type.kind.toLowerCase())) return type.kind + type.plural.slice(type.kind.length)
  if (type.kind.endsWith('y') && type.plural.endsWith('ies')) return type.kind.slice(0, -1) + 'ies'
  return type.plural
}
function tone(state: string) {
  if (/^(Ready|Running|Active|Bound|Complete|Succeeded)$/.test(state)) return 'var(--ok)'
  if (/Failed|Error|BackOff|Not ready|OOM|Lost/i.test(state)) return 'var(--err)'
  if (/Warning|Pending|Unknown|Terminating|Suspended/.test(state)) return 'var(--warn)'
  return 'var(--muted)'
}

function sections(types: Collection[], search: string) {
  const result = new Map<string, Collection[]>()
  const remaining = new Map(types.map(t => [t.id, t]))
  function add(group: string, t: Collection) {
    if (![group, t.id, t.kind].join(' ').toLowerCase().includes(search.trim().toLowerCase())) return
    if (!result.has(group)) result.set(group, [])
    result.get(group)!.push(t)
  }
  for (const [group, ids] of Object.entries(groups)) {
    for (const id of ids) {
      const t = remaining.get(id)
      if (t) add(group, t)
      remaining.delete(id)
    }
  }
  for (const t of remaining.values()) add(t.version.includes('/') ? t.version.split('/')[0] : 'Other', t)
  return result
}

async function loadCollection(cluster: Cluster, resource: string, namespace: string, signal: AbortSignal) {
  const rows: Resource[] = []
  let cursor = ''
  do {
    signal.throwIfAborted()
    const page = await getJson<Page>('/api/resources', { cluster, resource, namespace, cursor })
    for (const item of page.items) rows.push(item)
    cursor = page.next
  } while (cursor)
  return rows
}

function key(item: Resource) {
  return item.uid || item.namespace + '/' + item.name
}

function Status({ value }: { value: string }) {
  return <span className="rb-state" title={value} style={{ color: tone(value) }}>
    <i /><span>{value}</span>
  </span>
}

function useChildren(cluster: Cluster, namespace: string, resource: 'pods' | 'replicasets.apps') {
  return useQuery({
    queryKey: ['resources', cluster, resource, namespace],
    queryFn: ({ signal }) => loadCollection(cluster, resource, namespace, signal),
    retry: false,
  })
}

function DeploymentPods({ item, cluster, onPod }: { item: Resource; cluster: Cluster; onPod: OpenPod }) {
  const sets = useChildren(cluster, item.namespace, 'replicasets.apps')
  const pods = useChildren(cluster, item.namespace, 'pods')
  const children = deploymentPods(item, sets.data ?? [], pods.data ?? [])
  const [filter, setFilter] = useState('')
  const matches = children.filter(({ pod, owner }) =>
    [pod.name, owner, pod.details.Node, pod.status].join(' ').toLowerCase().includes(filter.trim().toLowerCase()))
  const error = sets.error || pods.error
  return <section className="rb-owned" aria-label="Deployment pods">
    <header><strong>Pods {pods.isSuccess && sets.isSuccess && item.uid && '· '+children.length}</strong>
      <button className="icon" aria-label="Refresh deployment pods" disabled={sets.isFetching || pods.isFetching}
        onClick={() => { void sets.refetch(); void pods.refetch() }}><RefreshCw size={14}/></button></header>
    {error ? <p role="alert">Unable to list {sets.error ? 'ReplicaSets' : 'pods'}. {error.message}</p>
      : !item.uid ? <p>Deployment UID unavailable.</p>
      : sets.isPending || pods.isPending ? <p role="status">Loading pods…</p>
      : !children.length ? <p>{item.details.Desired === 0 ? 'Scaled to zero replicas.' : 'No pods owned by this Deployment.'}</p>
      : <>
        {(children.length > 5 || filter) && <input type="search" value={filter} aria-label="Filter deployment pods"
          placeholder="Pod, node, ReplicaSet or status…" onChange={e => setFilter(e.target.value)}/>}
        {!matches.length && <p>No matching pods.</p>}
        <div className="rb-owned-list">{matches.map(({ pod, owner }) => <button className="rb-owned-pod" key={key(pod)}
          onClick={() => onPod(pod.namespace, pod.name, cluster, 'details', pod.uid ?? undefined)}>
          <strong>{pod.name}</strong>
          <span><Status value={pod.status}/>{pod.ready} ready · {pod.details.Restarts} restarts · {age(pod.created)}</span>
          <small>{pod.details.Node ?? 'Unscheduled'} · ReplicaSet {owner}</small>
        </button>)}</div>
      </>}
  </section>
}

function Details({ item, type, onPod, yaml, cluster }: {
  item: Resource; type: Collection; onPod: OpenPod; yaml: () => void; cluster: Cluster
}) {
  const [view, setView] = useState<PodView>('details')
  const fields = {
    Namespace: item.namespace,
    Created: item.created && new Date(item.created).toLocaleString(),
    Owner: item.owners.join(', '), ...item.details, UID: item.uid,
  }
  const details = <>
    {type.id !== 'pods' && <h4>Details</h4>}
    <dl>{Object.entries(fields).map(([name, value]) => value != null && value !== '' &&
      <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
    {item.conditions.length > 0 && <>
      <h4>Conditions</h4>
      <dl>{item.conditions.map((c, i) => <div key={i}>
        <dt>{c.type}</dt>
        <dd>{[c.status, c.reason].filter(Boolean).join(' · ')}
          {c.lastTransitionTime && <small>{new Date(c.lastTransitionTime).toLocaleString()}</small>}
        </dd>
      </div>)}</dl>
    </>}
  </>
  return <>
    <div className="rb-identity">
      <div><Box size={16} />{type.kind}<span>{type.version}</span></div>
      <h3>{item.name}</h3>
      <div className="rb-vitals">
        <Status value={item.status} />
        {item.ready && <span>{item.ready} ready</span>}
      </div>
      <div className="rb-actions">
        <button className="rb-view-yaml" onClick={yaml}><FileCode2 size={15} />View YAML</button>
        {type.id === 'pods' && <button onClick={() => onPod(item.namespace, item.name, cluster, 'logs', item.uid ?? undefined)}>
          <AlignLeft size={15}/>Pod logs</button>}
        {type.id === 'pods' && <button onClick={() => onPod(item.namespace, item.name, cluster, view, item.uid ?? undefined)}>Expand</button>}
      </div>
    </div>
    {type.id === 'deployments.apps' ? (
      <ResourceTabs<'details' | 'events'> title="Deployment views" tabs={['details', 'events']}
        labels={{ details: 'Overview', events: 'Events' }} view={view === 'events' ? 'events' : 'details'} onChange={setView}>
        {view === 'events'
          ? item.uid ? <ResourceEvents kind="deployment" target={{
              cluster, namespace: item.namespace, name: item.name, uid: item.uid,
            }}/> : <p role="alert">Deployment UID unavailable. Refresh the resource list.</p>
          : <><DeploymentPods item={item} cluster={cluster} onPod={onPod}/>{details}</>}
      </ResourceTabs>
    ) : type.id === 'pods'
      ? <PodTabs target={{ cluster, namespace: item.namespace, pod: item.name, uid: item.uid ?? undefined }}
          view={view} onChange={setView}/>
      : details}
  </>
}

export default function ResourceBrowser({ cluster, onPod, target }: {
  cluster: Cluster; onPod: OpenPod; target: ResourceTarget | null
}) {
  const [resource, setResource] = useState(target?.id ?? 'pods')
  const [namespace, setNamespace] = useState(target?.namespace ?? '')
  const [draft, setDraft] = useState(namespace)
  const [search, setSearch] = useState('')
  const [menuOpen, setMenuOpen] = useState(false)
  const [filter, setFilter] = useState(target?.name ?? '')
  const [sort, setSort] = useState<SortField>('name')
  const [selected, setSelected] = useState('')
  const [manifest, setManifest] = useState<ManifestTarget | null>(null)
  const listId = useId()
  const detail = useRef<HTMLElement>(null)
  const list = useRef<HTMLElement>(null)
  const openingTarget = useRef(target)
  const catalog = useQuery({
    queryKey: ['resource-catalog', cluster],
    queryFn: () => getJson<Catalog>('/api/resources', { cluster }),
  })
  const namespaces = useQuery({
    queryKey: ['namespaces', cluster],
    queryFn: () => getJson<NamespaceResponse>('/api/namespaces', { cluster }),
  })
  const types = catalog.data?.resources ?? []
  const current = types.find(t => t.id === resource) ?? (target ? undefined : types[0])
  const scope = current?.namespaced ? namespace : ''
  const rows = useQuery({
    queryKey: ['resources', cluster, current?.id, scope],
    queryFn: current ? ({ signal }) => loadCollection(cluster, current.id, scope, signal) : skipToken,
  })
  // Follow the link from Workload health once, without moving focus on refresh.
  useEffect(() => {
    if (!openingTarget.current || rows.isPending) return
    const match = openingTarget.current
    openingTarget.current = null
    if (resource !== match.id || scope !== match.namespace || filter !== match.name) return
    const pane = rows.data?.some(row => row.name === match.name) ? detail.current : list.current
    pane?.focus({ preventScroll: true })
    pane?.scrollIntoView({ block: 'nearest' })
  }, [resource, scope, filter, rows.isPending, rows.data])
  if (!current) return catalog.isError
    ? <p className="error" role="alert">{catalog.error.message} <button onClick={() => catalog.refetch()}>Retry</button></p>
    : catalog.isPending ? <p role="status">Discovering Kubernetes resources…</p>
    : <p role="alert">Resource type unavailable. {types.length > 0 &&
      <button onClick={() => { setResource(types[0].id); setFilter('') }}>Browse available types</button>}</p>

  const menu = sections(types, search)
  const items = rows.data ?? []
  const term = filter.toLowerCase().trim()
  const visible = items.filter(i => [i.name, i.namespace, i.status, ...Object.values(i.details)]
    .join(' ').toLowerCase().includes(term))
  visible.sort((a, b) => (sort === 'created' ? -1 : 1) * String(a[sort] ?? '').localeCompare(String(b[sort] ?? ''))
    || a.name.localeCompare(b.name))
  const fromHealth = target && resource === target.id && namespace === target.namespace && filter === target.name
  const chosen = visible.find(i => key(i) === selected) ??
    (fromHealth ? visible.find(i => i.name === target.name) : visible[0])
  const nsOptions = namespaces.data?.namespaces ?? []

  function changeScope(value: string) {
    setNamespace(value)
    setDraft(value)
    setSelected('')
  }

  function selectResource(t: Collection) {
    setResource(t.id)
    setSelected('')
    setFilter('')
    setMenuOpen(false)
  }

  return <div className="resource-browser">
    <div className="rb-toolbar">
      <button className="rb-types-toggle" aria-expanded={menuOpen} aria-controls={listId}
        onClick={() => setMenuOpen(!menuOpen)}><Layers size={16} />{label(current)}<ChevronDown size={14} /></button>
      {namespaces.isPending || nsOptions.length || !current.namespaced ? (
        <label className="rb-control">
          <Folder size={16} />
          <select aria-label="Namespace" disabled={!current.namespaced} value={scope} onChange={e => changeScope(e.target.value)}>
            <option value="">{current.namespaced ? 'All namespaces' : 'Cluster-wide'}</option>
            {namespace && !nsOptions.includes(namespace) && <option>{namespace}</option>}
            {nsOptions.map(ns => <option key={ns}>{ns}</option>)}
          </select>
        </label>
      ) : (
        <form onSubmit={e => { e.preventDefault(); changeScope(draft.trim()) }}>
          <input type="search" aria-label="Namespace, blank for all" placeholder="All namespaces"
            value={draft} onChange={e => setDraft(e.target.value)} />
          <button>Apply</button>
        </form>
      )}
      <span className="rb-updated" role="status"><Clock3 size={13} />
        {rows.data ? (rows.isError ? 'Previous results from ' : 'Updated ') +
          new Date(rows.dataUpdatedAt).toLocaleTimeString() : rows.isError ? 'Unavailable' : 'Loading…'}
      </span>
      <button disabled={rows.isFetching} onClick={() => rows.refetch()} aria-label="Refresh resources">
        <RefreshCw className={rows.isFetching ? 'spin' : ''} size={14} /><span>Refresh</span>
      </button>
    </div>
    {(catalog.data?.partial || catalog.isError) && <p className="banner" role="status">Some API groups were unavailable during discovery.</p>}
    <div className="rb-grid">
      <aside aria-label="Resource types" id={listId} className={menuOpen ? 'rb-open' : ''}>
        <label className="rb-control">
          <Search size={15} />
          <input type="search" placeholder="Find a type…" aria-label="Find a resource type"
            value={search} onChange={e => setSearch(e.target.value)} />
        </label>
        <div className="rb-scroll">
          {!menu.size && <p>No matching types</p>}
          {[...menu].map(([group, types]) => {
            const Icon = icons[group] ?? Layers
            return <details key={group} open={!!search || Object.hasOwn(groups, group) || types.includes(current)}>
              <summary><Icon size={14} /><span>{group}</span><ChevronDown size={14} /></summary>
              {types.map(t => <button key={t.id} title={t.id} aria-current={t === current}
                onClick={() => selectResource(t)}>{label(t)}</button>)}
            </details>
          })}
        </div>
      </aside>
      <section ref={list} className="rb-list" aria-label="Resource list" tabIndex={-1}>
        <h3>{label(current)} <small>{rows.data ? term ? visible.length + ' of ' + items.length : items.length : '—'}</small></h3>
        <div className="rb-tools">
          <label className="rb-control">
            <ListFilter size={16} />
            <input type="search" aria-label="Filter resources" placeholder="Filter resources…"
              value={filter} onChange={e => { setFilter(e.target.value); setSelected('') }} />
          </label>
          <label className="rb-control">
            <ArrowUpDown size={14} />
            <select aria-label="Sort resources" value={sort} onChange={e => setSort(e.target.value as SortField)}>
              <option value="name">Name</option><option value="namespace">Namespace</option>
              <option value="status">Status</option><option value="created">Newest</option>
            </select>
          </label>
        </div>
        <div className="rb-row"><span>Name</span><span>Status</span><span>Age</span></div>
        {rows.isError && <p role="alert" className="error">{rows.error.message}
          {current.namespaced && !scope && ' Try a namespace you can access.'}</p>}
        <div className="rb-scroll" key={current.id + '/' + scope}>
          {rows.isPending && <p role="status">Loading…</p>}
          {rows.isSuccess && !visible.length && <div className="rb-empty">
            {term ? <>No matching resources<button className="link" onClick={() => setFilter('')}>Clear filter</button></> : 'No resources found'}
          </div>}
          {visible.map(item => <button className="rb-row" key={key(item)} aria-current={chosen === item}
            onClick={() => {
              setSelected(key(item))
              if (detail.current && list.current && detail.current.getBoundingClientRect().top >= list.current.getBoundingClientRect().bottom) {
                detail.current.focus({ preventScroll: true })
                detail.current.scrollIntoView({ block: 'start' })
              }
            }}>
            <span className="rb-name" title={[item.namespace, item.name].filter(Boolean).join(' / ')}>
              {item.namespace && <small>{item.namespace}</small>}{item.name}
            </span>
            <span><Status value={item.status} />{item.ready && <small>{item.ready} ready</small>}</span>
            <small title={item.created ? new Date(item.created).toLocaleString() : undefined}>{age(item.created)}</small>
          </button>)}
        </div>
      </section>
      <section ref={detail} className="rb-detail" aria-label="Resource details" tabIndex={-1}>
        <button className="link rb-back" onClick={() => { list.current?.focus(); list.current?.scrollIntoView() }}>
          <ArrowLeft size={14} />Back to list
        </button>
        <div className="rb-scroll" key={chosen && key(chosen)}>
          {chosen ? <Details item={chosen} type={current} cluster={cluster} onPod={onPod}
            yaml={() => setManifest({ cluster, resource: current.id, kind: current.kind,
              namespace: chosen.namespace, name: chosen.name, uid: chosen.uid ?? '' })} />
            : <div className="rb-empty"><Box size={24} />{fromHealth && rows.isSuccess
              ? 'This workload is no longer in the list.' : 'Select a resource to inspect it.'}</div>}
        </div>
      </section>
    </div>
    {manifest && <ResourceYaml target={manifest} close={() => setManifest(null)} />}
  </div>
}
