import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, atLeast, post, useApi, type Device, type Overview } from '../api'
import { ago, reason } from '../format'
import { useOrg } from '../main'
import { Dialog, Loading, Pill, Problem } from '../ui'

type Scale = Device & { hive: { id: string, name: string } | null }

export function ScalesPage () {
  const org = useOrg()
  const { data, error, reload } = useApi<Scale[]>(`/orgs/${org.id}/devices`, 15000)
  const [adding, setAdding] = useState(false)
  const [moving, setMoving] = useState<Scale>()
  const [note, setNote] = useState('')
  if (!data) return error ? <Problem error={error} retry={reload} /> : <Loading what="scales" />
  const release = async (d: Scale) => {
    if (!confirm(`Release ${d.id}? ${org.name} loses control of this scale and it can be registered by someone else. Your history stays.`)) return
    try { await post(`/devices/${d.id}/release`); setNote(''); reload() } catch (e) { setNote((e as Error).message) }
  }
  return <>
    <div className="row"><h1>Scales</h1>{atLeast(org.role, 'technician') && <button className="primary" onClick={() => setAdding(true)}>Register scale</button>}</div>
    {note && <p className="error" role="alert">{note}</p>}
    <section>{!data.length ? <div className="empty">No scales registered yet.</div> : <ul className="log">{data.map(d => <li key={d.id} className="row">
      <div><h3>{d.id}{d.synthetic && ' · simulated'}</h3>
        <span className="muted">{d.hive ? <>on <Link to={`/hives/${d.hive.id}`}>{d.hive.name}</Link></> : 'not installed'} · firmware {d.firmware ?? 'unknown'} · contact {ago(d.last_contact_at)}</span></div>
      <div className="row"><Pill tone={d.connected ? 'good' : 'warn'}>{d.connected ? 'Connected' : 'Offline'}</Pill>
        {atLeast(org.role, 'technician') && <button onClick={() => setMoving(d)}>Move</button>}
        {org.role === 'owner' && <button className="quiet" onClick={() => release(d)}>Release</button>}</div></li>)}</ul>}</section>
    {adding && <Register onClose={() => { setAdding(false); reload() }} />}
    {moving && <Move scale={moving} onClose={() => { setMoving(undefined); reload() }} />}
  </>
}

function HivePicker ({ value, onChange }: { value: string, onChange: (id: string) => void }) {
  const org = useOrg()
  const { data } = useApi<Overview>(`/orgs/${org.id}/overview`)
  const free = data?.hives.filter(h => h.state === 'no_scale') ?? []
  return <><label>Hive<select required value={value} onChange={e => onChange(e.target.value)}><option value="">Choose a hive without a scale…</option>
    {data?.apiaries.map(a => <optgroup key={a.id} label={a.name}>{free.filter(h => h.apiary_id === a.id).map(h => <option key={h.id} value={h.id}>{h.name}</option>)}</optgroup>)}</select></label>
    {data && !free.length && <p>Every hive already has a scale. <Link to="/">Add a hive</Link> first.</p>}</>
}

const Occupied = ({ value, onChange }: { value: boolean, onChange: (v: boolean) => void }) => <>
  <label className="check"><input type="checkbox" checked={value} onChange={e => onChange(e.target.checked)} />Bees already live in this hive</label>
  {value && <p>The scale will show the change since installation. The empty weight stays unknown until you can weigh the empty hive.</p>}</>

function Move ({ scale, onClose }: { scale: Scale, onClose: () => void }) {
  const [hive, setHive] = useState('')
  const [occupied, setOccupied] = useState(false)
  const [error, setError] = useState('')
  return <Dialog title={`Move ${scale.id}`} onClose={onClose}>
    <p>Earlier readings stay with the earlier hive. The new hive starts without an empty weight, so measure it again.</p>
    <HivePicker value={hive} onChange={setHive} /><Occupied value={occupied} onChange={setOccupied} />
    {error && <p className="error" role="alert">{error}</p>}
    <div className="actions"><button className="primary" disabled={!hive} onClick={async () => {
      try { await post(`/devices/${scale.id}/move`, { hive_id: hive, change_only: occupied }); onClose() } catch (e) { setError((e as Error).message) }
    }}>Move scale</button></div>
  </Dialog>
}

declare global { interface Window { BarcodeDetector?: new (o: { formats: string[] }) => { detect: (v: HTMLVideoElement) => Promise<{ rawValue: string }[]> } } }

function Scanner ({ onFound }: { onFound: (id: string) => void }) {
  const video = useRef<HTMLVideoElement>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let stream: MediaStream | undefined, timer = 0, done = false
    navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } }).then(s => {
      if (done) return s.getTracks().forEach(t => t.stop())
      stream = s
      video.current!.srcObject = s
      const detector = new window.BarcodeDetector!({ formats: ['qr_code'] })
      timer = window.setInterval(async () => {
        const [code] = await detector.detect(video.current!).catch(() => [])
        if (!code) return
        const m = /^HIVESCALE:1:(HS-[0-9A-Z]{4,16})$/.exec(code.rawValue)
        m ? onFound(m[1]) : setError('This is not a HiveScale label.')
      }, 300)
    }).catch(() => setError('The camera is not available. Type the scale ID instead.'))
    return () => { done = true; clearInterval(timer); stream?.getTracks().forEach(t => t.stop()) }
  }, [])
  return <>{!error.includes('camera') && <video ref={video} autoPlay muted playsInline />}{error && <p className="error" role="alert">{error}</p>}</>
}

function Register ({ onClose }: { onClose: () => void }) {
  const [id, setId] = useState('')
  const [code, setCode] = useState('')
  const [hive, setHive] = useState('')
  const [occupied, setOccupied] = useState(false)
  const [scanning, setScanning] = useState(false)
  const [claim, setClaim] = useState<{ id: string, state: string, reason: string | null }>()
  const [error, setError] = useState('')
  useEffect(() => {
    if (claim?.state !== 'pending') return
    const t = setInterval(() => api<typeof claim>(`/claims/${claim.id}`).then(setClaim).catch(() => {}), 1000)
    return () => clearInterval(t)
  }, [claim?.id, claim?.state])
  const submit = async () => {
    setError('')
    try { setClaim(await post(`/devices/${id.trim().toUpperCase()}/claim`, { setup_code: code, hive_id: hive, change_only: occupied })) } catch (e) { setError((e as Error).message) }
  }
  if (claim?.state === 'completed') {
    return <Dialog title="Scale registered" onClose={onClose}><p>{id.toUpperCase()} proved its identity and is now linked to this hive.</p>
      <p>{occupied ? 'It will show the change since now.' : 'Next, measure the empty hive from the hive page.'}</p>
      <div className="actions"><Link className="button primary" to={`/hives/${hive}`}>Open hive</Link></div></Dialog>
  }
  if (claim?.state === 'pending') return <Dialog title="Checking the scale" onClose={onClose}><p role="status">Asking {id.toUpperCase()} to prove its identity. Keep it powered and online.</p><progress /></Dialog>
  return <Dialog title="Register scale" onClose={onClose}>
    <p>The scale must already be on Wi-Fi. Wi-Fi passwords never pass through this website.</p>
    <form onSubmit={e => { e.preventDefault(); submit() }}>
      {window.BarcodeDetector && <button type="button" onClick={() => setScanning(!scanning)}>{scanning ? 'Stop camera' : 'Scan QR label'}</button>}
      {scanning && <Scanner onFound={v => { setId(v); setScanning(false) }} />}
      <label>Scale ID<input value={id} onChange={e => setId(e.target.value)} placeholder="HS-0007" required autoCapitalize="characters" spellCheck={false} /></label>
      <label>Setup code, from the separate protected label<input value={code} onChange={e => setCode(e.target.value)} required autoComplete="off" spellCheck={false} /></label>
      <HivePicker value={hive} onChange={setHive} />
      <Occupied value={occupied} onChange={setOccupied} />
      <p>Press the setup button on the scale now. Pairing stays open for ten minutes.</p>
      {(error || claim?.state === 'failed') && <p className="error" role="alert">{error || reason(claim?.reason)}</p>}
      <div className="actions"><button className="primary" disabled={!id || !code || !hive}>Register</button></div>
    </form>
  </Dialog>
}
