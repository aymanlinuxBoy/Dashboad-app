import type { useMetrics } from './runaiQueries'
import { warningGroups, warningTitle } from './warnings'

type MetricsQuery = ReturnType<typeof useMetrics>

function errorsFor(query?: MetricsQuery): Record<string, string> {
  if (!query?.isEnabled) return {}
  return query.isError ? { metrics: query.error.message } : query.data?.errors ?? {}
}

export default function RunaiWarnings({ query, workloadError, projects }: {
  query: ReturnType<typeof useMetrics>
  workloadError?: string
  projects?: MetricsQuery
}) {
  if (!query.isEnabled) return null
  const groups = warningGroups(errorsFor(query), workloadError, errorsFor(projects))
  if (!groups.size) return query.isPending ? <p>Loading Run:ai metrics…</p> : null
  const outage = groups.size === 1 && groups.has('Run:ai returned HTTP 503')
  return <details className="metrics-warnings">
    <summary>{outage ? 'Run:ai service unavailable (HTTP 503). Retrying automatically.'
      : 'Some Run:ai data is stale or unavailable'}</summary>
    <ul>{Array.from(groups, ([message, entries]) => <li key={message}>
      {outage ? 'Affected data' : warningTitle(message)} <span className="muted">({entries.join(', ')})</span>
    </li>)}</ul>
  </details>
}
