/** What the AI Usage charts plot, worked out from the usage payload. */
import type { AiUsage } from '../../api/types'
import { OTHER_COLOR, SERIES_COLORS } from '../charts/palette'

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

/** `2026-12-04` -> `Dec 4`; anything else is passed through. Not a Date: that
 *  would move the day for a browser in another time zone than the add-on. */
export function dayLabel(day: string): string {
  const parts = /^\d{4}-(\d{2})-(\d{2})$/.exec(day)
  const month = parts && MONTHS[Number(parts[1]) - 1]
  return month ? `${month} ${Number(parts[2])}` : day
}

/** One daily figure for every day the charts cover, zero where nothing ran. */
export function dailySeries(usage: AiUsage, field: 'analyses' | 'tokens_total' | 'cost'): number[] {
  const byDay = new Map((usage.daily || []).map((row) => [row.day, row[field] || 0]))
  return (usage.chart_days || []).map((day) => byDay.get(day) || 0)
}

export interface CameraSeries {
  label: string
  data: number[]
  color: string
}

/** Analyses per day for each camera. Colours go by name, so they stay put as
 *  the numbers change; cameras past the last colour are added up as "Other". */
export function cameraSeries(usage: AiUsage): CameraSeries[] {
  const days = usage.chart_days || []
  const rows = usage.daily_cameras || []
  const names = [...new Set(rows.map((row) => row.camera))].sort((a, b) => a.localeCompare(b))
  const named = names.length > SERIES_COLORS.length ? names.slice(0, SERIES_COLORS.length - 1) : names
  const series = new Map<string, CameraSeries>()
  for (const [i, name] of named.entries()) {
    series.set(name, { label: name || 'Unknown camera', data: days.map(() => 0), color: SERIES_COLORS[i] })
  }
  const other: CameraSeries = { label: 'Other cameras', data: days.map(() => 0), color: OTHER_COLOR }
  for (const row of rows) {
    const at = days.indexOf(row.day)
    if (at >= 0) (series.get(row.camera) || other).data[at] += row.analyses
  }
  const result = [...series.values()]
  if (names.length > named.length) result.push(other)
  return result
}

export interface Share {
  label: string
  value: number
  color: string
}

/** What each model (and kind of use) accounts for, largest first. */
export function modelShares(usage: AiUsage, by: 'cost' | 'tokens'): Share[] {
  const totals = new Map<string, number>()
  for (const row of usage.by_model || []) {
    let label = row.model || 'Unknown model'
    if (row.escalated) label += ' (escalated)'
    if (row.assistant) label += ' (assistant questions)'
    if (row.failed) label += ' (failed attempts)'
    const value = by === 'cost' ? row.cost || 0 : (row.tokens_prompt || 0) + (row.tokens_completion || 0)
    totals.set(label, (totals.get(label) || 0) + value)
  }
  const sorted = [...totals].filter(([, value]) => value > 0).sort((a, b) => b[1] - a[1])
  const fits = sorted.length <= SERIES_COLORS.length
  const shares = sorted
    .slice(0, fits ? sorted.length : SERIES_COLORS.length - 1)
    .map(([label, value], i) => ({ label, value, color: SERIES_COLORS[i] }))
  if (!fits) {
    const rest = sorted.slice(SERIES_COLORS.length - 1).reduce((sum, [, value]) => sum + value, 0)
    shares.push({ label: 'Other models', value: rest, color: OTHER_COLOR })
  }
  return shares
}
