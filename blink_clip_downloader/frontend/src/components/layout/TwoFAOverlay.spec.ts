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

type Wrapper = ReturnType<typeof mount>

const boxes = (wrapper: Wrapper) => wrapper.findAll('input').map((w) => w.element as HTMLInputElement)
const shown = (wrapper: Wrapper) => boxes(wrapper).map((b) => b.value)

async function openOverlay() {
  const wrapper = mount(TwoFAOverlay, { attachTo: document.body })
  const auth = useAuthStore()
  auth.state = 'needs_2fa'
  await wrapper.vm.$nextTick()
  await wrapper.vm.$nextTick()
  return wrapper
}

// What a browser does when a key, a keyboard suggestion or autofill changes a box.
async function input(wrapper: Wrapper, index: number, value: string, inputType = 'insertText') {
  const box = boxes(wrapper)[index]!
  box.focus()
  box.value = value
  box.dispatchEvent(new InputEvent('input', { inputType, bubbles: true }))
  await wrapper.vm.$nextTick()
}

async function paste(wrapper: Wrapper, index: number, text: string) {
  const event = new Event('paste', { bubbles: true, cancelable: true })
  Object.defineProperty(event, 'clipboardData', { value: { getData: () => text } })
  boxes(wrapper)[index]!.dispatchEvent(event)
  await wrapper.vm.$nextTick()
  return event
}

function press(wrapper: Wrapper, index: number, key: string) {
  const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })
  boxes(wrapper)[index]!.dispatchEvent(event)
  return event
}

describe('TwoFAOverlay', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', vi.fn())
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    document.body.innerHTML = ''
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

    expect(shown(wrapper)).toEqual(['', '', '', '', '', ''])
    expect(document.activeElement).toBe(input.element)
    wrapper.unmount()
  })

  it('shows six boxes that each open the number keypad and offer the sent code', async () => {
    const wrapper = await openOverlay()
    expect(boxes(wrapper)).toHaveLength(6)
    boxes(wrapper).forEach((box, i) => {
      expect(box.getAttribute('inputmode')).toBe('numeric')
      expect(box.getAttribute('autocomplete')).toBe('one-time-code')
      expect(box.getAttribute('aria-label')).toBe(`Digit ${i + 1} of 6`)
      // A length limit would cut an autofilled code down to its first digit.
      expect(box.getAttribute('maxlength')).toBeNull()
    })
    expect(document.activeElement).toBe(boxes(wrapper)[0])
    wrapper.unmount()
  })

  it('moves on as digits are typed and deletes where the cursor is', async () => {
    const wrapper = await openOverlay()
    for (const [i, digit] of [...'123456'].entries()) {
      await input(wrapper, i, digit)
    }
    expect(shown(wrapper)).toEqual(['1', '2', '3', '4', '5', '6'])
    await input(wrapper, 5, '', 'deleteContentBackward')
    expect(shown(wrapper)).toEqual(['1', '2', '3', '4', '5', ''])
    // The next digit typed goes into the box just emptied.
    expect(document.activeElement).toBe(boxes(wrapper)[5])
    // Backspace in that empty box takes the digit before it.
    expect(press(wrapper, 5, 'Backspace').defaultPrevented).toBe(true)
    await wrapper.vm.$nextTick()
    expect(shown(wrapper)).toEqual(['1', '2', '3', '4', '', ''])
    expect(document.activeElement).toBe(boxes(wrapper)[4])
    wrapper.unmount()
  })

  it('leaves the cursor in front of what moved up after deleting from the middle', async () => {
    const wrapper = await openOverlay()
    await input(wrapper, 0, '123456')
    await input(wrapper, 2, '', 'deleteContentBackward')
    expect(shown(wrapper)).toEqual(['1', '2', '4', '5', '6', ''])
    const box = boxes(wrapper)[2]!
    expect(document.activeElement).toBe(box)
    expect([box.selectionStart, box.selectionEnd]).toEqual([0, 0])
    // Typed there, the digit is put back in front of the 4.
    await input(wrapper, 2, '34')
    expect(shown(wrapper)).toEqual(['1', '2', '3', '4', '5', '6'])
    expect(document.activeElement).toBe(boxes(wrapper)[3])
    wrapper.unmount()
  })

  it('has nothing to delete when the boxes are empty', async () => {
    const wrapper = await openOverlay()
    expect(press(wrapper, 0, 'Backspace').defaultPrevented).toBe(false)
    expect(shown(wrapper)).toEqual(['', '', '', '', '', ''])
    wrapper.unmount()
  })

  it.each([0, 3, 5])('fills every box from a whole code suggested into box %i', async (index) => {
    const wrapper = await openOverlay()
    await input(wrapper, 0, '9')
    await input(wrapper, index, '123456', 'insertReplacementText')
    expect(shown(wrapper)).toEqual(['1', '2', '3', '4', '5', '6'])
    expect(document.activeElement).toBe(boxes(wrapper)[5])
    // Suggested again, nothing changes and no box keeps the long value.
    await input(wrapper, 2, '123456')
    expect(shown(wrapper)).toEqual(['1', '2', '3', '4', '5', '6'])
    wrapper.unmount()
  })

  it('takes a suggested code written with a space', async () => {
    const wrapper = await openOverlay()
    await input(wrapper, 0, '123 456')
    expect(shown(wrapper)).toEqual(['1', '2', '3', '4', '5', '6'])
    wrapper.unmount()
  })

  it('spreads several digits over the boxes and never goes past six', async () => {
    const wrapper = await openOverlay()
    await input(wrapper, 0, '12')
    expect(shown(wrapper)).toEqual(['1', '2', '', '', '', ''])
    expect(document.activeElement).toBe(boxes(wrapper)[2])
    await input(wrapper, 2, '3456')
    // A seventh digit that the keyboard couldn't be stopped from adding.
    await input(wrapper, 5, '67')
    expect(shown(wrapper)).toEqual(['1', '2', '3', '4', '5', '6'])
    wrapper.unmount()
  })

  it('moves on whatever kind of typing the keyboard reports', async () => {
    const wrapper = await openOverlay()
    await input(wrapper, 0, '4', 'insertCompositionText')
    expect(document.activeElement).toBe(boxes(wrapper)[1])
    wrapper.unmount()
  })

  it('moves past both digits when one is typed after what a box holds', async () => {
    const wrapper = await openOverlay()
    await input(wrapper, 0, '1')
    await input(wrapper, 0, '12')
    expect(shown(wrapper)).toEqual(['1', '2', '', '', '', ''])
    expect(document.activeElement).toBe(boxes(wrapper)[2])
    wrapper.unmount()
  })

  it('puts a digit typed past the first empty box into that box', async () => {
    const wrapper = await openOverlay()
    await input(wrapper, 3, '7')
    expect(shown(wrapper)).toEqual(['7', '', '', '', '', ''])
    expect(document.activeElement).toBe(boxes(wrapper)[1])
    wrapper.unmount()
  })

  it('keeps what a box held when something other than a digit gets in', async () => {
    const wrapper = await openOverlay()
    await input(wrapper, 0, '1')
    await input(wrapper, 0, '.')
    await input(wrapper, 1, '-')
    expect(shown(wrapper)).toEqual(['1', '', '', '', '', ''])
    await input(wrapper, 1, '2 ')
    expect(shown(wrapper)).toEqual(['1', '2', '', '', '', ''])
    wrapper.unmount()
  })

  it.each([
    ['123456', '123456'],
    [' 123 456\n', '123456'],
    ['123-456', '123456'],
    ['1234567', '123456'],
  ])('fills the boxes from pasted %j', async (text, code) => {
    const wrapper = await openOverlay()
    const event = await paste(wrapper, 2, text)
    expect(event.defaultPrevented).toBe(true)
    expect(shown(wrapper)).toEqual([...code])
    wrapper.unmount()
  })

  it('ignores a paste with no digits in it', async () => {
    const wrapper = await openOverlay()
    await input(wrapper, 0, '1')
    const event = await paste(wrapper, 1, 'hello')
    expect(event.defaultPrevented).toBe(true)
    expect(shown(wrapper)).toEqual(['1', '', '', '', '', ''])
    await wrapper.find('fieldset').trigger('paste')
    expect(shown(wrapper)).toEqual(['1', '', '', '', '', ''])
    wrapper.unmount()
  })

  it('selects the digit in a box that is tapped, so typing replaces it', async () => {
    const wrapper = await openOverlay()
    await input(wrapper, 0, '1')
    const box = boxes(wrapper)[0]!
    box.setSelectionRange(1, 1)
    await wrapper.findAll('input')[0]!.trigger('click')
    expect([box.selectionStart, box.selectionEnd]).toEqual([0, 1])
    wrapper.unmount()
  })

  it('leaves editing and browser keys alone', async () => {
    const wrapper = await openOverlay()
    for (const key of ['Delete', 'F5', 'Escape', 'Home']) {
      expect(press(wrapper, 0, key).defaultPrevented).toBe(false)
    }
    // Still InputOtp's: an arrow moves between the boxes instead of scrolling.
    expect(press(wrapper, 0, 'ArrowUp').defaultPrevented).toBe(true)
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
