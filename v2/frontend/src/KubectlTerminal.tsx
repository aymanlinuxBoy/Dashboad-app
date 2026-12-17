import { useEffect, useRef } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import { getJson, type Cluster, type NamespaceResponse } from './api'
import {
  attachTerminal, chooseTarget, clearTerminal, connectTerminal, disconnectTerminal, useTerminalSnapshot,
} from './terminalSession'

// A kubectl terminal fixed to one cluster and one namespace (api/kubectl_session.py).
// The session itself lives in terminalSession.ts, so leaving this tab does not end it or erase the
// screen. This component only shows the screen and holds the controls.
export default function KubectlTerminal() {
  const state = useTerminalSnapshot()
  const hostRef = useRef<HTMLDivElement>(null)

  const namespaces = useQuery({ queryKey: ['namespaces', state.cluster],
    queryFn: () => getJson<NamespaceResponse>('/api/namespaces', { cluster: state.cluster }) })

  // Coming back to the tab: put the existing screen back on the page.
  useEffect(() => { if (hostRef.current) return attachTerminal(hostRef.current) }, [])

  const live = state.status === 'connecting' || state.status === 'open'

  return <section className="panel"><h2>Terminal</h2>
    <p role="note"><strong>Live terminal.</strong> Pick a cluster and a namespace, then type kubectl commands for that
      namespace: get, describe, logs, events, top and exec. <code>exec</code> runs commands inside containers.
      What you can actually do is limited by the Kubernetes permissions of this app. Secrets and configmaps are not
      shown. Switching tabs keeps the session and its output. It ends after 15 minutes without input, after 1 hour,
      or when you sign out.</p>
    <form className="controls" onSubmit={e => {
      e.preventDefault()
      if (state.namespace && !live && hostRef.current) {
        connectTerminal(hostRef.current, new Terminal({ cursorBlink: true, convertEol: true, fontSize: 13, scrollback: 5000 }), new FitAddon())
      }
    }}>
      <label>Cluster <select value={state.cluster} disabled={live}
        onChange={e => chooseTarget(e.target.value as Cluster, '')}>
        <option value="downstream">GPU cluster (downstream)</option>
        <option value="upstream">Control plane (upstream)</option>
      </select></label>
      <label>Namespace <select value={state.namespace} disabled={live}
        onChange={e => chooseTarget(state.cluster, e.target.value)}>
        <option value="">Choose a namespace</option>
        {namespaces.data?.namespaces.map(n => <option key={n} value={n}>{n}</option>)}
      </select></label>
      <button className="primary-action" type="submit" disabled={!state.namespace || live}>Connect</button>
      <button type="button" onClick={disconnectTerminal} disabled={!live}>Disconnect</button>
      <button type="button" onClick={clearTerminal} disabled={!state.hasScreen}
        title="Clear the screen (Ctrl+D at the prompt)">Clear</button>
    </form>
    {namespaces.isError && <p role="status">Namespace list unavailable: {namespaces.error.message}</p>}
    <p>Status: {state.status}{state.note ? ' · ' + state.note : ''}</p>
    <div ref={hostRef} className="terminal-host" />
  </section>
}
