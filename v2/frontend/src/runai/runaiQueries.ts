import { useCapabilities } from '../capabilities'
import { useQuery } from '@tanstack/react-query'
import { getJson } from '../api'

export type Series = { t?: string | number; v: number | null }[]
export type ProjectQuota = {
  GPU_QUOTA?: Series
  GPU_ALLOCATION?: Series
  current?: { GPU_QUOTA?: number; GPU_ALLOCATION?: number }
  department?: string | null
  error?: string
}

type Value = number | null

export type Metrics = {
  updatedAt: string
  errors: Record<string, string>
  sections: {
    clusterUtilization?: { GPU_UTILIZATION?: Series }
    cluster?: { name: string; version: string }
    nodes?: Record<string, Value>
    workloads?: { IDLE_ALLOCATED_GPUS?: Value; pendingBuckets?: { bucket: string; count: Value }[] }
    projectQuota?: Record<string, ProjectQuota>
    gpuNodes?: {
      byType: { gpuType: string; nodes: number; readyNodes: number; gpus: number; gpuMemoryGiB: Value }[]
      nodes: { name: string; status: string; nodePool: string | null; gpuType: string; gpuCount: number; gpuMemoryGiB: Value }[]
    }
  }
}
export type Workload = { id: string; name: string; projectName: string; phase: string; gpuRequested: Value; runningSeconds: Value; pendingSeconds: Value }

export function useMetrics(scope: 'cluster' | 'all' = 'cluster', requested = true) {
  const { cluster, runai } = useCapabilities()
  const enabled = runai && requested
  return useQuery({
    queryKey: ['metrics', cluster, scope],
    queryFn: () => getJson<Metrics>('/api/metrics', { cluster, scope }),
    enabled, staleTime: 25_000,
  })
}

export function useWorkloads() {
  const { cluster, runai: enabled } = useCapabilities()
  return useQuery({
    queryKey: ['workloads', cluster], queryFn: () => getJson<{ workloads: Workload[] }>('/api/workloads', { cluster }),
    enabled, staleTime: 25_000,
  })
}
