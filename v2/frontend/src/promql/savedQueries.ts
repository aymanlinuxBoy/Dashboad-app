// Queries saved from the PromQL tab so they can be placed on a custom tab. Saved in this browser only,
// like custom tabs, so they do not change what other people see.
import { useQuery } from '@tanstack/react-query'

export const VISUAL_IDS = ['line', 'stat', 'bar', 'gauge', 'table'] as const
export type Visual = (typeof VISUAL_IDS)[number]

export type SavedQuery = {
  id: string
  title: string
  datasource: string // id of a registered data source
  expr: string
  minutes: number
  visual: Visual
  unit: string
  gaugeMin: number
  gaugeMax: number
}

const STORAGE_KEY = 'dashboard.savedQueries.v1'
export const MAX_SAVED = 30
const MAX_TITLE = 60
const MAX_EXPR = 1000
const MAX_MINUTES = 10080

// Saved query ids start with 'q-', so a custom tab can tell them apart from built-in panel ids.
export function isQueryId(value: unknown): value is string {
  return typeof value === 'string' && value.startsWith('q-')
}

export function newQueryId() {
  return 'q-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 7)
}

// Reads the saved queries and drops anything malformed, so an old or edited value cannot break the page.
export function loadSavedQueries(): SavedQuery[] {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    const parsed: unknown = raw ? JSON.parse(raw) : []
    if (!Array.isArray(parsed)) return []
    return parsed.flatMap((item): SavedQuery[] => {
      if (!item || typeof item !== 'object') return []
      const q = item as Record<string, unknown>
      if (!isQueryId(q.id) || typeof q.datasource !== 'string') return []
      if (typeof q.expr !== 'string' || !q.expr.trim() || q.expr.length > MAX_EXPR) return []
      const minutes = Number(q.minutes)
      if (!Number.isInteger(minutes) || minutes < 1 || minutes > MAX_MINUTES) return []
      const visual = (VISUAL_IDS as readonly string[]).includes(q.visual as string) ? (q.visual as Visual) : 'line'
      const gaugeMin = Number(q.gaugeMin)
      const gaugeMax = Number(q.gaugeMax)
      return [{
        id: q.id,
        title: typeof q.title === 'string' && q.title.trim() ? q.title.trim().slice(0, MAX_TITLE) : 'Query',
        datasource: q.datasource,
        expr: q.expr.trim(),
        minutes,
        visual,
        unit: typeof q.unit === 'string' ? q.unit.slice(0, 12) : '',
        gaugeMin: Number.isFinite(gaugeMin) ? gaugeMin : 0,
        gaugeMax: Number.isFinite(gaugeMax) ? gaugeMax : 100,
      }]
    }).slice(0, MAX_SAVED)
  } catch {
    return []
  }
}

export function saveSavedQueries(queries: SavedQuery[]) {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(queries))
  } catch {
    // Storage is blocked (for example in a private window). The queries still work until the page reloads.
  }
}

// One React Query entry holds the saved queries, so the PromQL tab and the custom tabs stay in step.
export function useSavedQueries() {
  return useQuery({ queryKey: ['saved-queries'], queryFn: () => loadSavedQueries(), staleTime: Infinity })
}
