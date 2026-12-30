import { queryOptions, useQuery } from '@tanstack/react-query'
import { getJson, type Cluster } from '../api'

export type PodView = 'details' | 'metrics' | 'spec' | 'environment' | 'logs' | 'events'
export type OpenPod = (namespace: string, pod: string, cluster?: Cluster, view?: PodView, uid?: string) => void
export type NodeInfo = {
  name: string; roles: string[]; ready: boolean; readyCondition?: string
  cpuPct: number | null; memPct: number | null; pods: number; maxPods: number
  gpus: number; gpuProduct: string | null
}
type PodInfo = { name: string; namespace: string; phase: string | null; node: string | null; restarts: number }
export type Snapshot = {
  nodes: NodeInfo[]; context: string; updatedAt: string; errors: Record<string, string>
  pods: { workloadId: string | null; namespace: string; name: string; node: string | null; gpuRequest: number }[]
  allPods: PodInfo[]
}

export function snapshotOptions(cluster: Cluster) {
  return queryOptions({
    queryKey: ['kubernetes', cluster],
    queryFn: ({ signal }) => getJson<Snapshot>('/api/kubernetes', { cluster }, signal),
    staleTime: 20_000,
  })
}

export function useSnapshot(cluster: Cluster, enabled = true) {
  return useQuery({ ...snapshotOptions(cluster), enabled })
}
