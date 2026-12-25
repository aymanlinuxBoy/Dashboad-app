import { useQuery } from '@tanstack/react-query'
import { getJson, type Cluster, type WorkloadHealth } from '../api'

export function useWorkloadHealth(cluster: Cluster, enabled = true) {
  return useQuery({
    queryKey: ['workloads-health', cluster],
    enabled,
    queryFn: () => getJson<WorkloadHealth>('/api/workloads-health', { cluster }),
  })
}
