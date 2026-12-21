import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, Copy, FileCode2, RefreshCw, Search, ShieldCheck, X } from 'lucide-react'
import { ApiError, getJson, type Cluster } from '../api'

export type ManifestTarget = {
  cluster: Cluster
  resource: string
  kind: string
  namespace: string
  name: string
  uid: string
}

function formatYaml(text: string, term: string) {
  const pattern = term && new RegExp(term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi')
  let count = 0
  const lines = text.split(/(?<=\n)/).map((line, i) => {
    const key = line.match(/^ *(?:- )?[\w./-]+:(?= |\n|$)/)?.[0] ?? ''
    const redacted = line.includes('[REDACTED]')
    const parts = []
    let start = 0
    function plain(end: number) {
      if (start < key.length) parts.push(<b key={'k' + start}>{key.slice(start, end)}</b>)
      const value = line.slice(Math.max(start, key.length), end)
      if (value) parts.push(redacted ? <em key={'v' + start}>{value}</em> : value)
    }
    // Match the entire line so a search like "replicas: 2" spans the syntax styles.
    if (pattern) for (const hit of line.matchAll(pattern)) {
      plain(hit.index)
      parts.push(<mark key={hit.index} data-match={count++}>{hit[0]}</mark>)
      start = hit.index + hit[0].length
    }
    plain(line.length)
    return <span key={i} className="rb-line">{parts}</span>
  })
  return { lines, count }
}

export default function ResourceYaml({ target, close }: { target: ManifestTarget; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const title = useId()
  const [notice, setNotice] = useState('')
  const search = useRef<HTMLInputElement>(null)
  const [term, setTerm] = useState('')
  const [position, setPosition] = useState(0)
  const { cluster, resource, namespace, name, uid } = target
  const query = useQuery({
    queryKey: ['resource-yaml', cluster, resource, namespace, name, uid],
    queryFn: () => getJson<{ yaml: string }>('/api/resource-yaml', { cluster, resource, namespace, name, uid }),
    gcTime: 0, retry: false, refetchInterval: false, refetchOnWindowFocus: false, refetchOnReconnect: false,
  })
  const text = query.isError ? '' : query.data?.yaml ?? ''
  const { lines, count } = useMemo(() => formatYaml(text, term), [text, term])
  const active = Math.min(position, Math.max(0, count - 1))
  function move(step: number) {
    if (count) setPosition((active + step + count) % count)
  }
  useEffect(() => {
    const element = dialog.current!
    element.showModal()
    if (window.matchMedia('(pointer: fine)').matches) search.current?.focus()
    return () => element.close()
  }, [])

  useEffect(() => {
    if (!count) return
    const hit = dialog.current?.querySelector<HTMLElement>(`mark[data-match="${active}"]`)
    hit?.setAttribute('aria-current', 'true')
    hit?.scrollIntoView({ block: 'center', inline: 'nearest' })
    return () => hit?.removeAttribute('aria-current')
  }, [active, count, term, text])

  async function copy() {
    if (!query.data) return
    try {
      await navigator.clipboard.writeText(query.data.yaml)
      setNotice('Copied displayed YAML')
    } catch {
      setNotice('Clipboard unavailable. Select and copy the text manually.')
    }
  }

  return <dialog ref={dialog} className="rb-yaml" aria-labelledby={title} onCancel={close}
    onKeyDown={e => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f') {
        e.preventDefault()
        search.current?.focus()
        search.current?.select()
      }
    }}>
    <header>
      <div>
        <h2 id={title}><FileCode2 size={18} /> {target.kind} YAML</h2>
        <p>{cluster} · {namespace || 'Cluster-wide'} / <strong>{name}</strong></p>
      </div>
      <button className="icon" aria-label="Close YAML" onClick={close}><X /></button>
    </header>
    <div className="rb-yaml-tools">
      <span className="status info">Read only</span>
      <span role="status">{query.isFetching ? 'Fetching YAML…' : notice ||
        (query.isSuccess && 'Fetched ' + new Date(query.dataUpdatedAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false }))}</span>
      <button aria-label="Refresh YAML" disabled={query.isFetching} onClick={() => { setNotice(''); void query.refetch() }}>
        <RefreshCw className={query.isFetching ? 'spin' : ''} size={14} /><span>Refresh</span>
      </button>
      <button disabled={!query.data || query.isError || query.isFetching} onClick={copy}>
        <Copy size={14} />Copy YAML
      </button>
    </div>
    <div className="rb-yaml-search" role="search" aria-label="Find in YAML">
      <label>
        <Search size={16} aria-hidden="true" />
        <input ref={search} type="search" placeholder="Search YAML…" aria-label="Search YAML"
          aria-keyshortcuts="Meta+F Control+F" autoComplete="off" spellCheck={false} value={term}
          onChange={e => { setTerm(e.target.value); setPosition(0) }}
          onKeyDown={e => {
            if (e.key === 'Enter') { e.preventDefault(); move(e.shiftKey ? -1 : 1) }
          }} />
      </label>
      {!term && <kbd>⌘ / Ctrl + F</kbd>}
      <span role="status">{term && text && (count ? `${active + 1} of ${count}` : 'No matches')}</span>
      <button className="icon" aria-label="Previous match" title="Previous match (Shift+Enter)"
        disabled={!count} onClick={() => move(-1)}><ChevronUp /></button>
      <button className="icon" aria-label="Next match" title="Next match (Enter)"
        disabled={!count} onClick={() => move(1)}><ChevronDown /></button>
    </div>
    {query.isError ? <p role="alert" className="error">
      {query.error instanceof ApiError && query.error.status === 404
        ? 'YAML is unavailable on this server. Restart the updated v2 backend.' : query.error.message}
    </p> : query.data && <pre className="rb-source" tabIndex={0} aria-label="Read-only YAML"><code>{lines}</code></pre>}
    <footer><ShieldCheck size={15} />
      <span>Secret and ConfigMap values are masked. Annotations and managed fields are omitted. Check other fields before sharing.</span>
    </footer>
  </dialog>
}
