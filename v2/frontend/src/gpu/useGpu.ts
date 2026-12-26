import { useQuery } from '@tanstack/react-query'
import { useCapabilities } from '../capabilities'
import { getJson } from '../api'

type Device = {
  node: string | null
  gpu: string | null
  model: string | null
  utilPct: number | null
  fbUsedMiB: number | null
  fbFreeMiB: number | null
  namespace: string | null
  pod: string | null
}

type GpuReport = {
  updatedAt: string
  devices: Device[]
  avgUtilPct: number | null
  errors: Record<string, string>
}

export function useGpu() {
  const enabled = useCapabilities().gpu
  return useQuery({
    queryKey: ['gpu'],
    queryFn: () => getJson<GpuReport>('/api/gpu'),
    enabled,
    staleTime: 25_000,
  })
}
