import { lazy } from 'react'

// The login form and Overview are eager. Other screens load when opened.
export const Pods = lazy(() => import('./kubernetes/Pods'))
export const KubernetesResources = lazy(() => import('./kubernetes/KubernetesResources'))
export const Nodes = lazy(() => import('./nodes/Nodes'))
export const Logs = lazy(() => import('./Logs'))
export const GpuMetrics = lazy(() => import('./gpu/GpuMetrics'))
export const Storage = lazy(() => import('./storage/Storage'))
export const NodeNetwork = lazy(() => import('./nodes/NodeNetwork'))
export const AlertRules = lazy(() => import('./AlertRules'))
export const Availability = lazy(() => import('./availability/Availability'))
export const SystemStatus = lazy(() => import('./SystemStatus'))
export const PromQL = lazy(() => import('./promql/PromQL'))
export const DataSources = lazy(() => import('./promql/DataSources'))
export const RunaiMonitor = lazy(() => import('./runai/RunaiMonitor'))
