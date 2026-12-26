import { useQuery } from '@tanstack/react-query'
import { getJson } from '../api'
import { MetricsTable } from '../shared/MetricsTable'

type RoutedAlert = {
  id: string; name: string; severity: string; state: string; namespace: string; resource: string; summary: string; startsAt: string
}
export default function AlertmanagerAlerts() {
  const query = useQuery({ queryKey: ['alertmanager'], queryFn: () => getJson<{ alerts: RoutedAlert[] }>('/api/alerts') })
  return <section><h3>Alertmanager</h3>
    {query.isPending && <p>Loading alerts…</p>}
    {query.error && <p role="alert">{query.error.message}</p>}
    {query.isSuccess && <details className="alert-group">
      <summary>{query.data.alerts.filter(a => a.state === 'active').length} active · {query.data.alerts.length} reported</summary>
      <MetricsTable title="Alertmanager alerts" headers={['Alert', 'Severity', 'State', 'Resource', 'Started', 'Summary']}
        rows={query.data.alerts.map(a => ({ key: a.id, cells: [a.name, a.severity, a.state,
          [a.namespace, a.resource].filter(Boolean).join('/') || '—', new Date(a.startsAt).toLocaleString(), a.summary || '—'] }))} />
    </details>}
  </section>
}
