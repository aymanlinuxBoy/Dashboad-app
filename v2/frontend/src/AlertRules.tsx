import { useCapabilities } from './capabilities'
import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getJson, sendJson } from './api'

type Rule = {
  alert: string; expr: string; for: string; severity: string; summary: string
  state: string; health: string; lastError: string
}
type RulesResponse = { rules: Rule[]; errors: Record<string, string> }

const SEVERITIES = ['critical', 'warning', 'info']

export default function AlertRules() {
  const { cluster } = useCapabilities()
  const target = '?cluster=' + encodeURIComponent(cluster)
  const queryClient = useQueryClient()
  const [alert, setAlert] = useState('')
  const [expr, setExpr] = useState('')
  const [forDuration, setForDuration] = useState('2m')
  const [severity, setSeverity] = useState('warning')
  const [summary, setSummary] = useState('')

  const list = useQuery({
    queryKey: ['alert-rules', cluster],
    queryFn: () => getJson<RulesResponse>('/api/alert-rules', { cluster }),
    refetchInterval: 30_000,
  })

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['alert-rules', cluster] })

  const add = useMutation({
    mutationFn: () => sendJson<{ created: string }>('POST', '/api/alert-rules' + target,
      { alert, expr, for: forDuration, severity, summary }),
    onSuccess: () => {
      setAlert('')
      setExpr('')
      setSummary('')
      refresh()
    },
  })

  const remove = useMutation({
    mutationFn: (name: string) => sendJson<{ deleted: string }>('DELETE', '/api/alert-rules/' + encodeURIComponent(name) + target),
    onSuccess: refresh,
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    add.mutate()
  }

  const rules = list.data?.rules ?? []

  return <section className="panel">
    <h2>Alert rules</h2>
    <p className="muted">
      Rules are evaluated by Prometheus and sent by Alertmanager. The dashboard creates and deletes only rules it
      made itself. Newly created rules take up to a minute to load. Anyone who can open this page can change these
      rules.
    </p>

    <form onSubmit={submit} className="controls" aria-label="New alert rule">
      <label>Alert name <input value={alert} onChange={e => setAlert(e.target.value)} placeholder="DeploymentDown" required /></label>
      <label className="wide">Expression <input value={expr} onChange={e => setExpr(e.target.value)}
        placeholder='kube_deployment_status_replicas_available{deployment="x"} == 0' required /></label>
      <label>For <input value={forDuration} onChange={e => setForDuration(e.target.value)} size={5} required /></label>
      <label>Severity <select value={severity} onChange={e => setSeverity(e.target.value)}>
        {SEVERITIES.map(s => <option key={s} value={s}>{s}</option>)}
      </select></label>
      <label className="wide">Summary <input value={summary} onChange={e => setSummary(e.target.value)}
        placeholder="Deployment x has no available replicas" /></label>
      <button type="submit" disabled={add.isPending}>{add.isPending ? 'Creating…' : 'Create rule'}</button>
    </form>
    {add.isError && <p className="error" role="alert">{add.error.message}</p>}
    {remove.isError && <p className="error" role="alert">{remove.error.message}</p>}

    {list.isPending && <p>Loading alert rules…</p>}
    {list.isError && <p className="error" role="alert">{list.error.message}</p>}
    {list.data && Object.entries(list.data.errors).map(([source, message]) =>
      <p role="status" key={source}>{source}: {message}</p>)}
    {list.data && (rules.length === 0 ? <p>No alert rules created from the dashboard yet.</p> :
      <div className="table-wrap"><table aria-label="Alert rules">
        <thead><tr>{['Alert', 'Severity', 'For', 'State', 'Health', 'Expression', 'Summary', ''].map(h =>
          <th key={h} scope="col">{h}</th>)}</tr></thead>
        <tbody>{rules.map(r => <tr key={r.alert}>
          <td>{r.alert}</td><td>{r.severity}</td><td>{r.for}</td><td>{r.state}</td>
          <td title={r.lastError}>{r.health}</td><td><code>{r.expr}</code></td><td>{r.summary || '—'}</td>
          <td><button type="button" onClick={() => remove.mutate(r.alert)} disabled={remove.isPending}
            aria-label={'Delete ' + r.alert}>Delete</button></td>
        </tr>)}</tbody>
      </table></div>)}
  </section>
}
