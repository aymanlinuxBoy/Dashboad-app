import type { ProjectQuota } from '../OverviewCharts'
import type { Metrics, Workload } from '../runaiQueries'
import type { NodeInfo, Snapshot } from '../snapshot'

type RunaiNode = NonNullable<Metrics['sections']['gpuNodes']>['nodes'][number]
type Pod = Snapshot['pods'][number]
type Project = {
  name: string
  quota?: ProjectQuota
  running: number
  pending: number
  total: number
  gpuWorkloads: number
}
type Sources = {
  records?: Workload[]
  quota?: Record<string, ProjectQuota>
  pods?: Pod[]
  allPods?: Snapshot['allPods']
  kubeNodes?: NodeInfo[]
  runaiNodes?: RunaiNode[]
}

function gpuHosts(kube?: NodeInfo[], runai?: RunaiNode[]) {
  if (!kube && !runai) return undefined
  const hosts = new Map<string, { name: string; kube?: NodeInfo; runai?: RunaiNode }>()
  for (const node of kube ?? []) hosts.set(node.name, { name: node.name, kube: node })
  for (const node of runai ?? []) {
    hosts.set(node.name, { ...hosts.get(node.name), name: node.name, runai: node })
  }
  return [...hosts.values()].filter(n => (n.kube?.gpus ?? 0) > 0 || (n.runai?.gpuCount ?? 0) > 0)
    .sort((a, b) => a.name.localeCompare(b.name))
}

const priority = (phase: string) => phase === 'Running' ? 0 : phase === 'Pending' ? 1 : 2

export function clusterInventory({ records, quota, pods, allPods, kubeNodes, runaiNodes }: Sources) {
  const byWorkload = new Map<string, Pod[]>()
  for (const pod of pods ?? []) {
    if (!pod.workloadId) continue
    const linked = byWorkload.get(pod.workloadId) ?? []
    linked.push(pod)
    byWorkload.set(pod.workloadId, linked)
  }

  const projects = new Map<string, Project>()
  function project(name: string) {
    const row = projects.get(name) ?? { name, quota: quota?.[name], total: 0, running: 0, pending: 0, gpuWorkloads: 0 }
    projects.set(name, row)
    return row
  }
  for (const name of Object.keys(quota ?? {})) project(name)

  // A workload may request a fraction of a GPU, span many pods, or have no pod yet.
  // Count it once, and keep historical jobs when their pods have gone away.
  const jobs = records?.flatMap(workload => {
    const row = project(workload.projectName)
    row.total++
    if (workload.phase === 'Running') row.running++
    if (workload.phase === 'Pending') row.pending++
    const linked = byWorkload.get(workload.id) ?? []
    if (!(Number(workload.gpuRequested) > 0 || linked.some(p => p.gpuRequest > 0))) return []
    row.gpuWorkloads++
    return [{ ...workload, pods: linked }]
  }).sort((a, b) => priority(a.phase) - priority(b.phase) || a.name.localeCompare(b.name))

  return {
    jobs, nodes: gpuHosts(kubeNodes, runaiNodes), allPods, byWorkload,
    projects: quota || records ? [...projects.values()].sort((a, b) => a.name.localeCompare(b.name)) : undefined,
  }
}

export type Inventory = ReturnType<typeof clusterInventory>
export type View = 'jobs' | 'nodes' | 'projects' | 'allPods'
