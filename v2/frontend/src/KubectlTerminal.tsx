import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Terminal as XTerm } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import { getJson, type Cluster, type NamespaceResponse } from './api'

type Status = 'idle' | 'connecting' | 'open' | 'closed'
type Session = { ws: WebSocket; term: XTerm; onResize: () => void }
type ServerMessage =
  | { type: 'output'; data: string }
  | { type: 'error'; message: string }
  | { type: 'done'; exitCode: number }

const HELP = [
  'Commands run in this namespace only (the server adds -n and refuses -n, -A and --context).',
  '  get <resource> [name] [-o wide|json|yaml|name] [-l selector] [-w]     get nodes also works',
  '  describe <resource> [name]',
  '  logs <pod> [-f] [--tail N] [--since 10m] [-c container] [--previous]',
  '  events [-w]            top pods | top nodes',
  '  exec <pod> [-c container] -- <command>      for example: exec my-pod -- sh',
  'Local: help, clear, exit. Up and down arrows recall history. Ctrl+C stops a running command.',
]

// A kubectl terminal fixed to one cluster and one namespace (api/kubectl_session.py).
// Line editing happens here; each finished line is sent to the server, which checks and runs it.
export default function KubectlTerminal() {
  const [cluster, setCluster] = useState<Cluster>('downstream')
  const [namespace, setNamespace] = useState('')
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

    const params = new URLSearchParams({ cluster, namespace })
    const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
    const ws = new WebSocket(`${scheme}://${window.location.host}/ws/kubectl?${params}`)
    const label = `${cluster}/${namespace}`
    const promptText = `\x1b[32m${label}\x1b[0m $ `

    let line = ''
    let running = false
    let atLineStart = true
    const history: string[] = []
    let historyPos = 0

    const send = (message: object) => { if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(message)) }
    const showPrompt = () => { term.write((atLineStart ? '' : '\r\n') + promptText); atLineStart = false }
    const redraw = () => term.write('\r\x1b[2K' + promptText + line)
    const sendResize = () => send({ type: 'resize', cols: term.cols, rows: term.rows })
    const onResize = () => { fit.fit(); sendResize() }
    window.addEventListener('resize', onResize)
    sessionRef.current = { ws, term, onResize }

    function submit() {
      const command = line.trim()
      line = ''
      term.write('\r\n')
      atLineStart = true
      if (!command) { showPrompt(); return }
      history.push(command)
      historyPos = history.length
      if (command === 'clear') { term.clear(); atLineStart = true; showPrompt(); return }
      if (command === 'help') { term.write(HELP.join('\r\n') + '\r\n'); showPrompt(); return }
      if (command === 'exit') { disconnect(); return }
      running = true
      send({ type: 'run', command })
    }

    function recall(delta: number) {
      if (history.length === 0) return
      historyPos = Math.min(Math.max(historyPos + delta, 0), history.length)
      line = historyPos === history.length ? '' : history[historyPos]
      redraw()
    }

    term.onData(data => {
      if (running) { send({ type: 'input', data }); return }
      if (data.startsWith('\x1b')) {
        if (data === '\x1b[A') recall(-1)
        else if (data === '\x1b[B') recall(1)
        return
      }
      for (const ch of data) {
        if (ch === '\r') { submit(); return }
        if (ch === '\x7f') { if (line) { line = line.slice(0, -1); term.write('\b \b') } }
        else if (ch === '\x03') { term.write('^C\r\n'); line = ''; atLineStart = true; showPrompt() }
        else if (ch === '\x0c') { term.clear(); redraw() }
        else if (ch >= ' ') { line += ch; term.write(ch) }
      }
    })

    ws.onopen = () => {
      setStatus('open')
      sendResize()
      term.write(`Connected to ${label}. Type help for commands.\r\n`)
      atLineStart = true
      showPrompt()
      term.focus()
    }
    ws.onmessage = event => {
      let message: ServerMessage
      try { message = JSON.parse(String(event.data)) as ServerMessage } catch { return }
      if (message.type === 'output') {
        term.write(message.data)
        atLineStart = message.data.endsWith('\n')
      } else if (message.type === 'error') {
        if (!atLineStart) term.write('\r\n')
        term.write(`\x1b[31m${message.message}\x1b[0m\r\n`)
        atLineStart = true
      } else if (message.type === 'done') {
        running = false
        if (message.exitCode !== 0 && message.exitCode !== 2) {
          if (!atLineStart) term.write('\r\n')
          term.write(`\x1b[2m[exit ${message.exitCode}]\x1b[0m\r\n`)
          atLineStart = true
        }
        showPrompt()
      }
    }
    ws.onclose = event => {
      // Ignore a close from a session that was already replaced or torn down.
      if (sessionRef.current?.ws !== ws) return
      setStatus('closed')
      if (event.reason) setNote(event.reason)
      term.write('\r\n\x1b[2m[disconnected]\x1b[0m\r\n')
    }
  }

  function disconnect() {
    teardown()
    setStatus('idle')
  }

  const live = status === 'connecting' || status === 'open'

  return <section className="panel"><h2>Terminal</h2>
    <p role="note"><strong>Live terminal.</strong> Pick a cluster and a namespace, then type kubectl commands for that
      namespace: get, describe, logs, events, top and exec. <code>exec</code> runs commands inside containers.
      What you can actually do is limited by the Kubernetes permissions of this app. Secrets and configmaps are not
      shown. Sessions end after 15 minutes without input or after 1 hour.</p>
    <form className="controls" onSubmit={e => { e.preventDefault(); if (namespace && !live) connect() }}>
      <label>Cluster <select value={cluster} disabled={live} onChange={e => { setCluster(e.target.value as Cluster); setNamespace('') }}>
        <option value="downstream">GPU cluster (downstream)</option>
        <option value="upstream">Control plane (upstream)</option>
      </select></label>
      <label>Namespace <select value={namespace} disabled={live} onChange={e => setNamespace(e.target.value)}>
        <option value="">Choose a namespace</option>
        {namespaces.data?.namespaces.map(n => <option key={n} value={n}>{n}</option>)}
      </select></label>
      <button className="primary-action" type="submit" disabled={!namespace || live}>Connect</button>
      <button type="button" onClick={disconnect} disabled={!live}>Disconnect</button>
    </form>
    {namespaces.isError && <p role="status">Namespace list unavailable: {namespaces.error.message}</p>}
    <p>Status: {status}{note ? ' · ' + note : ''}</p>
    <div ref={hostRef} style={{ height: '60vh', background: '#000', padding: '0.5rem' }} />
  </section>
}
