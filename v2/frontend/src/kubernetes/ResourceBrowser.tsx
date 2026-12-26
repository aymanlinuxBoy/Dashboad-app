import { useEffect, useId, useMemo, useRef, useState } from 'react'
import {
  ArrowLeft, ArrowUpDown, Box, Boxes, ChevronDown, Clock3, Database, Folder, Layers,
  ListFilter, Network, RefreshCw, Search, Server, Settings2, Shield, type LucideIcon,
} from 'lucide-react'
import type { Cluster } from '../api'
import type { OpenPod } from './snapshot'
import {
  label, resourceGroups, resourceKey, sections, selectedResource, visibleResources,
  type Collection, type Resource, type ResourceTarget, type SortField,
} from './resourceModel'
import { useNamespaces } from './useNamespaces'
import { useResourceCatalog, useResourceList } from './resourceQueries'
import ResourceDetails from './ResourceDetails'
import ResourceRows from './ResourceRows'
import ResourceYaml, { type ManifestTarget } from './ResourceYaml'
import './ResourceBrowser.css'

const icons: Record<string, LucideIcon> = {
  Cluster: Server, Workloads: Boxes, Network, Storage: Database, Configuration: Settings2, Access: Shield,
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
  const catalog = useResourceCatalog(cluster)
  const namespaces = useNamespaces(cluster)
  const types = catalog.data?.resources ?? []
  const current = types.find(t => t.id === resource) ?? (target ? undefined : types[0])
  const scope = current?.namespaced ? namespace : ''
  const rows = useResourceList(cluster, current?.id, scope)
  const visible = useMemo(() => visibleResources(rows.data ?? [], filter, sort), [rows.data, filter, sort])
  const menu = useMemo(() => sections(catalog.data?.resources ?? [], search), [catalog.data, search])

  // Follow the link from Workload health once, without moving focus on refresh.
  useEffect(() => {
    if (!openingTarget.current || (!rows.complete && !rows.isError)) return
    const match = openingTarget.current
    openingTarget.current = null
    if (resource !== match.id || scope !== match.namespace || filter !== match.name) return
    const pane = rows.data?.some(row => row.name === match.name) ? detail.current : list.current
    pane?.focus({ preventScroll: true })
    pane?.scrollIntoView({ block: 'nearest' })
  }, [resource, scope, filter, rows.complete, rows.isError, rows.data])
  if (!current) return catalog.isError
    ? <p className="error" role="alert">{catalog.error.message} <button onClick={() => catalog.refetch()}>Retry</button></p>
    : catalog.isPending ? <p role="status">Discovering Kubernetes resources…</p>
    : <p role="alert">Resource type unavailable. {types.length > 0 &&
      <button onClick={() => { setResource(types[0].id); setFilter('') }}>Browse available types</button>}</p>

  const fromHealth = target && resource === target.id && namespace === target.namespace && filter === target.name
  const total = rows.data?.length
  const count = total == null ? '—' : filter.trim() ? visible.length + ' of ' + total : total
  const chosen = selectedResource(visible, selected, fromHealth ? target : null, !rows.hasNextPage)
  const nsOptions = namespaces.data?.namespaces ?? []

  function selectItem(item: Resource) {
    setSelected(resourceKey(item))
    if (detail.current && list.current && detail.current.getBoundingClientRect().top >= list.current.getBoundingClientRect().bottom) {
      detail.current.focus({ preventScroll: true })
      detail.current.scrollIntoView({ block: 'start' })
    }
  }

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
        {rows.hasNextPage ? (rows.isError ? 'Incomplete list' : 'Loading more resources…')
          : rows.data ? (rows.isError ? 'Previous results from ' : 'Updated ') +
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
            return <details key={group} open={!!search || Object.hasOwn(resourceGroups, group) || types.includes(current)}>
              <summary><Icon size={14} /><span>{group}</span><ChevronDown size={14} /></summary>
              {types.map(t => <button key={t.id} title={t.id} aria-current={t === current}
                onClick={() => selectResource(t)}>{label(t)}</button>)}
            </details>
          })}
        </div>
      </aside>
      <section ref={list} className="rb-list" aria-label="Resource list" tabIndex={-1}>
        <h3>{label(current)} <small>{count}{rows.hasNextPage && ' loaded'}</small></h3>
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
          {rows.complete && !visible.length && <div className="rb-empty">
            {filter.trim() ? <>No matching resources<button className="link" onClick={() => setFilter('')}>Clear filter</button></> : 'No resources found'}
          </div>}
          <ResourceRows key={JSON.stringify([current.id, scope, sort, filter])}
            items={visible} chosen={chosen} onSelect={selectItem}/>
        </div>
      </section>
      <section ref={detail} className="rb-detail" aria-label="Resource details" tabIndex={-1}>
        <button className="link rb-back" onClick={() => { list.current?.focus(); list.current?.scrollIntoView() }}>
          <ArrowLeft size={14} />Back to list
        </button>
        <div className="rb-scroll" key={chosen && resourceKey(chosen)}>
          {chosen ? <ResourceDetails item={chosen} type={current} cluster={cluster} onPod={onPod}
            yaml={() => setManifest({ cluster, resource: current.id, kind: current.kind,
              namespace: chosen.namespace, name: chosen.name, uid: chosen.uid ?? '' })} />
            : <div className="rb-empty"><Box size={24} />{fromHealth && rows.complete
              ? 'This workload is no longer in the list.'
              : fromHealth && !rows.isError ? 'Locating workload…' : 'Select a resource to inspect it.'}</div>}
        </div>
      </section>
    </div>
    {manifest && <ResourceYaml target={manifest} close={() => setManifest(null)} />}
  </div>
}
