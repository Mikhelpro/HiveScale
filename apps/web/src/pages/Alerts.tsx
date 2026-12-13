import { useState } from 'react'
import { Link } from 'react-router-dom'
import { atLeast, post, useApi, type Alert, type Role } from '../api'
import { ago, CELLS, kg, OUTCOMES, RULE, signedKg, stamp } from '../format'
import { useOrg } from '../main'
import { Loading, Problem } from '../ui'

function Evidence ({ alert, tz }: { alert: Alert, tz: string }) {
  const e = alert.evidence
  if (alert.rule === 'rapid_loss') {
    return <p>Measured: {kg(e.before_g)} kg before and {kg(e.after_g)} kg after, a loss of <strong>{kg(e.loss_g)} kg</strong> around {stamp(e.step_at, tz)}. Normal movement at the time was {kg(e.noise_g)} kg.</p>
  }
  if (alert.rule === 'stores_review') return <p>Measured daily change: {[...e.changes_g].reverse().map(signedKg).join(', ')} kg, up to {e.newest_day}.</p>
  if (alert.rule === 'sensor_fault') {
    const bad = (e.cell_g as (number | null)[]).map((g, i) => g == null ? `C${i + 1} ${CELLS[i].toLowerCase()}` : '').filter(Boolean)
    return <p>Not reporting: <strong>{bad.join(', ') || (e.faults as string[]).join(', ')}</strong>.</p>
  }
  if (e.last_contact_at) return <p>Last contact {stamp(e.last_contact_at, tz)}.</p>
  if (e.last_measurement_at) return <p>Last measurement {stamp(e.last_measurement_at, tz)}.</p>
  return null
}

export function AlertCard ({ alert, role, tz, onChange, showHive }: { alert: Alert, role: Role, tz: string, onChange: () => void, showHive?: boolean }) {
  const [outcome, setOutcome] = useState('')
  const [note, setNote] = useState('')
  const [error, setError] = useState('')
  const act = async (path: string, body?: unknown) => {
    try { await post(`/alerts/${alert.id}/${path}`, body); setError(''); onChange() } catch (e) { setError((e as Error).message) }
  }
  const can = atLeast(role, 'beekeeper')
  return <div className={`notice ${alert.resolved_at ? 'calm' : alert.severity === 'critical' ? 'bad' : ''}`}>
    <div className="row"><h3>{showHive && <><Link to={`/hives/${alert.hive_id}`}>{alert.hive_name}</Link> · </>}{RULE[alert.rule]?.title ?? alert.rule}</h3>
      <span>since {ago(alert.first_seen)}</span></div>
    <Evidence alert={alert} tz={tz} />
    {!alert.resolved_at && <p>{RULE[alert.rule]?.advice}</p>}
    {alert.acknowledged_at && <p>Seen by {alert.acknowledged_by ?? 'a member'} {ago(alert.acknowledged_at)}.</p>}
    {alert.resolved_at && <p>{alert.outcome ? <>Beekeeper's finding: <strong>{OUTCOMES[alert.outcome]}</strong>{alert.outcome_note && ` (${alert.outcome_note})`}.</> : 'Cleared by itself when the condition ended.'}</p>}
    {can && !alert.resolved_at && <div className="actions">
      {!alert.acknowledged_at && <button onClick={() => act('ack')}>Mark as seen</button>}
      <details><summary>Record what you found</summary>
        <label>Finding<select value={outcome} onChange={e => setOutcome(e.target.value)}><option value="">Choose…</option>{Object.entries(OUTCOMES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        <label>Note (optional)<input value={note} onChange={e => setNote(e.target.value)} maxLength={2000} /></label>
        <div className="actions"><button className="primary" disabled={!outcome} onClick={() => act('resolve', { outcome, note: note || null })}>Save and close alert</button></div>
      </details></div>}
    {error && <p className="error" role="alert">{error}</p>}
  </div>
}

export function AlertsPage () {
  const org = useOrg()
  const [resolved, setResolved] = useState(false)
  const { data, error, reload } = useApi<Alert[]>(`/orgs/${org.id}/alerts?resolved=${resolved}`, 15000)
  return <>
    <h1>Alerts</h1>
    <p>Alerts ask you to look at a hive. They never confirm a swarm or a disease.</p>
    <label className="check"><input type="checkbox" checked={resolved} onChange={e => setResolved(e.target.checked)} />Include closed alerts</label>
    {!data ? error ? <Problem error={error} retry={reload} /> : <Loading what="alerts" />
      : !data.length ? <section className="center"><h2>Nothing needs attention</h2><p>New alerts appear here when a scale stops reporting or a weight changes suddenly.</p></section>
        : data.map(a => <AlertCard key={a.id} alert={a} role={org.role} tz={a.timezone ?? 'UTC'} onChange={reload} showHive />)}
  </>
}
