import ClusterOptions from './shared/ClusterOptions'
import { lazy, Suspense, useEffect, useRef, useState, type ReactNode } from 'react'
import { useIsFetching, useQueryClient } from '@tanstack/react-query'
import {
  Activity, Bell, Box, Boxes, ChartNoAxesCombined, ChevronRight, Clock3, Cpu, Database,
  HardDrive, LayoutDashboard, LayoutGrid, LogOut, Moon, Network, PanelLeft, Pencil, Plus, RefreshCw,
  ScrollText, Search, Server, Settings, SquareTerminal, Sun, Terminal, X, Layers3, type LucideIcon,
} from 'lucide-react'
import { panelEnabled, useCapabilities } from './capabilities'
import { PANELS, type PanelId } from './panels'
import { useSnapshot, type OpenPod } from './kubernetes/snapshot'
import type { CustomTab } from './customTabs'
import type { Cluster } from './api'

type Destination = { id: string; label: string; icon: LucideIcon; group: string }
const Administration = lazy(() => import('./Administration'))
const groups: [string, [PanelId, LucideIcon, string?][]][] = [
  ['Cluster', [
    ['overview', LayoutDashboard], ['nodes', Server], ['pods', Box], ['kubernetes', Boxes],
    ['gpu', Cpu], ['storage', HardDrive], ['network', Network, 'Network'],
  ]],
  ['Slurm', [
    ['slurm-jobs', Activity], ['slurm-partitions', Layers3],
  ]],
  ['Run:ai', [
    ['runai', Layers3, 'Run:ai monitor'],
  ]],
  ['Observability', [
    ['logs', ScrollText], ['alert-rules', Bell], ['availability', Clock3, 'Availability'], ['promql', ChartNoAxesCombined],
  ]],
  ['Tools', [
    ['terminal', SquareTerminal], ['pod-shell', Terminal, 'Pod shell'], ['datasources', Database], ['status', Activity],
  ]],
]
const builtins = groups.flatMap(([group, items]) => items.map(([id, icon, label]) =>
  ({ id, icon, label: label ?? PANELS[id].label, group })))
export function Brand() {
  return <span className="brand" title="ClusterPulse">
    <img src="/favicon.svg" width="34" height="34" alt=""/>
    <span>Cluster<span>Pulse</span></span>
  </span>
}

function Palette({ items, navigate, openPod, close }: {
  items: Destination[]; navigate: (id: string) => void; openPod: OpenPod; close: () => void
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const [text, setText] = useState('')
  const [index, setIndex] = useState(0)
  const available = useCapabilities()
  const [cluster, setCluster] = useState<Cluster>(available.cluster)
  const { data, error, isPending } = useSnapshot(cluster, !available.exporter)
  const q = text.trim().toLowerCase()
  const pages = items.filter(item => (item.group+' '+item.label).toLowerCase().includes(q))
    .map(item => ({ ...item, run: () => navigate(item.id) }))
  const pods = q ? data?.allPods?.filter(p => (p.namespace+'/'+p.name).toLowerCase().includes(q)).slice(0,40) ?? [] : []
  const options = [...pages, ...pods.map(p => ({ id: p.namespace+'/'+p.name, label: p.name, icon: Box,
    group: p.namespace, run: () => openPod(p.namespace, p.name, cluster) }))]
  const active = Math.min(index, options.length - 1)
  useEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  useEffect(() => { ref.current?.querySelector('[aria-selected=true]')?.scrollIntoView({block:'nearest'}) }, [active])
  return <dialog className="palette" ref={ref} onCancel={close} aria-label="Search console"
    onClick={e => { if (e.target === e.currentTarget) close() }}>
    <div><div className="palette-query"><Search size={19}/>
      <input autoFocus aria-label="Search views and pods" placeholder={available.exporter ? "Find a view…" : "Find a view, namespace or pod…"} value={text}
        role="combobox" aria-controls="search-options" aria-expanded="true" aria-activedescendant={active >= 0 ? 'option-'+active : undefined}
        onChange={e => { setText(e.target.value); setIndex(0) }}
        onKeyDown={e => {
          if (e.key === 'Enter') options[active]?.run()
          if (options.length && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
            e.preventDefault()
            setIndex((active + (e.key === 'ArrowDown' ? 1 : -1) + options.length) % options.length)
          }
        }}/>
      <button className="icon" aria-label="Close search" onClick={close}><X/></button></div>
      {available.localPicker && <div className="palette-scope">Search pods in<select aria-label="Search cluster" value={cluster}
        onChange={e => { setCluster(e.target.value as Cluster); setIndex(0) }}>
        <ClusterOptions compute="Downstream" management="Upstream"/>
      </select></div>}
      <div id="search-options" role="listbox" aria-label="Results">
        {options.map(({id, label, icon: Icon, group, run}, i) =>
          <button key={id} id={'option-'+i} role="option" aria-selected={active === i} onClick={run}>
            <Icon size={16}/>{label}<small>{group}</small>
          </button>)}
        {!options.length && !isPending && <p>No matching views or pods.</p>}
      </div>
      {q && !available.exporter && (isPending || error || data?.errors.pods) && <p role="status">{isPending ? 'Loading pods…' : error?.message || data?.errors.pods}</p>}
    </div>
  </dialog>
}

type WorkspaceProps = {
  children: ReactNode; tab: string; tabs: CustomTab[]; user: string | null; editing: string | null
  onCluster: (id: Cluster) => void
  onSelect: (id: string) => void; onPod: OpenPod; onEdit: (id: string) => void; onSignOut: () => void
}
export function Workspace({ children, tab, tabs, user, editing, onSelect, onCluster, onPod, onEdit, onSignOut }: WorkspaceProps) {
  const [collapsed, setCollapsed] = useState(false)
  const [settings, setSettings] = useState(false)
  const [mobile, setMobile] = useState(false)
  const [search, setSearch] = useState(false)
  const [dark, setDark] = useState(document.documentElement.dataset.theme === 'dark')
  const client = useQueryClient()
  const busy = useIsFetching() > 0
  const available = useCapabilities()
  const destinations: Destination[] = [...builtins.filter(item => panelEnabled(item.id, available)), ...tabs.map(t => ({ id: t.id, label: t.title, group: 'Custom tabs', icon: LayoutGrid }))]
  const current = destinations.find(t => t.id === tab)!
  const title = editing ? (editing === 'new' ? 'New tab' : 'Edit tab') : current.label
  const scroll = useRef<HTMLDivElement>(null)
  const menu = useRef<HTMLButtonElement>(null)
  const closeMenu = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (mobile) closeMenu.current?.focus()
  }, [mobile])
  useEffect(() => { scroll.current?.scrollTo(0,0) }, [tab, editing, available.cluster])
  useEffect(() => {
    function keydown(e: KeyboardEvent) {
      if (e.key === 'Escape' && mobile) { setMobile(false); menu.current?.focus() }
      if (e.target instanceof Element && e.target.closest('.xterm')) return
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k' && !e.altKey && !document.querySelector('dialog[open]')) {
        e.preventDefault(); setMobile(false); setSearch(true)
      }
    }
    const desktop = window.matchMedia('(min-width:901px)')
    function resetMenu() { if (desktop.matches) setMobile(false) }
    desktop.addEventListener('change', resetMenu)
    window.addEventListener('keydown', keydown)
    return () => {
      window.removeEventListener('keydown', keydown)
      desktop.removeEventListener('change', resetMenu)
    }
  }, [mobile])
  function navigate(id: string) {
    setMobile(false); setSearch(false); onSelect(id)
  }
  function toggleTheme() {
    const mode = dark ? 'light' : 'dark'
    document.documentElement.dataset.theme = mode
    setDark(!dark)
    try { localStorage.setItem('dashboard.theme',mode) } catch { /* Session only */ }
  }
  const refreshable = !editing && !['terminal','pod-shell','promql'].includes(tab)
  return <div className={'workspace'+(collapsed ? ' compact' : '')+(mobile ? ' mobile-open' : '')}>
    {mobile && <button className="scrim" aria-label="Close navigation" onClick={() => setMobile(false)}/>}
    <aside className="sidebar">
      <div className="identity"><Brand/><button ref={closeMenu} className="icon mobile-only" aria-label="Close menu" onClick={() => setMobile(false)}><X/></button></div>
      <nav aria-label="Console navigation">
        {groups.filter(([group]) => destinations.some(item => item.group === group)).map(([group]) => <div key={group}>
          <div className="nav-heading">{group}</div>
          {destinations.filter(i => i.group === group).map(({id,label,icon: Icon}) =>
            <button title={label} key={id} aria-label={label} aria-current={tab === id && !editing ? 'page' : undefined}
              onClick={() => navigate(id)}><Icon/><span>{label}</span></button>)}
        </div>)}
        <div className="nav-heading">Custom tabs</div>
        {tabs.map(t => <button key={t.id} title={t.title} aria-label={t.title} aria-current={tab === t.id && !editing ? 'page' : undefined}
          onClick={() => navigate(t.id)}><LayoutGrid/><span>{t.title}</span></button>)}
        <button title="New tab" aria-label="New tab" onClick={() => { setMobile(false); onEdit('new') }}><Plus/><span>New tab</span></button>
      </nav>
      <div className="account">
        <span className="avatar">{(user || 'U').slice(0,2).toUpperCase()}</span><strong>{user || 'Signed in'}</strong>
        <button className="icon" title="Sign out" aria-label="Sign out" onClick={onSignOut}><LogOut/></button>
      </div>
    </aside>
    <div className="main-area" inert={mobile}>
      <header className="topbar">
        <button className="icon desktop-only" aria-label="Toggle sidebar" aria-expanded={!collapsed} onClick={() => setCollapsed(!collapsed)}><PanelLeft/></button>
        <button ref={menu} className="icon mobile-only" aria-label="Open navigation" aria-expanded={mobile} onClick={() => setMobile(true)}><PanelLeft/></button>
        <span className="crumb">{editing ? 'Custom tabs' : current.group}<ChevronRight size={14}/></span><strong>{title}</strong>
        {available.dynamic && <div className="active-cluster">
          <Boxes size={16}/>
          {available.clusters.length > 1
            ? <select aria-label="Active cluster" disabled={!!editing} value={available.cluster}
                onChange={e => onCluster(e.target.value)}><ClusterOptions/></select>
            : <span>{available.environment?.clusters[available.cluster]}</span>}
        </div>}
        <button className="quick-search" aria-label="Search views and pods" onClick={() => setSearch(true)}>
          <Search size={16}/><span>{available.exporter ? "Search views" : "Search views and pods"}</span><kbd>{/Mac/.test(navigator.platform) ? '⌘ K' : 'Ctrl K'}</kbd>
        </button>
        {refreshable && <button className="icon" aria-label="Refresh current view" title="Refresh current view"
          onClick={() => void client.refetchQueries({ type: 'active', predicate: query => query.queryKey[0] !== 'saved-queries' })}>
          <RefreshCw className={busy ? 'spin' : ''}/></button>}
        <button className="icon" aria-label="Toggle appearance" title={dark ? 'Light mode' : 'Dark mode'} onClick={toggleTheme}>{dark ? <Sun/> : <Moon/>}</button>
        {(available.administration || available.registration) && <button className="icon" aria-label="Settings" title="Settings"
          aria-haspopup="dialog" onClick={() => setSettings(true)}><Settings/></button>}
        {available.terminal && <button className="icon" aria-label="Open terminal" title="Open terminal" onClick={() => navigate('terminal')}><SquareTerminal/></button>}
      </header>
      <main id="section-content" aria-label={title} ref={scroll}>
        {current.group === 'Custom tabs' && !editing && <div className="panel-heading"><h1>{title}</h1>
          <button onClick={() => onEdit(tab)}><Pencil size={14}/>Edit tab</button></div>}
        <Suspense key={available.cluster} fallback={<p role="status">Loading {title}…</p>}>{children}</Suspense>
      </main>
    </div>
    {settings && (available.administration || available.registration) && <Suspense fallback={<p role="status">Opening settings…</p>}>
      <Administration close={() => setSettings(false)}/>
    </Suspense>}
    {search && <Palette items={destinations} navigate={navigate} openPod={(ns,p,c) => { setSearch(false); onPod(ns,p,c) }} close={() => setSearch(false)}/>}
  </div>
}
