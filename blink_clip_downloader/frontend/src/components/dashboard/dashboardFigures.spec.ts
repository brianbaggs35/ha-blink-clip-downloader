import { describe, expect, it } from 'vitest'
import {
  armState,
  cameraRows,
  comparedWithYesterday,
  greeting,
  hourLabel,
  hourSeries,
  plural,
  spark,
  verdictRows,
  verdictSeries,
} from './dashboardFigures'
import type { BatteryStatus, CameraHealthDevice, DashboardData, SyncModuleInfo } from '../../api/types'

const DATA: DashboardData = {
  days: [],
  today: { attention: 1, noted: 2, clear: 3, unchecked: 4 },
  hours: [{ hour: 0, person: 1, vehicle: 2, animal: 3, other: 4 }],
  attention: [],
  detection: true,
}

const module = (armed: boolean | null) => ({ armed }) as SyncModuleInfo
const device = (name: string, status: string, kind = 'camera') => ({ name, status, kind }) as CameraHealthDevice

describe('dashboard figures', () => {
  it('greets by the time of day', () => {
    expect(greeting(5)).toBe('Good morning')
    expect(greeting(12)).toBe('Good afternoon')
    expect(greeting(18)).toBe('Good evening')
    expect(greeting(2)).toBe('Good evening')
  })

  it('counts in words', () => {
    expect(plural(1, 'clip')).toBe('1 clip')
    expect(plural(0, 'clip')).toBe('0 clips')
    expect(plural(2, 'thing needs', 'things need')).toBe('2 things need')
  })

  it('compares today with yesterday', () => {
    expect(comparedWithYesterday(4, 4)).toBe('Same as yesterday')
    expect(comparedWithYesterday(6, 4)).toBe('+2 vs yesterday')
    expect(comparedWithYesterday(1, 4)).toBe('−3 vs yesterday')
  })

  it('draws a trend only when there is something in it', () => {
    expect(spark([0, 0])).toBeNull()
    expect(spark([0, 2], '#000000')?.datasets[0]).toMatchObject({ data: [0, 2], borderColor: '#000000' })
  })

  it('labels hours as a clock would', () => {
    expect([0, 9, 12, 23].map(hourLabel)).toEqual(['12a', '9a', '12p', '11p'])
  })

  it('stacks the past day by what was in the clips', () => {
    const series = hourSeries(DATA, true)

    expect(series.labels).toEqual(['12a'])
    expect(series.datasets.map((d) => [d.label, d.data[0]])).toEqual([
      ['People', 1],
      ['Vehicles', 2],
      ['Animals', 3],
      ['Other', 4],
    ])
  })

  it('shows plain clips when nothing says what was in them', () => {
    const series = hourSeries({ ...DATA, detection: false }, false)

    expect(series.datasets).toHaveLength(1)
    expect(series.datasets[0]).toMatchObject({ label: 'Clips', data: [10] })
  })

  it('names each slice of today', () => {
    expect(verdictRows(DATA.today).map((r) => [r.label, r.count])).toEqual([
      ['Needs a look', 1],
      ['Worth knowing', 2],
      ['All clear', 3],
      ['Not analyzed', 4],
    ])
    expect(verdictSeries(DATA.today, true).datasets[0].data).toEqual([1, 2, 3, 4])
  })

  it('says whether the system is armed', () => {
    expect(armState([])).toBeNull()
    expect(armState([module(null)])).toBeNull()
    expect(armState([module(true), module(null)])).toEqual({ label: 'Armed', severity: 'success' })
    expect(armState([module(true), module(false)])).toEqual({ label: 'Partly armed', severity: 'warn' })
    expect(armState([module(false)])).toEqual({ label: 'Disarmed', severity: 'warn' })
  })

  it('gives each camera its worst news', () => {
    const names = ['Off', 'Gone', 'Flat', 'Weak', 'Fine', 'Quiet']
    const rows = cameraRows(
      names.map((camera) => ({ camera, last_seen: '' })),
      [
        device('off', 'offline'),
        device('Gone', 'module_offline'),
        device('Flat', 'weak_wifi'),
        device('Weak', 'weak_wifi'),
        device('Fine', 'healthy'),
        device('Quiet', 'healthy', 'sync_module'),
      ],
      [{ camera: 'flat', battery_state: 'low' } as BatteryStatus],
    )

    expect(rows.map((r) => r.state?.label ?? null)).toEqual([
      'Offline',
      'Offline',
      'Battery low',
      'Weak Wi-Fi',
      'Online',
      null,
    ])
  })
})
