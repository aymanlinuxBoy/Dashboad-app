import { MetricsSection } from '../shared/MetricsTable'
import { useQuery } from '@tanstack/react-query'
import { getJson, type Cluster } from '../api'

type DiskHealthReport = {
  generatedAt: string
  filesystems: { node: string; mount: string | null; fstype: string | null; usedPct: number | null;
    inodesUsedPct: number | null; freeGiB: number | null; sizeGiB: number | null }[]
  devices: { node: string; device: string | null; readLatencyMs: number | null; writeLatencyMs: number | null;
    queueDepth: number | null; ioInFlight: number | null }[]
  cpuIowait: { node: string; iowaitPct: number | null }[]
  unavailable: { name: string; reason: string }[]
  errors: Record<string, string>
}

const pct = (value: number | null) => value == null ? '—' : value + '%'

export default function DiskHealth({ cluster }: { cluster: Cluster }) {
  const query = useQuery({
    queryKey: ['disk-health', cluster],
    queryFn: () => getJson<DiskHealthReport>('/api/disk-health', { cluster }),
    refetchInterval: 30_000,
  })

  return <section>
    <h2>Disk health</h2>
    {query.isPending && <p>Loading disk health metrics…</p>}
    {query.isError && <p className="error" role="alert">{query.error.message}</p>}
    {query.data && <>
      <p>Refreshed {new Date(query.data.generatedAt).toLocaleString()} · latency and queue depth use 5-minute averages</p>
      {Object.entries(query.data.errors).map(([source, message]) =>
        <p role="status" key={source}>{source}: {message}</p>)}

      <MetricsSection title="Filesystem space and inodes"
        headers={['Node', 'Mount', 'Type', 'Space used', 'Free (GiB)', 'Size (GiB)', 'Inodes used']}
        empty="No real filesystems reported."
        rows={query.data.filesystems.map(f => ({ key: f.node + '/' + f.mount, cells: [f.node, f.mount, f.fstype,
          pct(f.usedPct), f.freeGiB, f.sizeGiB, pct(f.inodesUsedPct)] }))} />

      <MetricsSection title="Disk latency and queue depth"
        headers={['Node', 'Device', 'Read latency (ms)', 'Write latency (ms)', 'Queue depth', 'I/O in flight']}
        empty="No disks reported."
        rows={query.data.devices.map(d => ({ key: d.node + '/' + d.device, cells: [d.node, d.device,
          d.readLatencyMs, d.writeLatencyMs, d.queueDepth, d.ioInFlight] }))} />

      <MetricsSection title="CPU iowait" headers={['Node', 'iowait (% of CPU time)']}
        empty="No CPU iowait reported."
        rows={query.data.cpuIowait.map(c => ({ key: c.node, cells: [c.node, pct(c.iowaitPct)] }))} />

      <section>
        <h3>Not available</h3>
        <ul>{query.data.unavailable.map(u => <li key={u.name}><strong>{u.name}:</strong> {u.reason}</li>)}</ul>
      </section>
    </>}
  </section>
}
