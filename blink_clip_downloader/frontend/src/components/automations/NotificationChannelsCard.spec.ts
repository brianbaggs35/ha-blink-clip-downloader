import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import NotificationChannelsCard from './NotificationChannelsCard.vue'

function jsonResponse(body: unknown, ok = true) {
  return {
    ok,
    status: ok ? 200 : 500,
    statusText: 'x',
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(''),
  } as Response
}

function findButtonByText(wrapper: ReturnType<typeof mount>, text: string) {
  const btn = wrapper.findAll('button').find((b) => b.text().includes(text))
  if (!btn) throw new Error(`button containing "${text}" not found`)
  return btn
}

describe('NotificationChannelsCard', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('renders a test action for each channel', () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse({ success: true, message: '' }))),
    )
    const wrapper = mount(NotificationChannelsCard)
    expect(wrapper.text()).toContain('Email')
    expect(wrapper.text()).toContain('Discord')
    expect(wrapper.text()).toContain('Mobile App')
    expect(wrapper.text()).toContain('Home Assistant')
    expect(wrapper.findAll('button')).toHaveLength(4)
  })

  it('sends a test email and shows the success message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/notifications/status')) return Promise.resolve(jsonResponse({ channels: {} }))
        expect(url).toContain('/api/notifications/test-email')
        return Promise.resolve(jsonResponse({ success: true, message: 'Test email sent to you@example.com' }))
      }),
    )
    const wrapper = mount(NotificationChannelsCard)
    await findButtonByText(wrapper, 'Send test email').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Test email sent to you@example.com')
  })

  it('sends a test Discord message and shows the success message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/notifications/status')) return Promise.resolve(jsonResponse({ channels: {} }))
        expect(url).toContain('/api/notifications/test-discord')
        return Promise.resolve(jsonResponse({ success: true, message: 'Test message sent to Discord.' }))
      }),
    )
    const wrapper = mount(NotificationChannelsCard)
    await findButtonByText(wrapper, 'Send test message').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Test message sent to Discord.')
  })

  it('sends a test Discord message and shows a failure message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/notifications/status')) return Promise.resolve(jsonResponse({ channels: {} }))
        expect(url).toContain('/api/notifications/test-discord')
        return Promise.resolve(jsonResponse({ success: false, message: 'Discord webhook URL is not configured.' }))
      }),
    )
    const wrapper = mount(NotificationChannelsCard)
    await findButtonByText(wrapper, 'Send test message').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Discord webhook URL is not configured.')
  })

  it('sends a test mobile notification and shows a failure message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/notifications/status')) return Promise.resolve(jsonResponse({ channels: {} }))
        expect(url).toContain('/api/notifications/test-mobile')
        return Promise.resolve(jsonResponse({ success: false, message: 'Mobile app target is not configured.' }))
      }),
    )
    const wrapper = mount(NotificationChannelsCard)
    await findButtonByText(wrapper, 'Send test notification').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Mobile app target is not configured.')
  })

  it('sends a test mobile notification and shows the success message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/notifications/status')) return Promise.resolve(jsonResponse({ channels: {} }))
        expect(url).toContain('/api/notifications/test-mobile')
        return Promise.resolve(jsonResponse({ success: true, message: 'Test notification sent to your device.' }))
      }),
    )
    const wrapper = mount(NotificationChannelsCard)
    await findButtonByText(wrapper, 'Send test notification').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Test notification sent to your device.')
  })

  it('sends a test HA notification and shows the success message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/notifications/status')) return Promise.resolve(jsonResponse({ channels: {} }))
        expect(url).toContain('/api/notifications/test-ha')
        return Promise.resolve(jsonResponse({ success: true, message: 'Test notification sent to Home Assistant.' }))
      }),
    )
    const wrapper = mount(NotificationChannelsCard)
    await findButtonByText(wrapper, 'Send test HA notification').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Test notification sent to Home Assistant.')
  })

  it('sends a test HA notification and shows a failure message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/notifications/status')) return Promise.resolve(jsonResponse({ channels: {} }))
        expect(url).toContain('/api/notifications/test-ha')
        return Promise.resolve(jsonResponse({ success: false, message: 'Home Assistant notify service failed.' }))
      }),
    )
    const wrapper = mount(NotificationChannelsCard)
    await findButtonByText(wrapper, 'Send test HA notification').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Home Assistant notify service failed.')
  })

  it('shows a generic failure message when the request throws', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('network down'))),
    )
    const wrapper = mount(NotificationChannelsCard)
    await findButtonByText(wrapper, 'Send test email').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('check the add-on logs')
  })

  it('shows how real alerts have fared on each channel', async () => {
    const channels = {
      email: {
        pending: 1,
        last_delivered_at: '',
        last_error: 'The mail server refused the login (535)',
        last_error_at: '2026-12-22T10:00:00+00:00',
      },
      discord: {
        pending: 2,
        last_delivered_at: '2026-12-22T11:00:00+00:00',
        last_error: 'Timed out waiting for an answer',
        last_error_at: '2026-12-22T10:00:00+00:00',
      },
      mobile: { pending: 0, last_delivered_at: '2026-12-22T11:00:00+00:00', last_error: '', last_error_at: '' },
    }
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse({ channels }))),
    )
    const wrapper = mount(NotificationChannelsCard)
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('1 alert is waiting to be sent.')
    expect(text).toContain('2 alerts are waiting to be sent.')
    expect(text).toContain('The mail server refused the login (535).')
    expect(text).toContain('Timed out waiting for an answer.')
    // Only Discord has delivered since its problem.
    expect(text.split('Alerts have been delivered since.')).toHaveLength(2)
    expect(wrapper.findAll('.delivery-status')).toHaveLength(4)
  })

  it('shows no delivery status when it cannot be loaded', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse({}, false))),
    )
    const wrapper = mount(NotificationChannelsCard)
    await flushPromises()
    expect(wrapper.find('.delivery-status').exists()).toBe(false)
  })
})
