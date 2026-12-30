// Section errors and the workload list come from separate requests.
export function warningGroups(errors: Record<string, string>, workloadError?: string, projects: Record<string, string> = {}) {
  const groups = new Map<string, string[]>()
  const entries = Object.entries(errors)
  for (const [section, message] of Object.entries(projects)) {
    if (errors[section] !== message) entries.push(['projects · ' + section, message])
  }
  if (workloadError) entries.push(['workload list', workloadError])
  for (const [section, message] of entries) {
    groups.set(message, [...(groups.get(message) ?? []), section])
  }
  return groups
}

export function warningTitle(message: string) {
  if (message === 'Run:ai returned HTTP 503') return 'Run:ai service unavailable (HTTP 503)'
  return message
}
