import type { ReactNode } from 'react'
import { CheckCircle2, RefreshCw, Search, SearchX } from 'lucide-react'

export type SettingsActions = {
  busy: boolean
  setBusy: (value: boolean) => void
  setEditing: (value: boolean) => void
}

export function Heading({ title, count, description, children }: {
  title: string; count?: number; description: string; children?: ReactNode
}) {
  return <div className="settings-heading">
    <div><h3>{title}{count != null && <span className="settings-count">{count}</span>}</h3>
      <p>{description}</p></div>
    {children && <div className="settings-actions">{children}</div>}
  </div>
}

export function Filters({ value, change, placeholder, children, refresh, fetching }: {
  value: string; change: (value: string) => void; placeholder: string; children: ReactNode
  refresh: () => void; fetching: boolean
}) {
  return <div className="settings-filters">
    <label><Search size={16}/><input type="search" aria-label={placeholder} placeholder={placeholder}
      value={value} onChange={e => change(e.target.value)}/></label>
    {children}
    <button className="icon" aria-label="Refresh list" title="Refresh list" disabled={fetching} onClick={refresh}>
      <RefreshCw className={fetching ? 'spin' : ''}/></button>
  </div>
}

export function NoMatches({ clear }: { clear: () => void }) {
  return <div className="settings-empty"><SearchX size={24}/><strong>No matches found</strong>
    <button className="link" onClick={clear}>Clear filters</button></div>
}

export function Notice({ children }: { children: ReactNode }) {
  return <p role="status" className="admin-notice"><CheckCircle2 size={16}/>{children}</p>
}
