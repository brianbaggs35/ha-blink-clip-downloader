import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import Button from 'primevue/button'
import InputNumber from 'primevue/inputnumber'
import ToggleSwitch from 'primevue/toggleswitch'
import IncidentSettingsSection from './IncidentSettingsSection.vue'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'
import type { IncidentSettingsView } from '../../api/types'
import { json } from './testing'

function view(overrides: Partial<IncidentSettingsView> = {}): IncidentSettingsView {
  return {
    settings: { enabled: true, gap_minutes: 3, max_minutes: 30 },
    load_failed: false,
    alerts_configured: true,
    ...overrides,
  }
}

let wrapper: ReturnType<typeof mountSection>

function mountSection() {
  return mount(IncidentSettingsSection)
}

/** Answers reads with *state* and records what is saved. */
function stubApi(state: IncidentSettingsView = view(), put?: () => Promise<Response>) {
  const sent: unknown[] = []
  const fetch = vi.fn((_url: string, init?: RequestInit) => {
    if (init?.method !== 'PUT') return json(state)
    const settings = JSON.parse(init.body as string)
    sent.push(settings)
    return put ? put() : json({ ...state, settings, load_failed: false })
  })
  vi.stubGlobal('fetch', fetch)
  return { sent, fetch }
}

async function open() {
  wrapper = mountSection()
  await flushPromises()
}

function button(label: string) {
  return wrapper.findAllComponents(Button).find((b) => b.text() === label)!
}

async function press(label: string) {
  await button(label).trigger('click')
  await flushPromises()
}

async function set(component: typeof ToggleSwitch | typeof InputNumber, index: number, value: unknown) {
  await wrapper.findAllComponents(component)[index]!.vm.$emit('update:modelValue', value)
}

describe('IncidentSettingsSection', () => {
  beforeEach(() => setActivePinia(createPinia()))
  afterEach(() => {
    wrapper.unmount()
    vi.unstubAllGlobals()
  })

  it('saves what was changed', async () => {
    const api = stubApi()
    const show = vi.spyOn(useToastStore(), 'show')
    await open()
    expect(button('Save').attributes('disabled')).toBeDefined()

    await set(ToggleSwitch, 0, false)
    await set(InputNumber, 0, 5)
    await set(InputNumber, 1, 45)
    await press('Save')

    expect(api.sent).toEqual([{ enabled: false, gap_minutes: 5, max_minutes: 45 }])
    expect(show).toHaveBeenCalledWith('Incident settings saved')
    expect(button('Save').attributes('disabled')).toBeDefined()
  })

  it('keeps the old number when a field is emptied, and can discard an edit', async () => {
    stubApi()
    await open()

    await set(InputNumber, 0, null)
    await set(InputNumber, 1, null)
    expect(button('Save').attributes('disabled')).toBeDefined()

    await set(InputNumber, 0, 7)
    await press('Discard')
    expect(wrapper.findAllComponents(InputNumber)[0]!.props('modelValue')).toBe(3)
  })

  it('keeps an unsaved edit through a refresh', async () => {
    const api = stubApi()
    await open()
    await set(InputNumber, 0, 9)

    useRefreshStore().bump()
    await flushPromises()

    expect(api.fetch).toHaveBeenCalledTimes(2)
    expect(wrapper.findAllComponents(InputNumber)[0]!.props('modelValue')).toBe(9)
  })

  it("says why a save failed in the server's words", async () => {
    stubApi(view(), () => json('An incident cannot be shorter than the gap between its clips', 400))
    const show = vi.spyOn(useToastStore(), 'show')
    await open()

    await set(InputNumber, 1, 1)
    await press('Save')

    expect(show).toHaveBeenCalledWith(expect.stringContaining('cannot be shorter'), true)
  })

  it('says when the saved settings could not be read', async () => {
    stubApi(view({ load_failed: true }))
    await open()
    expect(wrapper.text()).toContain('the defaults are in use')
  })

  it('offers to try again when they cannot be loaded, and keeps them after a failed refresh', async () => {
    let fail = true
    vi.stubGlobal(
      'fetch',
      vi.fn(() => (fail ? json('no', 500) : json(view()))),
    )
    await open()
    expect(wrapper.text()).toContain('Could not load the incident settings')

    fail = false
    await press('Try again')
    expect(wrapper.text()).toContain('One alert per incident')

    fail = true
    useRefreshStore().bump()
    await flushPromises()
    expect(wrapper.text()).toContain('One alert per incident')
    expect(wrapper.text()).not.toContain('Could not load')
  })

  it('ignores a slow read that a save has overtaken', async () => {
    let resolve: (response: Response) => void = () => {}
    let reads = 0
    vi.stubGlobal(
      'fetch',
      vi.fn((_url: string, init?: RequestInit) => {
        if (init?.method === 'PUT') return json(view({ settings: JSON.parse(init.body as string) }))
        reads += 1
        return reads === 1 ? json(view()) : new Promise<Response>((done) => (resolve = done))
      }),
    )
    await open()
    await set(InputNumber, 0, 8)
    useRefreshStore().bump()
    await press('Save')
    resolve(new Response(JSON.stringify(view())))
    await flushPromises()

    expect(wrapper.findAllComponents(InputNumber)[0]!.props('modelValue')).toBe(8)
  })

  it('ignores the failure of a read that a newer one has overtaken', async () => {
    const answers: ((response: Response) => void)[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise<Response>((done) => answers.push(done))),
    )
    await open()
    useRefreshStore().bump()
    await flushPromises()
    answers[0]!(new Response('no', { status: 500 }))
    await flushPromises()
    expect(wrapper.text()).not.toContain('Could not load')

    answers[1]!(new Response(JSON.stringify(view())))
    await flushPromises()
    expect(wrapper.text()).toContain('One alert per incident')
  })
})
