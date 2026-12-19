import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { getJson, type Cluster } from './api'
import DiskHealth from './DiskHealth'

type Metric = number | null
type DiskRates = { diskIops: Metric; diskMBps: Metric }
type Rates = DiskRates & { netInMBps: Metric; netOutMBps: Metric }
type Backing = { node: string; disk: string | null; mount: string | null }
type StorageReport = {
  updatedAt: string
  window: string
  cluster: Rates & { volUsedGiB: Metric; volCapGiB: Metric }
  errors: Record<string, string>
  nodes: (Rates & { name: string; fsFullPct: Metric })[]
  disks: (DiskRates & { node: string; disk: string; volumes: string[]; pods: { pod: string; diskMBps: Metric }[] })[]
  volumes: { namespace: string; claim: string; storageClass: string | null; usedGiB: Metric; capacityGiB: Metric;
    fullPct: Metric; pods: string[]; backing: Backing[] }[]
  volumeCount: number
  pods: (Rates & { namespace: string; pod: string; volumes: string[]; devices: string[] })[]
}

const percent = (value: Metric) => value == null ? '—' : value + '%'
const list = (values: string[]) => values.join(', ') || '—'

function Table({ title, headers, rows }: {
  title: string
  headers: string[]
  rows: { key: string; cells: (number | string | null)[] }[]
}) {
  return <section>
    <h3>{title}</h3>
    {rows.length === 0 ? <p>No metrics returned.</p> :
      <div className="table-wrap"><table aria-label={title}>
        <thead><tr>{headers.map(h => <th key={h} scope="col">{h}</th>)}</tr></thead>
        <tbody>{rows.map(row => <tr key={row.key}>
          {row.cells.map((cell, i) => <td key={headers[i]}>{cell ?? '—'}</td>)}
        </tr>)}</tbody>
      </table></div>}
  </section>
}

function Report({ data }: { data: StorageReport }) {
  const totals = data.cluster
  const full = data.volumes.filter(v => v.fullPct != null && v.fullPct >= 99)
  const cards = [
    ['Disk IOPS', totals.diskIops], ['Disk throughput (MB/s)', totals.diskMBps],
    ['Network in (MB/s)', totals.netInMBps], ['Network out (MB/s)', totals.netOutMBps],
    ['Volumes used (GiB)', totals.volUsedGiB], ['Volume capacity (GiB)', totals.volCapGiB],
  ] as const

  return <>
    <p>Refreshed {new Date(data.updatedAt).toLocaleString()} · {data.window}</p>
    {Object.entries(data.errors).map(([source, message]) => <p role="status" key={source}>{source}: {message}</p>)}
    {full.length > 0 && <div className="error" role="alert">
      Storage at or above 99% · {full.map(v => v.namespace + '/' + v.claim + ' (' + percent(v.fullPct) + ')').join(', ')}
    </div>}
    <div className="cards">{cards.map(([label, value]) => <div key={label} className="card">
      <div className="label">{label}</div><div className="number">{value ?? '—'}</div>
    </div>)}</div>
    <Table title="Physical disks" headers={['Node', 'Disk', 'IOPS', 'MB/s', 'Volumes stored here', 'Top pods']}
      rows={data.disks.map(d => ({ key: d.node + '/' + d.disk, cells: [d.node, d.disk, d.diskIops, d.diskMBps,
        list(d.volumes), list(d.pods.map(p => p.diskMBps == null ? p.pod : p.pod + ' (' + p.diskMBps + ' MB/s)'))] }))} />
    <Table title="Nodes" headers={['Node', 'Disk IOPS', 'Disk MB/s', 'Network in MB/s', 'Network out MB/s', 'Fullest filesystem']}
      rows={data.nodes.map(n => ({ key: n.name, cells: [n.name, n.diskIops, n.diskMBps, n.netInMBps, n.netOutMBps, percent(n.fsFullPct)] }))} />
    <Table title="Persistent volume claims" headers={['Namespace', 'Claim', 'Storage class', 'Used GiB', 'Capacity GiB', 'Full', 'Used by pod', 'Stored on']}
      rows={data.volumes.map(v => ({ key: v.namespace + '/' + v.claim, cells: [v.namespace, v.claim, v.storageClass,
        v.usedGiB, v.capacityGiB, percent(v.fullPct), list(v.pods), list(v.backing.map(b =>
          b.node + ' · ' + (b.disk || 'disk not resolved') + (b.mount ? ' (mount ' + b.mount + ')' : '')))] }))} />
    {data.volumeCount > data.volumes.length && <p>Showing {data.volumes.length} of {data.volumeCount} volumes.</p>}
    <Table title="Top pods" headers={['Namespace', 'Pod', 'Volumes', 'Devices', 'Disk IOPS', 'Disk MB/s', 'Network in MB/s', 'Network out MB/s']}
      rows={data.pods.map(p => ({ key: p.namespace + '/' + p.pod, cells: [p.namespace, p.pod, list(p.volumes), list(p.devices),
        p.diskIops, p.diskMBps, p.netInMBps, p.netOutMBps] }))} />
  </>
}

export default function Storage() {
  const [cluster, setCluster] = useState<Cluster>('downstream')
  const query = useQuery({
    queryKey: ['storage', cluster],
    queryFn: () => getJson<StorageReport>('/api/storage', { cluster }),
  })
  return <section className="panel">
    <h2>Storage and network</h2><div className="controls"><label>Cluster <select value={cluster} onChange={e => setCluster(e.target.value as Cluster)}>
      <option value="downstream">GPU cluster (downstream)</option>
      <option value="upstream">Control plane (upstream)</option>
    </select></label></div>
    {query.isPending && <p>Loading storage metrics…</p>}
    {query.isError && <p className="error" role="alert">{query.error.message}</p>}
    {query.data && <Report data={query.data} />}
    <DiskHealth cluster={cluster} />
  </section>
}
