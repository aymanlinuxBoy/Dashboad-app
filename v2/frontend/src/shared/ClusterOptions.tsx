import { useCapabilities } from '../capabilities'

// Option values are public routing IDs. Contexts stay on the server.
export default function ClusterOptions({ compute = 'GPU cluster (downstream)', management = 'Control plane (upstream)' }: {
  compute?: string
  management?: string
}) {
  const { environment, clusters, targets } = useCapabilities()
  return clusters.map(key => <option key={key} value={key}>
    {targets[key]?.environment && targets[key].environment + ' / '}{environment?.clusters[key] ?? (key === 'downstream' ? compute : management)}
  </option>)
}
