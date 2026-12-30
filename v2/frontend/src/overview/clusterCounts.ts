import type { Snapshot } from '../kubernetes/snapshot'

export function clusterCounts(snapshot?: Snapshot) {
  const nodes = snapshot?.errors.nodes ? undefined : snapshot?.nodes
  return {
    pods: snapshot?.errors.pods ? undefined : snapshot?.allPods?.length,
    nodes: nodes?.length,
    ready: nodes?.filter(node => node.ready).length,
    gpus: nodes?.reduce((total, node) => total + node.gpus, 0),
  }
}

// A missing field on any cluster makes only that total unknown.
export function clusterTotals(rows: ReturnType<typeof clusterCounts>[]) {
  function sum(key: keyof ReturnType<typeof clusterCounts>) {
    let total = 0
    for (const row of rows) {
      const value = row[key]
      if (value == null) return undefined
      total += value
    }
    return total
  }
  return { pods: sum('pods'), nodes: sum('nodes'), ready: sum('ready'), gpus: sum('gpus') }
}
