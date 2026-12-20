import { useEffect, useState } from 'react'
import { getJson, postJson, SIGNED_OUT_EVENT, type Cluster } from './api'
import Login from './Login'
import { closeTerminalSession } from './terminalSession'
import Logs from './Logs'
import CustomTabEditor from './CustomTabEditor'
import { PANELS, isPanelId } from './panels'
import { SavedQueryPanel } from './PromQL'
import { useSavedQueries } from './savedQueries'
import { loadCustomTabs, newTabId, saveCustomTabs, type CustomTab } from './customTabs'

import type { PodView } from './snapshot'
import { Workspace } from './Workspace'

type Pod = { cluster: Cluster; namespace: string; pod: string; view: PodView } | null

function Dashboard({ user, onSignOut }: { user: string | null; onSignOut: () => void }) {
  const [customTabs, setCustomTabs] = useState<CustomTab[]>(() => loadCustomTabs())
  const [tab, setTab] = useState<string>('overview')
  const [editing, setEditing] = useState<string | null>(null) // 'new', or the id of the tab being edited
  const [pod, setPod] = useState<Pod>(null)
  const savedQueries = useSavedQueries()
  const queries = savedQueries.data ?? []

  // The Terminal session outlives tab switches. It ends when the dashboard goes away (sign-out).
  useEffect(() => () => closeTerminalSession(), [])

  const current = customTabs.find(t => t.id === tab) ?? null

  // Opening a pod from Overview or from a custom tab goes to the built-in Logs tab with that pod.
  function openPod(namespace: string, name: string, cluster: Cluster = 'downstream', view: PodView = 'logs') {
    setPod({ cluster, namespace, pod: name, view })
    setEditing(null)
    setTab('logs')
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

  return (
    <Workspace tab={tab} user={user} tabs={customTabs} editing={editing} onSelect={selectTab}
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
          {current.panels.map(id => {
            if (isPanelId(id)) return <div key={id} className="custom-panel">{PANELS[id].render(openPod)}</div>
            // A saved query that was deleted is skipped, so the rest of the tab still shows.
            const query = queries.find(q => q.id === id)
            return query ? <div key={id} className="custom-panel"><SavedQueryPanel query={query} /></div> : null
          })}
        </div>
      ) : (
        isPanelId(tab) && (tab === 'logs'
          ? <Logs key={pod ? pod.cluster + '/' + pod.namespace + '/' + pod.pod + '/' + pod.view : 'logs'} initialPod={pod} />
          : PANELS[tab].render(openPod))
      )}
    </Workspace>
  )
}

type SessionInfo = { enabled: boolean; authenticated: boolean; user: string | null }

// Checks the session first. Until the backend says the user is signed in, no dashboard panel
// mounts, so no data requests are made.
export default function App() {
  const [state, setState] = useState<'checking' | 'out' | 'in'>('checking')
  const [user, setUser] = useState<string | null>(null)

  useEffect(() => {
    let alive = true
    getJson<SessionInfo>('/api/session')
      .then(info => {
        if (!alive) return
        setUser(info.user)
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
    await postJson('/api/logout', {}).catch(() => undefined)
    setUser(null)
    setState('out')
  }

  if (state === 'checking') return <main className="checking"><p>Loading…</p></main>
  if (state === 'out') return <Login onSignedIn={name => { setUser(name); setState('in') }} />
  return <Dashboard user={user} onSignOut={() => void signOut()} />
}
