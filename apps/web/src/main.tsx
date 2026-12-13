import { createContext, StrictMode, useContext, useEffect, useState, type FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Link, NavLink, Route, Routes } from 'react-router-dom'
import { api, ApiError, atLeast, post, setCsrf, useApi, type Me, type Org } from './api'
import { AlertsPage } from './pages/Alerts'
import { HivePage } from './pages/Hive'
import { MembersPage } from './pages/Members'
import { OverviewPage } from './pages/Overview'
import { ScalesPage } from './pages/Scales'
import { Dialog, Loading, Problem } from './ui'
import './style.css'

const OrgContext = createContext<Org>(null!)
export const useOrg = () => useContext(OrgContext)

function SignIn ({ done }: { done: () => void }) {
  const { data } = useApi<{ mode: string }>('/auth/mode')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = new FormData(e.currentTarget)
    setBusy(true); setError('')
    try { await post('/auth/login', { email: form.get('email'), password: form.get('password') }); done() } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  return <main><section className="login">
    <span className="brand"><i aria-hidden>⬢</i> HiveScale</span>
    <h1>Sign in</h1>
    {data?.mode === 'oidc' && <><p>Use the account your organization invited.</p><a className="button primary" style={{ width: '100%' }} href="/api/auth/oidc/start">Continue to sign-in</a></>}
    {data?.mode === 'local' && <form onSubmit={submit}>
      <label>Email<input name="email" type="email" autoComplete="username" required /></label>
      <label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
      <p>Forgot your password? Ask an owner of your organization for a new one.</p>
    </form>}
  </section></main>
}

function PasswordDialog ({ onClose }: { onClose: () => void }) {
  const [error, setError] = useState('')
  const [done, setDone] = useState(false)
  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const f = new FormData(e.currentTarget)
    if (f.get('new') !== f.get('again')) return setError('The two new passwords differ.')
    try { await post('/auth/password', { current: f.get('current'), new: f.get('new') }); setDone(true) } catch (e) { setError((e as Error).message) }
  }
  if (done) return <Dialog title="Password changed" onClose={onClose}><p>Your password was changed. Other devices were signed out.</p><div className="actions"><button className="primary" onClick={onClose}>Close</button></div></Dialog>
  return <Dialog title="Change password" onClose={onClose}><form onSubmit={submit}>
    <label>Current password<input name="current" type="password" autoComplete="current-password" required /></label>
    <label>New password, at least 12 characters<input name="new" type="password" autoComplete="new-password" minLength={12} required /></label>
    <label>New password again<input name="again" type="password" autoComplete="new-password" minLength={12} required /></label>
    {error && <p className="error" role="alert">{error}</p>}
    <div className="actions"><button className="primary">Change password</button></div>
  </form></Dialog>
}

function App () {
  const [changing, setChanging] = useState(false)
  const { data: auth } = useApi<{ mode: string }>('/auth/mode')
  const [me, setMe] = useState<Me | null>()
  const [error, setError] = useState<ApiError>()
  const [orgId, setOrgId] = useState(() => localStorage.getItem('org') ?? '')
  const load = () => api<Me>('/me').then(m => { setCsrf(m.csrf); setError(undefined); setMe(m) })
    .catch((e: ApiError) => e.status === 401 ? setMe(null) : setError(e))
  useEffect(() => { load() }, [])
  if (error) return <main><Problem error={error} retry={load} /></main>
  if (me === undefined) return <main><Loading what="HiveScale" /></main>
  if (me === null) return <SignIn done={load} />
  const org = me.organizations.find(o => o.id === orgId) ?? me.organizations[0]
  const signOut = async () => { await post('/auth/logout').catch(() => {}); setMe(null) }
  if (!org) return <main><section className="center"><h2>No organization yet</h2><p>Ask an owner to add {me.email} to their organization.</p><button onClick={signOut}>Sign out</button></section></main>
  return <OrgContext.Provider value={org}>
    <a className="skip" href="#main">Skip to content</a>
    {org.synthetic && <div className="demo">Simulated data. No real hives are shown here.</div>}
    <header className="top">
      <Link to="/" className="brand"><i aria-hidden>⬢</i> HiveScale</Link>
      <nav aria-label="Main">
        <NavLink to="/" end>Hives</NavLink><NavLink to="/alerts">Alerts</NavLink><NavLink to="/scales">Scales</NavLink>
        {atLeast(org.role, 'owner') && <NavLink to="/members">People</NavLink>}
      </nav>
      {me.organizations.length > 1 && <select aria-label="Organization" style={{ width: 'auto' }} value={org.id}
        onChange={e => { localStorage.setItem('org', e.target.value); setOrgId(e.target.value) }}>{me.organizations.map(o => <option key={o.id} value={o.id}>{o.name}</option>)}</select>}
      {auth?.mode === 'local' && <button className="quiet" onClick={() => setChanging(true)}>Password</button>}
      <button className="quiet" onClick={signOut}>Sign out</button>
    </header>
    {changing && <PasswordDialog onClose={() => setChanging(false)} />}
    <main id="main" key={org.id}>
      <Routes>
        <Route path="/" element={<OverviewPage />} />
        <Route path="/hives/:id" element={<HivePage />} />
        <Route path="/alerts" element={<AlertsPage />} />
        <Route path="/scales" element={<ScalesPage />} />
        <Route path="/members" element={<MembersPage />} />
        <Route path="*" element={<section className="center"><h2>Page not found</h2><Link to="/">Back to hives</Link></section>} />
      </Routes>
    </main>
  </OrgContext.Provider>
}

createRoot(document.getElementById('root')!).render(<StrictMode><BrowserRouter><App /></BrowserRouter></StrictMode>)
