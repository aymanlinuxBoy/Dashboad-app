import { useCapabilities } from '../capabilities'
import { useDataSources } from './useDataSources'
import { useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { sendJson, type QueryResult } from '../api'
import { MAX_SAVED, newQueryId, saveSavedQueries, useSavedQueries, type SavedQuery, type Visual } from './savedQueries'

// Step in seconds for a window, so each chart has a few hundred points at most.
function stepFor(minutes: number) {
  if (minutes <= 60) return 15
  if (minutes <= 360) return 60
  if (minutes <= 1440) return 120
  return 600
}

type QueryInput = Pick<SavedQuery, 'datasource' | 'expr' | 'minutes'>

export function usePromQuery(input: QueryInput | null) {
  const query = input && { datasource: input.datasource, expr: input.expr, minutes: input.minutes }
  return useQuery({
    queryKey: ['promql', query],
    enabled: query !== null,
    queryFn: () => {
      if (!query) throw new Error('Submit a query first.')
      return sendJson<QueryResult>('POST', '/api/query', { ...query, step: stepFor(query.minutes) })
    },
  })
}

export function usePromQL() {
  const { environment, clusters, cluster, dynamic, targets } = useCapabilities()
  const sources = useDataSources()
  const [sourceId, setSourceId] = useState(dynamic ? 'cluster-' + cluster : '')
  const [expr, setExpr] = useState('up')
  const [minutes, setMinutes] = useState(60)
  const [title, setTitle] = useState('')
  const [unit, setUnit] = useState('')
  const [visual, setVisual] = useState<Visual>('line')
  const [gaugeMin, setGaugeMin] = useState(0)
  const [gaugeMax, setGaugeMax] = useState(100)
  // The query that is on screen. The 30-second auto-refresh re-runs it.
  const [submitted, setSubmitted] = useState<QueryInput | null>(null)
  const queryClient = useQueryClient()
  const saved = useSavedQueries()
  const savedList = saved.data ?? []
  const [note, setNote] = useState('')

  const result = usePromQuery(submitted)

  const choices = [
    ...(sources.data?.sources ?? []),
    ...clusters.filter(key => {
      const target = Object.hasOwn(targets, key) ? targets[key] : undefined
      return !target || target.platform === 'Slurm' || target.platform === 'Bare metal' || target.capabilities.includes('Prometheus')
    }).map(key => ({
      id: 'cluster-' + key,
      name: (environment?.clusters[key] ?? (key === 'downstream' ? 'Downstream' : 'Upstream')) + ' · Prometheus',
    })),
  ]
  const chosen = choices.find(s => s.id === sourceId) ?? choices[0] ?? null
  const runnable = chosen !== null && expr.trim().length > 0

  // Run the query on submit, not on every keystroke.
  function run(event: FormEvent) {
    event.preventDefault()
    if (!chosen || !runnable) return
    const next = { datasource: chosen.id, expr: expr.trim(), minutes }
    if (submitted?.datasource === next.datasource && submitted.expr === next.expr && submitted.minutes === next.minutes) {
      void result.refetch()
    } else {
      setSubmitted(next)
    }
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

  return {
    sources, chosen, choices, setSourceId, expr, setExpr, minutes, setMinutes,
    title, setTitle, unit, setUnit, visual, setVisual, gaugeMin, setGaugeMin, gaugeMax, setGaugeMax,
    submitted, result, runnable, run, note, savedList, saveToDashboard, removeSaved,
  }
}
