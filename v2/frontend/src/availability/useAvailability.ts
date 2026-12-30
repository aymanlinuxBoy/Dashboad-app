import { useCapabilities } from '../capabilities'
import { useQueries } from '@tanstack/react-query'
import { getJson, type Cluster } from '../api'
import { snapshotOptions } from '../kubernetes/snapshot'
import { summarizeCluster, type Report } from './availabilityData'

export function useAvailability(clusters: Cluster[], days: string, level: string) {
  const { environment } = useCapabilities()
  const availability = useQueries({ queries: clusters.map(cluster => ({
    queryKey: ['availability', cluster, days, level],
    queryFn: async ({ signal }) => {
      const result = await getJson<Report | { error: string }>('/api/availability', { cluster, days, level }, signal)
      if ('error' in result) throw new Error(result.error)
      return result
    },
  })) })
  const snapshots = useQueries({ queries: clusters.map(snapshotOptions) })
  const reports = clusters.map((cluster, i) => summarizeCluster(cluster, availability[i].data,
    snapshots[i].data, availability[i].error?.message, snapshots[i].error?.message, environment?.clusters[cluster]))
  const canExport = !availability.some(q => q.isPending) && reports.some(r => r.data)
  return { reports, canExport }
}
