import { useCapabilities } from '../capabilities'
import { useState, type FormEvent } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { sendJson } from '../api'

type Preview = { alert: string; expr: string; for: string; severity: string; summary: string }

// Plain-language choices. The backend turns them into a fixed PromQL expression for this node.
const METRICS = [
  { value: 'cpu', label: 'CPU usage' },
  { value: 'memory', label: 'memory usage' },
  { value: 'ready', label: 'node not Ready' },
]

export default function NodeAlertForm({ node, onClose }: { node: string; onClose: () => void }) {
  const { cluster } = useCapabilities()
  const target = '?cluster=' + encodeURIComponent(cluster)
  const queryClient = useQueryClient()
  const [metric, setMetric] = useState('cpu')
  const [operator, setOperator] = useState('>')
  const [threshold, setThreshold] = useState('70')
  const [forDuration, setForDuration] = useState('5m')
  const [severity, setSeverity] = useState('warning')
  const [created, setCreated] = useState('')
  const [phrase, setPhrase] = useState('')
  const [filled, setFilled] = useState('')

  // Reads the sentence on the server and copies what it found into the dropdowns below.
  const parse = useMutation({
    mutationFn: () => sendJson<{ choices: { metric: string; operator: string | null; threshold: number | null;
      for: string | null; severity: string | null } }>('POST', '/api/node-alerts/parse', { text: phrase }),
    onSuccess: ({ choices }) => {
      setMetric(choices.metric)
      if (choices.operator) setOperator(choices.operator)
      if (choices.threshold != null) setThreshold(String(choices.threshold))
      if (choices.for) setForDuration(choices.for)
      if (choices.severity) setSeverity(choices.severity)
      setFilled('Filled in from your sentence. Check the choices below, then Show rule or Create alert.')
    },
    onError: () => setFilled(''),
  })

  const isReady = metric === 'ready'
  const body = () => ({
    node, metric, operator: isReady ? '>' : operator,
    threshold: isReady || threshold === '' ? null : Number(threshold),
    for: forDuration, severity,
  })

  const preview = useMutation({
    mutationFn: () => sendJson<{ preview: Preview }>('POST', '/api/node-alerts' + target, { ...body(), preview: true }),
    onSuccess: () => setCreated(''),
  })

  const create = useMutation({
    mutationFn: () => sendJson<{ created: string }>('POST', '/api/node-alerts' + target, { ...body(), preview: false }),
    onSuccess: (data) => {
      setCreated(data.created)
      queryClient.invalidateQueries({ queryKey: ['alert-rules', cluster] })
    },
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    create.mutate()
  }

  return <section className="panel node-alert">
    <h3>Alerts for {node}</h3>
    <div className="controls">
      <label className="wide">Describe it <input value={phrase} onChange={e => setPhrase(e.target.value)}
        placeholder="alert me when CPU above 70% for 5m critical" size={50} /></label>
      <button type="button" onClick={() => parse.mutate()} disabled={!phrase.trim() || parse.isPending}>
        {parse.isPending ? 'Reading…' : 'Fill in'}</button>
    </div>
    {parse.isError && <p className="error" role="alert">{parse.error.message}</p>}
    {filled && <p role="status">{filled}</p>}
    <form onSubmit={submit} aria-label={'Alert for ' + node} className="sentence">
      <p>
        Alert me when{' '}
        <select aria-label="Metric" value={metric} onChange={e => setMetric(e.target.value)}>
          {METRICS.map(m => <option key={m.value} value={m.value}>{m.label}</option>)}
        </select>
        {!isReady && <>
          {' '}is{' '}
          <select aria-label="Operator" value={operator} onChange={e => setOperator(e.target.value)}>
            <option value=">">above</option>
            <option value="<">below</option>
          </select>
          {' '}
          <input aria-label="Threshold percent" type="number" min={0} max={100} step={1} size={4}
            value={threshold} onChange={e => setThreshold(e.target.value)} required /> %
        </>}
        {' '}for{' '}
        <input aria-label="Duration" value={forDuration} onChange={e => setForDuration(e.target.value)} size={5} required />
        {' '}and send a{' '}
        <select aria-label="Severity" value={severity} onChange={e => setSeverity(e.target.value)}>
          <option value="warning">warning</option>
          <option value="critical">critical (Teams)</option>
          <option value="info">info</option>
        </select>
        {' '}alert.
      </p>
      <div className="controls">
        <button type="button" onClick={() => preview.mutate()} disabled={preview.isPending}>Show rule</button>
        <button type="submit" disabled={create.isPending}>{create.isPending ? 'Creating…' : 'Create alert'}</button>
        <button type="button" onClick={onClose}>Close</button>
      </div>
    </form>

    {preview.isError && <p className="error" role="alert">{preview.error.message}</p>}
    {preview.data && <p role="status">
      Rule <strong>{preview.data.preview.alert}</strong> ({preview.data.preview.severity}, for {preview.data.preview.for}):{' '}
      <code>{preview.data.preview.expr}</code>
    </p>}
    {create.isError && <p className="error" role="alert">{create.error.message}</p>}
    {created && <p role="status">Created {created}. It appears in the Alert rules tab within a minute.</p>}
  </section>
}
