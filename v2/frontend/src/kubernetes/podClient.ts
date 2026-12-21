import { getJson, type Cluster } from '../api'

export type PodTarget = { cluster: Cluster; namespace: string; pod: string; uid?: string }
export function inspect<T>(target: PodTarget, section: 'details' | 'metrics' | 'events') {
  const { cluster, namespace, pod: name, uid = '' } = target
  return getJson<T>('/api/pod-inspect', { cluster, namespace, name, uid, section })
}
