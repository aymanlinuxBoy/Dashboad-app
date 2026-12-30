import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Boxes, ChevronDown, Cloud, Download, Plus, RefreshCw, Server, Upload } from 'lucide-react'
import { Filters, Heading, NoMatches, Notice, type SettingsActions } from './SettingsControls'
import { matchingEnvironments } from './settingsLists'
import { getJson, sendJson } from './api'
import { useCapabilities, type RegisteredTarget } from './capabilities'

type Site = { id: string; name: string; location: string | null }
type Registration = { site: Site; id: string; name: string; platform: string; target: string }
type Registry = {
  environments: (Site & { clusters: Record<string, string> })[]
  targets: Record<string, RegisteredTarget>
  contexts: string[]
  sources: { id: string; name: string }[]
  warning?: string
}

const endpoint = '/api/admin/environments'
const locations = ['AWS', 'Azure', 'Google Cloud', 'On-premises', 'Private cloud', 'Hybrid cloud']
const platforms = ['Kubernetes', 'EKS', 'AKS', 'GKE', 'OpenShift', 'Slurm', 'Bare metal']
const pattern = '[a-z0-9]+(?:[\\-_][a-z0-9]+)*'
const blank: Registration = {
  site: { id: '', name: '', location: 'AWS' }, id: '', name: '', platform: 'EKS', target: '',
}
function slug(name: string) {
  return name.toLowerCase().replace(/[^a-z0-9]+/g, '-').slice(0, 63).replace(/^-|-$/g, '')
}

export default function Environments({ busy, setBusy, setEditing }: SettingsActions) {
  const client = useQueryClient()
  const { refreshRegistry } = useCapabilities()
  const registry = useQuery({ queryKey: ['admin-environments'], queryFn: () => getJson<Registry>(endpoint),
    retry: false, refetchInterval: false })
  const data = registry.data
  const file = useRef<HTMLInputElement>(null)
  const [draft, setDraft] = useState<Registration | null>(null)
  const [search, setSearch] = useState('')
  const [location, setLocation] = useState('')
  const [existing, setExisting] = useState(false)
  const [checked, setChecked] = useState<string[]>()
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const exporter = draft?.platform === 'Slurm' || draft?.platform === 'Bare metal'

  const feedback = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (checked || error) feedback.current?.scrollIntoView({ block: 'nearest' })
  }, [checked, error])

  function update(value: Registration | null) {
    setEditing(!!value)
    setDraft(value)
    setChecked(undefined)
    setError('')
    setNotice('')
  }
  function start(site?: Site) {
    setExisting(!!site)
    update(site ? { ...blank, site: { id: site.id, name: site.name, location: site.location }, platform: 'Kubernetes' } : blank)
  }
  async function perform(action: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    setError('')
    try { await action() }
    catch (err) {
      setChecked(undefined)
      setError(err instanceof Error ? err.message : 'Unable to complete this action.')
    }
    finally { setBusy(false) }
  }
  function submit(e: FormEvent) {
    e.preventDefault()
    if (!draft) return
    void perform(async () => {
      const result = await sendJson<{ capabilities: string[] }>('POST', endpoint + (checked ? '' : '/test'), draft)
      if (!checked) { setChecked(result.capabilities); return }
      setSearch('')
      setLocation('')
      update(null)
      setNotice(draft.name + ' registered. Select it from the cluster menu.')
      await Promise.all([registry.refetch(), client.invalidateQueries({ queryKey: ['admin-users'] }), refreshRegistry?.()])
    })
  }
  function recheck(id: string, name: string) {
    void perform(async () => {
      setNotice('')
      const result = await sendJson<{ capabilities: string[] }>('POST', endpoint + '/' + id + '/recheck', {})
      setNotice(name + ' checked · ' + result.capabilities.join(' · '))
      await Promise.all([registry.refetch(), refreshRegistry?.()])
    })
  }
  function download(id: string) {
    void perform(async () => {
      const { yaml } = await getJson<{ yaml: string }>(endpoint + '/' + id + '/export')
      const link = document.createElement('a')
      link.href = URL.createObjectURL(new Blob([yaml], { type: 'application/yaml' }))
      link.download = id + '.yaml'
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href), 1000)
    })
  }

  if (!data) return registry.error ? <p role="alert">{registry.error.message} <button onClick={() => void registry.refetch()}>Retry</button></p>
    : <p role="status">Loading environments…</p>
  const site = draft?.site
  const options = exporter ? data.sources : data.contexts.map(id => ({ id, name: id }))
  const availableLocations = [...new Set(data.environments.map(env => env.location).filter((loc): loc is string => !!loc))]
  const matches = matchingEnvironments(data.environments, data.targets, search, location)
  return <div className="registry">
    <Heading title={draft ? existing ? 'Add cluster' : 'Add environment' : 'Environments'}
      count={draft ? undefined : data.environments.length}
      description={draft ? existing ? 'Connect another cluster to ' + site?.name + '.' :
        'Set up the first cluster and verify access before saving.' : 'Manage clusters and their monitoring connections.'}>
      {!draft && <>
        <input hidden type="file" ref={file} accept=".yaml,.yml" onChange={e => {
          const selected = e.target.files?.[0]
          e.target.value = ''
          if (selected) void perform(async () => {
            if (selected.size > 8192) throw new Error('Choose a registration YAML file under 8 KB.')
            const item = await sendJson<Registration>('POST', endpoint + '/import', { yaml: await selected.text() })
            setExisting(data.environments.some(env => env.id === item.site.id))
            update(item)
          })
        }}/>
        <button disabled={busy} onClick={() => file.current?.click()}><Upload size={15}/>Import YAML</button>
        <button className="primary-action" disabled={busy} onClick={() => start()}><Plus size={16}/>Add environment</button></>}
    </Heading>
    {notice && <Notice>{notice}</Notice>}
    {error && !draft && <p role="alert">{error}</p>}
    {draft && site ? <form onSubmit={submit}>
      {!existing && <fieldset disabled={busy}>
          <legend>Environment details</legend>
          <div className="admin-fields">
            <label>Environment name<input autoFocus required maxLength={100} placeholder="AWS Production" value={site.name}
              onChange={e => update({ ...draft, site: { ...site, name: e.target.value,
                id: site.id === slug(site.name) ? slug(e.target.value) : site.id } })}/></label>
            <label>Environment ID<input required pattern={pattern} maxLength={63} placeholder="aws-production" value={site.id}
              onChange={e => update({ ...draft, site: { ...site, id: e.target.value } })}/></label>
            <label>Infrastructure<select required value={site.location ?? ''} onChange={e => {
              const location = e.target.value
              const platform = ({ AWS: 'EKS', Azure: 'AKS', 'Google Cloud': 'GKE' } as Record<string, string>)[location] ?? 'Kubernetes'
              update({ ...draft, site: { ...site, location }, platform, target: '' })
            }}>
              {site.location && !locations.includes(site.location) && <option>{site.location}</option>}
              {locations.map(loc => <option key={loc}>{loc}</option>)}
            </select></label>
          </div>
      </fieldset>}
      <fieldset disabled={busy}>
        <legend>Cluster connection</legend>
        <div className="admin-fields">
          <label>Cluster name<input autoFocus={existing} required maxLength={100} placeholder="Training" value={draft.name}
            onChange={e => update({ ...draft, name: e.target.value,
              id: draft.id === slug(draft.name) ? slug(e.target.value) : draft.id })}/></label>
          <label>Cluster ID<input required maxLength={63} pattern={pattern} value={draft.id} placeholder="training"
            onChange={e => update({ ...draft, id: e.target.value })}/></label>
          <label>Platform<select value={draft.platform} onChange={e => update({ ...draft, platform: e.target.value, target: '' })}>
            {platforms.map(platform => <option key={platform}>{platform}</option>)}
          </select></label>
          <label>{exporter ? 'Prometheus source' : 'Kubernetes context'}
            <select required value={draft.target} onChange={e => update({ ...draft, target: e.target.value })}>
              <option value="">{options.length ? 'Select a connection' : 'No unused connections'}</option>
              {options.map(opt => <option key={opt.id} value={opt.id}>{opt.name}</option>)}
            </select>
          </label>
        </div>
        <p>{exporter
          ? 'Use a dedicated Prometheus source from Tools → Data sources. Assigned users can query every series in that source. ' +
            (draft.platform === 'Slurm' ? 'Slurm exporter metrics are required.' : 'Node Exporter metrics are required.')
          : 'Select a context from the server kubeconfig. For RKE2, choose Kubernetes as the platform.'}</p>
        {!exporter && data.warning && <p role="alert">{data.warning}</p>}
        <button type="button" className="link" disabled={registry.isFetching}
          onClick={() => { update({ ...draft, target: '' }); void registry.refetch() }}><RefreshCw size={14}/>Refresh connections</button>
        <div className="settings-result" ref={feedback}>
          {error ? <p role="alert">{error}</p> : checked && <>
            <Notice>Connection verified · {checked.join(' · ')}</Notice>
            <p>Global accounts will have access. Scoped accounts require an explicit assignment.</p>
          </>}
        </div>
      </fieldset>
      <footer><button type="button" data-cancel disabled={busy} onClick={() => update(null)}>Cancel</button>
        <button className="primary-action" type="submit" disabled={busy || !options.some(opt => opt.id === draft.target)}>
          {busy ? checked ? 'Saving…' : 'Testing…' : checked ? 'Save registration' : 'Test connection'}</button>
      </footer>
    </form> : <>
      <Filters value={search} change={setSearch} placeholder="Search environments or clusters"
        fetching={registry.isFetching || busy} refresh={() => void registry.refetch()}>
        <select aria-label="Filter by infrastructure" value={location} onChange={e => setLocation(e.target.value)}>
          <option value="">All infrastructure</option>
          {availableLocations.map(loc => <option key={loc} value={loc}>{loc}</option>)}
        </select>
      </Filters>
      {!matches.length && <NoMatches clear={() => { setSearch(''); setLocation('') }}/>}
      {matches.map(({ env, clusters }) => {
        const Icon = env.location?.toLowerCase().startsWith('on-prem') ? Server : Cloud
        return <section className="registry-site" key={env.id}>
          <div className="site-title"><span className="site-symbol"><Icon size={18}/></span>
            <div><strong>{env.name}</strong><small>{env.location && env.location + ' · '}{env.id}</small></div>
            <button disabled={busy} onClick={() => start(env)}><Plus size={15}/>Add cluster</button></div>
          {clusters.map(([key, name]) => {
            const target = Object.hasOwn(data.targets, key) ? data.targets[key] : undefined
            return <div key={key} className="cluster-row">
              <Boxes size={16}/><div><strong>{name}</strong><small>{key}</small></div>
              <span className="platform-type">{target?.platform ?? 'Kubernetes'}</span>
              {target ? <>
                <details><summary><ChevronDown size={14}/>Capabilities</summary>
                  <small>{target.capabilities.join(' · ')}</small></details>
                <span className="target-actions">
                  <button disabled={busy} onClick={() => recheck(key, name)}>Recheck</button>
                  <button className="icon" disabled={busy} title="Export YAML" aria-label={'Export ' + name + ' YAML'}
                    onClick={() => download(key)}><Download size={16}/></button>
                </span>
              </> : <small className="profile-source">Installation profile</small>}
            </div>
          })}
        </section>
      })}
    </>}
  </div>
}
