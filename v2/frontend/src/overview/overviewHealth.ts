import type { WorkloadHealth } from '../api'
import type { Workload } from '../runai/runaiQueries'

type HealthInputs = {
  notReady?: { name: string }[]
  unknown?: { name: string }[]
  records?: Workload[]
  health?: WorkloadHealth
  nodesFailed: boolean
  workloadsFailed: boolean
  healthFailed: boolean
}

export function overviewHealth({ notReady, unknown, records, health, nodesFailed, workloadsFailed, healthFailed }: HealthInputs) {
  type Finding = { namespace: string; pod: string; severity: string; reason: string }
  const failures: { resource: string; reason: string; findings?: Finding[] }[] = []
  const warnings: typeof failures = []
  const coverage: string[] = []
  for (const node of notReady ?? []) failures.push({ resource: node.name, reason: 'Kubernetes node is NotReady' })
  for (const node of unknown ?? []) warnings.push({ resource: node.name, reason: 'Kubernetes readiness unknown' })
  if (nodesFailed) coverage.push('Kubernetes node readiness')
  if (workloadsFailed) coverage.push('Run:ai workload status')
  else for (const w of records ?? []) {
    if (w.phase === 'Failed') failures.push({ resource: w.projectName + '/' + w.name, reason: 'Run:ai workload failed' })
  }
  if (healthFailed) coverage.push('Kubernetes workload health')
  else if (health) {
    const h = health
    if (h.configError) coverage.push(h.configError)
    if (h.notFound.length) coverage.push('Missing configured namespaces (' + h.notFound.length + '): ' + h.notFound.join(', '))
    for (const [source, message] of Object.entries(h.errors)) coverage.push(source + ': ' + message)
    const affected = new Map<string, { critical: boolean; summary: string; findings: Finding[] }>()
    for (const w of h.workloads) {
      const stalled = w.rollout === 'stalled'
      if (!stalled && w.current >= w.desired) continue
      const resource = w.namespace + '/' + w.name + ' (' + w.kind + ')'
      const replicas = w.current + ' of ' + w.desired + ' replicas ready'
      affected.set(resource, { critical: stalled || w.current === 0,
        summary: stalled ? 'Rollout stalled · ' + replicas : replicas, findings: [] })
    }
    for (const p of h.warnings) {
      if (p.severity !== 'critical' && p.severity !== 'warning') continue
      const resource = p.namespace + '/' + p.workload + ' (' + p.kind + ')'
      const group = affected.get(resource) ?? { critical: false, summary: '', findings: [] }
      if (p.severity === 'critical') group.critical = true
      group.findings.push({ namespace: p.namespace, pod: p.pod, severity: p.severity, reason: p.reasons.join(', ') })
      affected.set(resource, group)
    }
    for (const [resource, group] of affected) {
      const items = group.critical ? failures : warnings
      items.push({ resource, reason: group.summary, findings: group.findings })
    }
  }
  return { failures, warnings, coverage }
}
