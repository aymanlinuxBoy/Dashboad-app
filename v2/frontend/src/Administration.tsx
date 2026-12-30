import { useEffect, useRef, useState } from 'react'
import { Cloud, Settings2, ShieldCheck, Users, X } from 'lucide-react'
import { useCapabilities } from './capabilities'
import Environments from './Environments'
import UserDirectory, { Permissions } from './UserDirectory'
import './Administration.css'

type Page = 'users' | 'roles' | 'environments'

export default function Administration({ close }: { close: () => void }) {
  const { registration, administration } = useCapabilities()
  const [page, setPage] = useState<Page>(administration ? 'users' : 'environments')
  const [busy, setBusy] = useState(false)
  const [editing, setEditing] = useState(false)
  const dialog = useRef<HTMLDialogElement>(null)
  const content = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const modal = dialog.current!
    modal.showModal()
    return () => modal.close()
  }, [])
  useEffect(() => {
    content.current?.scrollTo(0, 0)
  }, [page, editing])

  function dismiss() {
    if (busy) return
    const cancel = content.current?.querySelector<HTMLButtonElement>('[data-cancel]')
    if (cancel) cancel.click()
    else close()
  }

  const actions = { busy, setBusy, setEditing }
  return <dialog ref={dialog} className={'administration' + (administration ? '' : ' single-page')}
    aria-labelledby="admin-heading" onCancel={e => { e.preventDefault(); dismiss() }}>
    <header className="settings-top">
      <h2 id="admin-heading"><Settings2 size={20}/>Settings</h2>
      <span className="settings-admin"><ShieldCheck size={15}/>Administrator</span>
      <button className="icon" aria-label={editing ? 'Cancel and return' : 'Close settings'} disabled={busy}
        onClick={dismiss}><X/></button>
    </header>
    {administration && <nav className="settings-nav" aria-label="Settings">
      <div className="settings-group">Access control</div>
      <button aria-current={page === 'users' ? 'page' : undefined} disabled={busy || editing}
        onClick={() => setPage('users')}><Users/>Users</button>
      <button aria-current={page === 'roles' ? 'page' : undefined} disabled={busy || editing}
        onClick={() => setPage('roles')}><ShieldCheck/>Roles &amp; permissions</button>
      {registration && <>
        <div className="settings-group">Infrastructure</div>
        <button aria-current={page === 'environments' ? 'page' : undefined} disabled={busy || editing}
          onClick={() => setPage('environments')}><Cloud/>Environments</button>
      </>}
    </nav>}
    <div ref={content} className="settings-content" aria-busy={busy}>
      {page === 'environments' ? <Environments {...actions}/> :
        page === 'roles' ? <Permissions/> : <UserDirectory {...actions}/>}
    </div>
  </dialog>
}
