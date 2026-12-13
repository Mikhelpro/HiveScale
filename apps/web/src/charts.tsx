import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { clock, dateLabel, DAY_STATUS, dayLabel, kg, signedKg, stamp } from './format'
import type { Day } from './api'

export interface Sample { t: number, v: number | null }
export interface Marker { t: number, label: string }

function useWidth () {
  const ref = useRef<HTMLDivElement>(null)
  const [width, set] = useState(0)
  useEffect(() => {
    const o = new ResizeObserver(([e]) => set(Math.round(e.contentRect.width)))
    o.observe(ref.current!)
    return () => o.disconnect()
  }, [])
  return [ref, width] as const
}

function ticks (lo: number, hi: number, count: number) {
  const raw = (hi - lo) / count
  const base = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 5, 10].map(m => m * base).find(s => s >= raw)!
  const out = []
  for (let v = Math.ceil(lo / step) * step; v <= hi + step / 1e6; v += step) out.push(Math.round(v * 1e6) / 1e6)
  return out
}

const L = 52, R = 14, T = 26, B = 28

/** One measured series. The line breaks wherever readings are missing, and the gap is shaded and named. */
export function WeightChart ({ samples, stepMs, from, to, tz, name, markers, selected, onSelect }: {
  samples: Sample[], stepMs: number, from: number, to: number, tz: string, name: string, markers: Marker[]
  selected: number, onSelect: (i: number) => void
}) {
  const [ref, width] = useWidth()
  const [hover, setHover] = useState(-1)
  const H = width < 500 ? 230 : 290
  const x = (t: number) => L + (t - from) / (to - from) * (width - L - R)
  const { lo, hi, runs, gaps, valid } = useMemo(() => {
    const valid = samples.map((s, i) => ({ ...s, i })).filter((s): s is { t: number, v: number, i: number } => s.v != null)
    let lo = Math.min(...valid.map(s => s.v)), hi = Math.max(...valid.map(s => s.v))
    const pad = Math.max(250, (hi - lo) * 0.12)  // never magnify noise to full height
    lo -= pad; hi += pad
    const runs: typeof valid[] = [], gaps: [number, number][] = []
    let last: number | null = null
    for (const s of valid) {
      if (last == null || s.t - last > stepMs * 2.2) {
        if (s.t - (last ?? from) > stepMs * 2.2) gaps.push([last ?? from, s.t])
        runs.push([])
      }
      runs[runs.length - 1].push(s)
      last = s.t
    }
    if (last != null && to - last > Math.max(stepMs * 2.2, 5 * 60e3)) gaps.push([last, to])
    return { lo, hi, runs, gaps, valid }
  }, [samples, stepMs, from, to])
  const y = (v: number) => T + (hi - v) / (hi - lo) * (H - T - B)
  const active = hover >= 0 ? hover : selected
  const point = samples[active]?.v != null ? samples[active] as { t: number, v: number } : null

  const nearest = (e: PointerEvent) => {
    const t = from + (e.clientX - ref.current!.getBoundingClientRect().left - L) / (width - L - R) * (to - from)
    return valid.reduce((a, b) => Math.abs(b.t - t) < Math.abs(a.t - t) ? b : a).i
  }
  const key = (e: KeyboardEvent) => {
    const step = { ArrowLeft: -1, ArrowRight: 1, PageUp: -12, PageDown: 12 }[e.key]
    if (!step) return
    e.preventDefault()
    const at = valid.findIndex(s => s.i === selected)
    onSelect(valid[at < 0 ? valid.length - 1 : Math.min(valid.length - 1, Math.max(0, at + step))].i)
  }
  const spanDays = (to - from) / 864e5
  const xTicks = useMemo(() => {
    const every = spanDays <= 1 ? (width < 500 ? 6 : 3) * 36e5 : Math.ceil(spanDays / (width < 500 ? 4 : 7)) * 864e5
    // Align to local midnight of the apiary.
    const midnight = from - ((([h, m]) => (h * 60 + m) * 6e4)(clock(from, tz).split(':').map(Number)))
    const out = []
    for (let t = midnight; t <= to; t += every) if (t >= from) out.push(t)
    return out
  }, [from, to, width, tz, spanDays])

  if (!valid.length) return <div ref={ref} className="empty">No valid readings in this period.</div>
  const end = runs[runs.length - 1].at(-1)!
  return <div ref={ref} className="chart">
    {width > 0 && <svg width={width} height={H} role="application" tabIndex={0} onKeyDown={key}
      aria-label={`${name} from ${stamp(new Date(from).toISOString(), tz)} to now, between ${kg(Math.min(...valid.map(s => s.v)))} and ${kg(Math.max(...valid.map(s => s.v)))} kg. Use the arrow keys to step through readings.`}
      onPointerMove={e => setHover(nearest(e))} onPointerLeave={() => setHover(-1)} onClick={e => onSelect(nearest(e as unknown as PointerEvent))}>
      {ticks(lo / 1000, hi / 1000, 4).map(v => <g key={v}><line x1={L} x2={width - R} y1={y(v * 1000)} y2={y(v * 1000)} className="grid" />
        <text x={L - 8} y={y(v * 1000) + 4} textAnchor="end">{v.toFixed((hi - lo) < 2500 ? 1 : 0)}</text></g>)}
      <text x={L - 8} y={12} textAnchor="end">kg</text>
      {gaps.map(([a, b]) => <g key={a}><rect x={x(a)} width={Math.max(0, x(b) - x(a))} y={T} height={H - T - B} className="gap" />
        {x(b) - x(a) > 66 && <text x={(x(a) + x(b)) / 2} y={T + 16} textAnchor="middle">No data</text>}</g>)}
      {xTicks.map(t => x(t) > L + 12 && x(t) < width - R - 16 && <text key={t} x={x(t)} y={H - 8} textAnchor="middle">{spanDays <= 1 ? clock(t, tz) : dayLabel(t, tz)}</text>)}
      {markers.map((m, i) => <g key={i} transform={`translate(${x(m.t)} 0)`} className="marker"><title>{m.label}</title>
        <line y1={T - 4} y2={H - B} /><path d={`M-6 ${T - 14}H6L0 ${T - 4}Z`} /></g>)}
      {runs.map((run, i) => run.length === 1
        ? <circle key={i} cx={x(run[0].t)} cy={y(run[0].v)} r={2} className="dot" />
        : <polyline key={i} points={run.map(s => `${x(s.t).toFixed(1)},${y(s.v).toFixed(1)}`).join(' ')} className="line" />)}
      <circle cx={x(end.t)} cy={y(end.v)} r={5} className="dot ring" />
      {point && <><line x1={x(point.t)} x2={x(point.t)} y1={T} y2={H - B} className="cross" /><circle cx={x(point.t)} cy={y(point.v)} r={5} className="dot ring" /></>}
    </svg>}
    {point && hover >= 0 && <div className="tip" style={{ left: Math.min(Math.max(x(point.t), 80), width - 80), top: Math.max(0, y(point.v) - 62) }}>
      <strong>{kg(point.v)} kg</strong>{stamp(new Date(point.t).toISOString(), tz)}</div>}
  </div>
}

/** Adjusted change per day. Days that cannot be compared stay visible as an empty slot with a reason. */
export function DailyChart ({ days }: { days: Day[] }) {
  const [ref, width] = useWidth()
  const [active, setActive] = useState(-1)
  const H = 210, top = 24, bottom = 26
  const shown = days.slice(width < 500 ? -14 : -30)
  const values = shown.map(d => d.adjusted_change_g ?? 0)
  const max = Math.max(200, ...values), min = Math.min(-200, ...values)
  const y = (v: number) => top + (max - v) / (max - min) * (H - top - bottom)
  const slot = (width - L - R) / Math.max(shown.length, 7)
  const bar = Math.min(24, slot - 2)
  const d = shown[active]
  const largest = values.reduce((a, v, i) => Math.abs(v) > Math.abs(values[a]) ? i : a, 0)
  return <div ref={ref} className="chart">
    {width > 0 && <svg width={width} height={H} role="img" aria-label="Adjusted weight change per day. The same values are in the table below." onPointerLeave={() => setActive(-1)}>
      {ticks(min / 1000, max / 1000, 3).map(v => <g key={v}><line x1={L} x2={width - R} y1={y(v * 1000)} y2={y(v * 1000)} className={v ? 'grid' : 'axis'} />
        <text x={L - 8} y={y(v * 1000) + 4} textAnchor="end">{v.toFixed(1).replace('-', '−')}</text></g>)}
      <text x={L - 8} y={12} textAnchor="end">kg</text>
      {shown.map((d, i) => {
        const v = d.adjusted_change_g, cx = L + slot * (i + 0.5), h = v == null ? 0 : Math.abs(y(v) - y(0)), up = (v ?? 0) >= 0, r = Math.min(4, h)
        return <g key={d.date} onPointerEnter={() => setActive(i)} onClick={() => setActive(i)}>
          <rect x={cx - slot / 2} y={0} width={slot} height={H} fill="transparent" />
          {v == null
            ? <text x={cx} y={y(0) - 6} textAnchor="middle">?</text>
            : <path className={up ? 'gain' : 'loss'} d={up
              ? `M${cx - bar / 2} ${y(0)}v${-(h - r)}q0 ${-r} ${r} ${-r}h${bar - 2 * r}q${r} 0 ${r} ${r}v${h - r}z`
              : `M${cx - bar / 2} ${y(0)}v${h - r}q0 ${r} ${r} ${r}h${bar - 2 * r}q${r} 0 ${r} ${-r}v${-(h - r)}z`} />}
          {i === largest && v != null && v !== 0 && <text x={cx} y={up ? y(v) - 6 : y(v) + 14} textAnchor="middle" className="strong">{signedKg(v)}</text>}
          {(shown.length - 1 - i) % Math.ceil(44 / slot) === 0 && <text x={cx} y={H - 6} textAnchor="middle">{dateLabel(d.date)}</text>}
        </g>
      })}
    </svg>}
    {d && <div className="tip" style={{ left: Math.min(Math.max(L + slot * (active + 0.5), 90), width - 90), top: 0 }}>
      <strong>{d.adjusted_change_g == null ? 'Not compared' : signedKg(d.adjusted_change_g) + ' kg'}</strong>{dateLabel(d.date)}{DAY_STATUS[d.status] && <> · {DAY_STATUS[d.status]}</>}</div>}
  </div>
}

export function Sparkline ({ values, label }: { values: (number | null)[], label: string }) {
  const ok = values.filter((v): v is number => v != null)
  if (ok.length < 2) return <span className="muted">Not enough days</span>
  const lo = Math.min(...ok), hi = Math.max(...ok), span = Math.max(400, hi - lo), mid = (lo + hi) / 2
  const at = (v: number, i: number) => [4 + i * 88 / Math.max(1, values.length - 1), 16 - (v - mid) / span * 22] as const
  let d = '', pen = false
  values.forEach((v, i) => { if (v == null) { pen = false; return } const [x, y] = at(v, i); d += `${pen ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`; pen = true })
  const last = values.length - 1
  return <svg width="96" height="32" role="img" aria-label={label} className="spark"><path d={d} className="line" />
    {values[last] != null && <circle cx={at(values[last]!, last)[0]} cy={at(values[last]!, last)[1]} r="3.5" className="dot" />}</svg>
}
