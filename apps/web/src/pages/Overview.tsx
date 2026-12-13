import { useState } from 'react'
import { Link } from 'react-router-dom'
import { atLeast, post, useApi, type HiveRow, type Overview } from '../api'
import { Sparkline } from '../charts'
import { ago, DAY_STATUS, kg, RULE, signedKg } from '../format'
import { useOrg } from '../main'
import { Dialog, Loading, Pill, Problem, StatePill } from '../ui'

const FILTERS: Record<string, (h: HiveRow) => boolean> = {
  all: () => true, alerts: h => h.alerts.length > 0, offline: h => h.state === 'offline',
  fault: h => h.state === 'sensor_error' || h.state === 'no_measurements', healthy: h => h.state === 'ok' && !h.alerts.length,
  no_scale: h => h.state === 'no_scale'
}

export function OverviewPage () {
  const org = useOrg()
  const { data, error, reload } = useApi<Overview>(`/orgs/${org.id}/overview`, 15000)
  const [text, setText] = useState('')
  const [site, setSite] = useState('')
  const [filter, setFilter] = useState('all')
  const [adding, setAdding] = useState(false)
  if (!data) return error ? <Problem error={error} retry={reload} /> : <Loading what="hives" />
  const now = Date.parse(data.now)
  const shown = data.hives.filter(h => FILTERS[filter](h) && (!site || h.apiary_id === site) &&
    `${h.name} ${h.apiary_name} ${h.device?.id ?? ''}`.toLowerCase().includes(text.trim().toLowerCase()))
  const attention = data.hives.filter(h => h.alerts.length).length
  return <>
    <small>{org.name}</small>
    <div className="row"><h1>{attention ? `${attention} of ${data.hives.length} hives need attention` : `${data.hives.length} hives`}</h1>
      {atLeast(org.role, 'technician') && <button onClick={() => setAdding(true)}>Add apiary or hive</button>}</div>
    {error && <div className="notice" role="status">Could not refresh. Showing the last loaded values. {error.message}</div>}
    <div className="filters">
      <input type="search" aria-label="Search hives" placeholder="Search hive, apiary or scale" value={text} onChange={e => setText(e.target.value)} />
      <select aria-label="Apiary" value={site} onChange={e => setSite(e.target.value)}><option value="">All apiaries</option>
        {data.apiaries.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}</select>
      <select aria-label="Show" value={filter} onChange={e => setFilter(e.target.value)}>
        <option value="all">All hives</option><option value="alerts">With alerts</option><option value="healthy">Measuring, no alerts</option>
        <option value="offline">Offline</option><option value="fault">Sensor or data fault</option><option value="no_scale">Without scale</option></select>
    </div>
    <section>
      {!shown.length
        ? <div className="empty">{data.hives.length ? 'No hive matches this search.' : 'No hives yet. Add an apiary and a hive, then register a scale.'}</div>
        : <table className="hives"><thead><tr><th>Hive</th><th>State</th><th className="num">Weight</th><th className="num">Change since yesterday</th><th>Seven days</th><th className="num">Last contact</th></tr></thead>
          <tbody>{shown.map(h => {
            const stale = h.state !== 'ok'
            const day = h.latest_day
            return <tr key={h.id}>
              <td><Link to={`/hives/${h.id}`}>{h.name}</Link><span className="sub">{h.apiary_name}</span></td>
              <td>{h.alerts.map(a => <div key={a.id}><Pill tone={a.severity === 'critical' ? 'bad' : 'warn'}>{RULE[a.rule]?.title ?? a.rule}</Pill></div>)}
                {!h.alerts.length && <StatePill state={h.state} />}</td>
              <td className="num"><span className={`big ${stale ? 'muted' : ''}`}>{h.last_valid ? kg(h.last_valid.gross_g) + ' kg' : '—'}</span>
                <span className="sub">{h.last_valid ? (stale ? 'last valid ' : 'measured ') + ago(h.last_valid.observed_at, now) : 'no valid reading'}</span></td>
              <td className="num"><span>{day?.adjusted_change_g != null ? signedKg(day.adjusted_change_g) + ' kg' : '—'}</span>
                <span className="sub">{day ? DAY_STATUS[day.status] || 'without recorded work' : 'no daily baseline'}</span></td>
              <td className="trend"><Sparkline values={h.trend.map(t => t.baseline_g)} label={`Daily baseline of ${h.name} over ${h.trend.length} days`} /></td>
              <td className="num"><span className="sub">{h.device ? 'contact ' + ago(h.device.last_contact_at, now) : 'no scale'}</span></td>
            </tr>
          })}</tbody></table>}
    </section>
    {adding && <AddDialog orgId={org.id} apiaries={data.apiaries} onClose={() => { setAdding(false); reload() }} />}
  </>
}

function AddDialog ({ orgId, apiaries, onClose }: { orgId: string, apiaries: Overview['apiaries'], onClose: () => void }) {
  const [kind, setKind] = useState(apiaries.length ? 'hive' : 'apiary')
  const [place, setPlace] = useState<{ latitude: string, longitude: string, source: 'gps' | 'manual' }>({ latitude: '', longitude: '', source: 'manual' })
  const [error, setError] = useState('')
  const locate = () => navigator.geolocation
    ? navigator.geolocation.getCurrentPosition(
      p => setPlace({ latitude: p.coords.latitude.toFixed(5), longitude: p.coords.longitude.toFixed(5), source: 'gps' }),
      () => setError('Location was not allowed. Enter it by hand or leave it empty.'))
    : setError('This browser has no location service. Enter it by hand or leave it empty.')
  return <Dialog title="Add apiary or hive" onClose={onClose}>
    <div className="tabs" role="group" aria-label="What to add">
      <button aria-pressed={kind === 'hive'} disabled={!apiaries.length} onClick={() => setKind('hive')}>Hive</button>
      <button aria-pressed={kind === 'apiary'} onClick={() => setKind('apiary')}>Apiary</button></div>
    <form onSubmit={async e => {
      e.preventDefault(); setError('')
      const f = new FormData(e.currentTarget)
      try {
        if (kind === 'hive') await post(`/apiaries/${f.get('apiary')}/hives`, { name: f.get('name') })
        else {
          const at = place.latitude && place.longitude
          await post(`/orgs/${orgId}/apiaries`, { name: f.get('name'), timezone: f.get('timezone'), latitude: at ? Number(place.latitude) : null, longitude: at ? Number(place.longitude) : null, location_source: at ? place.source : null })
        }
        onClose()
      } catch (e) { setError((e as Error).message) }
    }}>
      <label>Name<input name="name" required maxLength={80} /></label>
      {kind === 'hive'
        ? <label>Apiary<select name="apiary">{apiaries.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
        : <>
          <label>Time zone<input name="timezone" defaultValue="Africa/Addis_Ababa" required /></label>
          <label>Latitude (optional)<input inputMode="decimal" value={place.latitude} onChange={e => setPlace({ ...place, latitude: e.target.value, source: 'manual' })} /></label>
          <label>Longitude (optional)<input inputMode="decimal" value={place.longitude} onChange={e => setPlace({ ...place, longitude: e.target.value, source: 'manual' })} /></label>
          <p>Exact coordinates are visible only to owners and people given location access.</p>
          <button type="button" onClick={locate}>Use my current location</button></>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="actions"><button className="primary">Save</button></div>
    </form>
  </Dialog>
}
