import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getJson, sendJson, type DataSource } from './api'

// Add and remove Prometheus-compatible data sources (for example Prometheus or Thanos Query).
// Any dashboard user can add one for now; management comes later.
export default function DataSources() {
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const [url, setUrl] = useState('')

  const list = useQuery({
    queryKey: ['datasources'],
    queryFn: () => getJson<{ sources: DataSource[] }>('/api/datasources'),
  })

  const add = useMutation({
    mutationFn: () => sendJson<DataSource>('POST', '/api/datasources', { name, url }),
    onSuccess: () => {
      setName('')
      setUrl('')
      queryClient.invalidateQueries({ queryKey: ['datasources'] })
    },
  })

  const remove = useMutation({
    mutationFn: (id: string) => sendJson<{ removed: string }>('DELETE', '/api/datasources/' + id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['datasources'] }),
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    add.mutate()
  }

  const sources = list.data?.sources ?? []

  return <section className="panel">
    <h2>Data sources</h2>
    <p>The PromQL tab can query each cluster’s Prometheus directly through Kubernetes.</p>
    <h3>Additional sources</h3>
    <p className="muted">Prometheus-compatible HTTP APIs inside the cluster, such as Prometheus or Thanos Query. The dashboard
      sends read-only range queries to them. Only addresses ending in <code>.monitoring.svc</code> are accepted. Use the
      base address only, for example <code>http://kube-prometheus-stack-prometheus.monitoring.svc:9090</code>.
      A source must answer its readiness check before it is saved.</p>

    {list.isPending && <p role="status">Loading data sources…</p>}
    {list.isError && <p className="error" role="alert">{list.error.message}</p>}
    {list.data && sources.length === 0 && <p className="muted">No additional sources configured.</p>}

    {sources.length > 0 && <div className="table-wrap"><table>
      <thead><tr><th>Name</th><th>URL</th><th></th></tr></thead>
      <tbody>{sources.map(source => <tr key={source.id}>
        <th scope="row">{source.name}</th>
        <td><code>{source.url}</code></td>
        <td><button type="button" disabled={remove.isPending} onClick={() => remove.mutate(source.id)}>Remove</button></td>
      </tr>)}</tbody>
    </table></div>}
    {remove.isError && <p className="error" role="alert">{remove.error.message}</p>}

    <form onSubmit={submit} className="controls" style={{ marginTop: '1rem' }}>
      <label>Name <input value={name} maxLength={40} required placeholder="e.g. Thanos (vision lab)"
        onChange={e => setName(e.target.value)} /></label>
      <label>Base URL <input value={url} required placeholder="http://kube-prometheus-stack-prometheus.monitoring.svc:9090" size={48}
        onChange={e => setUrl(e.target.value)} /></label>
      <button type="submit" className="primary-action" disabled={add.isPending || !name.trim() || !url.trim()}>
        {add.isPending ? 'Adding…' : 'Add data source'}
      </button>
    </form>
    {add.isError && <p className="error" role="alert">{add.error.message}</p>}
  </section>
}
