import type { RegisteredTarget } from './capabilities'

export function userPage<T extends { username: string; role: string; enabled: boolean }>(
  users: T[], search: string, role: string, status: string, page: number, pageSize: number,
) {
  const term = search.trim().toLowerCase()
  const matches = users.filter(user => user.username.toLowerCase().includes(term) &&
    (!role || role === user.role) && (!status || user.enabled === (status === 'active')))
  const total = matches.length
  // An account can disappear from the last page when its status changes.
  const start = Math.max(0, Math.min(page, Math.ceil(total / pageSize) - 1)) * pageSize
  return { total, start, rows: matches.slice(start, start + pageSize) }
}

type Environment = { name: string; id: string; location: string | null; clusters: Record<string, string> }

export function matchingEnvironments(
  environments: Environment[], targets: Record<string, RegisteredTarget>, search: string, location: string,
) {
  const term = search.trim().toLowerCase()
  return environments.flatMap(env => {
    if (location && env.location !== location) return []
    const clusters = Object.entries(env.clusters).filter(([id, name]) =>
      [env.name, env.id, env.location, name, id, targets[id]?.platform ?? 'Kubernetes']
        .some(field => field?.toLowerCase().includes(term)))
    return clusters.length ? [{ env, clusters }] : []
  })
}
