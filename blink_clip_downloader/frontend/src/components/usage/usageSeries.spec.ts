import { describe, expect, it } from 'vitest'
import type { AiUsage, TokenUsageModelRow } from '../../api/types'
import { OTHER_COLOR, SERIES_COLORS } from '../charts/palette'
import { cameraSeries, dailySeries, dayLabel, modelShares } from './usageSeries'

const usage = (overrides: Partial<AiUsage>) => ({ daily: [], by_model: [], ...overrides }) as unknown as AiUsage
const days = ['2026-01-04', '2026-01-05']
const row = (model: string, overrides: Partial<TokenUsageModelRow> = {}) =>
  ({
    model,
    analyses: 1,
    tokens_prompt: 10,
    tokens_completion: 5,
    escalated: false,
    cost: 1,
    ...overrides,
  }) as TokenUsageModelRow

describe('usage chart figures', () => {
  it('labels a day without moving it to another time zone', () => {
    expect(dayLabel('2026-12-04')).toBe('Dec 4')
    expect(dayLabel('2026-13-04')).toBe('2026-13-04')
    expect(dayLabel('today')).toBe('today')
  })

  it('has a figure for every day, zero where nothing ran', () => {
    const data = usage({
      chart_days: days,
      daily: [{ day: '2026-01-05', analyses: 3, tokens_prompt: 1, tokens_completion: 1, tokens_total: 2, cost: null }],
    })
    expect(dailySeries(data, 'analyses')).toEqual([0, 3])
    expect(dailySeries(data, 'cost')).toEqual([0, 0])
    expect(dailySeries(usage({ daily: undefined }), 'analyses')).toEqual([])
  })

  it('gives each camera its own colour by name', () => {
    const series = cameraSeries(
      usage({
        chart_days: days,
        daily_cameras: [
          { day: '2026-01-05', camera: 'Porch', analyses: 4 },
          { day: '2026-01-04', camera: 'Drive', analyses: 1 },
          // Older than the chart, so it has nowhere to go.
          { day: '2025-01-01', camera: 'Drive', analyses: 9 },
          { day: '2026-01-04', camera: '', analyses: 2 },
        ],
      }),
    )
    expect(series.map((s) => [s.label, s.data, s.color])).toEqual([
      ['Unknown camera', [2, 0], SERIES_COLORS[0]],
      ['Drive', [1, 0], SERIES_COLORS[1]],
      ['Porch', [0, 4], SERIES_COLORS[2]],
    ])
  })

  it('adds up the cameras there is no colour for', () => {
    const series = cameraSeries(
      usage({
        chart_days: days,
        daily_cameras: ['a', 'b', 'c', 'd', 'e', 'f', 'g'].map((camera) => ({
          day: '2026-01-04',
          camera,
          analyses: 1,
        })),
      }),
    )
    expect(series.map((s) => s.label)).toEqual(['a', 'b', 'c', 'd', 'Other cameras'])
    expect(series[4]).toMatchObject({ data: [3, 0], color: OTHER_COLOR })
    expect(cameraSeries(usage({}))).toEqual([])
  })

  it('shares the cost or the tokens out by model and kind of use', () => {
    const data = usage({
      by_model: [
        row('small', { cost: 1 }),
        row('small', { escalated: true, cost: 4 }),
        row('small', { assistant: true, cost: 2 }),
        row('', { failed: true, cost: 3 }),
        row('unpriced', { cost: null, tokens_prompt: 90 }),
        row('untold', { cost: null, tokens_prompt: undefined, tokens_completion: undefined }),
      ],
    })
    expect(modelShares(data, 'cost').map((s) => [s.label, s.value])).toEqual([
      ['small (escalated)', 4],
      ['Unknown model (failed attempts)', 3],
      ['small (assistant questions)', 2],
      ['small', 1],
    ])
    expect(modelShares(data, 'tokens')[0]).toEqual({ label: 'unpriced', value: 95, color: SERIES_COLORS[0] })
    expect(modelShares(usage({ by_model: undefined }), 'cost')).toEqual([])
  })

  it('adds up the models there is no colour for', () => {
    const data = usage({ by_model: [7, 6, 5, 4, 3, 2].map((cost) => row(`m${cost}`, { cost })) })
    const shares = modelShares(data, 'cost')
    expect(shares.map((s) => s.label)).toEqual(['m7', 'm6', 'm5', 'm4', 'Other models'])
    expect(shares[4]).toMatchObject({ value: 5, color: OTHER_COLOR })
  })
})
