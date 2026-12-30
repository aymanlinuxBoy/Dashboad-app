import { useState, type FormEvent } from 'react'
import { ArrowRight, ChevronRight, Eye, EyeOff, LockKeyhole } from 'lucide-react'
import gpuCluster from './gpu-cluster.svg'
import { Brand } from './Workspace'
import type { ProviderFlags } from './capabilities'
import { sendJson } from './api'

type LoginProps = {
  keycloak?: boolean
  onSignedIn: (user: string, flags: ProviderFlags) => void
}

function PasswordLogin({ onSignedIn, keycloak }: LoginProps) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [show, setShow] = useState(false)
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !username || !password) return
    setBusy(true)
    setError(null)
    try {
      const result = await sendJson<{ ok: boolean; user: string } & ProviderFlags>('POST', '/api/login', { username, password })
      setPassword('')
      onSignedIn(result.user, result)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign-in failed.')
    } finally {
      setBusy(false)
    }
  }

  return <form onSubmit={submit}>
    <label htmlFor="username">Username</label>
    <input id="username" value={username} autoComplete="username" maxLength={64} autoFocus required
      onChange={e => setUsername(e.target.value)}/>
    <label htmlFor="password">Password</label>
    <div className="password-field">
      <input id="password" type={show ? 'text' : 'password'} value={password} autoComplete="current-password"
        maxLength={256} required onChange={e => setPassword(e.target.value)}/>
      <button type="button" className="icon" aria-label={show ? 'Hide password' : 'Show password'} onClick={() => setShow(!show)}>
        {show ? <EyeOff/> : <Eye/>}
      </button>
    </div>
    {error && <p role="alert">{error}</p>}
    <button className={keycloak ? 'admin-submit' : 'primary-action'} type="submit" disabled={busy || !username || !password}>
      {busy ? 'Signing in…' : keycloak ? 'Sign in as administrator' : 'Sign in'} <ArrowRight size={17}/>
    </button>
  </form>
}

export default function Login({ onSignedIn, keycloak }: LoginProps) {
  const [expanded, setExpanded] = useState(false)
  const failed = new URLSearchParams(location.search).get('signin') === 'failed'

  return <main className="signin">
    <section className="login-panel">
      <Brand/>
      <div className="login-content">
        {keycloak ? <>
          <h1>Welcome to ClusterPulse</h1>
          <p>Sign in with your organization’s account.</p>
          {failed && <p role="alert">Single sign-on failed. Try again or contact your administrator.</p>}
          <a className="sso-action" href="/api/keycloak/login">
            <LockKeyhole size={18} aria-hidden="true"/>Continue with SSO
          </a>
          <div className="emergency-access">
            <button type="button" aria-expanded={expanded} aria-controls="admin-login" onClick={() => setExpanded(!expanded)}>
              <ChevronRight size={15} aria-hidden="true"/>Emergency administrator access
            </button>
            <div id="admin-login" hidden={!expanded}>
              {expanded && <PasswordLogin keycloak onSignedIn={onSignedIn}/>}
            </div>
          </div>
        </> : <>
          <h1>Sign in</h1>
          <p>Access your Kubernetes and GPU workspace.</p>
          <PasswordLogin onSignedIn={onSignedIn}/>
        </>}
      </div>
    </section>
    <div className="login-art">
      <div className="login-hero">
        <img src={gpuCluster} alt="" width="820" height="580"/>
        <div className="login-caption">AI Infrastructure Observability</div>
        <p>Every GPU. Every workload. <span>One view.</span></p>
      </div>
    </div>
  </main>
}
