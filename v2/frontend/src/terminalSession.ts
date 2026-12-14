import { useSyncExternalStore } from 'react'
import { Terminal as XTerm } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import type { Cluster } from './api'

// The terminal session lives here, outside any React component, so it survives tab switches.
// The Terminal tab only attaches the terminal's screen to the page when it is shown and detaches it
// when it is hidden. The screen, scrollback and the live connection are kept. closeTerminalSession()
// ends it for good (sign-out) and Clear removes the screen text.

export type Status = 'idle' | 'connecting' | 'open' | 'closed'
export type TerminalSnapshot = { cluster: Cluster; namespace: string; status: Status; note: string | null; hasScreen: boolean }

type ServerMessage =
  | { type: 'output'; data: string }
  | { type: 'error'; message: string }
  | { type: 'done'; exitCode: number }

type Session = { ws: WebSocket; term: XTerm; fit: FitAddon; sendResize: () => void }

const HELP = [
  'Commands run in this namespace only (the server adds -n and refuses -n, -A and --context).',
  '  get <resource> [name] [-o wide|json|yaml|name] [-l selector] [-w]     get nodes also works',
  '  describe <resource> [name]',
  '  logs <pod> [-f] [--tail N] [--since 10m] [-c container] [--previous]',
  '  events [-w]            top pods | top nodes',
  '  exec <pod> [-c container] -- <command>      for example: exec my-pod -- sh',
  'Local: help, clear, exit. Up and down arrows recall earlier commands. Ctrl+C stops a running command.',
  'Ctrl+D or the Clear button clears the screen. Switching tabs keeps everything.',
]

let session: Session | null = null
let snapshot: TerminalSnapshot = { cluster: 'downstream', namespace: '', status: 'idle', note: null, hasScreen: false }
const listeners = new Set<() => void>()

function update(patch: Partial<TerminalSnapshot>) {
  snapshot = { ...snapshot, ...patch }
  listeners.forEach(listener => listener())
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

export function useTerminalSnapshot(): TerminalSnapshot {
  return useSyncExternalStore(subscribe, () => snapshot)
}

// Refit the screen when the window changes size, but only while it is attached to the page.
window.addEventListener('resize', () => {
  if (session && session.term.element?.isConnected) {
    session.fit.fit()
    session.sendResize()
  }
})

export function chooseTarget(cluster: Cluster, namespace: string) {
  update({ cluster, namespace })
}

// Called when the Terminal tab is shown: put the existing screen into the new container.
export function attachTerminal(host: HTMLElement) {
  if (!session || !session.term.element) return
  host.appendChild(session.term.element)
  session.fit.fit()
  session.sendResize()
}

export function clearTerminal() {
  session?.term.clear() // keeps the current prompt line, drops everything above it
}

export function disconnectTerminal() {
  session?.ws.close()
}

// Ends the session and removes its screen. Used on sign-out.
export function closeTerminalSession() {
  const current = session
  session = null
  if (current) {
    current.ws.close()
    current.term.dispose()
  }
  update({ status: 'idle', note: null, hasScreen: false })
}

export function connectTerminal(host: HTMLElement) {
  const { cluster, namespace } = snapshot
  closeTerminalSession() // a new connection starts with a fresh screen
  update({ status: 'connecting', note: null, hasScreen: true })

  const term = new XTerm({ cursorBlink: true, convertEol: true, fontSize: 13, scrollback: 5000 })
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
  const sendResize = () => send({ type: 'resize', cols: term.cols, rows: term.rows })
  const showPrompt = () => { term.write((atLineStart ? '' : '\r\n') + promptText); atLineStart = false }
  const redraw = () => term.write('\r\x1b[2K' + promptText + line)
  session = { ws, term, fit, sendResize }

  function submit() {
    const command = line.trim()
    line = ''
    term.write('\r\n')
    atLineStart = true
    if (!command) { showPrompt(); return }
    history.push(command)
    historyPos = history.length
    if (command === 'clear') { term.clear(); showPrompt(); return }
    if (command === 'help') { term.write(HELP.join('\r\n') + '\r\n'); showPrompt(); return }
    if (command === 'exit') { ws.close(); return }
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
    if (running) { send({ type: 'input', data }); return } // Ctrl+D goes to the running command here
    if (data.startsWith('\x1b')) {
      if (data === '\x1b[A') recall(-1)
      else if (data === '\x1b[B') recall(1)
      return
    }
    for (const ch of data) {
      if (ch === '\r') { submit(); return }
      if (ch === '\x7f') { if (line) { line = line.slice(0, -1); term.write('\b \b') } }
      else if (ch === '\x03') { term.write('^C\r\n'); line = ''; atLineStart = true; showPrompt() }
      else if (ch === '\x04') { term.clear() } // Ctrl+D at the prompt clears the screen
      else if (ch === '\x0c') { term.clear(); redraw() }
      else if (ch >= ' ') { line += ch; term.write(ch) }
    }
  })

  ws.onopen = () => {
    update({ status: 'open' })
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
    // Ignore a close from a session that was already replaced or ended.
    if (session?.ws !== ws) return
    update({ status: 'closed', note: event.reason || null })
    if (!atLineStart) term.write('\r\n')
    term.write('\x1b[2m[disconnected]\x1b[0m\r\n')
    atLineStart = true
  }
}
