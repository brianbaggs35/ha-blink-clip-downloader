import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import DashboardPage from './DashboardPage.vue'
import * as ai from '../../api/ai'
import * as battery from '../../api/battery'
import * as budgetApi from '../../api/budget'
import * as cameraHealth from '../../api/cameraHealth'
import * as clips from '../../api/clips'
import * as dashboard from '../../api/dashboard'
import * as syncModule from '../../api/syncModule'
import type { DashboardData } from '../../api/types'
import { useClipViewerStore } from '../../stores/clipViewer'
import { useConnectionStore } from '../../stores/connection'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'

const day = (date: string, clipCount: number, extra = {}) => ({
  date,
  clips: clipCount,
  attention: 0,
  people: 0,
  household: 0,
  ...extra,
})

const DATA: DashboardData = {
  days: [day('2026-01-04', 3), day('2026-01-05', 5, { attention: 1, people: 2, household: 1 })],
  today: { attention: 1, noted: 0, clear: 4, unchecked: 0 },
  hours: [{ hour: 8, person: 2, vehicle: 1, animal: 0, other: 2 }],
  attention: [{ clip_id: 'c1', camera: 'Front Door', timestamp: '2026-01-05T08:00:00Z', summary: 'A stranger' }],
  detection: true,
}

function answers(overrides: { data?: DashboardData; aiOn?: boolean } = {}) {
  vi.spyOn(dashboard, 'getDashboard').mockResolvedValue(overrides.data ?? DATA)
  vi.spyOn(clips, 'getStats').mockResolvedValue({
    connected: true,
    total_count: 12,
    disk: { used_mb: 900 },
  } as never)
  vi.spyOn(clips, 'getCameras').mockResolvedValue([
    { camera: 'Front Door', last_seen: '2026-01-05T08:00:00Z' },
    { camera: 'Backyard', last_seen: '' },
  ] as never)
  vi.spyOn(cameraHealth, 'getCameraHealth').mockResolvedValue({
    devices: [
      { kind: 'camera', name: 'Front Door', status: 'healthy', wifi: null },
      { kind: 'camera', name: 'Backyard', status: 'weak_wifi', wifi: '-80 dBm' },
      { kind: 'sync_module', name: 'Home', status: 'offline', wifi: null },
    ],
  } as never)
  vi.spyOn(battery, 'getBatteryStatus').mockResolvedValue([
    { camera: 'Backyard', battery_state: 'low', battery_voltage: 104 },
    { camera: 'Porch', battery_state: 'low', battery_voltage: null },
  ] as never)
  vi.spyOn(syncModule, 'getSyncModules').mockResolvedValue([{ armed: true }] as never)
  vi.spyOn(ai, 'getAiUsage').mockResolvedValue({
    enabled: overrides.aiOn ?? true,
    daily: [{ cost: 0.1 }, { cost: null }, { cost: 0.2 }],
  } as never)
  vi.spyOn(budgetApi, 'getAiBudget').mockResolvedValue({
    enabled: overrides.aiOn ?? true,
    paid: true,
    spent_usd: 0.42,
    monthly_usd: 5,
    level: 'ok',
  } as never)
}

let wrapper: VueWrapper

async function show() {
  wrapper = mount(DashboardPage)
  await flushPromises()
  return wrapper
}

const tile = (key: string) => wrapper.find(`[data-tile="${key}"]`)
const button = (name: string) => wrapper.find(`button[aria-label="${name}"]`)

describe('DashboardPage', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    answers()
  })
  afterEach(() => {
    wrapper.unmount()
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  it('sums up today', async () => {
    await show()

    expect(tile('clips').text()).toContain('5')
    expect(tile('clips').text()).toContain('+2 vs yesterday')
    expect(tile('attention').text()).toContain('Flagged today')
    expect(tile('people').text()).toContain('1 with household')
    expect(tile('cost').text()).toContain('$0.42')
    expect(tile('cost').text()).toContain('8% of budget')
    const ring = wrapper.findAllComponents({ name: 'ChartStub' }).find((c) => c.props('type') === 'doughnut')!
    expect(ring.props('options').plugins.tooltip.callbacks.label({ parsed: 4 })).toBe('4 clips')
    expect(wrapper.find('[data-testid="dash-arm"]').text()).toContain('Armed')
    expect(wrapper.find('[data-testid="dash-subtitle"]').text()).toContain('5 things need a look')
    expect(wrapper.text()).toContain('Online')
    expect(wrapper.text()).toContain('Battery low')
    expect(wrapper.text()).toContain('No clips yet')
    expect(useConnectionStore().connected).toBe(true)
  })

  it('leads from each problem to where it is dealt with', async () => {
    await show()
    const viewer = useClipViewerStore()

    await button('Review: A stranger').trigger('click')
    await button('Details: Backyard has weak Wi-Fi').trigger('click')
    await button('Details: Home is offline').trigger('click')
    await button('Details: Backyard battery is low').trigger('click')
    await button('Details: Porch battery is low').trigger('click')
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'All clips')!
      .trigger('click')

    expect(viewer.clipId).toBe('c1')
    expect(wrapper.emitted('navigate')).toEqual([['status'], ['status'], ['status'], ['status'], ['library']])
    expect(wrapper.text()).toContain('1.04 V')
    expect(wrapper.text()).toContain('Replace it soon')
  })

  it('does without the AI tiles when there is no AI or detection', async () => {
    answers({
      aiOn: false,
      data: {
        ...DATA,
        days: [day('2026-01-04', 0), day('2026-01-05', 0)],
        attention: [],
        detection: false,
      },
    })
    vi.spyOn(cameraHealth, 'getCameraHealth').mockResolvedValue({ devices: [] } as never)
    vi.spyOn(battery, 'getBatteryStatus').mockResolvedValue([])
    vi.spyOn(clips, 'getCameras').mockResolvedValue([])
    vi.spyOn(syncModule, 'getSyncModules').mockResolvedValue([])
    await show()

    expect(tile('attention').exists()).toBe(false)
    expect(tile('people').exists()).toBe(false)
    expect(tile('cost').exists()).toBe(false)
    expect(tile('week').text()).toContain('Past 7 days')
    expect(tile('storage').text()).toContain('900 MB')
    expect(tile('storage').text()).toContain('12 clips kept')
    expect(wrapper.text()).toContain('Nothing needs your attention.')
    expect(wrapper.text()).toContain('No cameras yet.')
    expect(wrapper.text()).toContain('all quiet')
    expect(wrapper.text()).not.toContain('Today’s clips')
    expect(wrapper.find('[data-testid="dash-arm"]').exists()).toBe(false)
  })

  it('says so when there have been no clips today', async () => {
    answers({ data: { ...DATA, today: { attention: 0, noted: 0, clear: 0, unchecked: 0 } } })
    await show()

    expect(wrapper.text()).toContain('No clips yet today.')
  })

  it('warns of a budget nearly spent, or none set', async () => {
    vi.spyOn(budgetApi, 'getAiBudget').mockResolvedValue({
      enabled: true,
      paid: true,
      spent_usd: 1,
      monthly_usd: 0,
      level: 'warning',
    } as never)
    await show()

    expect(tile('cost').text()).toContain('No budget set')
    expect(tile('cost').find('.dash-icon.warn').exists()).toBe(true)
  })

  it('says when it cannot load, and recovers on the next refresh', async () => {
    vi.spyOn(dashboard, 'getDashboard').mockRejectedValueOnce(new Error('no'))
    vi.spyOn(clips, 'getStats').mockRejectedValue(new Error('no'))
    await show()

    expect(wrapper.text()).toContain('The dashboard could not be loaded.')

    useRefreshStore().bump()
    await flushPromises()

    expect(wrapper.text()).not.toContain('could not be loaded')
    expect(tile('clips').exists()).toBe(true)
  })

  it('refreshes once a minute while the page can be seen', async () => {
    vi.useFakeTimers()
    wrapper = mount(DashboardPage)
    await vi.advanceTimersByTimeAsync(60_000)
    expect(dashboard.getDashboard).toHaveBeenCalledTimes(2)

    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
    await vi.advanceTimersByTimeAsync(60_000)
    expect(dashboard.getDashboard).toHaveBeenCalledTimes(2)
    hidden.mockRestore()
  })

  it('ignores an answer that arrives after a newer one', async () => {
    let finishFirst: (value: DashboardData) => void = () => {}
    let failFirst: (error: Error) => void = () => {}
    vi.spyOn(dashboard, 'getDashboard').mockReturnValueOnce(new Promise((resolve) => (finishFirst = resolve)))
    vi.spyOn(clips, 'getCameras').mockReturnValueOnce(new Promise((_, reject) => (failFirst = reject)))
    wrapper = mount(DashboardPage)
    useRefreshStore().bump()
    await flushPromises()

    finishFirst({ ...DATA, days: [day('2026-01-04', 0), day('2026-01-05', 99)] })
    failFirst(new Error('late'))
    await flushPromises()

    expect(tile('clips').text()).not.toContain('99')
    expect(tile('clips').text()).toContain('5')
  })

  it('ignores a late failure too', async () => {
    let failFirst: (error: Error) => void = () => {}
    vi.spyOn(dashboard, 'getDashboard').mockReturnValueOnce(new Promise((_, reject) => (failFirst = reject)))
    let finishStats: (value: never) => void = () => {}
    vi.spyOn(clips, 'getStats').mockReturnValueOnce(new Promise((resolve) => (finishStats = resolve)))
    wrapper = mount(DashboardPage)
    useRefreshStore().bump()
    await flushPromises()

    failFirst(new Error('late'))
    finishStats({ connected: false } as never)
    await flushPromises()

    expect(wrapper.text()).not.toContain('could not be loaded')
    expect(useConnectionStore().connected).toBe(true)
  })

  it('copes with the parts Blink or the add-on leave out', async () => {
    answers({
      data: {
        ...DATA,
        days: [day('2026-01-04', 0), day('2026-01-05', 1)],
        today: { attention: 0, noted: 0, clear: 1, unchecked: 0 },
        attention: [{ clip_id: 'c2', camera: 'Porch', timestamp: '', summary: '' }],
      },
    })
    vi.spyOn(clips, 'getStats').mockResolvedValue({} as never)
    vi.spyOn(ai, 'getAiUsage').mockResolvedValue({ enabled: true } as never)
    vi.spyOn(cameraHealth, 'getCameraHealth').mockResolvedValue({
      devices: [
        { kind: 'camera', name: 'Porch', status: 'offline', wifi: null },
        { kind: 'sync_module', name: 'Home', status: 'weak_wifi', wifi: '-80 dBm' },
      ],
    } as never)
    await show()

    expect(wrapper.text()).toContain('A clip needs a look')
    expect(wrapper.text()).toContain('-80 dBm')
    expect(wrapper.find('.dash-ring-total').text()).toBe('1clip')
    expect(tile('clips').text()).toContain('+1 vs yesterday')
    expect(useConnectionStore().connected).toBeNull()

    vi.spyOn(budgetApi, 'getAiBudget').mockResolvedValue({ enabled: false } as never)
    useRefreshStore().bump()
    await flushPromises()

    expect(tile('storage').text()).toContain('0 MB')
    expect(tile('storage').text()).toContain('0 clips kept')
  })

  it('does not call the library empty when its figures cannot be loaded', async () => {
    answers()
    vi.spyOn(clips, 'getStats').mockRejectedValue(new Error('no'))
    vi.spyOn(budgetApi, 'getAiBudget').mockResolvedValue({ enabled: false } as never)
    await show()

    expect(tile('storage').text()).toContain('Not available right now')
    expect(tile('storage').text()).not.toContain('0')
  })

  it('still shows the cost when the usage history cannot be read', async () => {
    vi.spyOn(ai, 'getAiUsage').mockRejectedValue(new Error('no'))
    await show()

    expect(tile('cost').text()).toContain('$0.42')
    expect(tile('cost').find('.dash-spark').exists()).toBe(false)
  })

  it('starts a download and reports how it went', async () => {
    const download = vi.spyOn(clips, 'downloadNow').mockResolvedValue({ triggered: true })
    await show()
    const toast = useToastStore()
    const shown = vi.spyOn(toast, 'show')
    const press = () =>
      wrapper
        .findAll('button')
        .find((b) => b.text() === 'Download now')!
        .trigger('click')

    await press()
    await flushPromises()
    expect(shown).toHaveBeenLastCalledWith('Checking Blink for new clips')

    download.mockRejectedValue(new Error('no'))
    await press()
    await flushPromises()
    expect(shown).toHaveBeenLastCalledWith('Could not start a download', true)
  })
})
