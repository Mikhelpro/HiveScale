import { useCallback, useEffect, useRef, useState } from 'react'

export class ApiError extends Error {
  constructor (public status: number, message: string, public code?: string) { super(message) }
}

let csrf = ''
export const setCsrf = (token: string) => { csrf = token }

export async function api<T> (path: string, options: { method?: string, body?: unknown } = {}): Promise<T> {
  let r: Response
  try {
    r = await fetch('/api' + path, {
      method: options.method ?? 'GET',
      headers: { ...(options.body ? { 'Content-Type': 'application/json' } : {}), ...(options.method ? { 'X-CSRF-Token': csrf } : {}) },
      body: options.body ? JSON.stringify(options.body) : undefined
    })
  } catch {
    throw new ApiError(0, 'Cannot reach HiveScale. Check your connection.')
  }
  if (r.ok) return await r.json()
  const detail = (await r.json().catch(() => null))?.detail
  if (Array.isArray(detail)) throw new ApiError(r.status, detail.map(d => String(d.msg).replace('Value error, ', '')).join('. '))
  if (detail?.message) throw new ApiError(r.status, detail.message, detail.code)
  throw new ApiError(r.status, typeof detail === 'string' ? detail : 'The request failed. Try again.')
}

export const post = <T,>(path: string, body: unknown = {}) => api<T>(path, { method: 'POST', body })

/** Loads a path and refreshes it while the page is visible. Old data stays on screen when a refresh fails. */
export function useApi<T> (path: string | null, everyMs = 0) {
  const [state, set] = useState<{ path: string | null, data?: T, error?: ApiError }>({ path })
  const current = useRef(path)
  current.current = path
  const load = useCallback(async () => {
    if (!path) return
    try {
      const data = await api<T>(path)
      if (current.current === path) set({ path, data })
    } catch (e) {
      if (current.current === path) set(s => ({ path, data: s.path === path ? s.data : undefined, error: e as ApiError }))
    }
  }, [path])
  useEffect(() => {
    load()
    if (!everyMs) return
    const id = setInterval(() => { if (!document.hidden) load() }, everyMs)
    return () => clearInterval(id)
  }, [load, everyMs])
  const fresh = state.path === path
  return { data: fresh ? state.data : undefined, error: fresh ? state.error : undefined, reload: load }
}

export type Role = 'viewer' | 'beekeeper' | 'technician' | 'owner'
export interface Org { id: string, name: string, synthetic: boolean, role: Role, can_view_location: boolean }
export interface Me { id: string, email: string, name: string, csrf: string, organizations: Org[] }
export interface Apiary {
  id: string, name: string, timezone: string, baseline_start: string, baseline_minutes: number, has_location: boolean
  location_visible: boolean, location?: { latitude: number, longitude: number, source: string }
}
export interface Alert {
  id: string, hive_id: string, hive_name: string | null, timezone: string | null, device_id: string, rule: string, severity: 'critical' | 'warning' | 'info'
  evidence: Record<string, any>, first_seen: string, last_seen: string, acknowledged_at: string | null, acknowledged_by: string | null
  resolved_at: string | null, resolution: string | null, outcome: string | null, outcome_note: string | null
}
export interface Reading {
  observed_at: string, gross_g: number | null, net_g: number | null, cell_g: (number | null)[], range_g: number | null
  valid_seconds: number, window_s: number, faults: string[], time_quality: string, tare_version: number, calibration_version: number
}
export interface Device {
  id: string, synthetic: boolean, firmware: string | null, connected: boolean, ready_for_commands: boolean
  last_contact_at: string | null, calibration_version: number | null, tare_version: number | null
}
export interface Day {
  date: string, baseline_g: number | null, valid_minutes: number, observed_change_g: number | null
  external_change_g: number | null, adjusted_change_g: number | null, status: string
}
export type HiveState = 'ok' | 'offline' | 'sensor_error' | 'no_measurements' | 'waiting' | 'no_scale'
interface HiveBase {
  id: string, name: string, alerts: Alert[], state: HiveState, colony: { label: string, started_at: string } | null
  installation: { id: string, started_at: string, change_only: boolean, start_reference_g: number | null, start_reference_at: string | null } | null
  device: Device | null, last_valid: Reading | null, last_reading: Reading | null
  empty_equipment_g: number | null, change_since_start_g: number | null
}
export interface HiveRow extends HiveBase {
  apiary_id: string, apiary_name: string, timezone: string, latest_day: Day | null, trend: { date: string, baseline_g: number | null }[]
}
export interface Hive extends HiveBase { now: string, apiary: Apiary, role: Role }
export interface Overview { now: string, apiaries: Apiary[], hives: HiveRow[] }
export interface Event {
  id: string, category: string, started_at: string, ended_at: string | null, mass_known: boolean, mass_delta_g: number | null
  equipment_delta_g: number | null, extracted_honey_g: number | null, notes: string | null, operator: string | null
  replaced_by: string | null, voided_at: string | null
}
export interface Tare {
  id: string, version: number, mass_g: number, equipment: string[], range_g: number | null, valid_seconds: number | null
  effective_at: string, operator: string | null, device_id: string
}
export interface Point {
  t: string, gross_g: number | null, net_g: number | null, cell_g: (number | null)[], range_g: number | null, faults: string[]
  time_quality: string, records: number, valid: number
}
export interface Series {
  range: string, from: string, to: string, step_s: number, points: Point[], events: Event[], tares: Tare[], has_undated_readings: boolean
}
export interface Command {
  id: string, state: 'pending' | 'sent' | 'applied' | 'rejected' | 'expired' | 'unconfirmed', reason: string | null
  result: Record<string, any> | null, expires_at: string
}

const RANK: Record<Role, number> = { viewer: 0, beekeeper: 1, technician: 2, owner: 3 }
export const atLeast = (role: Role | undefined, need: Role) => !!role && RANK[role] >= RANK[need]
