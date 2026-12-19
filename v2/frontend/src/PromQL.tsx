import { useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { getJson, sendJson, type DataSource, type QueryResult, type QuerySeries } from './api'
import { MAX_SAVED, newQueryId, saveSavedQueries, useSavedQueries, type SavedQuery, type Visual } from './savedQueries'

// Colour-blind-safe hues for the first six series. Series past six are drawn in grey, not with more hues.
const COLOURS = ['#2563eb', '#16a34a', '#ea580c', '#9333ea', '#0891b2', '#db2777']
const OTHER = '#94a3b8'
const WINDOWS = [
  { minutes: 15, label: 'Last 15 minutes' },
  { minutes: 60, label: 'Last hour' },
  { minutes: 360, label: 'Last 6 hours' },
  { minutes: 1440, label: 'Last 24 hours' },
  { minutes: 10080, label: 'Last 7 days' },
]
const VISUALS: { id: Visual; label: string }[] = [
  { id: 'line', label: 'Line chart' },
  { id: 'stat', label: 'Stat tiles' },
  { id: 'bar', label: 'Bar chart (latest)' },
  { id: 'gauge', label: 'Gauge (first series, latest)' },
  { id: 'table', label: 'Table (latest)' },
]

// Step in seconds for a window, so each chart has a few hundred points at most.
function stepFor(minutes: number) {
  if (minutes <= 60) return 15
  if (minutes <= 360) return 60
  if (minutes <= 1440) return 120
  return 600
}

function seriesName(labels: Record<string, string>, fallback: string) {
  const parts = Object.entries(labels).filter(([key]) => key !== '__name__').map(([k, v]) => `${k}="${v}"`)
  return parts.length ? parts.join(', ') : labels.__name__ ?? fallback
}

// The newest value of a series, or null when it has no points.
function latest(series: QuerySeries): number | null {
  return series.points.length ? series.points[series.points.length - 1][1] : null
}

function formatValue(value: number | null, unit: string) {
  if (value === null) return '—'
  return Number(value.toPrecision(4)).toLocaleString() + (unit ? ' ' + unit : '')
}

const W = 800
const H = 260
const PAD = { left: 64, right: 12, top: 12, bottom: 30 }

function LineChart({ series, start, end, unit }: { series: QuerySeries[]; start: number; end: number; unit: string }) {
  const points = series.flatMap(s => s.points)
  if (points.length === 0) return <p className="muted">No data points in this window.</p>

  const values = points.map(p => p[1])
  let minV = Math.min(...values)
  let maxV = Math.max(...values)
  if (minV === maxV) { minV -= 1; maxV += 1 }
  const spanX = end - start || 1
  const x = (t: number) => PAD.left + ((t - start) / spanX) * (W - PAD.left - PAD.right)
  const y = (v: number) => PAD.top + (1 - (v - minV) / (maxV - minV)) * (H - PAD.top - PAD.bottom)
  const ticks = [0, 1, 2, 3].map(i => minV + ((maxV - minV) * i) / 3)
  const longWindow = spanX > 86400
  const stamp = (t: number) => new Date(t * 1000).toLocaleString(undefined, longWindow
    ? { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }
    : { hour: '2-digit', minute: '2-digit' })

  return <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Query chart" className="promql-chart">
    {ticks.map(v => <g key={v}>
      <line x1={PAD.left} x2={W - PAD.right} y1={y(v)} y2={y(v)} stroke="var(--border)" strokeWidth="1" />
      <text x={PAD.left - 6} y={y(v) + 4} textAnchor="end" fontSize="12" fill="currentColor">
        {Number(v.toPrecision(3)).toLocaleString()}</text>
    </g>)}
    <text x={PAD.left} y={H - 8} fontSize="12" fill="currentColor">{stamp(start)}</text>
    <text x={W - PAD.right} y={H - 8} fontSize="12" textAnchor="end" fill="currentColor">{stamp(end)}</text>
    {unit && <text x={PAD.left - 6} y={PAD.top + 10} textAnchor="end" fontSize="12" fill="currentColor">{unit}</text>}
    {series.map((s, i) => s.points.length > 0 && <polyline key={i} fill="none" strokeWidth="2"
      stroke={i < COLOURS.length ? COLOURS[i] : OTHER}
      points={s.points.map(([t, v]) => `${x(t)},${y(v)}`).join(' ')} />)}
  </svg>
}

function StatTiles({ series, expr, unit }: { series: QuerySeries[]; expr: string; unit: string }) {
  return <div className="promql-tiles">
    {series.map((s, i) => <div key={i} className="promql-tile" style={{ borderTopColor: i < COLOURS.length ? COLOURS[i] : OTHER }}>
      <span className="promql-tile-value">{formatValue(latest(s), unit)}</span>
      <span className="promql-tile-label muted">{seriesName(s.labels, expr)}</span>
    </div>)}
  </div>
}

function BarChart({ series, expr, unit }: { series: QuerySeries[]; expr: string; unit: string }) {
  const rows = series.map((s, i) => ({ name: seriesName(s.labels, expr), value: latest(s), colour: i < COLOURS.length ? COLOURS[i] : OTHER }))
  const max = Math.max(0, ...rows.map(r => r.value ?? 0))
  return <div className="promql-bars">
    {rows.map((r, i) => <div key={i} className="promql-bar-row">
      <span className="promql-bar-name" title={r.name}>{r.name}</span>
      <span className="promql-bar-track"><i style={{ width: max > 0 && r.value !== null ? `${(100 * r.value) / max}%` : '0%', background: r.colour }} /></span>
      <span className="promql-bar-value">{formatValue(r.value, unit)}</span>
    </div>)}
  </div>
}

function Gauge({ series, unit, min, max }: { series: QuerySeries[]; unit: string; min: number; max: number }) {
  const value = series.length ? latest(series[0]) : null
  const share = value === null || max <= min ? 0 : Math.max(0, Math.min(100, (100 * (value - min)) / (max - min)))
  return <div className="promql-gauge">
    <div className="uptime-ring" style={{ width: '9rem', height: '9rem' }}>
      <svg viewBox="0 0 36 36" role="img" aria-label={`Gauge ${formatValue(value, unit)}`}>
        <circle className="ring-track" cx="18" cy="18" r="15.9" pathLength={100} />
        {share > 0 && <circle cx="18" cy="18" r="15.9" pathLength={100} fill="none" strokeWidth="3"
          stroke={COLOURS[0]} strokeLinecap="round" strokeDasharray={`${share} ${100 - share}`} />}
      </svg>
      <span className="uptime-ring-center" aria-hidden="true">{formatValue(value, unit)}</span>
    </div>
    <p className="muted">Scale {min} to {max}{unit ? ' ' + unit : ''}</p>
  </div>
}

function Table({ series, expr, unit }: { series: QuerySeries[]; expr: string; unit: string }) {
  return <div className="table-wrap"><table>
    <thead><tr><th>Series</th><th>Latest value</th></tr></thead>
    <tbody>{series.map((s, i) => <tr key={i}>
      <th scope="row">{seriesName(s.labels, expr)}</th>
      <td>{formatValue(latest(s), unit)}</td>
    </tr>)}</tbody>
  </table></div>
}

// The chart, tiles, bars, gauge or table for a query result. Shared by the PromQL tab and saved panels.
export function QueryOutput({ data, visual, unit, gaugeMin, gaugeMax }: {
  data: QueryResult; visual: Visual; unit: string; gaugeMin: number; gaugeMax: number
}) {
  return <>
    {data.truncated && <p role="status">Showing the first 20 series. The query returned more.</p>}
    {data.series.length === 0 && <p className="muted">The query returned no series for this window.</p>}

    {data.series.length > 0 && visual === 'line' && <>
      {data.series.length > COLOURS.length && <p className="muted">Series past {COLOURS.length} are drawn in grey.</p>}
      <LineChart series={data.series} start={data.start} end={data.end} unit={unit} />
      <ul className="promql-legend" aria-label="Series">
        {data.series.map((s, i) => <li key={i}>
          <i style={{ background: i < COLOURS.length ? COLOURS[i] : OTHER }} />
          {seriesName(s.labels, data.expr)}
        </li>)}
      </ul>
    </>}
    {data.series.length > 0 && visual === 'stat' && <StatTiles series={data.series} expr={data.expr} unit={unit} />}
    {data.series.length > 0 && visual === 'bar' && <BarChart series={data.series} expr={data.expr} unit={unit} />}
    {data.series.length > 0 && visual === 'gauge' && <Gauge series={data.series} unit={unit} min={gaugeMin} max={gaugeMax} />}
    {data.series.length > 0 && visual === 'table' && <Table series={data.series} expr={data.expr} unit={unit} />}
  </>
}

// A saved query shown on a custom tab. It runs again every 30 seconds.
export function SavedQueryPanel({ query }: { query: SavedQuery }) {
  const result = useQuery({
    queryKey: ['promql', { datasource: query.datasource, expr: query.expr, minutes: query.minutes }],
    queryFn: () => sendJson<QueryResult>('POST', '/api/query', {
      datasource: query.datasource, expr: query.expr, minutes: query.minutes, step: stepFor(query.minutes),
    }),
    refetchInterval: 30000,
  })
  return <section className="panel saved-query">
    <h3>{query.title}</h3>
    {result.isPending && <p role="status">Running query…</p>}
    {result.isError && <p className="error" role="alert">{result.error.message}</p>}
    {result.data && <>
      <p className="muted">{result.data.source} · step {result.data.step} s · refreshed {new Date(result.data.updatedAt).toLocaleTimeString()}</p>
      <QueryOutput data={result.data} visual={query.visual} unit={query.unit} gaugeMin={query.gaugeMin} gaugeMax={query.gaugeMax} />
    </>}
  </section>
}

export default function PromQL() {
  const sources = useQuery({
    queryKey: ['datasources'],
    queryFn: () => getJson<{ sources: DataSource[] }>('/api/datasources'),
  })
  const [sourceId, setSourceId] = useState('')
  const [expr, setExpr] = useState('up')
  const [minutes, setMinutes] = useState(60)
  const [title, setTitle] = useState('')
  const [unit, setUnit] = useState('')
  const [visual, setVisual] = useState<Visual>('line')
  const [gaugeMin, setGaugeMin] = useState(0)
  const [gaugeMax, setGaugeMax] = useState(100)
  // The query that is on screen. The 30-second auto-refresh re-runs it.
  const [submitted, setSubmitted] = useState<{ datasource: string; expr: string; minutes: number } | null>(null)
  const queryClient = useQueryClient()
  const saved = useSavedQueries()
  const savedList = saved.data ?? []
  const [note, setNote] = useState('')

  const result = useQuery({
    queryKey: ['promql', submitted],
    enabled: submitted !== null,
    queryFn: () => sendJson<QueryResult>('POST', '/api/query', {
      datasource: submitted!.datasource, expr: submitted!.expr,
      minutes: submitted!.minutes, step: stepFor(submitted!.minutes),
    }),
  })

  const choices = [
    ...(sources.data?.sources ?? []),
    { id: 'cluster-downstream', name: 'Downstream · Prometheus' },
    { id: 'cluster-upstream', name: 'Upstream · Prometheus' },
  ]
  const chosen = choices.find(s => s.id === sourceId) ?? choices[0] ?? null
  const runnable = chosen !== null && expr.trim().length > 0

  // Run the query on submit, not on every keystroke.
  function run(event: FormEvent) {
    event.preventDefault()
    if (chosen) setSubmitted({ datasource: chosen.id, expr: expr.trim(), minutes })
  }

  function writeSaved(next: SavedQuery[]) {
    saveSavedQueries(next)
    queryClient.setQueryData(['saved-queries'], next)
  }

  // Saves the query on screen, with the chart type and unit the user has chosen.
  function saveToDashboard() {
    if (!submitted) return
    if (savedList.length >= MAX_SAVED) {
      setNote(`You can save up to ${MAX_SAVED} queries. Delete one first.`)
      return
    }
    writeSaved([...savedList, {
      id: newQueryId(),
      title: title.trim() || submitted.expr.slice(0, 60),
      datasource: submitted.datasource,
      expr: submitted.expr,
      minutes: submitted.minutes,
      visual,
      unit: unit.trim(),
      gaugeMin,
      gaugeMax,
    }])
    setNote('Saved. Add it to a tab with New tab or Edit this tab.')
  }

  function removeSaved(id: string) {
    writeSaved(savedList.filter(q => q.id !== id))
    setNote('')
  }

  const data = result.data
  const shownTitle = title.trim() || (data ? data.expr : 'PromQL widget')
  return <section className="panel">
    <h2>PromQL widget</h2>
    <p className="muted">Run a PromQL range query against either cluster or a registered data source and show the result as a chart, tiles,
      a bar chart, a gauge or a table. Everyone who can open the dashboard can run queries for now.</p>

    {sources.isPending && <p role="status">Loading data sources…</p>}
    {sources.isError && <p className="error" role="alert">{sources.error.message}</p>}

    {chosen && <form onSubmit={run} className="promql-form">
      <div className="controls">
        <label>Data source <select value={chosen.id} onChange={e => setSourceId(e.target.value)}>
          {choices.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
        </select></label>
        <label>Window <select value={minutes} onChange={e => setMinutes(Number(e.target.value))}>
          {WINDOWS.map(w => <option key={w.minutes} value={w.minutes}>{w.label}</option>)}
        </select></label>
        <label>Show as <select value={visual} onChange={e => setVisual(e.target.value as Visual)}>
          {VISUALS.map(v => <option key={v.id} value={v.id}>{v.label}</option>)}
        </select></label>
      </div>
      <div className="controls">
        <label>Title <input value={title} maxLength={60} placeholder="Optional" onChange={e => setTitle(e.target.value)} /></label>
        <label>Unit <input value={unit} maxLength={12} placeholder="e.g. %, GiB" onChange={e => setUnit(e.target.value)} /></label>
        {visual === 'gauge' && <>
          <label>Scale min <input type="number" value={gaugeMin} onChange={e => setGaugeMin(Number(e.target.value))} /></label>
          <label>Scale max <input type="number" value={gaugeMax} onChange={e => setGaugeMax(Number(e.target.value))} /></label>
        </>}
      </div>
      <label className="promql-expr">PromQL
        <textarea value={expr} rows={3} spellCheck={false} maxLength={1000}
          onChange={e => setExpr(e.target.value)} placeholder="e.g. sum(rate(node_cpu_seconds_total[5m])) by (instance)" />
      </label>
      <button type="submit" className="primary-action" disabled={!runnable || result.isFetching}>
        {result.isFetching ? 'Running…' : 'Run query'}
      </button>
      <button type="button" disabled={!submitted || result.isFetching} onClick={saveToDashboard}>Save to dashboard</button>
    </form>}
    {note && <p role="status">{note}</p>}

    {result.isError && <p className="error" role="alert">{result.error.message}</p>}
    {data && <>
      <h3>{shownTitle}</h3>
      <p className="muted">{data.source} · step {data.step} s · refreshed {new Date(data.updatedAt).toLocaleTimeString()}</p>
      <QueryOutput data={data} visual={visual} unit={unit} gaugeMin={gaugeMin} gaugeMax={gaugeMax} />
    </>}

    {savedList.length > 0 && <div className="saved-list">
      <h3>Saved queries</h3>
      <p className="muted">Saved in this browser. Tick them in the tab editor (New tab or Edit this tab) to show them on a tab.</p>
      <ul>{savedList.map(q => <li key={q.id}>
        <strong>{q.title}</strong> <code>{q.expr}</code>{' '}
        <button type="button" onClick={() => removeSaved(q.id)}>Delete</button>
      </li>)}</ul>
    </div>}
  </section>
}
