import { useQuery } from '@tanstack/react-query'
import { getJson } from './api'

type Nic = {
  node: string; device: string; up: boolean | null; carrier: boolean | null; speedMbps: number | null
  rxMbps: number | null; txMbps: number | null; errors5m: number | null; drops5m: number | null
}
type Bond = { node: string; bond: string | null; slaves: number | null; activeSlaves: number | null }
type Latency = { node: string; target: string; reachable: boolean | null; rttMs: number | null }
type NetworkReport = {
  generatedAt: string
  nics: Nic[]
  bonds: Bond[]
  latency: Latency[]
  errors: Record<string, string>
}

const yesNo = (value: boolean | null) => value == null ? '—' : value ? 'Yes' : 'No'
const upDown = (value: boolean | null) => value == null ? '—' : value ? 'Up' : 'Down'
const text = (value: number | string | null) => value ?? '—'

function Table({ title, headers, rows, empty }: {
  title: string
  headers: string[]
  rows: { key: string; cells: (number | string | null)[] }[]
  empty: string
}) {
  return <section>
    <h3>{title}</h3>
    {rows.length === 0 ? <p>{empty}</p> :
      <div className="table-wrap"><table aria-label={title}>
        <thead><tr>{headers.map(h => <th key={h} scope="col">{h}</th>)}</tr></thead>
        <tbody>{rows.map(row => <tr key={row.key}>
          {row.cells.map((cell, i) => <td key={headers[i]}>{text(cell)}</td>)}
        </tr>)}</tbody>
      </table></div>}
  </section>
}

export default function NodeNetwork() {
  const query = useQuery({
    queryKey: ['node-network'],
    queryFn: () => getJson<NetworkReport>('/api/node-network'),
    refetchInterval: 30_000,
  })

  return <section className="panel">
    <h2>Node network</h2>
    <p>Downstream (GPU) nodes, from Prometheus. Throughput is the 5-minute average.</p>
    {query.isPending && <p>Loading node network metrics…</p>}
    {query.isError && <p className="error" role="alert">{query.error.message}</p>}
    {query.data && <>
      <p>Refreshed {new Date(query.data.generatedAt).toLocaleString()}</p>
      {Object.entries(query.data.errors).map(([source, message]) =>
        <p role="status" key={source}>{source}: {message}</p>)}

      <Table title="Latency (ICMP)" headers={['Node', 'Target', 'Reachable', 'Round trip (ms)']}
        empty="No latency probes reported. Check the blackbox exporter and the node-latency Probes."
        rows={query.data.latency.map(l => ({ key: l.node, cells: [l.node, l.target, yesNo(l.reachable), l.rttMs] }))} />

      <Table title="NIC status and throughput"
        headers={['Node', 'Interface', 'Link', 'Carrier', 'Speed (Mb/s)', 'In (Mb/s)', 'Out (Mb/s)', 'Errors (5m)', 'Drops (5m)']}
        empty="No physical NICs reported."
        rows={query.data.nics.map(n => ({ key: n.node + '/' + n.device, cells: [n.node, n.device, upDown(n.up),
          yesNo(n.carrier), n.speedMbps ?? 'unknown', n.rxMbps, n.txMbps, n.errors5m, n.drops5m] }))} />

      <Table title="Bonds" headers={['Node', 'Bond', 'Slaves', 'Active slaves']}
        empty="No bond interfaces on these nodes."
        rows={query.data.bonds.map(b => ({ key: b.node + '/' + b.bond, cells: [b.node, b.bond, b.slaves, b.activeSlaves] }))} />
    </>}
  </section>
}
