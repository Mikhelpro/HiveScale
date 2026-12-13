import { useState } from 'react'
import { api, useApi, type Apiary, type Role } from '../api'
import { useOrg } from '../main'
import { Dialog, Loading, Problem } from '../ui'

interface Member { id: string, email: string, name: string, role: Role, all_apiaries: boolean, apiary_ids: string[], can_view_location: boolean }

const ROLES: Record<Role, string> = {
  viewer: 'Viewer: reads the dashboard', beekeeper: 'Beekeeper: also records work and handles alerts',
  technician: 'Technician: also registers, moves and tares scales', owner: 'Owner: also manages people and ownership'
}

export function MembersPage () {
  const org = useOrg()
  const { data, error, reload } = useApi<Member[]>(`/orgs/${org.id}/members`)
  const { data: apiaries } = useApi<Apiary[]>(`/orgs/${org.id}/apiaries`)
  const [editing, setEditing] = useState<Partial<Member>>()
  const [note, setNote] = useState('')
  const [secret, setSecret] = useState<{ email: string, password: string }>()
  if (!data || !apiaries) return error ? <Problem error={error} retry={reload} /> : <Loading what="people" />
  const remove = async (m: Member) => {
    if (!confirm(`Remove ${m.name} from ${org.name}? Their records stay.`)) return
    try { await api(`/orgs/${org.id}/members/${m.id}`, { method: 'DELETE' }); setNote(''); reload() } catch (e) { setNote((e as Error).message) }
  }
  const newPassword = async (m: Member) => {
    if (!confirm(`Give ${m.name} a new temporary password? Their current one stops working and they are signed out.`)) return
    try { const r = await api<{ temporary_password: string }>(`/orgs/${org.id}/members/${m.id}/password`, { method: 'POST' }); setNote(''); setSecret({ email: m.email, password: r.temporary_password }) } catch (e) { setNote((e as Error).message) }
  }
  return <>
    <div className="row"><h1>People</h1><button className="primary" onClick={() => setEditing({ role: 'viewer', all_apiaries: true, apiary_ids: [] })}>Invite person</button></div>
    {note && <p className="error" role="alert">{note}</p>}
    <section><ul className="log">{data.map(m => <li key={m.id} className="row">
      <div><h3>{m.name}</h3><span className="muted">{m.email}<br />{ROLES[m.role].split(':')[0]} · {m.all_apiaries || m.role === 'owner' ? 'all apiaries' : apiaries.filter(a => m.apiary_ids.includes(a.id)).map(a => a.name).join(', ') || 'no apiary'}{m.can_view_location && ' · sees exact locations'}</span></div>
      <div className="row"><button onClick={() => setEditing(m)}>Change</button><button className="quiet" onClick={() => newPassword(m)}>New password</button><button className="quiet" onClick={() => remove(m)}>Remove</button></div></li>)}</ul></section>
    {editing && <Editor orgId={org.id} member={editing} apiaries={apiaries} onSecret={setSecret} onClose={() => { setEditing(undefined); reload() }} />}
    {secret && <Dialog title="Temporary password" onClose={() => setSecret(undefined)}>
      <p>Give this to {secret.email} in person or by phone. It is shown only now. They can change it under Password after signing in.</p>
      <p><code style={{ fontSize: '1.3em', userSelect: 'all' }}>{secret.password}</code></p>
      <div className="actions"><button className="primary" onClick={() => setSecret(undefined)}>Done</button></div>
    </Dialog>}
  </>
}

function Editor ({ orgId, member, apiaries, onClose, onSecret }: { orgId: string, member: Partial<Member>, apiaries: Apiary[], onClose: () => void, onSecret: (s: { email: string, password: string }) => void }) {
  const [m, set] = useState(member)
  const [error, setError] = useState('')
  const ids = m.apiary_ids ?? []
  return <Dialog title={member.id ? 'Change access' : 'Invite person'} onClose={onClose}>
    <form onSubmit={async e => {
      e.preventDefault()
      try {
        const saved = await api<{ email: string, temporary_password?: string }>(`/orgs/${orgId}/members`, { method: 'PUT', body: { email: m.email, display_name: m.name, role: m.role, all_apiaries: !!m.all_apiaries, apiary_ids: ids, can_view_location: !!m.can_view_location } })
        if (saved.temporary_password) onSecret({ email: saved.email, password: saved.temporary_password })
        onClose()
      } catch (e) { setError((e as Error).message) }
    }}>
      <label>Name<input required value={m.name ?? ''} disabled={!!member.id} onChange={e => set({ ...m, name: e.target.value })} /></label>
      <label>Email used to sign in<input type="email" required value={m.email ?? ''} disabled={!!member.id} onChange={e => set({ ...m, email: e.target.value })} /></label>
      <label>Role<select value={m.role} onChange={e => set({ ...m, role: e.target.value as Role })}>{Object.entries(ROLES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
      <label className="check"><input type="checkbox" checked={!!m.all_apiaries} onChange={e => set({ ...m, all_apiaries: e.target.checked })} />All apiaries</label>
      {!m.all_apiaries && apiaries.map(a => <label className="check" key={a.id}><input type="checkbox" checked={ids.includes(a.id)}
        onChange={e => set({ ...m, apiary_ids: e.target.checked ? [...ids, a.id] : ids.filter(i => i !== a.id) })} />{a.name}</label>)}
      <label className="check"><input type="checkbox" checked={!!m.can_view_location} onChange={e => set({ ...m, can_view_location: e.target.checked })} />May see exact apiary locations</label>
      {!member.id && <p>HiveScale does not send an email. After saving you get a temporary password to hand over. A person who already has an account keeps their password.</p>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="actions"><button className="primary">Save</button></div>
    </form>
  </Dialog>
}
