import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import TwoFAOverlay from './TwoFAOverlay.vue'
import { useAuthStore } from '../../stores/auth'

function jsonResponse(body: unknown, ok = true) {
  return {
    ok,
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(typeof body === 'string' ? body : JSON.stringify(body)),
  } as Response
}

describe('TwoFAOverlay', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', vi.fn())
  })
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('opens when the auth store needs 2FA', async () => {
    const wrapper = mount(TwoFAOverlay)
    const auth = useAuthStore()
    auth.state = 'needs_2fa'
    await wrapper.vm.$nextTick()
    expect(wrapper.classes()).toContain('open')
  })

  it('closes when the auth store no longer needs 2FA', async () => {
    const wrapper = mount(TwoFAOverlay)
    const auth = useAuthStore()
    auth.state = 'needs_2fa'
    await wrapper.vm.$nextTick()
    expect(wrapper.classes()).toContain('open')

    auth.state = 'connected'
    await wrapper.vm.$nextTick()
    expect(wrapper.classes()).not.toContain('open')
  })

  it('submits the entered code via the auth store', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ seq: 1 }))
    const wrapper = mount(TwoFAOverlay)
    const auth = useAuthStore()
    auth.state = 'needs_2fa'
    await wrapper.vm.$nextTick()

    await wrapper.find('input').setValue('123456')
    await wrapper.find('button').trigger('click')
    await flushPromises()

    expect(fetch).toHaveBeenCalledWith(
      '/api/auth/2fa',
      expect.objectContaining({ body: JSON.stringify({ code: '123456' }) }),
    )
    expect(wrapper.find('button').text()).toContain('Submitted')
  })

  it('shows the verifying label while the request is in flight', async () => {
    let resolveFetch: (v: Response) => void = () => {}
    vi.mocked(fetch).mockReturnValue(new Promise((resolve) => (resolveFetch = resolve)))
    const wrapper = mount(TwoFAOverlay)
    const auth = useAuthStore()
    auth.state = 'needs_2fa'
    await wrapper.vm.$nextTick()

    await wrapper.find('input').setValue('123456')
    const clickPromise = wrapper.find('button').trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('button').text()).toContain('Verifying')

    resolveFetch(jsonResponse({ seq: 1 }))
    await clickPromise
  })

  it('clears the input and refocuses after a rejected code', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse('Invalid code', false))
    const wrapper = mount(TwoFAOverlay, { attachTo: document.body })
    const auth = useAuthStore()
    auth.state = 'needs_2fa'
    await wrapper.vm.$nextTick()

    const input = wrapper.find('input')
    await input.setValue('123456')
    await wrapper.find('button').trigger('click')
    await flushPromises()
    await wrapper.vm.$nextTick()

    expect((input.element as HTMLInputElement).value).toBe('')
    expect(document.activeElement).toBe(input.element)
    wrapper.unmount()
  })

  it('non-digit keys other than control keys are prevented', async () => {
    const wrapper = mount(TwoFAOverlay)
    const auth = useAuthStore()
    auth.state = 'needs_2fa'
    await wrapper.vm.$nextTick()

    const input = wrapper.find('input')
    const event = new KeyboardEvent('keydown', { key: 'a', cancelable: true })
    input.element.dispatchEvent(event)
    expect(event.defaultPrevented).toBe(true)
  })

  it('Enter key submits the form', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ seq: 1 }))
    const wrapper = mount(TwoFAOverlay)
    const auth = useAuthStore()
    auth.state = 'needs_2fa'
    await wrapper.vm.$nextTick()
    await wrapper.find('input').setValue('123456')

    const event = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true })
    wrapper.find('input').element.dispatchEvent(event)
    await flushPromises()
    expect(fetch).toHaveBeenCalled()
  })

  it('puts the one-time-code autocomplete on the real input element', () => {
    // The attribute is bound rather than written literally (see the
    // component for why), so what matters is that it still lands on the
    // <input> PrimeVue renders — that token is what makes a phone offer the
    // code from the SMS instead of a password manager filling the account
    // password into a six-digit box.
    const wrapper = mount(TwoFAOverlay)
    const input = wrapper.find('#two-fa-code')
    expect(input.element.tagName).toBe('INPUT')
    expect(input.attributes('autocomplete')).toBe('one-time-code')
  })
  it('asks for a new code, then clears the box once it has been sent', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ requested: true }))
    const wrapper = mount(TwoFAOverlay, { attachTo: document.body })
    const auth = useAuthStore()
    auth.state = 'needs_2fa'
    await wrapper.vm.$nextTick()

    const input = wrapper.find('input')
    await input.setValue('123456')
    await wrapper.find('button.two-fa-new-code').trigger('click')
    await flushPromises()
    expect(fetch).toHaveBeenCalledWith('/api/auth/2fa/new-code', { method: 'POST' })
    expect(wrapper.find('button.two-fa-new-code').attributes('disabled')).toBeDefined()

    // Enter must not send the old code while the new one is on its way.
    input.element.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', cancelable: true }))
    expect(fetch).toHaveBeenCalledTimes(1)

    auth.twoFAPhase = 'idle'
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()
    expect((input.element as HTMLInputElement).value).toBe('')
    expect(document.activeElement).toBe(input.element)
    wrapper.unmount()
  })
})

function flushPromises() {
  return new Promise((resolve) => setTimeout(resolve, 0))
}
