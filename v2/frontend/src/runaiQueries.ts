import { createContext, useContext } from 'react'
import { useQuery } from '@tanstack/react-query'
import { getJson } from './api'
import type { ProjectQuota, Series } from './OverviewCharts'

// Servers predating the optional provider flag always require Run:ai.
export const RunaiEnabled = createContext(true)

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

export function useMetrics() {
  const enabled = useContext(RunaiEnabled)
  return useQuery({ queryKey: ['metrics'], queryFn: () => getJson<Metrics>('/api/metrics'), enabled, staleTime: 25_000 })
}

export function useWorkloads() {
  const enabled = useContext(RunaiEnabled)
  return useQuery({
    queryKey: ['workloads'], queryFn: () => getJson<{ workloads: Workload[] }>('/api/workloads'),
    enabled, staleTime: 25_000,
  })
}
