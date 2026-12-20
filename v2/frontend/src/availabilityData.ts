import type { Cluster } from './api'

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
export type KubeSnapshot = { updatedAt: string; errors: Record<string, string>; nodes: { name: string; ready: boolean }[] }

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
  error?: string, kubeError?: string) {
  const title = cluster === 'downstream' ? 'GPU cluster (downstream)' : 'Control plane (upstream)'
  const statusError = kubeError || kube?.errors?.nodes
  const readiness = new Map(kube?.nodes.map(n => [n.name, n.ready]))
  const notReady = new Set([...readiness].filter(([, ready]) => !ready).map(([name]) => name))

  // Cluster totals, over observed time only (the same basis as the uptime percentage).
  const totals = (data?.nodes ?? []).reduce((acc, n) => ({
    up: acc.up + n.uptimeSeconds, down: acc.down + n.downtimeSeconds, noData: acc.noData + n.noDataSeconds,
  }), { up: 0, down: 0, noData: 0 })
  const observedSeconds = totals.up + totals.down
  const clusterUp = observedSeconds ? 100 * totals.up / observedSeconds : null
  const reboots = data?.nodes.reduce((sum, n) => sum + n.reboots, 0) ?? 0

  return { cluster, title, data, error, statusError, readiness, notReady, statusAt: kube?.updatedAt,
    totals, clusterUp, reboots }
}

export type ClusterReport = ReturnType<typeof summarizeCluster>
