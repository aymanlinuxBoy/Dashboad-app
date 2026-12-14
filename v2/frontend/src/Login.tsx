import { useState, type FormEvent } from 'react'
import { postJson } from './api'

// Shown until the backend accepts a user name and password (POST /api/login sets the session cookie).
export default function Login({ onSignedIn }: { onSignedIn: (user: string) => void }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !username || !password) return
    setBusy(true)
    setError(null)
    try {
      const result = await postJson<{ ok: boolean; user: string }>('/api/login', { username, password })
      setPassword('')
      onSignedIn(result.user)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign-in failed.')
    } finally {
      setBusy(false)
    }
  }

  return <main className="shell"><section className="panel"><h1>Run:ai dashboard</h1>
    <h2>Sign in</h2>
    <form className="controls" onSubmit={submit}>
      <label>User name <input value={username} autoComplete="username" maxLength={64} autoFocus
        onChange={e => setUsername(e.target.value)} /></label>
      <label>Password <input type="password" value={password} autoComplete="current-password" maxLength={256}
        onChange={e => setPassword(e.target.value)} /></label>
      <button className="primary-action" type="submit" disabled={busy || !username || !password}>{busy ? 'Signing in…' : 'Sign in'}</button>
    </form>
    {error && <p role="alert">{error}</p>}
  </section></main>
}
