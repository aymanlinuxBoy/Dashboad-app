import type { useMetrics } from './runaiQueries'

export default function RunaiWarnings({ query }: { query: ReturnType<typeof useMetrics> }) {
  if (!query.isEnabled) return <p className="muted">Run:ai is disabled for this dashboard.</p>
  if (query.isPending) return <p>Loading Run:ai metrics…</p>
  if (query.isError) return <p role="alert">{query.error.message}</p>
  const warnings = Object.entries(query.data.errors)
  if (!warnings.length) return null
  const groups = new Map<string, string[]>()
  for (const [section, message] of warnings) {
    groups.set(message, [...(groups.get(message) ?? []), section])
  }
  return <details className="metrics-warnings">
    <summary>Some Run:ai metrics are stale or unavailable ({warnings.length})</summary>
    <ul>{Array.from(groups, ([message, entries]) => <li key={message}>
      {message} <span className="muted">({entries.join(', ')})</span>
    </li>)}</ul>
  </details>
}
