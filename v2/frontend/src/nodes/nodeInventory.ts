import type { NodeInfo, Snapshot } from '../kubernetes/snapshot'

export function readiness(node: Pick<NodeInfo, 'readyCondition' | 'ready'>) {
  // Older snapshots only report the Ready boolean.
  const condition = node.readyCondition ?? (node.ready ? 'True' : 'False')
  return condition === 'True' ? 'Ready' : condition === 'False' ? 'NotReady' : 'Unknown'
}

// Each collection in a snapshot can fail independently. A failed pod list, for
// example, returns zero counts even when pods are running on the node.
export function nodeInventory(snapshot: Pick<Snapshot, 'nodes' | 'errors'>) {
  const { nodes, errors } = snapshot
  if (errors.nodes) return undefined
  return nodes.map(node => ({
    ...node,
    readiness: readiness(node),
    cpuPct: errors.nodeMetrics ? null : node.cpuPct,
    memPct: errors.nodeMetrics ? null : node.memPct,
    pods: errors.pods ? null : node.pods,
  }))
}
