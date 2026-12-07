import { isPanelId, type PanelId } from './panels'

// A tab a user made. Saved in this browser only, so it does not change what other people see.
export type CustomTab = { id: string; title: string; panels: PanelId[] }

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
      return [{ id, title: title.trim().slice(0, MAX_TITLE), panels: panels.filter(isPanelId) }]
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
