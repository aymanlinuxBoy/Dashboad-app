import { useState } from 'react'
import { postJson, type Cluster } from './api'

// Shape of POST /api/terminal. Output is capped by the backend; truncated says when it was.
type CommandResult = {
  command: string
  exitCode: number
  output: string
  truncated: boolean
  error: string | null
}

const QUICK_COMMANDS = ['get pods -A', 'get nodes -o wide', 'top nodes', 'events -A', 'get pods -n runai -o wide']

export default function Terminal() {
  const [cluster, setCluster] = useState<Cluster>('downstream')
  const [draft, setDraft] = useState('')
  const [result, setResult] = useState<CommandResult | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function run(command: string) {
    setBusy(true)
    setError(null)
    try {
      setResult(await postJson<CommandResult>('/api/terminal', { cluster, command }))
    } catch (e) {
      setResult(null)
      setError(e instanceof Error ? e.message : 'Command failed.')
    } finally {
      setBusy(false)
    }
  }

  return <section className="panel"><h2>Command runner (read-only)</h2>
    <p>Allowed: get, describe, logs, top and events. Secrets and configmaps are never shown. Pipes and shell syntax are not supported.</p>
    <form className="controls" onSubmit={e => { e.preventDefault(); if (draft.trim()) void run(draft.trim()) }}>
      <label>Cluster <select value={cluster} onChange={e => setCluster(e.target.value as Cluster)}>
        <option value="downstream">GPU cluster (downstream)</option>
        <option value="upstream">Control plane (upstream)</option>
      </select></label>
      <label>Command <input value={draft} maxLength={300} placeholder="get pods -n runai" onChange={e => setDraft(e.target.value)} /></label>
      <button className="primary-action" type="submit" disabled={busy}>{busy ? 'Running…' : 'Run'}</button>
    </form>
    <div className="controls">
      {QUICK_COMMANDS.map(c => <button key={c} type="button" disabled={busy}
        onClick={() => { setDraft(c); void run(c) }}>{c}</button>)}
    </div>
    {error && <p role="alert">{error}</p>}
    {result && <>
      <p>kubectl {result.command} · exit {result.exitCode}
        {result.error ? ' · ' + result.error : ''}{result.truncated ? ' · output truncated' : ''}</p>
      <pre style={{ maxHeight: '60vh', overflow: 'auto', whiteSpace: 'pre', fontSize: '0.85rem' }}>{result.output || '(no output)'}</pre>
    </>}
  </section>
}
