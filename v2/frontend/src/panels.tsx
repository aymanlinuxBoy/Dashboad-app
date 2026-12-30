import PlatformMetrics, { ExporterMetrics } from './overview/PlatformMetrics'
import type { OpenPod } from './kubernetes/snapshot'
import { Suspense, type ReactNode } from 'react'
import Overview from './overview/Overview'
import { KubectlTerminal, PodShell } from './terminal/TerminalPanels'
import {
  AlertRules, Availability, DataSources, GpuMetrics, KubernetesResources, Logs, NodeNetwork,
  Nodes, Pods, PromQL, RunaiMonitor, Storage, SystemStatus,
} from './LazyPanels'

export type PanelId = 'slurm-jobs' | 'slurm-partitions' | 'pods' | 'overview' | 'nodes' | 'gpu' | 'kubernetes' | 'storage' | 'availability' | 'logs' | 'status'
  | 'promql' | 'datasources' | 'availability-downstream' | 'network' | 'alert-rules' | 'terminal' | 'pod-shell' | 'runai'

// The panels a tab can contain. Each one is a built-in component, so a custom tab can only show
// what the dashboard already knows how to show. It cannot add its own queries.
export const PANELS: Record<PanelId, { label: string; render: (openPod: OpenPod) => ReactNode }> = {
  overview: { label: 'Overview', render: (openPod) => <PlatformMetrics view="overview"><Overview onPod={openPod} /></PlatformMetrics> },
  'slurm-jobs': { label: 'Job metrics', render: () => <ExporterMetrics view="jobs"/> },
  'slurm-partitions': { label: 'Partitions', render: () => <ExporterMetrics view="partitions"/> },
  pods: { label: 'Pods', render: onPod => <Pods onPod={onPod} /> },
  nodes: { label: 'Nodes', render: () => <PlatformMetrics view="nodes"><Nodes /></PlatformMetrics> },
  gpu: { label: 'GPU metrics', render: () => <PlatformMetrics view="gpu"><GpuMetrics /></PlatformMetrics> },
  kubernetes: { label: 'Kubernetes resources', render: onPod => <KubernetesResources onPod={onPod} /> },
  storage: { label: 'Storage', render: () => <PlatformMetrics view="storage"><Storage /></PlatformMetrics> },
  network: { label: 'Node network', render: () => <PlatformMetrics view="network"><NodeNetwork /></PlatformMetrics> },
  'alert-rules': { label: 'Alert rules', render: () => <AlertRules /> },
  availability: { label: 'Availability', render: () => <Availability /> },
  logs: { label: 'Logs', render: () => <Logs /> },
  status: { label: 'System status', render: () => <SystemStatus /> },
  promql: { label: 'PromQL query', render: () => <PromQL /> },
  datasources: { label: 'Data sources', render: () => <DataSources /> },
  terminal: { label: 'Terminal', render: () => <Suspense fallback={<p>Loading terminal…</p>}><KubectlTerminal /></Suspense> },
  'pod-shell': { label: 'Pod shell (POC)', render: () => <Suspense fallback={<p>Loading shell…</p>}><PodShell /></Suspense> },
  'availability-downstream': { label: 'Node availability (downstream only)',
    render: () => <Availability clusters={['downstream']} /> },
  runai: { label: 'Run:ai', render: () => <RunaiMonitor /> },
}

// The order of the built-in tabs, and the order panels appear in the editor.
export const PANEL_IDS = Object.keys(PANELS) as PanelId[]

export function isPanelId(value: unknown): value is PanelId {
  return typeof value === 'string' && Object.prototype.hasOwnProperty.call(PANELS, value)
}
