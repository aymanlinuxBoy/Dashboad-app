import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Terminal as XTerm } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import { getJson, type Cluster, type NamespaceResponse } from './api'

type Status = 'idle' | 'connecting' | 'open' | 'closed'
type Session = { ws: WebSocket; term: XTerm; fit: FitAddon; onResize: () => void }

// Proof of concept: an interactive shell inside one pod, over a WebSocket (api/pod_shell.py).
// Everything typed runs in that container. The backend applies the Origin, name and session limits.
export default function PodShell() {
  const [cluster, setCluster] = useState<Cluster>('downstream')
  const [namespace, setNamespace] = useState('')
  const [pod, setPod] = useState('')
  const [container, setContainer] = useState('')
  const [status, setStatus] = useState<Status>('idle')
  const [note, setNote] = useState<string | null>(null)
  const hostRef = useRef<HTMLDivElement>(null)
  const sessionRef = useRef<Session | null>(null)

  const namespaces = useQuery({ queryKey: ['namespaces', cluster],
    queryFn: () => getJson<NamespaceResponse>('/api/namespaces', { cluster }) })

  function teardown() {
    const session = sessionRef.current
    if (!session) return
    sessionRef.current = null
    window.removeEventListener('resize', session.onResize)
    session.ws.close()
    session.term.dispose()
  }

  // Close the shell when the page unmounts or the tab is left.
  useEffect(() => () => teardown(), [])

  function connect() {
    teardown()
    setNote(null)
    setStatus('connecting')
    const host = hostRef.current
    if (!host) return

    const term = new XTerm({ cursorBlink: true, convertEol: true, fontSize: 13 })
    const fit = new FitAddon()
    term.loadAddon(fit)
    term.open(host)
    fit.fit()

    const params = new URLSearchParams({ cluster, namespace, pod, container })
    const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
    const ws = new WebSocket(`${scheme}://${window.location.host}/ws/pod-shell?${params}`)
    const sendResize = () => {
      if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows }))
    }
    const onResize = () => { fit.fit(); sendResize() }
    window.addEventListener('resize', onResize)
    sessionRef.current = { ws, term, fit, onResize }

    ws.onopen = () => { setStatus('open'); sendResize(); term.focus() }
    ws.onmessage = event => { if (typeof event.data === 'string') term.write(event.data) }
    ws.onclose = event => {
      // Ignore a close from a session that was already replaced or torn down.
      if (sessionRef.current?.ws !== ws) return
      setStatus('closed')
      if (event.reason) setNote(event.reason)
      term.write('\r\n[disconnected]\r\n')
    }
    term.onData(data => {
      if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'input', data }))
    })
  }

  function disconnect() {
    teardown()
    setStatus('idle')
  }

  const live = status === 'connecting' || status === 'open'
  const ready = Boolean(namespace && pod.trim())

  return <section className="panel"><h2>Pod shell (proof of concept)</h2>
    <p role="note"><strong>Live shell.</strong> Anything typed runs inside the chosen container, with that container's
      permissions. Disconnect when finished. Sessions end after 15 minutes without input or after 1 hour.</p>
    <form className="controls" onSubmit={e => { e.preventDefault(); if (ready && !live) connect() }}>
      <label>Cluster <select value={cluster} disabled={live} onChange={e => { setCluster(e.target.value as Cluster); setNamespace('') }}>
        <option value="downstream">GPU cluster (downstream)</option>
        <option value="upstream">Control plane (upstream)</option>
      </select></label>
      <label>Namespace <select value={namespace} disabled={live} onChange={e => setNamespace(e.target.value)}>
        <option value="">Choose a namespace</option>
        {namespaces.data?.namespaces.map(n => <option key={n} value={n}>{n}</option>)}
      </select></label>
      <label>Pod <input value={pod} disabled={live} maxLength={63} placeholder="pod-name" onChange={e => setPod(e.target.value.trim())} /></label>
      <label>Container (optional) <input value={container} disabled={live} maxLength={63} placeholder="default container"
        onChange={e => setContainer(e.target.value.trim())} /></label>
      <button className="primary-action" type="submit" disabled={!ready || live}>Connect</button>
      <button type="button" onClick={disconnect} disabled={!live}>Disconnect</button>
    </form>
    {namespaces.isError && <p role="status">Namespace list unavailable: {namespaces.error.message}</p>}
    <p>Status: {status}{note ? ' · ' + note : ''}</p>
    <div ref={hostRef} style={{ height: '60vh', background: '#000', padding: '0.5rem' }} />
  </section>
}
