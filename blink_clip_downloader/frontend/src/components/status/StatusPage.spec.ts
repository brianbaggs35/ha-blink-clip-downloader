import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import StatusPage from './StatusPage.vue'
import BatteryHistoryModal from './BatteryHistoryModal.vue'
import { useConnectionStore } from '../../stores/connection'
import { useDateFilterStore } from '../../stores/dateFilter'
import { useRefreshStore } from '../../stores/refresh'

const STATS = {
  connected: true,
  account_id: 'acct-1',
  last_download: '2026-01-05T10:00:00Z',
  total_count: 42,
  today_count: 3,
  week_count: 10,
  starred_count: 5,
  archived_count: 1,
  disk: {
    used_bytes: 900,
    used_mb: 900,
    free_bytes: 1000,
    free_gb: 1,
    total_bytes: 2000,
    total_gb: 2,
    quota_bytes: 1000,
    quota_gb: 1,
  },
}
const CAMERAS = [{ camera: 'front', total: 10, size_bytes: 0, today: 2, this_week: 5, last_seen: '' }]
const ACTIVITY = [{ date: '2026-01-05', hour: 8, count: 4 }]
const BATTERY_STATUS = [
  {
    camera: 'Front Door',
    battery_state: 'ok',
    battery_level: 3,
    battery_voltage: 165,
    recorded_at: '2026-01-05T08:00:00Z',
    temperature_c: 21.5,
    temperature_f: 70.7,
  },
  {
    camera: 'Backyard',
    battery_state: 'low',
    battery_level: 0,
    battery_voltage: 105,
    recorded_at: '2026-01-05T09:00:00Z',
    temperature_c: null,
    temperature_f: null,
  },
]
const BATTERY_HISTORY = [
  {
    camera: 'Backyard',
    battery_state: 'low',
    battery_level: 0,
    battery_voltage: 105,
    recorded_at: '2026-01-05T09:00:00Z',
  },
  {
    camera: 'Backyard',
    battery_state: 'ok',
    battery_level: 3,
    battery_voltage: 170,
    recorded_at: '2026-01-01T09:00:00Z',
  },
]
const AI_STATUS = {
  enabled: true,
  prompt_debug_enabled: false,
  ai_online: true,
  provider: 'anthropic',
  model: 'claude-haiku-4-5',
  smtp_configured: false,
  queue: {
    pending: 2,
    processing: 0,
    completed: 5,
    failed: 0,
    in_schedule: true,
    min_confidence: 0.5,
    schedule_start: null,
    schedule_end: null,
  },
  analysis_stats: {
    total_analyzed: 20,
    suspicious_count: 3,
    total_frames_analyzed: 100,
    frames_analyzed_today: 5,
    last_analysis: null,
  },
}

const CAMERA_HEALTH = {
  alerts_enabled: false,
  wait_minutes: 15,
  devices: [{ kind: 'camera', name: 'Porch', status: 'offline', since: null, wifi: null }],
}

function mockFetch(statsOverride: Record<string, unknown> = {}) {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      if (url.startsWith('/api/stats'))
        return Promise.resolve({ ok: true, json: () => Promise.resolve({ ...STATS, ...statsOverride }) })
      if (url.startsWith('/api/cameras')) return Promise.resolve({ ok: true, json: () => Promise.resolve(CAMERAS) })
      if (url.startsWith('/api/activity')) return Promise.resolve({ ok: true, json: () => Promise.resolve(ACTIVITY) })
      if (url.startsWith('/api/ai/status')) return Promise.resolve({ ok: true, json: () => Promise.resolve(AI_STATUS) })
      if (url.startsWith('/api/battery/history/'))
        return Promise.resolve({ ok: true, json: () => Promise.resolve(BATTERY_HISTORY) })
      if (url.startsWith('/api/battery/status'))
        return Promise.resolve({ ok: true, json: () => Promise.resolve(BATTERY_STATUS) })
      if (url.startsWith('/api/camera-health'))
        return Promise.resolve({ ok: true, json: () => Promise.resolve(CAMERA_HEALTH) })
      return Promise.reject(new Error(`unexpected fetch ${url}`))
    }),
  )
}

describe('StatusPage', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    mockFetch()
  })
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('shows the camera health card with the other cards', async () => {
    mockFetch()
    const wrapper = mount(StatusPage)
    await flushPromises()
    expect(wrapper.find('[data-testid="camera-health"]').text()).toContain('Porch')
    wrapper.unmount()
  })

  it('shows a loading state, then renders all cards once data resolves', async () => {
    const wrapper = mount(StatusPage)
    // The page header, unlike every other tab, used to be missing entirely —
    // it must show regardless of loading/error/loaded state, not just once
    // data resolves.
    expect(wrapper.find('h2').text()).toBe('Status')
    // Skeleton placeholders, not real data, while the initial load is in flight.
    expect(wrapper.findAllComponents({ name: 'Skeleton' }).length).toBeGreaterThan(0)
    expect(wrapper.text()).not.toContain('Connected')
    await flushPromises()
    expect(wrapper.find('h2').text()).toBe('Status')
    expect(wrapper.text()).toContain('Connected')
    expect(wrapper.text()).toContain('acct-1')
    expect(wrapper.text()).toContain('42')
    expect(wrapper.text()).toContain('900 MB')
    expect(wrapper.text()).toContain('front')
    expect(wrapper.text()).toContain('Anthropic (Claude)')
    expect(wrapper.text()).toContain('Online')
  })

  it('lets the Last download value wrap instead of truncating it with an ellipsis', async () => {
    const wrapper = mount(StatusPage)
    await flushPromises()
    const lastDownloadRow = wrapper.findAll('.status-row').find((r) => r.text().startsWith('Last download'))!
    expect(lastDownloadRow.find('.val').classes()).toContain('wrap')
  })

  it('shows the newest clip and marks it when a connected feed has gone quiet for a day', async () => {
    const stale = new Date(Date.now() - 3 * 24 * 60 * 60 * 1000).toISOString()
    mockFetch({ newest_clip_at: stale })
    const wrapper = mount(StatusPage)
    await flushPromises()
    const row = wrapper.find('[data-testid="newest-clip"]')
    expect(row.exists()).toBe(true)
    expect(row.text()).toContain('Newest clip')
    expect(row.find('.val').classes()).toContain('warn')
  })

  it('does not warn about a recent newest clip, a disconnected account or an unreadable date', async () => {
    mockFetch({ newest_clip_at: new Date(Date.now() - 60 * 60 * 1000).toISOString() })
    let wrapper = mount(StatusPage)
    await flushPromises()
    expect(wrapper.find('[data-testid="newest-clip"] .val').classes()).not.toContain('warn')

    mockFetch({ connected: false, newest_clip_at: '2020-01-01T00:00:00Z' })
    wrapper = mount(StatusPage)
    await flushPromises()
    expect(wrapper.find('[data-testid="newest-clip"] .val').classes()).not.toContain('warn')

    mockFetch({ newest_clip_at: 'not a date' })
    wrapper = mount(StatusPage)
    await flushPromises()
    expect(wrapper.find('[data-testid="newest-clip"]').exists()).toBe(false)

    mockFetch({})
    wrapper = mount(StatusPage)
    await flushPromises()
    expect(wrapper.find('[data-testid="newest-clip"]').exists()).toBe(false)
  })

  it('warns when Blink has listed no clip for hours, and says the saved clips are safe', async () => {
    mockFetch({ download_retries: { retrying: 0, given_up: 0, quiet_hours: 30 } })
    const wrapper = mount(StatusPage)
    await flushPromises()
    const banner = wrapper.find('[data-testid="quiet-feed"]')
    expect(banner.text()).toContain('has not listed a new clip for 30 hours')
    expect(banner.text()).toContain('saved clips are still in the Library')

    mockFetch({ download_retries: { retrying: 0, given_up: 0, quiet_hours: null } })
    const calm = mount(StatusPage)
    await flushPromises()
    expect(calm.find('[data-testid="quiet-feed"]').exists()).toBe(false)
  })

  it('hides the download retry rows when nothing is owed', async () => {
    const wrapper = mount(StatusPage)
    await flushPromises()
    expect(wrapper.find('[data-testid="download-retrying"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="download-given-up"]').exists()).toBe(false)
  })

  it('shows clips waiting on a retry and clips given up on', async () => {
    Object.assign(STATS, { download_retries: { retrying: 2, given_up: 1 } })
    try {
      const wrapper = mount(StatusPage)
      await flushPromises()
      const retrying = wrapper.find('[data-testid="download-retrying"]')
      expect(retrying.text()).toContain('Retrying downloads')
      expect(retrying.find('.val').text()).toBe('2 clips')
      expect(retrying.find('.val').classes()).toContain('warn')
      const givenUp = wrapper.find('[data-testid="download-given-up"]')
      expect(givenUp.text()).toContain('Downloads given up (7 days)')
      expect(givenUp.find('.val').text()).toBe('1 clip')
      expect(givenUp.find('.val').classes()).toContain('err')
    } finally {
      delete (STATS as Record<string, unknown>).download_retries
    }
  })

  it('shows only the row that has something in it', async () => {
    Object.assign(STATS, { download_retries: { retrying: 0, given_up: 3 } })
    try {
      const wrapper = mount(StatusPage)
      await flushPromises()
      expect(wrapper.find('[data-testid="download-retrying"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="download-given-up"] .val').text()).toBe('3 clips')
    } finally {
      delete (STATS as Record<string, unknown>).download_retries
    }
  })

  it('reports connectivity to the shared connection store', async () => {
    const wrapper = mount(StatusPage)
    await flushPromises()
    expect(useConnectionStore().connected).toBe(true)
    wrapper.unmount()
  })

  it('requests a date filter when an activity bar is clicked', async () => {
    const wrapper = mount(StatusPage)
    await flushPromises()
    await wrapper.find('.act-bar-wrap').trigger('click')
    expect(useDateFilterStore().date).toBe('2026-01-05')
  })

  it('closes the battery history modal when it emits close', async () => {
    const wrapper = mount(StatusPage)
    await flushPromises()
    await wrapper.find('.battery-tile').trigger('click')
    await flushPromises()
    expect(wrapper.findComponent(BatteryHistoryModal).exists()).toBe(true)

    await wrapper.findComponent(BatteryHistoryModal).vm.$emit('close')
    await flushPromises()
    expect(wrapper.findComponent(BatteryHistoryModal).exists()).toBe(false)
  })

  it('shows an error state when the fetch fails', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve({ ok: false, status: 500, statusText: 'err', text: () => Promise.resolve('') })),
    )
    const wrapper = mount(StatusPage)
    await flushPromises()
    expect(wrapper.text()).toContain('Failed to load status.')
  })

  it('reloads when the refresh store ticks', async () => {
    const wrapper = mount(StatusPage)
    await flushPromises()
    const calls = vi.mocked(fetch).mock.calls.length
    useRefreshStore().bump()
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls.length).toBeGreaterThan(calls)
    wrapper.unmount()
  })

  it('does not blank the dashboard for a background refresh', async () => {
    // The shared signal fires from other tabs' actions, not just a manual
    // refresh — replacing a page someone is reading with skeleton cards is
    // not the right response to one.
    const wrapper = mount(StatusPage)
    await flushPromises()
    expect(wrapper.findAll('.skeleton')).toHaveLength(0)
    useRefreshStore().bump()
    expect(wrapper.findAll('.skeleton')).toHaveLength(0)
    await flushPromises()
    wrapper.unmount()
  })

  it('ignores a slow earlier refresh that answers after a newer one', async () => {
    const pending: ((v: unknown) => void)[] = []
    let statsCalls = 0
    const base = vi.mocked(fetch).getMockImplementation()!
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url.startsWith('/api/stats')) {
          statsCalls += 1
          if (statsCalls > 1) return new Promise((resolve) => pending.push(resolve))
        }
        return base(url, opts)
      }),
    )
    const wrapper = mount(StatusPage)
    await flushPromises()
    useRefreshStore().bump()
    await flushPromises()
    useRefreshStore().bump()
    await flushPromises()
    expect(pending).toHaveLength(2)
    pending[1]({ ok: true, status: 200, json: () => Promise.resolve({ total_count: 42 }) })
    await flushPromises()
    pending[0]({ ok: true, status: 200, json: () => Promise.resolve({ total_count: 9999 }) })
    await flushPromises()
    expect(wrapper.text()).not.toContain('9999')
    wrapper.unmount()
  })

  it('does not surface an error from a refresh the page has moved past', async () => {
    const pending: { resolve: (v: unknown) => void; reject: (e: Error) => void }[] = []
    let statsCalls = 0
    const base = vi.mocked(fetch).getMockImplementation()!
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url.startsWith('/api/stats')) {
          statsCalls += 1
          if (statsCalls > 1) return new Promise((resolve, reject) => pending.push({ resolve, reject }))
        }
        return base(url, opts)
      }),
    )
    const wrapper = mount(StatusPage)
    await flushPromises()
    useRefreshStore().bump()
    await flushPromises()
    useRefreshStore().bump()
    await flushPromises()

    pending[1].resolve({ ok: true, status: 200, json: () => Promise.resolve({ total_count: 42 }) })
    await flushPromises()
    pending[0].reject(new Error('down'))
    await flushPromises()
    expect(wrapper.text()).not.toContain('Failed to load status.')
    wrapper.unmount()
  })

  it('omits optional cards/rows when their data is minimal or absent', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.startsWith('/api/stats'))
          return Promise.resolve({
            ok: true,
            json: () =>
              Promise.resolve({
                connected: false,
                total_count: 0,
                today_count: 0,
                week_count: 0,
                starred_count: 0,
                archived_count: 0,
              }),
          })
        if (url.startsWith('/api/cameras')) return Promise.resolve({ ok: true, json: () => Promise.resolve([]) })
        if (url.startsWith('/api/activity')) return Promise.resolve({ ok: true, json: () => Promise.resolve([]) })
        if (url.startsWith('/api/ai/status'))
          return Promise.resolve({ ok: true, json: () => Promise.resolve({ enabled: false }) })
        if (url.startsWith('/api/battery/status')) return Promise.resolve({ ok: true, json: () => Promise.resolve([]) })
        return Promise.reject(new Error(`unexpected fetch ${url}`))
      }),
    )
    const wrapper = mount(StatusPage)
    await flushPromises()
    expect(wrapper.text()).toContain('Disconnected')
    expect(wrapper.text()).not.toContain('Account ID')
    expect(wrapper.text()).not.toContain('Storage')
    expect(wrapper.text()).not.toContain('Frames Analyzed')
    expect(wrapper.text()).not.toContain('Cameras (')
    expect(wrapper.text()).not.toContain('AI Analysis')
    wrapper.unmount()
  })

  it('shows zero values (not blank) for frames/camera/queue/disk-pct fallbacks', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.startsWith('/api/stats'))
          return Promise.resolve({
            ok: true,
            json: () =>
              Promise.resolve({
                ...STATS,
                disk: { ...STATS.disk, used_bytes: 0, used_mb: 0 },
              }),
          })
        if (url.startsWith('/api/cameras'))
          return Promise.resolve({
            ok: true,
            json: () =>
              Promise.resolve([{ camera: 'front', total: 0, size_bytes: 0, today: 0, this_week: 0, last_seen: '' }]),
          })
        if (url.startsWith('/api/activity')) return Promise.resolve({ ok: true, json: () => Promise.resolve(ACTIVITY) })
        if (url.startsWith('/api/ai/status'))
          return Promise.resolve({
            ok: true,
            json: () =>
              Promise.resolve({
                ...AI_STATUS,
                queue: { ...AI_STATUS.queue, pending: 0 },
                analysis_stats: { ...AI_STATUS.analysis_stats, frames_analyzed_today: 0 },
              }),
          })
        if (url.startsWith('/api/battery/status')) return Promise.resolve({ ok: true, json: () => Promise.resolve([]) })
        return Promise.reject(new Error(`unexpected fetch ${url}`))
      }),
    )
    const wrapper = mount(StatusPage)
    await flushPromises()
    expect(wrapper.text()).toContain('0 clips — 0 today')
    expect(wrapper.text()).toContain('Pending')
  })

  it('shows a disk usage card without a quota bar when no quota is configured', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.startsWith('/api/stats'))
          return Promise.resolve({
            ok: true,
            json: () =>
              Promise.resolve({
                connected: true,
                total_count: 1,
                today_count: 0,
                week_count: 0,
                starred_count: 0,
                archived_count: 0,
                disk: {
                  used_bytes: 100,
                  used_mb: 1,
                  free_bytes: 200,
                  free_gb: 1,
                  total_bytes: 300,
                  total_gb: 1,
                  quota_bytes: 0,
                  quota_gb: 0,
                },
              }),
          })
        if (url.startsWith('/api/cameras')) return Promise.resolve({ ok: true, json: () => Promise.resolve([]) })
        if (url.startsWith('/api/activity')) return Promise.resolve({ ok: true, json: () => Promise.resolve([]) })
        if (url.startsWith('/api/ai/status')) return Promise.resolve({ ok: true, json: () => Promise.resolve(null) })
        if (url.startsWith('/api/battery/status')) return Promise.resolve({ ok: true, json: () => Promise.resolve([]) })
        return Promise.reject(new Error(`unexpected fetch ${url}`))
      }),
    )
    const wrapper = mount(StatusPage)
    await flushPromises()
    expect(wrapper.text()).toContain('Storage')
    expect(wrapper.text()).not.toContain('Quota')
    expect(wrapper.text()).not.toContain('Free (quota)')
    wrapper.unmount()
  })

  it('shows used storage in GB with two decimals once it passes 1GB, like the Free and Quota rows', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.startsWith('/api/stats'))
          return Promise.resolve({
            ok: true,
            json: () => Promise.resolve({ ...STATS, disk: { ...STATS.disk, used_mb: 14552.5, quota_bytes: 0 } }),
          })
        if (url.startsWith('/api/cameras')) return Promise.resolve({ ok: true, json: () => Promise.resolve(CAMERAS) })
        if (url.startsWith('/api/activity')) return Promise.resolve({ ok: true, json: () => Promise.resolve(ACTIVITY) })
        if (url.startsWith('/api/ai/status'))
          return Promise.resolve({ ok: true, json: () => Promise.resolve(AI_STATUS) })
        if (url.startsWith('/api/battery/status')) return Promise.resolve({ ok: true, json: () => Promise.resolve([]) })
        return Promise.reject(new Error(`unexpected fetch ${url}`))
      }),
    )
    const wrapper = mount(StatusPage)
    await flushPromises()
    const used = wrapper.findAll('.status-row').find((row) => row.text().startsWith('Used'))
    expect(used?.text()).toContain('14.21 GB')
    expect(used?.text()).not.toContain('MB')
    wrapper.unmount()
  })

  it.each([
    ['the room left under the quota', 55.35, '44.65 GB'],
    ['room under 1 GB in MB', 99.5, '512 MB'],
    ['nothing once the quota is passed', 101, '0 MB'],
  ])('shows %s below the disk space', async (_name, usedGb, shown) => {
    const gb = 1024 ** 3
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.startsWith('/api/stats'))
          return Promise.resolve({
            ok: true,
            json: () =>
              Promise.resolve({
                ...STATS,
                disk: { ...STATS.disk, used_bytes: usedGb * gb, used_mb: usedGb * 1024, quota_bytes: 100 * gb },
              }),
          })
        if (url.startsWith('/api/cameras')) return Promise.resolve({ ok: true, json: () => Promise.resolve(CAMERAS) })
        if (url.startsWith('/api/activity')) return Promise.resolve({ ok: true, json: () => Promise.resolve(ACTIVITY) })
        if (url.startsWith('/api/ai/status'))
          return Promise.resolve({ ok: true, json: () => Promise.resolve(AI_STATUS) })
        if (url.startsWith('/api/battery/status')) return Promise.resolve({ ok: true, json: () => Promise.resolve([]) })
        return Promise.reject(new Error(`unexpected fetch ${url}`))
      }),
    )
    const wrapper = mount(StatusPage)
    await flushPromises()
    const rows = wrapper.findAll('.status-row').map((row) => row.text())
    const disk = rows.findIndex((text) => text.startsWith('Free (disk)'))
    expect(rows[disk + 1]).toBe(`Free (quota)${shown}`)
    wrapper.unmount()
  })

  it('flags disk usage above 90% as danger on both the value and the progress bar', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.startsWith('/api/stats'))
          return Promise.resolve({
            ok: true,
            json: () => Promise.resolve({ ...STATS, disk: { ...STATS.disk, used_bytes: 950, used_mb: 950 } }),
          })
        if (url.startsWith('/api/cameras')) return Promise.resolve({ ok: true, json: () => Promise.resolve(CAMERAS) })
        if (url.startsWith('/api/activity')) return Promise.resolve({ ok: true, json: () => Promise.resolve(ACTIVITY) })
        if (url.startsWith('/api/ai/status'))
          return Promise.resolve({ ok: true, json: () => Promise.resolve(AI_STATUS) })
        if (url.startsWith('/api/battery/status')) return Promise.resolve({ ok: true, json: () => Promise.resolve([]) })
        return Promise.reject(new Error(`unexpected fetch ${url}`))
      }),
    )
    const wrapper = mount(StatusPage)
    await flushPromises()
    const usedRow = wrapper.findAll('.status-row').find((r) => r.text().startsWith('Used'))!
    expect(usedRow.find('.val').classes()).toContain('danger')
    expect(wrapper.find('.prog-fill').classes()).toContain('danger')
    wrapper.unmount()
  })

  it('shows an AI Analysis card without queue/analyzed/suspicious rows when absent', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.startsWith('/api/stats'))
          return Promise.resolve({
            ok: true,
            json: () =>
              Promise.resolve({
                connected: true,
                total_count: 0,
                today_count: 0,
                week_count: 0,
                starred_count: 0,
                archived_count: 0,
              }),
          })
        if (url.startsWith('/api/cameras')) return Promise.resolve({ ok: true, json: () => Promise.resolve([]) })
        if (url.startsWith('/api/activity')) return Promise.resolve({ ok: true, json: () => Promise.resolve([]) })
        if (url.startsWith('/api/ai/status'))
          return Promise.resolve({
            ok: true,
            json: () =>
              Promise.resolve({
                enabled: true,
                ai_online: false,
                provider: 'unknown_provider',
                smtp_configured: false,
                analysis_stats: {
                  total_analyzed: 0,
                  suspicious_count: 0,
                  total_frames_analyzed: 0,
                  frames_analyzed_today: 0,
                  last_analysis: null,
                },
              }),
          })
        if (url.startsWith('/api/battery/status')) return Promise.resolve({ ok: true, json: () => Promise.resolve([]) })
        return Promise.reject(new Error(`unexpected fetch ${url}`))
      }),
    )
    const wrapper = mount(StatusPage)
    await flushPromises()
    expect(wrapper.text()).toContain('AI Analysis')
    expect(wrapper.text()).toContain('Offline')
    expect(wrapper.text()).toContain('unknown_provider')
    expect(wrapper.text()).not.toContain('Pending')
    expect(wrapper.text()).not.toContain('Analyzed')
    expect(wrapper.text()).not.toContain('Suspicious')
    wrapper.unmount()
  })

  it('renders a battery tile per camera, distinguishing low from normal', async () => {
    const wrapper = mount(StatusPage)
    await flushPromises()
    const tiles = wrapper.findAll('.battery-tile')
    expect(tiles).toHaveLength(2)
    const front = tiles.find((t) => t.text().includes('Front Door'))!
    const back = tiles.find((t) => t.text().includes('Backyard'))!
    expect(front.classes()).not.toContain('low')
    expect(front.text()).toContain('Normal')
    expect(back.classes()).toContain('low')
    expect(back.text()).toContain('Low')
    wrapper.unmount()
  })

  it('omits the battery strip entirely when there is no battery data', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.startsWith('/api/stats')) return Promise.resolve({ ok: true, json: () => Promise.resolve(STATS) })
        if (url.startsWith('/api/cameras')) return Promise.resolve({ ok: true, json: () => Promise.resolve(CAMERAS) })
        if (url.startsWith('/api/activity')) return Promise.resolve({ ok: true, json: () => Promise.resolve(ACTIVITY) })
        if (url.startsWith('/api/ai/status'))
          return Promise.resolve({ ok: true, json: () => Promise.resolve(AI_STATUS) })
        if (url.startsWith('/api/battery/status')) return Promise.resolve({ ok: true, json: () => Promise.resolve([]) })
        return Promise.reject(new Error(`unexpected fetch ${url}`))
      }),
    )
    const wrapper = mount(StatusPage)
    await flushPromises()
    expect(wrapper.find('#battery-strip').exists()).toBe(false)
    wrapper.unmount()
  })

  it('opens the battery history modal when a tile is clicked, showing its history', async () => {
    const wrapper = mount(StatusPage)
    await flushPromises()
    const back = wrapper.findAll('.battery-tile').find((t) => t.text().includes('Backyard'))!
    await back.trigger('click')
    await flushPromises()

    const body = new DOMWrapper(document.body)
    expect(body.text()).toContain('Backyard — Battery History')
    expect(body.text()).toContain('Went low')
    expect(body.text()).toContain('Back to normal')
    wrapper.unmount()
  })

  it("shows each camera's temperature on its tile, and none for a camera that reports none", async () => {
    const wrapper = mount(StatusPage)
    await flushPromises()
    const tiles = wrapper.findAll('.battery-tile')
    const front = tiles.find((t) => t.text().includes('Front Door'))!
    const back = tiles.find((t) => t.text().includes('Backyard'))!
    expect(front.find('.battery-tile-temp').text()).toBe('21.5°C')
    expect(back.find('.battery-tile-temp').exists()).toBe(false)
    wrapper.unmount()
  })

  it("passes the clicked camera's temperature to the battery history modal", async () => {
    const wrapper = mount(StatusPage)
    await flushPromises()
    await wrapper
      .findAll('.battery-tile')
      .find((t) => t.text().includes('Front Door'))!
      .trigger('click')
    await flushPromises()

    expect(new DOMWrapper(document.body).text()).toContain('Temperature now: 21.5°C (70.7°F)')
    wrapper.unmount()
    // The dialog teleports into the body and outlives the wrapper.
    document.body.innerHTML = ''
  })

  it('leaves the temperature out of the modal for a camera that reports none', async () => {
    const wrapper = mount(StatusPage)
    await flushPromises()
    await wrapper
      .findAll('.battery-tile')
      .find((t) => t.text().includes('Backyard'))!
      .trigger('click')
    await flushPromises()

    expect(new DOMWrapper(document.body).text()).not.toContain('Temperature now')
    wrapper.unmount()
  })
})
