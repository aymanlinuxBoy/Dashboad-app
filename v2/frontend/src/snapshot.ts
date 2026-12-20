import { useQuery } from '@tanstack/react-query'
import { getJson, type Cluster } from './api'

export type PodView = 'details' | 'metrics' | 'spec' | 'environment' | 'logs' | 'events'
export type OpenPod = (namespace: string, pod: string, cluster?: Cluster, view?: PodView, uid?: string) => void
export type NodeInfo = {
  name: string; roles: string[]; ready: boolean; readyCondition?: string
  cpuPct: number | null; memPct: number | null; pods: number; maxPods: number
}
type PodInfo = { name: string; namespace: string; phase: string | null; node: string | null; restarts: number }
type Snapshot = {
  nodes: NodeInfo[]; context: string; updatedAt: string; errors: Record<string, string>
  pods: { workloadId: string; namespace: string; name: string }[]
  allPods: PodInfo[]
}

export function useSnapshot(cluster: Cluster) {
  return useQuery({
    queryKey: ['kubernetes', cluster],
    queryFn: () => getJson<Snapshot>('/api/kubernetes', { cluster }),
    staleTime: 20_000,
  })
}
