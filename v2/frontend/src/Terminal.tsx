import { useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { postJson, type Cluster } from './api'

// Shape of POST /api/terminal. Output is capped by the backend; truncated says when it was.
type CommandResult = {
  command: string
  exitCode: number
  output: string
  truncated: boolean
  error: string | null
}

type Entry = {
  id: number
  cluster: Cluster
  command: string
  result: CommandResult | null
  error: string | null
}

// A typed, read-only terminal. Each line goes through the backend allow-list (api/terminal.py),
// so only get, describe, logs, top and events run. This is not an interactive shell.
export default function Terminal() {
  const [cluster, setCluster] = useState<Cluster>('downstream')
  const [input, setInput] = useState('')
  const [entries, setEntries] = useState<Entry[]>([])
  const [busy, setBusy] = useState(false)
  const [history, setHistory] = useState<string[]>([])     // commands sent, oldest first
  const [cursor, setCursor] = useState<number | null>(null) // position while browsing with the arrow keys
  const nextId = useRef(1)

  async function run(command: string) {
    const id = nextId.current++
    setBusy(true)
    setEntries(prev => [...prev, { id, cluster, command, result: null, error: null }])
    try {
      const result = await postJson<CommandResult>('/api/terminal', { cluster, command })
      setEntries(prev => prev.map(entry => (entry.id === id ? { ...entry, result } : entry)))
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Command failed.'
      setEntries(prev => prev.map(entry => (entry.id === id ? { ...entry, error: message } : entry)))
    } finally {
      setBusy(false)
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const command = input.trim()
    if (!command || busy) return
    setHistory(prev => [...prev, command])
    setCursor(null)
    setInput('')
    void run(command)
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return
    if (history.length === 0) return
    event.preventDefault()
    if (event.key === 'ArrowUp') {
      const next = cursor === null ? history.length - 1 : Math.max(0, cursor - 1)
      setCursor(next)
      setInput(history[next])
    } else if (cursor !== null) {
      const next = cursor + 1
      if (next >= history.length) {
        setCursor(null)
        setInput('')
      } else {
        setCursor(next)
        setInput(history[next])
      }
    }
  }

  return <section className="panel"><h2>Terminal (read-only)</h2>
    <p>Type a kubectl command without the word kubectl, for example <code>get pods -n runai</code>.
      Allowed: get, describe, logs, top and events. Secrets and configmaps are never shown.
      Pipes, redirects and shell syntax are rejected. Use the up and down arrows for history.</p>
    <form className="controls" onSubmit={submit}>
      <label>Cluster <select value={cluster} onChange={e => setCluster(e.target.value as Cluster)}>
        <option value="downstream">GPU cluster (downstream)</option>
        <option value="upstream">Control plane (upstream)</option>
      </select></label>
      <label style={{ flex: 1 }}>kubectl <input value={input} maxLength={300} placeholder="get pods -n runai"
        style={{ width: '100%' }} onChange={e => { setInput(e.target.value); setCursor(null) }} onKeyDown={onKeyDown} /></label>
      <button className="primary-action" type="submit" disabled={busy || !input.trim()}>{busy ? 'Running…' : 'Run'}</button>
      <button type="button" onClick={() => setEntries([])} disabled={entries.length === 0}>Clear</button>
    </form>
    {entries.map(entry => <div key={entry.id} style={{ marginTop: '1rem' }}>
      <p><code>{entry.cluster}</code> <code>kubectl {entry.command}</code></p>
      {entry.error && <p role="alert">{entry.error}</p>}
      {!entry.result && !entry.error && <p>Running…</p>}
      {entry.result && <>
        <p>exit {entry.result.exitCode}{entry.result.error ? ' · ' + entry.result.error : ''}
          {entry.result.truncated ? ' · output truncated' : ''}</p>
        <pre style={{ maxHeight: '40vh', overflow: 'auto', whiteSpace: 'pre', fontSize: '0.85rem' }}>
          {entry.result.output || '(no output)'}
        </pre>
      </>}
    </div>)}
  </section>
}
