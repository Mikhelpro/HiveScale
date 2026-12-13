import { useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api, ApiError, atLeast, post, useApi, type Command, type Day, type Event, type Hive, type Series, type Tare } from '../api'
import { DailyChart, WeightChart } from '../charts'
import { ago, CATEGORY, CELLS, dateLabel, DAY_STATUS, kg, reason, signedKg, stamp } from '../format'
import { Dialog, Frame, Loading, Pill, Problem, StatePill } from '../ui'
import { AlertCard } from './Alerts'

export function HivePage () {
  const { id } = useParams()
  const { data: hive, error, reload } = useApi<Hive>(`/hives/${id}`, 15000)
  const [range, setRange] = useState('24h')
  const series = useApi<Series>(`/hives/${id}/series?range=${range}`, 60000)
  const daily = useApi<Day[]>(`/hives/${id}/daily`, 60000)
  const events = useApi<Event[]>(`/hives/${id}/events`)
  const tares = useApi<Tare[]>(`/hives/${id}/tares`)
  const [metric, setMetric] = useState<'gross' | 'net'>('gross')
  const [cell, setCell] = useState(-1)
  const [picked, setPicked] = useState('')
  const [open, setOpen] = useState<'' | 'tare' | 'event' | 'colony'>('')
  const [editing, setEditing] = useState<Event>()
  const refresh = () => { reload(); series.reload(); daily.reload(); events.reload(); tares.reload() }
  const samples = useMemo(() => (series.data?.points ?? []).map(p => ({
    t: Date.parse(p.t), v: cell >= 0 ? p.cell_g[cell] : metric === 'net' ? p.net_g : p.gross_g
  })), [series.data, cell, metric])
  if (!hive) return error ? <Problem error={error} retry={reload} /> : <Loading what="hive" />

  const tz = hive.apiary.timezone, now = Date.parse(hive.now), v = hive.last_valid, live = hive.state === 'ok'
  const day = daily.data?.at(-1)
  const points = series.data?.points ?? []
  const index = points.findIndex(p => p.t === picked)
  const point = points[index]
  const markers = [...(series.data?.events ?? []).map(e => ({ t: Date.parse(e.ended_at ?? e.started_at), label: `${CATEGORY[e.category]} ${e.mass_known ? signedKg(e.mass_delta_g) + ' kg' : ''}, ${stamp(e.started_at, tz)}` })),
    ...(series.data?.tares ?? []).map(t => ({ t: Date.parse(t.effective_at), label: `Empty hive measured, ${kg(t.mass_g)} kg` }))]
  const openVisit = events.data?.find(e => e.ended_at == null)
  const can = { log: atLeast(hive.role, 'beekeeper'), commission: atLeast(hive.role, 'technician') }
  const active = hive.alerts.filter(a => !a.resolved_at)
  const net = cell < 0 && metric === 'net'

  return <>
    <small><Link to="/">Hives</Link> / {hive.apiary.name}</small>
    <div className="row"><h1>{hive.name}</h1><StatePill state={hive.state} /></div>
    <p>{hive.colony ? `${hive.colony.label}, since ${stamp(hive.colony.started_at, tz)}` : 'No colony recorded'}{hive.device && <> · Scale {hive.device.id}</>}</p>
    {error && <div className="notice" role="status">Could not refresh. Showing the last loaded values.</div>}
    {active.map(a => <AlertCard key={a.id} alert={a} role={hive.role} tz={tz} onChange={reload} />)}

    {!hive.installation
      ? <section className="center"><h2>No scale on this hive</h2><p>Register a scale to start measuring.</p>{can.commission && <Link className="button primary" to="/scales">Register scale</Link>}</section>
      : <div className={`stats ${live ? '' : 'stale'}`}>
        <div className="stat"><small>Gross weight</small><b>{kg(v?.gross_g)} <span>kg</span></b>
          <p>{v ? `${live ? 'Measured' : 'Last valid measurement'} ${ago(v.observed_at, now)}` : 'No valid measurement yet'}. Contact {ago(hive.device?.last_contact_at, now)}.</p></div>
        {hive.empty_equipment_g != null
          ? <div className="stat"><small>Above empty hive</small><b>{kg(v?.net_g)} <span>kg</span></b>
            <p>{(v?.net_g ?? 0) < 0 ? 'Below zero: check the tare, equipment and scale.' : `Empty equipment ${kg(hive.empty_equipment_g)} kg. Bees, brood, stores and water together.`}</p></div>
          : <div className="stat"><small>Change since start</small><b>{signedKg(hive.change_since_start_g)} <span>kg</span></b>
            <p>Empty weight unknown.{hive.installation.start_reference_at && ` Start: ${kg(hive.installation.start_reference_g)} kg on ${stamp(hive.installation.start_reference_at, tz)}.`}</p></div>}
        <div className="stat"><small>Daily change, adjusted</small><b>{signedKg(day?.adjusted_change_g)} <span>kg</span></b>
          <p>{!day ? 'No daily baseline yet.' : `${dateLabel(day.date)}. ${DAY_STATUS[day.status] || 'Recorded work is taken out.'}`}</p></div>
      </div>}

    <section>
      <div className="row"><h2>{cell >= 0 ? `C${cell + 1} ${CELLS[cell].toLowerCase()}` : net ? 'Weight above empty hive' : 'Gross weight'}</h2>
        <div className="row">
          {cell >= 0
            ? <button onClick={() => setCell(-1)}>Show whole hive</button>
            : <div className="tabs" role="group" aria-label="Weight shown"><button aria-pressed={!net} onClick={() => setMetric('gross')}>Gross</button><button aria-pressed={net} onClick={() => setMetric('net')}>Above empty</button></div>}
          <div className="tabs" role="group" aria-label="Period">{[['24h', '24 hours'], ['7d', '7 days'], ['30d', '30 days']].map(([k, n]) => <button key={k} aria-pressed={range === k} onClick={() => setRange(k)}>{n}</button>)}</div>
        </div></div>
      {!series.data
        ? <div className="empty">{series.error ? series.error.message : 'Loading history…'}</div>
        : net && !samples.some(s => s.v != null)
          ? <div className="empty">The empty weight is unknown for this period. Gross weight is still available.</div>
          : <WeightChart samples={samples} stepMs={series.data.step_s * 1000} from={Date.parse(series.data.from)} to={Date.parse(series.data.to)} tz={tz}
            name={cell >= 0 ? `C${cell + 1}` : net ? 'Weight above empty hive' : 'Gross weight'} markers={markers} selected={index} onSelect={i => setPicked(points[i].t)} />}
      {series.data?.has_undated_readings && <p>Some readings were taken before the scale knew the time. They are stored but not drawn.</p>}
      {point
        ? <div className="notice calm" aria-live="polite"><strong>{stamp(point.t, tz)}</strong> · gross {kg(point.gross_g)} kg{point.net_g != null && <> · above empty {kg(point.net_g)} kg</>}
          <p>{point.cell_g.map((g, i) => `C${i + 1} ${g == null ? 'no data' : kg(g) + ' kg'}`).join(' · ')}</p>
          <p>Movement within the minute {point.range_g == null ? 'unknown' : kg(point.range_g, 3) + ' kg'} · {point.valid} of {point.records} records valid{point.time_quality === 'recovered' && ' · time recovered after restart'}{point.faults.length > 0 && ' · ' + point.faults.join(', ')}</p></div>
        : <p>Select a point for exact time and support readings. Triangles mark recorded work and tare changes.</p>}
    </section>

    <div className="cols">
      <section><h2>Daily change</h2><p><i className="key" style={{ background: 'var(--line)' }} />gain <i className="key" style={{ background: 'var(--loss)', marginLeft: 12 }} />loss, between early-morning baselines from {hive.apiary.baseline_start}, without recorded work.</p>
        {daily.data?.length ? <><DailyChart days={daily.data} />
          <details><summary>Show as table</summary><div className="scroll"><table><thead><tr><th>Day</th><th className="num">Baseline kg</th><th className="num">Observed kg</th><th className="num">Recorded work kg</th><th className="num">Adjusted kg</th><th>Note</th></tr></thead>
            <tbody>{[...daily.data].reverse().map(d => <tr key={d.date}><td>{dateLabel(d.date)}</td><td className="num">{kg(d.baseline_g)}</td><td className="num">{signedKg(d.observed_change_g)}</td><td className="num">{signedKg(d.external_change_g)}</td><td className="num">{signedKg(d.adjusted_change_g)}</td><td>{DAY_STATUS[d.status]}</td></tr>)}</tbody></table></div></details></>
          : <div className="empty">The first comparison appears after two mornings.</div>}
      </section>
      {hive.installation && <section className="map"><div className="row"><h2>Supports</h2><small>Top view</small></div>
        <Frame cells={hive.last_reading?.cell_g ?? null} selected={cell} onSelect={setCell} /><p>Select a support to see its own history.</p></section>}
    </div>

    <div className="cols">
      <section>
        <div className="row"><h2>Activity log</h2>{can.log && <div className="row">
          {openVisit
            ? <button className="primary" onClick={async () => { await post(`/events/${openVisit.id}/finish`); refresh() }}>Finish inspection</button>
            : <button className="primary" onClick={async () => { await post(`/hives/${id}/events`, { category: 'inspection', open: true }); refresh() }}>Start inspection</button>}
          <button onClick={() => setOpen('event')}>Record work</button></div>}</div>
        {events.data?.length
          ? <ul className="log">{events.data.slice(0, 12).map(e => <li key={e.id} className="row"><div><h3>{CATEGORY[e.category]} {e.ended_at == null && <Pill tone="idle">in progress</Pill>}</h3>
            <span className="muted">{stamp(e.started_at, tz)} · {e.operator}</span>
            {(e.category !== 'inspection' || e.mass_known) && <div>{e.mass_known ? <><strong>{signedKg(e.mass_delta_g)} kg</strong>{e.equipment_delta_g != null && `, of which empty equipment ${signedKg(e.equipment_delta_g)} kg`}</> : 'Mass unknown'}{e.extracted_honey_g != null && `. Honey weighed after extraction: ${kg(e.extracted_honey_g)} kg`}</div>}
            {e.notes && <div>{e.notes}</div>}</div>
          {can.log && e.ended_at && <button className="quiet" onClick={() => setEditing(e)}>Correct</button>}</li>)}</ul>
          : <div className="empty">No work recorded yet.</div>}
      </section>
      <section>
        <div className="row"><h2>Empty hive weight</h2>{can.commission && hive.installation && <button onClick={() => setOpen('tare')}>Measure</button>}</div>
        {tares.data?.length
          ? <ul className="log">{tares.data.map((t, i) => <li key={t.id}><h3>{kg(t.mass_g)} kg {i === 0 && hive.empty_equipment_g != null && <Pill tone="good">in use</Pill>}</h3>
            <span className="muted">{stamp(t.effective_at, tz)} · {t.operator ?? 'set on the scale'} · version {t.version} · {t.device_id}</span><div>{t.equipment.join(', ')}</div></li>)}</ul>
          : <p>Not measured. The scale shows gross weight and change since start.</p>}
        <div className="row" style={{ marginTop: 14 }}><span>{hive.colony ? `Colony: ${hive.colony.label}` : 'No colony recorded'}</span>{can.log && <button onClick={() => setOpen('colony')}>{hive.colony ? 'End period' : 'Add colony'}</button>}</div>
      </section>
    </div>
    {hive.device && <Diagnostics id={hive.device.id} tz={tz} />}

    {open === 'tare' && <TareDialog hive={hive} onClose={() => { setOpen(''); refresh() }} />}
    {(open === 'event' || editing) && <EventDialog hiveId={hive.id} old={editing} onClose={() => { setOpen(''); setEditing(undefined); refresh() }} />}
    {open === 'colony' && <ColonyDialog hive={hive} onClose={() => { setOpen(''); refresh() }} />}
  </>
}

function ColonyDialog ({ hive, onClose }: { hive: Hive, onClose: () => void }) {
  const [text, setText] = useState('')
  const [error, setError] = useState('')
  return <Dialog title={hive.colony ? 'End colony period' : 'Add colony'} onClose={onClose}>
    <p>{hive.colony ? 'The records of this colony stay. A new colony starts a new period.' : 'Record when bees move in. While a colony is recorded, the empty weight cannot be measured.'}</p>
    <form onSubmit={async e => {
      e.preventDefault()
      try { await post(`/hives/${hive.id}/colonies${hive.colony ? '/end' : ''}`, hive.colony ? { reason: text } : { label: text }); onClose() } catch (e) { setError((e as Error).message) }
    }}><label>{hive.colony ? 'Reason' : 'Colony name'}<input value={text} onChange={e => setText(e.target.value)} required maxLength={80} /></label>
      {error && <p className="error" role="alert">{error}</p>}<div className="actions"><button className="primary">Save</button></div></form>
  </Dialog>
}

const localInput = (iso?: string) => { const d = iso ? new Date(iso) : new Date(); return new Date(d.getTime() - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 16) }

function EventDialog ({ hiveId, old, onClose }: { hiveId: string, old?: Event, onClose: () => void }) {
  const [category, setCategory] = useState(old?.category ?? 'feed')
  const [known, setKnown] = useState(old ? old.mass_known : true)
  const [sign, setSign] = useState((old?.mass_delta_g ?? 1) < 0 ? -1 : 1)
  const [mass, setMass] = useState(old?.mass_delta_g != null ? String(Math.abs(old.mass_delta_g) / 1000) : '')
  const [equipment, setEquipment] = useState(old?.equipment_delta_g != null ? String(Math.abs(old.equipment_delta_g) / 1000) : '')
  const [honey, setHoney] = useState(old?.extracted_honey_g != null ? String(old.extracted_honey_g / 1000) : '')
  const [when, setWhen] = useState(localInput(old?.started_at))
  const [notes, setNotes] = useState(old?.notes ?? '')
  const [error, setError] = useState('')
  const direction = category === 'feed' ? 1 : category === 'harvest' ? -1 : sign
  const grams = (s: string) => Math.round(Number(s.replace(',', '.')) * 1000)
  const save = async () => {
    const total = grams(mass)
    if (known && (!mass || !Number.isFinite(total))) return setError('Enter the mass in kg, or choose unknown.')
    const body = {
      category, started_at: new Date(when).toISOString(), mass_known: known, mass_delta_g: known ? direction * total : null,
      equipment_delta_g: known && equipment ? direction * grams(equipment) : null, extracted_honey_g: honey ? grams(honey) : null, notes: notes || null
    }
    try { await api(old ? `/events/${old.id}` : `/hives/${hiveId}/events`, { method: old ? 'PUT' : 'POST', body }); onClose() } catch (e) { setError((e as Error).message) }
  }
  return <Dialog title={old ? 'Correct record' : 'Record work'} onClose={onClose}>
    {old && <p>The original stays in the history.</p>}
    <form onSubmit={e => { e.preventDefault(); save() }}>
      <label>What was done<select value={category} onChange={e => setCategory(e.target.value)}>{Object.entries(CATEGORY).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
      <label>When, in this device's time<input type="datetime-local" value={when} onChange={e => setWhen(e.target.value)} required /></label>
      <label className="check"><input type="checkbox" checked={!known} onChange={e => setKnown(!e.target.checked)} />The mass is unknown</label>
      {known
        ? <>
          {!['feed', 'harvest'].includes(category) && <div className="tabs" role="group" aria-label="Direction"><button type="button" aria-pressed={sign > 0} onClick={() => setSign(1)}>Added</button><button type="button" aria-pressed={sign < 0} onClick={() => setSign(-1)}>Removed</button></div>}
          <label>Total {direction > 0 ? 'added' : 'removed'}, kg<input inputMode="decimal" value={mass} onChange={e => setMass(e.target.value)} /></label>
          {['box_change', 'harvest', 'other'].includes(category) && <label>Of which empty, dry equipment, kg (optional)<input inputMode="decimal" value={equipment} onChange={e => setEquipment(e.target.value)} /></label>}</>
        : <p>The daily change of this interval will be shown as affected, not as zero.</p>}
      {category === 'harvest' && <label>Honey weighed after extraction, kg (optional)<input inputMode="decimal" value={honey} onChange={e => setHoney(e.target.value)} /></label>}
      <label>Notes (optional)<textarea rows={2} value={notes} onChange={e => setNotes(e.target.value)} maxLength={2000} /></label>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="actions"><button className="primary">Save</button>
        {old && <button type="button" className="quiet" onClick={async () => { if (confirm('Cancel this record? It stays in the history.')) { try { await post(`/events/${old.id}/void`); onClose() } catch (e) { setError((e as Error).message) } } }}>Cancel record</button>}</div>
    </form>
  </Dialog>
}

const PARTS = ['Bottom board', 'Brood box', 'Frames', 'Super', 'Inner cover', 'Lid', 'Feeder']

/** Two stages: the board measures, then the same board applies it only if nothing has changed. */
function TareDialog ({ hive, onClose }: { hive: Hive, onClose: () => void }) {
  const [parts, setParts] = useState<string[]>(['Bottom board', 'Brood box', 'Frames', 'Lid'])
  const [extra, setExtra] = useState('')
  const [preview, setPreview] = useState<Command>()
  const [applied, setApplied] = useState<Command>()
  const [error, setError] = useState('')
  const [confirmId] = useState(() => crypto.randomUUID?.() ?? '10000000-1000-4000-8000-100000000000'.replace(/[018]/g, c => (Number(c) ^ crypto.getRandomValues(new Uint8Array(1))[0] & 15 >> Number(c) / 4).toString(16)))
  const [now, setNow] = useState(Date.now())
  const watch = applied ?? preview
  const running = watch && (watch.state === 'pending' || watch.state === 'sent')
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [])
  useEffect(() => {
    if (!running) return
    const t = setInterval(() => api<Command>(`/commands/${watch.id}`).then(applied ? setApplied : setPreview).catch(() => {}), 1000)
    return () => clearInterval(t)
  }, [running, watch?.id])
  const device = hive.device!, r = preview?.result
  const list = [...parts, ...extra.split(',').map(s => s.trim()).filter(Boolean)]
  const left = r ? Math.round((Date.parse(r.expires_at) - now) / 1000) : 0
  const start = async () => {
    setError(''); setPreview(undefined)
    try { setPreview(await post(`/devices/${device.id}/tare-preview`, { installation_id: hive.installation!.id })) } catch (e) { setError((e as ApiError).message) }
  }
  const confirmTare = async () => {
    setError('')
    try {
      setApplied(await post(`/devices/${device.id}/tare-confirm`, { command_id: confirmId, preview_command_id: preview!.id, preview_token: r!.preview_token, installation_id: hive.installation!.id, calibration_version: r!.calibration_version, expected_tare_version: r!.tare_version, equipment: list }))
    } catch (e) { setError((e as ApiError).message) }
  }
  let body
  if (hive.colony) body = <p>A colony is recorded in this hive, so its empty weight cannot be measured now. HiveScale shows the change since installation instead.</p>
  else if (applied?.state === 'applied') body = <><p>Saved on the scale as version {applied.result!.tare_version}.</p><div className="huge">{kg(applied.result!.mass_g)} kg</div><p>{list.join(', ')}</p></>
  else if (applied?.state === 'unconfirmed') body = <p role="status">The scale did not answer, so it is not known whether the weight was saved. The result appears here by itself when the scale reports again. Do not repeat the measurement yet.</p>
  else if (applied && !running) body = <><p className="error" role="alert">{reason(applied.reason)}</p><p>Close this window to start again.</p></>
  else if (applied) body = <><p role="status">Waiting for the scale to save…</p><progress /></>
  else if (preview?.state === 'applied' && left > 0) {
    body = <><p>Measured over {r!.valid_seconds} valid seconds, moving {kg(r!.range_g, 3)} kg.</p><div className="huge">{kg(r!.mass_g)} kg</div>
      <p><strong>On the scale:</strong> {list.join(', ')}</p><p>Keep everything as it is. The scale checks the weight again before saving. {left} s left.</p>
      <div className="actions"><button className="primary" onClick={confirmTare}>Save as empty weight</button><button onClick={start}>Measure again</button></div></>
  } else if (running) body = <><p role="status">Measuring for 60 seconds. Do not touch the hive.</p><progress /></>
  else {
    body = <><p>Place the whole empty hive on the scale, with everything that will stay on it. Nothing may lean on the ground or a wall.</p>
      {PARTS.map(p => <label className="check" key={p}><input type="checkbox" checked={parts.includes(p)} onChange={e => setParts(e.target.checked ? [...parts, p] : parts.filter(x => x !== p))} />{p}</label>)}
      <label>Other equipment, separated by commas<input value={extra} onChange={e => setExtra(e.target.value)} /></label>
      {preview && <p className="error" role="alert">{preview.state === 'applied' ? 'The measurement expired. Measure again.' : reason(preview.reason)}</p>}
      {!device.ready_for_commands && <p className="error">The scale is offline. Measuring needs a connected scale.</p>}
      <div className="actions"><button className="primary" disabled={!list.length || !device.ready_for_commands} onClick={start}>Measure empty hive</button></div></>
  }
  return <Dialog title="Measure the empty hive" onClose={onClose}>{body}{error && <p className="error" role="alert">{error}</p>}</Dialog>
}

function Diagnostics ({ id, tz }: { id: string, tz: string }) {
  const [open, setOpen] = useState(false)
  const { data, error } = useApi<any>(open ? `/devices/${id}/diagnostics` : null, 15000)
  const last = data?.last_reading
  return <section><details onToggle={e => setOpen(e.currentTarget.open)}><summary>Diagnostics of {id}</summary>
    {!data ? <p>{error ? error.message : 'Loading…'}</p> : <>
      <div className="cells">{data.cells.map((c: any) => <div key={c.cell} className={`cell ${c.fault || c.raw == null ? 'fault' : ''}`}><small>C{c.cell} · {c.name}</small><b>{c.raw ?? '—'}</b>{c.fault ?? 'Receiving'}<br />
        {kg(c.grams)} kg · spread {c.spread ?? '—'}<br />Samples {c.count ?? '—'} · age {c.age_ms ?? '—'} ms<br />DT {c.dt} · SCK {c.sck}</div>)}</div>
      <p>Large numbers are raw counts of the last status message, {ago(data.device.last_contact_at)}. The kilograms come from the last reading{last && `, ${stamp(last.observed_at, tz)}`}.</p>
      <dl><dt>Firmware</dt><dd>{data.device.firmware ?? '—'}</dd><dt>Calibration</dt><dd>version {data.calibration?.version ?? '—'}</dd>
        <dt>Tare</dt><dd>version {data.device.tare_version ?? '—'}</dd><dt>Wi-Fi signal</dt><dd>{data.rssi_dbm ?? '—'} dBm</dd>
        <dt>Running since</dt><dd>{data.uptime_s == null ? '—' : `${(data.uptime_s / 3600).toFixed(1)} h (${data.reset_reason ?? 'unknown reset'})`}</dd>
        <dt>Records waiting on the scale</dt><dd>{data.queue_depth ?? '—'}, {data.queue_dropped ?? 0} lost</dd>
        <dt>Readings without a certain time</dt><dd>{data.undated_readings}</dd><dt>Readings not assigned to a hive</dt><dd>{data.unassigned_readings}</dd></dl>
      <p>Calibration is done at the hive with the local setup page, one sensor at a time.</p></>}
  </details></section>
}
