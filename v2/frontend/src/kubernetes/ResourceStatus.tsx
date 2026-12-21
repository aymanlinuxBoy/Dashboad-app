function tone(state: string) {
  if (/^(Ready|Running|Active|Bound|Complete|Succeeded)$/.test(state)) return 'var(--ok)'
  if (/Failed|Error|BackOff|Not ready|OOM|Lost/i.test(state)) return 'var(--err)'
  if (/Warning|Pending|Unknown|Terminating|Suspended/.test(state)) return 'var(--warn)'
  return 'var(--muted)'
}

export default function ResourceStatus({ value }: { value: string }) {
  return <span className="rb-state" title={value} style={{ color: tone(value) }}>
    <i /><span>{value}</span>
  </span>
}
