import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import MuteIndicator from './MuteIndicator.vue'
import { stubAlertApi, view } from './testing'

const MUTES = [
  { camera: '', until: '2026-12-26T23:00:00+00:00' },
  { camera: 'Porch', until: '2026-12-26T23:00:00+00:00' },
]

describe('MuteIndicator', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    setActivePinia(createPinia())
  })
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('appears while something is muted, names it and opens the settings', async () => {
    const api = stubAlertApi(view({ mutes: MUTES }))
    const wrapper = mount(MuteIndicator)
    await flushPromises()

    const button = wrapper.get('[data-testid="mute-indicator"]')
    expect(button.text()).toBe('Alerts muted')
    expect(button.attributes('aria-label')).toBe('Alerts muted for all cameras, Porch')
    await button.trigger('click')
    expect(wrapper.emitted('open')).toHaveLength(1)

    // The mute ran out: the next read takes the button away.
    api.set(view())
    await vi.advanceTimersByTimeAsync(30_000)
    expect(wrapper.find('[data-testid="mute-indicator"]').exists()).toBe(false)

    wrapper.unmount()
    const reads = api.fetch.mock.calls.length
    await vi.advanceTimersByTimeAsync(60_000)
    expect(api.fetch.mock.calls).toHaveLength(reads)
  })

  it('is only an icon in the narrow sidebar', async () => {
    stubAlertApi(view({ mutes: MUTES }))
    const wrapper = mount(MuteIndicator, { props: { compact: true } })
    await flushPromises()

    expect(wrapper.get('[data-testid="mute-indicator"]').text()).toBe('')
    wrapper.unmount()
  })
})
