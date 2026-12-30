import type { Cluster } from '../api'
import type { NodeInfo, Snapshot } from '../kubernetes/snapshot'
import { readiness as nodeReadiness } from '../nodes/nodeInventory.ts'

type NodeTotals = {
  node: string
  instance: string | null
  uptimePct: number | null
  uptimeSeconds: number
  downtimeSeconds: number
  noDataSeconds: number
  reboots: number
}

export type Report = {
  updatedAt: string
  window: { start: string; end: string; days: number }
  warning: string | null
  errors: Record<string, string>
  nodes: NodeTotals[]
}

// Only the fields this view needs from GET /api/kubernetes.
type KubeSnapshot = Pick<Snapshot, 'updatedAt' | 'errors'> & {
  nodes: Pick<NodeInfo, 'name' | 'ready' | 'readyCondition'>[]
}

export function duration(seconds: number) {
  const minutes = Math.round(seconds / 60)
  return Math.floor(minutes / 60) + ' h ' + minutes % 60 + ' m'
}

// The ring shows observed time, with a solid red override for a node that is down now.
export function nodeRingUp(node: NodeTotals, down: boolean) {
  if (down) return 0
  const observed = node.uptimeSeconds + node.downtimeSeconds
  return observed ? 100 * node.uptimeSeconds / observed : null
}

export function summarizeCluster(cluster: Cluster, data: Report | undefined, kube: KubeSnapshot | undefined,
  error?: string, kubeError?: string, label?: string) {
  const title = label ?? (cluster === 'downstream' ? 'GPU cluster (downstream)' : 'Control plane (upstream)')
  const statusError = kubeError || kube?.errors?.nodes
  // React Query can retain the previous snapshot when a refresh fails.
  const readiness = new Map<string, ReturnType<typeof nodeReadiness>>()
  const notReady = new Set<string>()
  if (kube && !statusError) {
    for (const node of kube.nodes) {
      const state = nodeReadiness(node)
      readiness.set(node.name, state)
      if (state === 'NotReady') notReady.add(node.name)
    }
  }

  // Cluster totals, over observed time only (the same basis as the uptime percentage).
  const totals = (data?.nodes ?? []).reduce((acc, n) => ({
    up: acc.up + n.uptimeSeconds, down: acc.down + n.downtimeSeconds, noData: acc.noData + n.noDataSeconds,
  }), { up: 0, down: 0, noData: 0 })
  const observedSeconds = totals.up + totals.down
  const clusterUp = observedSeconds ? 100 * totals.up / observedSeconds : null
  const reboots = data?.nodes.reduce((sum, n) => sum + n.reboots, 0) ?? 0

  return { cluster, title, data, error, statusError, readiness, notReady, statusAt: statusError ? undefined : kube?.updatedAt,
    totals, clusterUp, reboots }
}

export type ClusterReport = ReturnType<typeof summarizeCluster>
