export const CELLS = ['Left rear', 'Left front', 'Right rear', 'Right front']

/** Two decimals: the display must not suggest gram-level accuracy. */
export const kg = (g: number | null | undefined, digits = 2) => g == null ? '—' : (g / 1000).toFixed(digits).replace('-', '−').replace(/^−(0\.?0*)$/, '$1')
export const signedKg = (g: number | null | undefined) => {
  if (g == null) return '—'
  const s = kg(g)
  return /^0\.?0*$/.test(s) ? s : g > 0 ? '+' + s : s
}

export function ago (iso: string | null | undefined, now = Date.now()) {
  if (!iso) return 'never'
  const s = Math.max(0, Math.round((now - Date.parse(iso)) / 1000))
  if (s < 90) return `${s} s ago`
  if (s < 5400) return `${Math.round(s / 60)} min ago`
  if (s < 129600) return `${Math.round(s / 3600)} h ago`
  return `${Math.round(s / 86400)} days ago`
}

export const stamp = (iso: string, tz: string) =>
  new Intl.DateTimeFormat('en-GB', { timeZone: tz, day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }).format(new Date(iso))
export const clock = (iso: string | number, tz: string) =>
  new Intl.DateTimeFormat('en-GB', { timeZone: tz, hour: '2-digit', minute: '2-digit' }).format(new Date(iso))
export const dayLabel = (iso: string | number, tz: string) =>
  new Intl.DateTimeFormat('en-GB', { timeZone: tz, day: 'numeric', month: 'short' }).format(new Date(iso))
/** A calendar date that already is local to the apiary. */
export const dateLabel = (date: string) => dayLabel(date + 'T00:00:00Z', 'UTC')

export const STATE: Record<string, { label: string, tone: 'good' | 'warn' | 'bad' | 'idle' }> = {
  ok: { label: 'Measuring', tone: 'good' },
  offline: { label: 'Offline', tone: 'warn' },
  sensor_error: { label: 'Sensor fault', tone: 'warn' },
  no_measurements: { label: 'No measurements', tone: 'warn' },
  waiting: { label: 'Waiting for first reading', tone: 'idle' },
  no_scale: { label: 'No scale', tone: 'idle' }
}

export const RULE: Record<string, { title: string, advice: string }> = {
  rapid_loss: {
    title: 'Sudden weight loss',
    advice: 'Inspect this hive soon. Possible reasons include a swarm, a harvest or equipment change that was not recorded, a disturbance, or a scale fault.'
  },
  stores_review: {
    title: 'Losing weight for three days',
    advice: 'Check the food stores and recent weather. The scale cannot tell which part of the hive became lighter.'
  },
  board_offline: { title: 'Scale is offline', advice: 'Check power and Wi-Fi at the hive. Weights shown are the last ones received.' },
  telemetry_missing: { title: 'Scale sends no measurements', advice: 'The board is online but stopped measuring. Open the diagnostics and restart the board.' },
  sensor_fault: { title: 'A weight sensor is not reporting', advice: 'The total is unavailable until all four supports report. Check the wiring of the sensor named below.' }
}

export const OUTCOMES: Record<string, string> = {
  no_issue_found: 'No problem found', swarm_observed: 'Swarm observed', harvest: 'Harvest', equipment_change: 'Equipment change',
  disturbance: 'Disturbance', scale_fault: 'Scale fault', food_shortage: 'Food shortage', other: 'Other'
}

export const CATEGORY: Record<string, string> = {
  inspection: 'Inspection', feed: 'Feeding', harvest: 'Harvest', box_change: 'Box or equipment change', relocation: 'Relocation',
  colony_event: 'Colony event', other: 'Other'
}

export const DAY_STATUS: Record<string, string> = {
  ok: '', no_previous_baseline: 'No baseline the day before', insufficient_coverage: 'Too few valid readings',
  calibration_changed: 'Calibration changed', relocated: 'Hive was moved', intervention_in_baseline: 'Work during the baseline window',
  unknown_intervention: 'Recorded work with unknown mass'
}

export const REASON: Record<string, string> = {
  mass_changed: 'The weight changed after it was measured. Nothing was saved. Measure again.',
  unstable: 'The weight moved during the measurement. Let the hive settle and measure again.',
  support_missing: 'A support stopped reporting. Nothing was saved.',
  preview_expired: 'The measurement expired. Nothing was saved. Measure again.',
  preview_unknown: 'The scale restarted and forgot this measurement. Nothing was saved. Measure again.',
  calibration_changed: 'The calibration changed. Nothing was saved. Measure again.',
  tare_changed: 'Another tare was saved first. Reload the page.',
  installation_mismatch: 'The scale is not yet set to this hive. Wait a minute and try again.',
  expired: 'The scale did not act in time. Nothing was saved.',
  not_delivered: 'The scale could not be reached. Nothing was saved.',
  no_acknowledgement: 'The scale did not answer.',
  busy: 'The scale is already measuring. Wait a minute.',
  clock_not_synchronised: 'The scale does not know the time yet. Wait a minute and try again.',
  storage_error: 'The scale could not save it. The previous value is still in use.',
  pairing_closed: 'The pairing window closed. Press the setup button and try again.',
  proof_mismatch: 'The scale could not prove its identity. Check the setup label.',
  already_registered: 'This scale is already registered.',
  hive_already_has_a_scale: 'This hive already has a scale.'
}
export const reason = (code: string | null | undefined) => (code && REASON[code]) || 'The scale refused the request. Try again.'
