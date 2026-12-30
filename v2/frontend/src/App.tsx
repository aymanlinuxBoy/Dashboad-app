import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { getJson, sendJson, SIGNED_OUT_EVENT, type Cluster } from './api'
import Login from './Login'
import { Logs } from './LazyPanels'
import { CapabilityContext, capabilities, panelEnabled, useCapabilities, type ProviderFlags } from './capabilities'
import { chooseTarget, closeTerminalSession } from './terminal/terminalSession'
import { PANELS, isPanelId } from './panels'
import { useSavedQueries } from './promql/savedQueries'
import { loadCustomTabs, newTabId, saveCustomTabs, type CustomTab } from './customTabs'

import type { PodView } from './kubernetes/snapshot'
import { X } from 'lucide-react'
import { Workspace } from './Workspace'

const CustomTabEditor = lazy(() => import('./CustomTabEditor'))
const SavedQueryPanel = lazy(() => import('./promql/PromQL').then(module => ({ default: module.SavedQueryPanel })))

type Pod = { cluster: Cluster; namespace: string; pod: string; view: PodView; uid?: string }

function PodDialog({ pod, close }: { pod: Pod; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  return <dialog ref={ref} className="pi-dialog" aria-label="Pod details" onCancel={close}>
    <header><h2>Pod details</h2><button className="icon" aria-label="Close pod details" onClick={close}><X size={18}/></button></header>
    <Suspense fallback={<p role="status">Loading pod details…</p>}><Logs initialPod={pod}/></Suspense>
  </dialog>
}

function Dashboard({ user, onSignOut }: { user: string | null; onSignOut: () => void }) {
  const available = useCapabilities()
  const [customTabs, setCustomTabs] = useState<CustomTab[]>(() => loadCustomTabs())
  const [tab, setTab] = useState<string>('overview')
  const [editing, setEditing] = useState<string | null>(null) // 'new', or the id of the tab being edited
  const [pod, setPod] = useState<Pod | null>(null)
  const savedQueries = useSavedQueries()
  const queries = savedQueries.data ?? []

  useEffect(() => {
    chooseTarget(available.cluster, '')
    return closeTerminalSession
  }, [available.cluster])

  function switchCluster(id: Cluster) {
    if (!available.clusters.includes(id) || id === available.cluster) return
    closeTerminalSession()
    chooseTarget(id, '')
    setPod(null)
    setEditing(null)
    available.selectCluster?.(id)
  }

  const current = customTabs.find(t => t.id === tab) ?? null

  function openPod(namespace: string, name: string, cluster: Cluster = available.cluster, view: PodView = 'details', uid?: string) {
    setPod({ cluster, namespace, pod: name, view, uid })
    setEditing(null)
  }

  function selectTab(id: string) {
    if (id === 'logs') setPod(null)
    setEditing(null)
    setTab(id)
  }

  function saveTab(saved: CustomTab) {
    const next = customTabs.some(t => t.id === saved.id)
      ? customTabs.map(t => (t.id === saved.id ? saved : t))
      : [...customTabs, saved]
    setCustomTabs(next)
    saveCustomTabs(next)
    setEditing(null)
    setTab(saved.id)
  }

  function deleteTab(id: string) {
    const next = customTabs.filter(t => t.id !== id)
    setCustomTabs(next)
    saveCustomTabs(next)
    setEditing(null)
    if (tab === id) setTab('overview')
  }

  const editingTab = editing && editing !== 'new' ? customTabs.find(t => t.id === editing) ?? null : null

  const activeTab = panelEnabled(tab, available) ? tab : 'overview'
  return (
    <Workspace tab={activeTab} onCluster={switchCluster} user={user} tabs={customTabs} editing={editing} onSelect={selectTab}
      onPod={openPod} onEdit={setEditing} onSignOut={onSignOut}>
      {editing !== null ? (
        <CustomTabEditor
          key={editing}
          initial={editingTab}
          queries={queries}
          makeId={newTabId}
          onSave={saveTab}
          onDelete={deleteTab}
          onCancel={() => setEditing(null)}
        />
      ) : current ? (
        <div className="custom-tab">
          {!current.panels.some(id => panelEnabled(id, available)) &&
            <p className="muted">These panels are disabled in this environment. Your layout is saved.</p>}
          {current.panels.filter(id => panelEnabled(id, available)).map(id => {
            if (isPanelId(id)) return <div key={id} className="custom-panel">
              <Suspense fallback={<p role="status">Loading {PANELS[id].label}…</p>}>{PANELS[id].render(openPod)}</Suspense>
            </div>
            // A saved query that was deleted is skipped, so the rest of the tab still shows.
            const query = queries.find(q => q.id === id)
            return query ? <div key={id} className="custom-panel"><SavedQueryPanel query={query} /></div> : null
          })}
        </div>
      ) : (
        isPanelId(activeTab) && PANELS[activeTab].render(openPod)
      )}
      {pod && <PodDialog pod={pod} close={() => setPod(null)}/>}
    </Workspace>
  )
}

type SessionInfo = { enabled: boolean; authenticated: boolean; user: string | null } & ProviderFlags

// Checks the session first. Until the backend says the user is signed in, no dashboard panel
// mounts, so no data requests are made.
export default function App() {
  const client = useQueryClient()
  const [state, setState] = useState<'checking' | 'out' | 'in'>('checking')
  const [user, setUser] = useState<string | null>(null)
  const [flags, setFlags] = useState<ProviderFlags>({})
  const [cluster, setCluster] = useState<Cluster>()

  // Clear session-bound data after the dashboard has unmounted, including on expiry.
  useEffect(() => {
    if (state === 'out') client.clear()
  }, [client, state])

  useEffect(() => {
    let alive = true
    getJson<SessionInfo>('/api/session')
      .then(info => {
        if (!alive) return
        setUser(info.user)
        setFlags(info)
        setState(info.authenticated ? 'in' : 'out')
      })
      .catch(() => { if (alive) setState('out') })
    const signedOut = () => setState('out')
    window.addEventListener(SIGNED_OUT_EVENT, signedOut)
    return () => {
      alive = false
      window.removeEventListener(SIGNED_OUT_EVENT, signedOut)
    }
  }, [])

  async function signOut() {
    await sendJson('POST', '/api/logout', {}).catch(() => undefined)
    setUser(null)
    setState('out')
  }

  if (state === 'checking') return <main className="checking"><p>Loading…</p></main>
  if (state === 'out') return <Login keycloak={flags.keycloakEnabled} onSignedIn={(name, flags) => {
    setUser(name)
    setFlags(flags)
    setCluster(undefined)
    setState('in')
  }} />
  async function refreshRegistry() {
    const info = await getJson<SessionInfo>('/api/session')
    if (info.authenticated) setFlags(info)
    else setState('out')
  }
  const available = capabilities(flags, cluster, setCluster, refreshRegistry)
  return <CapabilityContext value={available}><Dashboard user={user} onSignOut={() => void signOut()} /></CapabilityContext>
}
