import { useState, type FormEvent } from 'react'
import { ArrowRight, Eye, EyeOff } from 'lucide-react'
import gpuCluster from './gpu-cluster.svg'
import { Brand } from './Workspace'
import type { ProviderFlags } from './capabilities'
import { sendJson } from './api'

// Shown until the backend accepts a user name and password (POST /api/login sets the session cookie).
export default function Login({ onSignedIn }: { onSignedIn: (user: string, flags: ProviderFlags) => void }) {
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

  return <main className="signin">
    <section className="login-panel">
      <Brand/>
      <form onSubmit={submit}>
        <h1>Sign in</h1>
        <p>Access your Kubernetes and GPU workspace.</p>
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
        <button className="primary-action" type="submit" disabled={busy || !username || !password}>
          {busy ? 'Signing in…' : 'Sign in'} <ArrowRight size={17}/>
        </button>
      </form>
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
