import { useCapabilities } from '../capabilities'
import { useGpu } from './useGpu'

function percent(value: number | null) {
  return value === null ? '—' : value + '%'
}

export default function GpuMetrics() {
  const { environment, cluster } = useCapabilities()
  const query = useGpu()
  const report = query.data

  return <section className="panel">
    <h2>GPU metrics · {environment?.clusters[cluster] ?? 'downstream cluster'}</h2>
    {query.isPending && <p>Loading GPU metrics…</p>}
    {query.isError && <p className="error" role="alert">{query.error.message}</p>}
    {report && <>
      <div className="cards">
        <div className="card"><span className="label">Devices reporting</span><strong className="number">{report.devices.length}</strong></div>
        <div className="card"><span className="label">Average utilization</span><strong className="number">{percent(report.avgUtilPct)}</strong></div>
      </div>
      <p className="muted">Refreshed {new Date(report.updatedAt).toLocaleString()}</p>
      {Object.entries(report.errors).map(([source, message]) => <p key={source} role="status">{source}: {message}</p>)}
      {report.devices.length === 0 ? <p>No GPU devices reported.</p> :
        <div className="table-wrap"><table aria-label="GPU devices">
          <thead><tr>{['Node', 'GPU', 'Model', 'Utilization', 'Used MiB', 'Total MiB', 'Reported pod'].map(h => <th scope="col" key={h}>{h}</th>)}</tr></thead>
          <tbody>{report.devices.map(d => <tr key={JSON.stringify([d.node, d.gpu])}>
            <td>{d.node ?? '—'}</td><td>{d.gpu ?? '—'}</td><td>{d.model ?? '—'}</td><td>{d.utilPct !== null && <meter aria-label="GPU utilization" min={0} max={100} value={d.utilPct} />} {percent(d.utilPct)}</td>
            <td>{d.fbUsedMiB ?? '—'}</td>
            <td>{d.fbUsedMiB !== null && d.fbFreeMiB !== null ? d.fbUsedMiB + d.fbFreeMiB : '—'}</td>
            <td>{[d.namespace, d.pod].filter(Boolean).join(' / ') || '—'}</td>
          </tr>)}</tbody>
        </table></div>}
    </>}
  </section>
}
