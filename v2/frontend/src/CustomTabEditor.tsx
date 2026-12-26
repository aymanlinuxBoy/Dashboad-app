import { useId, useState, type FormEvent } from 'react'
import { panelEnabled, useCapabilities } from './capabilities'
import { PANELS, PANEL_IDS } from './panels'
import type { CustomTab } from './customTabs'
import type { SavedQuery } from './promql/savedQueries'

type Props = {
  initial: CustomTab | null
  queries: SavedQuery[]
  makeId: () => string
  onSave: (tab: CustomTab) => void
  onDelete: (id: string) => void
  onCancel: () => void
}

export default function CustomTabEditor({ initial, queries, makeId, onSave, onDelete, onCancel }: Props) {
  const available = useCapabilities()
  const headingId = useId()
  const [title, setTitle] = useState(initial?.title ?? '')
  const [picked, setPicked] = useState<string[]>(initial?.panels ?? [])
  const [confirmingDelete, setConfirmingDelete] = useState(false)
  const ready = title.trim().length > 0 && picked.length > 0

  function toggle(id: string) {
    setPicked(current => current.includes(id) ? current.filter(p => p !== id) : [...current, id])
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!ready) return
    onSave({
      id: initial?.id ?? makeId(),
      title: title.trim().slice(0, 40),
      // Built-in panels first, in their usual order, then saved queries in the order they were saved.
      panels: [
        ...PANEL_IDS.filter(id => picked.includes(id)),
        ...queries.filter(q => picked.includes(q.id)).map(q => q.id),
      ],
    })
  }

  return <section className="panel custom-editor" aria-labelledby={headingId}>
    <h2 id={headingId}>{initial ? 'Edit tab' : 'New tab'}</h2>
    <p className="muted">Pick a name and the panels to show. Panels appear in the order they are listed below.</p>
    <form onSubmit={submit}>
      <label className="editor-field">Tab name
        <input value={title} maxLength={40} required placeholder="e.g. Vision lab GPUs"
          onChange={e => setTitle(e.target.value)} />
      </label>

      <fieldset className="panel-picker">
        <legend>What this tab shows</legend>
        {PANEL_IDS.filter(id => panelEnabled(id, available)).map(id => <label key={id} className="panel-choice">
          <input type="checkbox" checked={picked.includes(id)} onChange={() => toggle(id)} />
          <span>{PANELS[id].label}</span>
        </label>)}
        {queries.map(q => <label key={q.id} className="panel-choice">
          <input type="checkbox" checked={picked.includes(q.id)} onChange={() => toggle(q.id)} />
          <span>{q.title} <span className="muted">(saved query)</span></span>
        </label>)}
      </fieldset>

      {!ready && <p className="muted" role="status">Add a name and choose at least one panel to save.</p>}
      <div className="controls editor-actions">
        <button type="submit" className="primary-action" disabled={!ready}>Save tab</button>
        <button type="button" onClick={onCancel}>Cancel</button>
        {initial && !confirmingDelete && <button type="button" onClick={() => setConfirmingDelete(true)}>Delete tab</button>}
        {initial && confirmingDelete && <>
          <span className="muted">Delete this tab?</span>
          <button type="button" onClick={() => onDelete(initial.id)}>Yes, delete</button>
          <button type="button" onClick={() => setConfirmingDelete(false)}>Keep it</button>
        </>}
      </div>
    </form>
  </section>
}
