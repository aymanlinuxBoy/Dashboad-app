import { useRef, useState, type FormEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Check, ChevronLeft, ChevronRight, Cloud, Eye, Minus, Pencil, Plus, Server, ShieldCheck } from 'lucide-react'
import { userPage } from './settingsLists'
import { getJson, sendJson } from './api'
import { Filters, Heading, NoMatches, Notice, type SettingsActions } from './SettingsControls'

const roles = {
  read: { name: 'Read', icon: Eye, description: 'View metrics, logs and resources.' },
  write: { name: 'Write', icon: Pencil, description: 'Read data and manage alert rules where enabled.' },
  admin: { name: 'Admin', icon: ShieldCheck, description: 'Manage users, connections and all clusters.' },
}
type Role = keyof typeof roles
type Grants = Record<string, 'read' | 'write'>
type User = { id: string | null; username: string; enabled: boolean; role: Role; grants?: Grants }
type Environment = { id: string; name: string; location?: string; clusters: Record<string, string> }
type Directory = { current: string | null; users: User[]; environments: Environment[]; writable: string[] }
const roleKeys = Object.keys(roles) as Role[]
const pageSize = 10

function RoleTag({ role }: { role: Role }) {
  const { name, icon: Icon } = roles[role]
  return <span className={'role-tag ' + role}><Icon size={13}/>{name}</span>
}

export function Permissions() {
  const permissions: [string, Role][] = [
    ['View resources and metrics', 'read'],
    ['Read logs and run queries', 'read'],
    ['Manage alert rules', 'write'],
    ['Manage environments and data sources', 'admin'],
    ['Create, enable and disable users', 'admin'],
    ['Open terminals and pod shells', 'admin'],
  ]
  return <>
    <Heading title="Roles & permissions" description="Compare the three built-in roles before assigning access."/>
    <div className="table-wrap permission-table"><table aria-label="Role permissions">
      <thead><tr><th>Permission</th>{roleKeys.map(key => <th key={key}>{roles[key].name}</th>)}</tr></thead>
      <tbody>{permissions.map(([name, minimum]) => <tr key={name}>
        <th scope="row">{name}</th>
        {roleKeys.map((role, index) => <td key={role}>{index >= roleKeys.indexOf(minimum)
          ? <Check aria-label="Allowed" size={17}/> : <Minus aria-label="Unavailable" size={16}/>}</td>)}
      </tr>)}</tbody>
    </table></div>
    <h4>Cluster access</h4>
    <p>For scoped accounts, Read and Write apply only to assigned clusters. Administrators have access to every current and future cluster.</p>
    <p>Each cluster’s configuration determines whether features such as logs, rule changes and terminals are available.</p>
  </>
}

function ClusterAccess({ grants, environments }: { grants?: Grants; environments: Environment[] }) {
  if (!grants) return <>All clusters</>
  const count = Object.keys(grants).length
  return <details className="access-list">
    <summary>{count} {count === 1 ? 'cluster' : 'clusters'}</summary>
    {environments.flatMap(site => Object.entries(site.clusters).map(([key, name]) => {
      const access = grants[key]
      return access && <small key={key}>{site.name} / {name} · {roles[access].name}</small>
    }))}
  </details>
}

export default function UserDirectory({ busy, setBusy, setEditing }: SettingsActions) {
  const [adding, setAdding] = useState(false)
  const [role, setRole] = useState<Role>('read')
  const [grants, setGrants] = useState<Grants>({})
  const [confirm, setConfirm] = useState<User | null>(null)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState('')
  const [status, setStatus] = useState('')
  const [page, setPage] = useState(0)
  const lastAction = useRef('')
  const directory = useQuery({
    queryKey: ['admin-users'], queryFn: () => getJson<Directory>('/api/admin/users'), retry: false,
  })
  const environments = directory.data?.environments ?? []
  const writable = directory.data?.writable ?? []
  const scoped = environments.length > 0 && role !== 'admin'
  const selectionValid = !scoped || Object.values(grants).includes(role)
  const { rows, start, total } = userPage(directory.data?.users ?? [], search, filter, status, page, pageSize)

  function clear() {
    setSearch('')
    setFilter('')
    setStatus('')
    setPage(0)
  }
  function setPermission(id: string, value: string) {
    const next = { ...grants }
    if (value === 'read' || value === 'write') next[id] = value
    else delete next[id]
    setGrants(next)
  }
  function reset() {
    setAdding(false)
    setEditing(false)
    setRole('read')
    setGrants({})
    setConfirm(null)
    setError('')
    setNotice('')
    requestAnimationFrame(() => document.getElementById(lastAction.current)?.focus())
  }
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    setBusy(true)
    setError('')
    try {
      if (confirm) {
        await sendJson('PUT', '/api/admin/users/' + confirm.id, { enabled: !confirm.enabled })
        reset()
        setNotice(confirm.username + (confirm.enabled ? ' disabled.' : ' enabled.'))
      } else {
        const data = new FormData(event.currentTarget)
        const result = await sendJson<User>('POST', '/api/admin/users', {
          username: data.get('username'), password: data.get('password'), role, grants: scoped ? grants : undefined,
        })
        clear()
        reset()
        setNotice(result.username + ' added. The user will set a new password at first sign-in.')
      }
      await directory.refetch()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save changes.')
    } finally {
      setBusy(false)
    }
  }

  if (adding || confirm) return <form onSubmit={save}>
    <Heading title={confirm ? (confirm.enabled ? 'Disable user' : 'Enable user') : 'Add user'}
      description={confirm ? 'Review the change to this account.' : 'Create a Keycloak account and assign cluster access.'}/>
    {confirm ? <p className={confirm.enabled ? 'banner' : ''}>{confirm.enabled ? 'Disable' : 'Enable'} access for <strong>{confirm.username}</strong>?
      {confirm.enabled && ' This will end all active dashboard sessions for this user.'}</p> : <>
      <fieldset disabled={busy}><legend>Account details</legend>
        <div className="admin-fields">
          <label>Username<input name="username" autoComplete="off" pattern="[a-zA-Z0-9][a-zA-Z0-9._\-]{0,63}"
            autoFocus required maxLength={64} placeholder="alex.smith"/></label>
          <label>Temporary password<input name="password" type="password" autoComplete="new-password"
            placeholder="At least 12 characters" minLength={12} maxLength={256} required/></label>
        </div>
        <p>The user will set a new password at first sign-in.</p>
      </fieldset>
      <fieldset disabled={busy}><legend>Role</legend>
        <div className="admin-roles">{roleKeys.map(key => {
          const { name, description, icon: Icon } = roles[key]
          return <label key={key}><input type="radio" name="role" value={key} checked={role === key}
            disabled={key === 'write' && environments.length > 0 && writable.length === 0}
            onChange={() => { setRole(key); setGrants({}) }} aria-label={name}/><strong><Icon size={15}/>{name}</strong>
            <span>{description}</span></label>
        })}</div>
      </fieldset>
      {scoped && <fieldset className="admin-scope" disabled={busy}>
        <legend>Environment access</legend>
        <p>{role === 'write'
          ? 'Grant Write on at least one eligible cluster. Other clusters can have Read or no access.'
          : 'Select at least one cluster. New clusters start with no access.'}</p>
        {environments.map(site => {
          const Icon = site.location?.toLowerCase().startsWith('on-prem') ? Server : Cloud
          return <section key={site.id}>
            <div className="scope-title"><Icon size={16}/><strong>{site.name}</strong>
              {site.location && <small>{site.location}</small>}</div>
            {Object.entries(site.clusters).map(([id, name]) => <label key={id}>
              <span>{name}</span>
              <select aria-label={site.name + ' · ' + name} value={grants[id] ?? ''}
                onChange={e => setPermission(id, e.target.value)}>
                <option value="">No access</option><option value="read">Read</option>
                {role === 'write' && writable.includes(id) && <option value="write">Write</option>}
              </select>
            </label>)}
          </section>
        })}
      </fieldset>}
      {role === 'admin' && <p className="banner">Admins can manage users and access all current and future clusters.</p>}
    </>}
    {error && <p role="alert">{error}</p>}
    <footer><button type="button" data-cancel onClick={reset} disabled={busy} autoFocus={!!confirm}>Cancel</button>
      <button type="submit" className={confirm?.enabled ? 'disable-user' : 'primary-action'} disabled={busy || (adding && !selectionValid)}>{busy ? 'Saving…' : confirm
        ? confirm.enabled ? 'Disable user' : 'Enable user' : 'Create user'}</button></footer>
  </form>

  return <>
    <Heading title="Users" count={directory.data?.users.length} description="Manage sign-in and cluster access for your team.">
      <button id="settings-add-user" className="primary-action" disabled={busy || !directory.data}
        onClick={() => { lastAction.current = 'settings-add-user'; setEditing(true); setAdding(true); setNotice('') }}>
        <Plus size={16}/>Add user</button>
    </Heading>
    {notice && <Notice>{notice}</Notice>}
    {directory.isPending && <p role="status">Loading users…</p>}
    {directory.error && <p role="alert">{directory.error.message} <button onClick={() => void directory.refetch()}>Retry</button></p>}
    {directory.data && <>
      <Filters value={search} change={value => { setSearch(value); setPage(0) }} placeholder="Search users"
        fetching={directory.isFetching} refresh={() => void directory.refetch()}>
        <select aria-label="Filter by role" value={filter} onChange={e => { setFilter(e.target.value); setPage(0) }}>
          <option value="">All roles</option>{roleKeys.map(key => <option key={key} value={key}>{roles[key].name}</option>)}
        </select>
        <select aria-label="Filter by status" value={status} onChange={e => { setStatus(e.target.value); setPage(0) }}>
          <option value="">All statuses</option><option value="active">Active</option><option value="disabled">Disabled</option>
        </select>
      </Filters>
      {total === 0 ? <NoMatches clear={clear}/> : <div className="table-wrap users-table">
        <table aria-label="Dashboard users">
          <thead><tr><th>User</th><th>Role</th><th>Cluster access</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>{rows.map(user => <tr key={user.id ?? 'local'}>
            <td><div className="account-name"><span className="avatar" aria-hidden>{user.username.slice(0,2).toUpperCase()}</span>
              <div><strong>{user.username}</strong>{directory.data.current === user.id && <small className="me">You</small>}
              <small>{user.id ? 'Keycloak SSO' : 'Local administrator'}</small></div></div></td>
            <td><RoleTag role={user.role}/></td>
            <td><ClusterAccess grants={user.grants} environments={environments}/></td>
            <td><span className={'account-state' + (user.enabled ? ' enabled' : '')}>{user.enabled ? 'Active' : 'Disabled'}</span></td>
            <td>{user.id && user.id !== directory.data.current && <button id={'settings-user-' + user.id}
              disabled={busy} onClick={() => {
                lastAction.current = 'settings-user-' + user.id
                setConfirm(user); setNotice(''); setEditing(true)
              }}>{user.enabled ? 'Disable' : 'Enable'}</button>}</td>
          </tr>)}</tbody>
        </table>
        <div className="settings-pagination">
          <span aria-live="polite">{start + 1}–{Math.min(start + pageSize, total)} of {total} {total === 1 ? 'user' : 'users'}</span>
          {total > pageSize && <>
            <button className="icon" aria-label="Previous page" disabled={!start} onClick={() => setPage(start / pageSize - 1)}><ChevronLeft/></button>
            <button className="icon" aria-label="Next page" disabled={start + pageSize >= total} onClick={() => setPage(start / pageSize + 1)}><ChevronRight/></button>
          </>}
        </div>
      </div>}
    </>}
  </>
}
