export interface Recording {
  incident_id: string
  duration_s: number
  metrics: number
}
export interface Signal {
  direction: 'up' | 'down'
  reference_median: number
  threshold: number
  bin_medians: number[]
}
export interface Alert {
  kind: 'alert'
  alert_id: string
  second: number
  estimated_onset_s: number
  diagnosis_due_s: number
  signals: Record<string, Signal>
}
export interface Evidence {
  id: string
  metric: string
  service: string
  before_samples: number
  after_samples: number
  before_median: number | null
  after_median: number | null
  change: number | null
  threshold: number | null
  metric_score: number | null
  status: 'above_threshold' | 'within_threshold' | 'insufficient_samples'
  trend?: (number | null)[]
}
export interface Service {
  service: string
  score: number | null
  rank: number | null
  evidence_id: string | null
}
export interface Diagnosis {
  outcome: 'ranked' | 'tied' | 'abstained'
  services: Service[]
  leaders: string[]
  explanation: string
  window_seconds: number
  trend_bin_seconds: number
  evidence: Evidence[]
  next_checks: { check: string }[]
}
export interface Report {
  kind: 'diagnosis'
  alert_id: string
  second: number
  result: Diagnosis
}
export interface Replay extends Recording {
  checks: { second: number; eligible: number; confirmed: number }[]
  events: (Alert | Report)[]
}

export const time = (s: number) =>
  [Math.floor(s / 60), s % 60].map(x => String(x).padStart(2, '0')).join(':')

export function number(n: number | null, precision = 4) {
  if (n === null) return '—'
  return String(Number(n.toPrecision(precision)))
}

export function visible(run: Replay, clock: number): Replay {
  return { ...run, duration_s: clock,
    checks: run.checks.filter(c => c.second <= clock),
    events: run.events.filter(e => e.second <= clock) }
}

export function inspect(run: Replay, preferred: string) {
  const alerts = run.events.filter(e => e.kind === 'alert')
  const reports = new Map(run.events.filter(e => e.kind === 'diagnosis')
    .map(e => [e.alert_id, e]))
  // Follow a newly completed diagnosis, but keep a simultaneous new alert
  // visible. An explicit history selection takes precedence over either.
  const latest = alerts.at(-1)
  const event = run.events.at(-1)
  const active = preferred || (event && latest && event.second > latest.second ? event.alert_id : '')
  const selected = alerts.find(a => a.alert_id === active) ?? latest
  const report = selected && reports.get(selected.alert_id)
  return { alerts, reports, selected, report }
}

// Open on the first available ranking for review. No injection metadata is used.
export function initialClock(run: Replay) {
  return run.events.find(e => e.kind === 'diagnosis' && e.result.leaders.length)?.second
    ?? run.events[0]?.second ?? 0
}

export function demo() {
  return { incident_id: 'inc_' + '0'.repeat(32), metrics: {
    checkoutservice_cpu: Array.from({ length: 481 }, (_, i) =>
      (i < 240 ? 1 : 12) * (1 + 0.08 * Math.sin(i / 9))),
    cartservice_cpu: Array(481).fill(2),
    paymentservice_mem: Array(481).fill(4),
  }}
}

export async function request<T>(path: string, signal: AbortSignal, body?: unknown): Promise<T> {
  const response = await fetch(path, {
    signal, ...(body ? { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body) } : {}),
  })
  if (!response.ok) throw new Error('Request failed (' + response.status + ')')
  return response.json()
}

export function exportReplay(run: Replay) {
  const blob = new Blob([JSON.stringify(run, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = 'rootiq-' + run.incident_id + '-' + run.duration_s + 's.json'
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
