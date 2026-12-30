import { createContext, useContext } from 'react'
import type { Cluster } from './api'

type EnvironmentInfo = {
  id: string
  name: string
  clusters: Record<Cluster, string>
  defaultCluster?: Cluster
}

// Older servers omit flags for enabled providers.
export type RegisteredTarget = { platform: string; capabilities: string[]; environment: string }

export function isExporter(target?: RegisteredTarget) {
  return target?.platform === 'Slurm' || target?.platform === 'Bare metal'
}

export type ProviderFlags = {
  registrationEnabled?: boolean
  targets?: Record<Cluster, RegisteredTarget>
  keycloakEnabled?: boolean
  role?: 'read' | 'write' | 'admin'
  clusterRoles?: Record<Cluster, 'read' | 'write'>
  runaiEnabled?: boolean
  gpuEnabled?: boolean
  availabilityEnabled?: boolean
  logsEnabled?: boolean
  alertmanagerEnabled?: boolean
  environment?: EnvironmentInfo
  gpuClusters?: Cluster[]
  terminalEnabled?: boolean
  rulesEnabled?: boolean
  ruleClusters?: Cluster[]
}

export function capabilities(flags: ProviderFlags, selected?: Cluster, selectCluster?: (id: Cluster) => void, refreshRegistry?: () => Promise<void>) {
  const environment = flags.environment
  const clusters = environment ? Object.keys(environment.clusters) : ['downstream', 'upstream']
  const dynamic = environment?.defaultCluster !== undefined
  const defaultCluster = environment?.defaultCluster ?? 'downstream'
  const cluster = selected && clusters.includes(selected) ? selected : defaultCluster
  const targets = flags.targets ?? {}
  const target = Object.hasOwn(targets, cluster) ? targets[cluster] : undefined
  const exporter = isExporter(target)
  const prometheus = !target || exporter || target.capabilities.includes('Prometheus')
  const primary = !target && cluster === defaultCluster
  const role = flags.clusterRoles?.[cluster] ?? flags.role ?? (flags.keycloakEnabled ? 'read' : 'admin')
  const admin = role === 'admin'
  return {
    environment, clusters, cluster, defaultCluster, dynamic, selectCluster,
    target, targets, exporter, prometheus, refreshRegistry,
    registration: admin && !!flags.registrationEnabled,
    role, admin, scoped: !!flags.clusterRoles, administration: admin && !!flags.keycloakEnabled,
    localPicker: !dynamic && clusters.length > 1,
    terminal: !target && admin && flags.terminalEnabled !== false,
    rules: (admin || role === 'write') && (flags.ruleClusters?.includes(cluster) ?? flags.rulesEnabled !== false),
    logs: !target && flags.logsEnabled !== false,
    alertmanager: primary && flags.alertmanagerEnabled !== false,
    runai: primary && flags.runaiEnabled !== false,
    gpu: flags.gpuClusters?.includes(cluster) ?? flags.gpuEnabled !== false,
    availability: !exporter && prometheus && flags.availabilityEnabled !== false,
  }
}

export const CapabilityContext = createContext(capabilities({}))

export function useCapabilities() {
  return useContext(CapabilityContext)
}

export function panelEnabled(id: string, flags: ReturnType<typeof capabilities>) {
  if (id === 'slurm-jobs' || id === 'slurm-partitions') {
    return flags.target?.platform === 'Slurm' && flags.target.capabilities.includes(id === 'slurm-jobs' ? 'Jobs' : 'Partitions')
  }
  if (flags.exporter && ['pods', 'kubernetes', 'alert-rules', 'availability', 'logs', 'runai'].includes(id)) return false
  if (!flags.prometheus && ['storage', 'network', 'promql'].includes(id)) return false
  if (flags.exporter && ['nodes', 'storage', 'network', 'gpu'].includes(id)) {
    const capability = id === 'gpu' ? 'DCGM' : id[0].toUpperCase() + id.slice(1)
    return !!flags.target?.capabilities.includes(capability)
  }
  switch (id) {
    case 'logs': return flags.logs
    case 'datasources': return flags.admin
    case 'status': return !flags.scoped
    case 'runai': return flags.runai
    case 'gpu': return flags.gpu
    case 'availability': return flags.availability
    case 'availability-downstream': return !flags.dynamic && flags.availability
    case 'terminal':
    case 'pod-shell': return flags.terminal
    case 'alert-rules': return flags.rules
    default: return true
  }
}
