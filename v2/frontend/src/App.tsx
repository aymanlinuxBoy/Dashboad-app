import { useEffect, useState } from 'react'
import { getJson, postJson, SIGNED_OUT_EVENT } from './api'
import Login from './Login'
import { closeTerminalSession } from './terminalSession'
import Logs from './Logs'
import CustomTabEditor from './CustomTabEditor'
import { PANELS, isPanelId, type PanelId } from './panels'
import { SavedQueryPanel } from './PromQL'
import { useSavedQueries } from './savedQueries'
import { loadCustomTabs, newTabId, saveCustomTabs, type CustomTab } from './customTabs'

// Built-in tabs come first, in this order. Tabs the user made follow them.
const BUILTIN: PanelId[] = ['overview', 'nodes', 'gpu', 'kubernetes', 'storage', 'network', 'alert-rules', 'availability', 'logs', 'status',
  'promql', 'datasources', 'terminal', 'pod-shell']

type Pod = { namespace: string; pod: string } | null

function Dashboard({ user, onSignOut }: { user: string | null; onSignOut: () => void }) {
  const [customTabs, setCustomTabs] = useState<CustomTab[]>(() => loadCustomTabs())
  const [tab, setTab] = useState<string>('overview')
  const [editing, setEditing] = useState<string | null>(null) // 'new', or the id of the tab being edited
  const [pod, setPod] = useState<Pod>(null)
  const savedQueries = useSavedQueries()
  const queries = savedQueries.data ?? []

  // The Terminal session outlives tab switches. It ends when the dashboard goes away (sign-out).
  useEffect(() => () => closeTerminalSession(), [])

  const tabs = [
    ...BUILTIN.map(id => ({ id: id as string, label: PANELS[id].label })),
    ...customTabs.map(t => ({ id: t.id, label: t.title })),
  ]
  const current = customTabs.find(t => t.id === tab) ?? null

  // Opening a pod from Overview or from a custom tab goes to the built-in Logs tab with that pod.
  function openPod(namespace: string, name: string) {
    setPod({ namespace, pod: name })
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
    <main className="shell">
      <header>
        <div className="header-top">
          <h1>Run:ai dashboard</h1>
          <button type="button" onClick={onSignOut}>Sign out{user ? ` (${user})` : ''}</button>
        </div>
        <nav className="tabs" role="tablist" aria-label="Sections">
          {tabs.map(({ id, label }, index) => <button key={id} id={'tab-' + id} role="tab"
            aria-selected={tab === id} aria-controls="section-content" tabIndex={tab === id ? 0 : -1}
            className={tab === id ? 'tab active' : 'tab'}
            onClick={() => selectTab(id)}
            onKeyDown={event => {
              const destinations: Record<string, number> = {
                ArrowRight: (index + 1) % tabs.length, ArrowLeft: (index + tabs.length - 1) % tabs.length,
                Home: 0, End: tabs.length - 1,
              }
              const next = destinations[event.key]
              if (next === undefined) return
              event.preventDefault()
              const button = event.currentTarget.parentElement?.children[next] as HTMLButtonElement
              button.focus()
              button.click()
            }}>{label}</button>)}
        </nav>
      </header>

      <div className="customize-bar">
        <button type="button" onClick={() => setEditing('new')}>+ New tab</button>
        {current && <button type="button" onClick={() => setEditing(current.id)}>Edit this tab</button>}
        {customTabs.length > 0 && <span className="muted">{customTabs.length} custom {customTabs.length === 1 ? 'tab' : 'tabs'} saved in this browser</span>}
      </div>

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
      ) : (
        <div id="section-content" role="tabpanel" aria-labelledby={'tab-' + tab}>
          {current ? (
            <div className="custom-tab">
              {current.panels.map(id => {
                if (isPanelId(id)) return <div key={id} className="custom-panel">{PANELS[id].render(openPod)}</div>
                // A saved query that was deleted is skipped, so the rest of the tab still shows.
                const query = queries.find(q => q.id === id)
                return query ? <div key={id} className="custom-panel"><SavedQueryPanel query={query} /></div> : null
              })}
            </div>
          ) : (
            BUILTIN.includes(tab as PanelId) && (tab === 'logs'
              ? <Logs key={pod ? pod.namespace + '/' + pod.pod : 'logs'} initialPod={pod} />
              : PANELS[tab as PanelId].render(openPod))
          )}
        </div>
      )}
    </main>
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

  if (state === 'checking') return <main className="shell"><p>Loading…</p></main>
  if (state === 'out') return <Login onSignedIn={name => { setUser(name); setState('in') }} />
  return <Dashboard user={user} onSignOut={() => void signOut()} />
}
