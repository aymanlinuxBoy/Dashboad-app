import { createContext, useContext } from 'react'

// Older servers omit flags for enabled providers.
export type ProviderFlags = { runaiEnabled?: boolean; gpuEnabled?: boolean; availabilityEnabled?: boolean }

export function capabilities(flags: ProviderFlags) {
  return {
    runai: flags.runaiEnabled !== false,
    gpu: flags.gpuEnabled !== false,
    availability: flags.availabilityEnabled !== false,
  }
}

export const CapabilityContext = createContext(capabilities({}))

export function useCapabilities() {
  return useContext(CapabilityContext)
}

export function panelEnabled(id: string, flags: ReturnType<typeof capabilities>) {
  switch (id) {
    case 'runai': return flags.runai
    case 'gpu': return flags.gpu
    case 'availability':
    case 'availability-downstream': return flags.availability
    default: return true
  }
}
