// What the Dashboard works out from the server's answers: its words and chart
// series. Kept apart from the page so each rule can be tested on its own.
import type { BatteryStatus, CameraHealthDevice, DashboardData, SyncModuleInfo } from '../../api/types'
import { OTHER_COLOR, SERIES_COLORS, chartInk } from '../charts/palette'

export type Severity = 'success' | 'warn' | 'danger' | 'secondary'

export function greeting(hour: number): string {
  if (hour >= 5 && hour < 12) return 'Good morning'
  if (hour >= 12 && hour < 18) return 'Good afternoon'
  return 'Good evening'
}

export function plural(count: number, one: string, many = `${one}s`): string {
  return `${count} ${count === 1 ? one : many}`
}

export function comparedWithYesterday(today: number, yesterday: number): string {
  const difference = today - yesterday
  if (difference === 0) return 'Same as yesterday'
  return `${difference > 0 ? '+' : '−'}${Math.abs(difference)} vs yesterday`
}

/** A small trend line, or nothing when there was nothing to draw. */
export function spark(values: number[], color = SERIES_COLORS[0]) {
  if (!values.some((value) => value > 0)) return null
  return {
    labels: values.map((_, i) => i),
    datasets: [{ data: values, borderColor: color, backgroundColor: `${color}2e`, fill: true, borderWidth: 2 }],
  }
}

export function hourLabel(hour: number): string {
  return `${hour % 12 || 12}${hour < 12 ? 'a' : 'p'}`
}

const SUBJECTS = [
  { key: 'person', label: 'People', color: SERIES_COLORS[0] },
  { key: 'vehicle', label: 'Vehicles', color: SERIES_COLORS[1] },
  { key: 'animal', label: 'Animals', color: SERIES_COLORS[2] },
  { key: 'other', label: 'Other', color: OTHER_COLOR },
] as const

/** Stacked bars for the past 24 hours. Without object detection there is
 *  nothing to split them by, so they are simply clips. */
export function hourSeries(data: DashboardData, dark: boolean) {
  const border = chartInk(dark).surface
  const bar = { borderRadius: 4, borderColor: border, borderWidth: { top: 2 } }
  return {
    labels: data.hours.map((h) => hourLabel(h.hour)),
    datasets: data.detection
      ? SUBJECTS.map((s) => ({
          ...bar,
          label: s.label,
          backgroundColor: s.color,
          data: data.hours.map((h) => h[s.key]),
        }))
      : [
          {
            ...bar,
            label: 'Clips',
            backgroundColor: SERIES_COLORS[0],
            data: data.hours.map((h) => h.person + h.vehicle + h.animal + h.other),
          },
        ],
  }
}

const VERDICTS = [
  { key: 'attention', label: 'Needs a look', color: '#e11d48' },
  { key: 'noted', label: 'Worth knowing', color: SERIES_COLORS[2] },
  { key: 'clear', label: 'All clear', color: SERIES_COLORS[1] },
  { key: 'unchecked', label: 'Not analyzed', color: OTHER_COLOR },
] as const

export function verdictRows(today: DashboardData['today']) {
  return VERDICTS.map((v) => ({ label: v.label, color: v.color, count: today[v.key] }))
}

export function verdictSeries(today: DashboardData['today'], dark: boolean) {
  const rows = verdictRows(today)
  return {
    labels: rows.map((r) => r.label),
    datasets: [
      {
        data: rows.map((r) => r.count),
        backgroundColor: rows.map((r) => r.color),
        borderColor: chartInk(dark).surface,
        borderWidth: 3,
      },
    ],
  }
}

/** Whether the whole system is armed, as the Sync Module tab has it. Null
 *  when Blink does not say. */
export function armState(modules: SyncModuleInfo[]): { label: string; severity: Severity } | null {
  const armed = modules.map((m) => m.armed).filter((value): value is boolean => value !== null)
  if (!armed.length) return null
  if (armed.every(Boolean)) return { label: 'Armed', severity: 'success' }
  if (armed.some(Boolean)) return { label: 'Partly armed', severity: 'warn' }
  return { label: 'Disarmed', severity: 'warn' }
}

export interface CameraRow {
  name: string
  lastSeen: string
  state: { label: string; severity: Severity } | null
}

/** What to say about each camera, worst news first. */
export function cameraRows(
  cameras: { camera: string; last_seen: string }[],
  health: CameraHealthDevice[],
  batteries: BatteryStatus[],
): CameraRow[] {
  return cameras.map((camera) => {
    const name = camera.camera.toLowerCase()
    const status = health.find((d) => d.kind === 'camera' && d.name.toLowerCase() === name)?.status
    const battery = batteries.find((b) => b.camera.toLowerCase() === name)
    let state: CameraRow['state'] = null
    if (status === 'offline' || status === 'module_offline') state = { label: 'Offline', severity: 'danger' }
    else if (battery?.battery_state === 'low') state = { label: 'Battery low', severity: 'warn' }
    else if (status === 'weak_wifi') state = { label: 'Weak Wi-Fi', severity: 'warn' }
    else if (status === 'healthy') state = { label: 'Online', severity: 'success' }
    return { name: camera.camera, lastSeen: camera.last_seen, state }
  })
}
