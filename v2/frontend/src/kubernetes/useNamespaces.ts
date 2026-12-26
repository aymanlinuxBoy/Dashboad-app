import { useQuery } from '@tanstack/react-query'
import { getJson, type Cluster, type NamespaceResponse } from '../api'

export function useNamespaces(cluster: Cluster, enabled = true) {
  return useQuery({
    enabled,
    queryKey: ['namespaces', cluster],
    queryFn: ({ signal }) => getJson<NamespaceResponse>('/api/namespaces', { cluster }, signal),
    staleTime: 30_000,
  })
}
