import { isPanelId } from './panels'
import { isQueryId } from './promql/savedQueries'

// A tab a user made. Saved in this browser only, so it does not change what other people see.
// Each entry in panels is a built-in panel id, or the id of a saved query ('q-...').
export type CustomTab = { id: string; title: string; panels: string[] }

const STORAGE_KEY = 'dashboard.customTabs.v1'
const MAX_TITLE = 40

export function newTabId() {
  return 'custom-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 7)
}

// Reads the saved tabs and drops anything malformed, so an old or edited value cannot break the page.
export function loadCustomTabs(): CustomTab[] {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    const parsed: unknown = raw ? JSON.parse(raw) : []
    if (!Array.isArray(parsed)) return []
    return parsed.flatMap((item): CustomTab[] => {
      if (!item || typeof item !== 'object') return []
      const { id, title, panels } = item as Record<string, unknown>
      if (typeof id !== 'string' || !id.startsWith('custom-')) return []
      if (typeof title !== 'string' || !title.trim()) return []
      if (!Array.isArray(panels)) return []
      const kept = panels.filter((p): p is string => isPanelId(p) || isQueryId(p))
      return [{ id, title: title.trim().slice(0, MAX_TITLE), panels: kept }]
    })
  } catch {
    return []
  }
}

export function saveCustomTabs(tabs: CustomTab[]) {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(tabs))
  } catch {
    // Storage is blocked (for example in a private window). The tabs still work until the page reloads.
  }
}
