import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import CameraHealthCard from './CameraHealthCard.vue'
import type { CameraHealth } from '../../api/types'
import { useRefreshStore } from '../../stores/refresh'

const SINCE = '2026-01-05T04:10:00+00:00'
const TIME = { hour: 'numeric', minute: '2-digit' } as const
const SINCE_DAY = new Date(SINCE).toLocaleString([], { month: 'short', day: 'numeric', ...TIME })

const HEALTH: CameraHealth = {
  alerts_enabled: false,
  wait_minutes: 15,
  devices: [
    { kind: 'sync_module', name: 'Home', status: 'offline', since: null, wifi: null },
    { kind: 'camera', name: 'Porch', status: 'healthy', since: null, wifi: '-50 dBm' },
    { kind: 'camera', name: 'Garage', status: 'offline', since: SINCE, wifi: null },
    { kind: 'camera', name: 'Yard', status: 'weak_wifi', since: SINCE, wifi: '-80 dBm' },
    { kind: 'camera', name: 'Gate', status: 'weak_wifi', since: null, wifi: null },
    { kind: 'camera', name: 'Shed', status: 'module_offline', since: null, wifi: '3 of 5 bars' },
    { kind: 'camera', name: 'Attic', status: 'unknown', since: null, wifi: null },
  ],
}

function answer(...responses: (CameraHealth | Error)[]) {
  const fetchMock = vi.fn(async () => {
    const next = responses.length > 1 ? responses.shift() : responses[0]
    if (next instanceof Error) throw next
    return new Response(JSON.stringify(next), { status: 200 })
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

describe('CameraHealthCard', () => {
  beforeEach(() => setActivePinia(createPinia()))
  afterEach(() => vi.unstubAllGlobals())

  async function render() {
    const wrapper = mount(CameraHealthCard)
    await flushPromises()
    return wrapper
  }

  it('says how each camera and Sync Module is', async () => {
    answer(HEALTH)
    const wrapper = await render()
    const rows = wrapper.findAll('.status-row').map((row) => [row.find('.lbl').text(), row.find('.val').text()])
    expect(rows).toEqual([
      ['Sync Module Home', 'Offline'],
      ['Porch', 'Healthy'],
      ['Garage', `Offline since ${SINCE_DAY}`],
      ['Yard', `Weak Wi-Fi (-80 dBm) since ${SINCE_DAY}`],
      ['Gate', 'Weak Wi-Fi'],
      ['Shed', 'Sync Module offline'],
      ['Attic', 'Not reported'],
    ])
    expect(wrapper.findAll('.val')[2].classes()).toContain('err')
    expect(wrapper.text()).toContain('Alerts are off')
  })

  it('gives only the time for a problem that started today', async () => {
    const now = new Date().toISOString()
    answer({ ...HEALTH, devices: [{ ...HEALTH.devices[2], since: now }] })
    const wrapper = await render()
    expect(wrapper.find('.val').text()).toBe(`Offline since ${new Date(now).toLocaleTimeString([], TIME)}`)
  })

  it('says how long a problem lasts before an alert when alerts are on', async () => {
    answer({ ...HEALTH, alerts_enabled: true })
    const wrapper = await render()
    expect(wrapper.text()).toContain('lasted 15 minutes')
    expect(wrapper.text()).not.toContain('Alerts are off')
  })

  it('is not shown when there is nothing to report', async () => {
    answer({ ...HEALTH, devices: [] })
    const wrapper = await render()
    expect(wrapper.find('[data-testid="camera-health"]').exists()).toBe(false)
  })

  it('reloads on refresh and keeps the last answer when a reload fails', async () => {
    const fetchMock = answer(HEALTH, new Error('offline'))
    const wrapper = await render()
    useRefreshStore().tick++
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('Garage')
  })

  it('drops an answer that arrives after a newer one', async () => {
    const pending: ((health: CameraHealth) => void)[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise<Response>((resolve) => {
            pending.push((health) => resolve(new Response(JSON.stringify(health), { status: 200 })))
          }),
      ),
    )
    const wrapper = mount(CameraHealthCard)
    useRefreshStore().tick++
    await flushPromises()
    pending[1]({ ...HEALTH, devices: [HEALTH.devices[1]] })
    await flushPromises()
    pending[0](HEALTH)
    await flushPromises()
    expect(wrapper.findAll('.status-row')).toHaveLength(1)
  })
})
