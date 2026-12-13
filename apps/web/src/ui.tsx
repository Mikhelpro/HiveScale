import { useEffect, useRef, type ReactNode } from 'react'
import type { ApiError, HiveState } from './api'
import { CELLS, kg, STATE } from './format'

const GLYPH = { good: '●', warn: '▲', bad: '■', idle: '○' }

export const Pill = ({ tone, children }: { tone: keyof typeof GLYPH, children: ReactNode }) =>
  <span className={`pill ${tone}`}><span aria-hidden>{GLYPH[tone]}</span> {children}</span>

export const StatePill = ({ state }: { state: HiveState }) => <Pill tone={STATE[state].tone}>{STATE[state].label}</Pill>

export function Problem ({ error, retry }: { error: ApiError, retry?: () => void }) {
  const denied = error.status === 403 || error.status === 404
  return <section className="center" role="alert">
    <h2>{error.status === 404 ? 'Not available' : denied ? 'No access' : 'Could not load this page'}</h2>
    <p>{error.status === 404 ? 'This does not exist, or your account has no access to it.' : error.message}</p>
    {retry && !denied && <button onClick={retry}>Try again</button>}
  </section>
}

export const Loading = ({ what }: { what: string }) => <section className="center" role="status"><p>Loading {what}…</p></section>

export function Dialog ({ title, onClose, children }: { title: string, onClose: () => void, children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => { const d = ref.current!; if (!d.open) d.showModal(); return () => d.close() }, [])
  return <dialog ref={ref} aria-label={title} onCancel={e => { e.preventDefault(); onClose() }}>
    <div className="row"><h2>{title}</h2><button type="button" className="quiet" onClick={onClose}>Close</button></div>
    {children}
  </dialog>
}

/** The frame illustration of the commissioning page. Cell order and pin labels are fixed. */
export function Frame ({ cells, selected, onSelect }: { cells: (number | null)[] | null, selected: number, onSelect: (i: number) => void }) {
  return <svg viewBox="0 0 520 356" role="group" aria-label="Scale seen from above, two sensors on each side rail">
    <defs><pattern id="comb" width="48" height="28" patternUnits="userSpaceOnUse">
      <path d="M0 0H8L16 14 8 28H0 M16 14H32L40 0H48 M32 14L40 28H48" fill="none" stroke="#d69b31" opacity=".35" /></pattern></defs>
    <rect x="122" y="46" width="276" height="276" rx="13" fill="#14392c" opacity=".16" />
    <rect x="122" y="38" width="276" height="276" rx="13" fill="#3d6153" />
    <rect x="143" y="59" width="234" height="234" rx="4" fill="#ffda83" /><rect x="143" y="59" width="234" height="234" fill="url(#comb)" />
    <g fill="#ffc043" stroke="#243c31" strokeWidth="5" transform="translate(260 176) rotate(28)" aria-hidden>
      <ellipse cx="-23" cy="-5" rx="16" ry="24" fill="#fffef4" /><ellipse cx="23" cy="-5" rx="16" ry="24" fill="#fffef4" />
      <ellipse rx="17" ry="29" /><path d="M-17 0H17 M-14 14H14" strokeWidth="8" /><circle cy="-23" r="12" fill="#243c31" /></g>
    <text x="260" y="344" fill="#496457" textAnchor="middle" fontSize="12" letterSpacing="3">FRONT</text>
    {CELLS.map((name, i) => {
      const missing = cells && cells[i] == null
      const label = !cells ? '—' : missing ? 'No data' : kg(cells[i]) + ' kg'
      const pick = () => onSelect(selected === i ? -1 : i)
      return <g key={i} transform={`translate(${i < 2 ? 132 : 388} ${i % 2 ? 254 : 98})`} role="button" tabIndex={0} aria-pressed={selected === i}
        aria-label={`C${i + 1} ${name}, ${label}. Show history`} onClick={pick}
        onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick() } }}>
        <rect x="-62" y="-32" width="124" height="64" rx="12" fill={selected === i ? '#ffbd40' : missing ? '#fff0df' : '#fff'} stroke={missing ? '#973f12' : '#cbd6c9'} />
        <text textAnchor="middle" fill={missing && selected !== i ? '#973f12' : '#173b32'}>
          <tspan y="-7" fontSize="13">C{i + 1} · {name}</tspan><tspan x="0" y="16" fontWeight="bold" fontSize="17">{label}</tspan></text>
      </g>
    })}
  </svg>
}
