import Pods from './Pods'
import type { OpenPod } from './snapshot'
import { Suspense, type ReactNode } from 'react'
import KubernetesResources from './kubernetes/KubernetesResources'
import { Overview, Nodes } from './ClusterMetrics'
import Logs from './Logs'
import GpuMetrics from './GpuMetrics'
import Storage from './Storage'
import NodeNetwork from './NodeNetwork'
import AlertRules from './AlertRules'
import Availability from './Availability'
import SystemStatus from './SystemStatus'
import PromQL from './PromQL'
import DataSources from './DataSources'
import { KubectlTerminal, PodShell } from './TerminalPanels'
import RunaiMonitor from './RunaiMonitor'

export type PanelId = 'pods' | 'overview' | 'nodes' | 'gpu' | 'kubernetes' | 'storage' | 'availability' | 'logs' | 'status'
  | 'promql' | 'datasources' | 'availability-downstream' | 'network' | 'alert-rules' | 'terminal' | 'pod-shell' | 'runai'

// The panels a tab can contain. Each one is a built-in component, so a custom tab can only show
// what the dashboard already knows how to show. It cannot add its own queries.
export const PANELS: Record<PanelId, { label: string; render: (openPod: OpenPod) => ReactNode }> = {
  overview: { label: 'Overview', render: (openPod) => <Overview onPod={openPod} /> },
  pods: { label: 'Pods', render: onPod => <Pods onPod={onPod} /> },
  nodes: { label: 'Nodes', render: () => <Nodes /> },
  gpu: { label: 'GPU metrics', render: () => <GpuMetrics /> },
  kubernetes: { label: 'Kubernetes resources', render: onPod => <KubernetesResources onPod={onPod} /> },
  storage: { label: 'Storage', render: () => <Storage /> },
  network: { label: 'Node network', render: () => <NodeNetwork /> },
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
