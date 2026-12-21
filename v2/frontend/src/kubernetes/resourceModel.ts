export type ResourceTarget = { id: string; namespace: string; name: string }
export type Collection = { id: string; kind: string; plural: string; version: string; namespaced: boolean }
export type Resource = {
  name: string; namespace: string; uid: string | null; created: string | null
  status: string; controllerUid?: string | null; ready?: string; owners: string[]; details: Record<string, string | number>
  conditions: { type?: string; status?: string; reason?: string; lastTransitionTime?: string }[]
}
export type SortField = 'name' | 'namespace' | 'status' | 'created'

export const resourceGroups = {
  Cluster: ['nodes','namespaces','events','componentstatuses'],
  Workloads: ['pods','deployments.apps','daemonsets.apps','statefulsets.apps','replicasets.apps','jobs.batch','cronjobs.batch','replicationcontrollers','horizontalpodautoscalers.autoscaling','poddisruptionbudgets.policy'],
  Network: ['services','endpoints','endpointslices.discovery.k8s.io','ingresses.networking.k8s.io','ingressclasses.networking.k8s.io','networkpolicies.networking.k8s.io'],
  Storage: ['persistentvolumeclaims','persistentvolumes','storageclasses.storage.k8s.io','volumeattachments.storage.k8s.io','csidrivers.storage.k8s.io','csinodes.storage.k8s.io'],
  Configuration: ['configmaps','secrets','resourcequotas','limitranges','serviceaccounts'],
  Access: ['roles.rbac.authorization.k8s.io','rolebindings.rbac.authorization.k8s.io','clusterroles.rbac.authorization.k8s.io','clusterrolebindings.rbac.authorization.k8s.io']
}

export function age(created: string | null) {
  if (!created) return '—'
  const seconds = Math.max(0, (Date.now()-Date.parse(created))/1000)
  for (const [unit, size] of [['d',86400],['h',3600],['m',60],['s',1]] as const) {
    if (seconds >= size || (size === 1 && Number.isFinite(seconds))) return Math.floor(seconds/size)+unit
  }
  return '—'
}

export function label(type: Collection) {
  if (type.plural.startsWith(type.kind.toLowerCase())) return type.kind + type.plural.slice(type.kind.length)
  if (type.kind.endsWith('y') && type.plural.endsWith('ies')) return type.kind.slice(0, -1) + 'ies'
  return type.plural
}

export function sections(types: Collection[], search: string) {
  const term = search.trim().toLowerCase()
  const result = new Map<string, Collection[]>()
  const remaining = new Map(types.map(t => [t.id, t]))
  function add(group: string, t: Collection) {
    if (![group, t.id, t.kind].join(' ').toLowerCase().includes(term)) return
    if (!result.has(group)) result.set(group, [])
    result.get(group)!.push(t)
  }
  for (const [group, ids] of Object.entries(resourceGroups)) {
    for (const id of ids) {
      const t = remaining.get(id)
      if (t) add(group, t)
      remaining.delete(id)
    }
  }
  for (const t of remaining.values()) add(t.version.includes('/') ? t.version.split('/')[0] : 'Other', t)
  return result
}

export function resourceKey(item: Resource) {
  return item.uid || item.namespace + '/' + item.name
}

export function visibleResources(items: Resource[], filter: string, sort: SortField) {
  const term = filter.toLowerCase().trim()
  const matches = items.filter(item => [item.name, item.namespace, item.status, ...Object.values(item.details)]
    .join(' ').toLowerCase().includes(term))
  const direction = sort === 'created' ? -1 : 1
  return matches.sort((a, b) =>
    direction * String(a[sort] ?? '').localeCompare(String(b[sort] ?? '')) || a.name.localeCompare(b.name))
}

// A missing Workload health target must never open a different workload with a similar name.
export function selectedResource(rows: Resource[], selected: string, target: ResourceTarget | null, autoSelect = true) {
  const explicit = rows.find(item => resourceKey(item) === selected)
  if (explicit) return explicit
  // Later pages can change the first sorted item. Avoid opening a different inspector on each page.
  if (!target) return autoSelect ? rows[0] : undefined
  return rows.find(item => item.name === target.name && item.namespace === target.namespace)
}
