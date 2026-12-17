import { useState, type FormEvent } from 'react'
import { ArrowRight, Eye, EyeOff } from 'lucide-react'
import { Brand } from './Workspace'
import { postJson } from './api'

// Shown until the backend accepts a user name and password (POST /api/login sets the session cookie).
export default function Login({ onSignedIn }: { onSignedIn: (user: string) => void }) {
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
      const result = await postJson<{ ok: boolean; user: string }>('/api/login', { username, password })
      setPassword('')
      onSignedIn(result.user)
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
    <div className="login-art" aria-hidden="true">
      <svg viewBox="-350 -320 700 640" fill="none">
        <defs>
          <linearGradient id="top" x2=".7" y2="1"><stop stopColor="white"/><stop offset="1" stopColor="#b6daff"/></linearGradient>
          <linearGradient id="side" x2=".3" y2="1"><stop stopColor="#a6ceff"/><stop offset="1" stopColor="#689cff"/></linearGradient>
          <linearGradient id="face" x2=".1" y2="1"><stop stopColor="#81acff"/><stop offset="1" stopColor="#285be6"/></linearGradient>
          <g id="unit" stroke="#d2eaff" strokeWidth="1" strokeLinejoin="round">
            <path d="M0 -50 86 0 0 50 -86 0Z" fill="url(#top)"/>
            <path d="M-86 0 0 50V85L-86 35Z" fill="url(#side)"/>
            <path d="M86 0 0 50V85L86 35Z" fill="url(#face)"/>
            <path d="M14 59 41 43" strokeWidth="4" strokeLinecap="round"/>
            <circle cx="-71" cy="26" r="3" fill="white"/>
          </g>
          <g id="satellite"><use href="#unit" y="41"/><use href="#unit"/></g>
        </defs>
        <g stroke="#9ac1ff" strokeWidth="1.5">
          <path d="M0 -228 295 -57V60L0 231 -295 60V-57Z" strokeDasharray="4 7" opacity=".6"/>
          <path d="M-211 -111V-44L-56 45M211 -111V-44L56 45M0 32 211 154M0 32 -211 154M0 0V-212"/>
        </g>
        {[[0,-220],[-211,-132],[211,-132],[-211,112],[211,112]].map(([x,y]) =>
          <use key={x+'-'+y} href="#satellite" transform={'translate('+x+' '+y+') scale(.58)'}/>)}
        {[54,0,-54].map(y => <use key={y} href="#unit" transform={'translate(0 '+y+') scale(1.25)'}/>)}
        <path d="M0 -90 62 -54 0 -18 -62 -54Z" stroke="#618bfa" strokeWidth="2"/>
        <path d="M0 -77 40 -54 0 -31 -40 -54Z" fill="#4269ed"/>
      </svg>
    </div>
  </main>
}
