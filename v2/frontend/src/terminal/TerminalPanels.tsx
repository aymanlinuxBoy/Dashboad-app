import { lazy } from 'react'

// The workspace keeps session state, but only a terminal view needs xterm itself.
export const KubectlTerminal = lazy(() => import('./KubectlTerminal'))
export const PodShell = lazy(() => import('./PodShell'))
