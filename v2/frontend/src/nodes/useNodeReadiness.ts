import { useSnapshot } from '../kubernetes/snapshot'
import { readiness } from './nodeInventory'

export function useNodeReadiness() {
  const snapshot = useSnapshot('downstream')
  const statuses = new Map(snapshot.data?.nodes.map(node => [node.name, readiness(node)]))
  function statusFor(name: string) {
    if (snapshot.isPending) return 'Loading…'
    if (snapshot.isError || snapshot.data?.errors.nodes) return 'Unknown'
    return statuses.get(name) ?? 'Unknown'
  }
  return { snapshot, statusFor }
}
