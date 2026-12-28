import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import Button from 'primevue/button'
import MultiSelect from 'primevue/multiselect'
import ToggleSwitch from 'primevue/toggleswitch'
import AlertRulesSection from './AlertRulesSection.vue'
import AlertRuleFields from './AlertRuleFields.vue'
import { useAlertMutesStore } from '../../stores/alertMutes'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'
import type { AlertRulesView } from '../../api/types'
import { json, rule, stubAlertApi, view } from './testing'

let wrapper: ReturnType<typeof mountSection>

function mountSection() {
  return mount(AlertRulesSection)
}

async function open(state: AlertRulesView = view()) {
  const api = stubAlertApi(state)
  wrapper = mountSection()
  await flushPromises()
  return api
}

function button(label: string) {
  return wrapper.findAllComponents(Button).find((b) => b.text() === label)!
}

async function press(label: string) {
  await button(label).trigger('click')
  await flushPromises()
}

/** The "own rule" switch beside *camera*. */
function ownRuleSwitch(camera: string) {
  const row = wrapper.findAll('.rules-camera').find((r) => r.text().includes(camera))!
  return row.findComponent(ToggleSwitch)
}

async function reload() {
  useRefreshStore().bump()
  await flushPromises()
}

describe('AlertRulesSection', () => {
  beforeEach(() => setActivePinia(createPinia()))
  afterEach(() => {
    wrapper.unmount()
    vi.unstubAllGlobals()
  })

  it('shows the rules with no warnings when everything is in order', async () => {
    await open(view({ mutes: [{ camera: 'Garage', until: '2026-12-26T23:00:00+00:00' }] }))

    expect(wrapper.text()).toContain('now says 21:45 CET')
    expect(wrapper.findAll('.p-message')).toHaveLength(0)
    expect(useAlertMutesStore().mutes).toHaveLength(1)
    expect(button('Save').attributes('disabled')).toBeDefined()
  })

  it('says what stops the rules from doing what they say', async () => {
    await open(
      view({
        load_failed: true,
        alerts_configured: false,
        severity_available: false,
        people: null,
        clock: { now: '21:45', timezone: '' },
      }),
    )

    expect(wrapper.text()).toContain('could not be read, so every alert is being sent')
    expect(wrapper.text()).toContain('No alert channel is turned on')
    expect(wrapper.text()).toContain('hold every alert')
    expect(wrapper.text()).toContain('people could not be read')
    expect(wrapper.text()).toContain('now says 21:45.')
  })

  it('says when Home Assistant has no people', async () => {
    await open(view({ people: [], cameras: [] }))

    expect(wrapper.text()).toContain('has no people set up')
    expect(wrapper.text()).not.toContain('Cameras with their own rule')
  })

  it('offers each person with where they are, and keeps a chosen one that is gone', async () => {
    const people = ['home', 'not_home', 'unavailable', 'Work'].map((state, i) => ({
      entity_id: `person.p${i}`,
      name: `P${i}`,
      state,
    }))
    await open(view({ people, rules: { default: rule(), cameras: {}, people: ['person.p0', 'person.gone'] } }))

    expect(wrapper.findComponent(MultiSelect).props('options')).toEqual([
      { label: 'P0 (home)', value: 'person.p0' },
      { label: 'P1 (away)', value: 'person.p1' },
      { label: 'P2 (unknown)', value: 'person.p2' },
      { label: 'P3 (in Work)', value: 'person.p3' },
      { label: 'person.gone (not found)', value: 'person.gone' },
    ])
  })

  it('saves the whole rule set, with a camera rule that starts from the general one', async () => {
    const api = await open()

    await wrapper.findComponent(AlertRuleFields).vm.$emit('update:modelValue', rule({ away_only: true }))
    await ownRuleSwitch('Garage').vm.$emit('update:modelValue', true)
    const own = wrapper.findAllComponents(AlertRuleFields)[1]
    expect(own.props('modelValue')).toEqual(rule({ away_only: true }))
    await own.vm.$emit('update:modelValue', rule({ quiet_enabled: true }))
    await wrapper.findComponent(MultiSelect).vm.$emit('update:modelValue', ['person.sam'])
    expect(wrapper.text()).toContain('You have unsaved changes.')

    await press('Save')

    expect(api.sent).toEqual([
      {
        url: '/api/settings/alert-rules',
        body: {
          default: rule({ away_only: true }),
          cameras: { Garage: rule({ quiet_enabled: true }) },
          people: ['person.sam'],
        },
      },
    ])
    expect(useToastStore().message).toBe('Alert rules saved')
    expect(wrapper.text()).not.toContain('You have unsaved changes.')
  })

  it('removes a camera rule filed under other capitals', async () => {
    const api = await open(
      view({ rules: { default: rule(), cameras: { 'front door': rule({ away_only: true }) }, people: [] } }),
    )
    expect(wrapper.findAllComponents(AlertRuleFields)).toHaveLength(2)

    await ownRuleSwitch('Front Door').vm.$emit('update:modelValue', false)
    await press('Save')

    expect(api.sent[0].body.cameras).toEqual({})
  })

  it('puts unsaved changes back', async () => {
    await open()

    await ownRuleSwitch('Garage').vm.$emit('update:modelValue', true)
    await press('Discard')

    expect(wrapper.findAllComponents(AlertRuleFields)).toHaveLength(1)
    expect(button('Save').attributes('disabled')).toBeDefined()
  })

  it('keeps unsaved changes through a refresh and takes new rules when there are none', async () => {
    const api = await open()
    const changed = view({ rules: { default: rule({ away_only: true }), cameras: {}, people: [] } })

    api.set(changed)
    await reload()
    expect(wrapper.findComponent(AlertRuleFields).props('modelValue').away_only).toBe(true)

    await ownRuleSwitch('Garage').vm.$emit('update:modelValue', true)
    api.set(view())
    await reload()
    expect(wrapper.findAllComponents(AlertRuleFields)).toHaveLength(2)
    expect(wrapper.findComponent(AlertRuleFields).props('modelValue').away_only).toBe(true)
  })

  it('keeps what was typed when the add-on refuses it', async () => {
    stubAlertApi(view(), () => json('Quiet hours need different start and end times', 400))
    wrapper = mountSection()
    await flushPromises()

    await ownRuleSwitch('Garage').vm.$emit('update:modelValue', true)
    await press('Save')

    expect(useToastStore().message).toBe('Quiet hours need different start and end times')
    expect(useToastStore().isError).toBe(true)
    expect(wrapper.findAllComponents(AlertRuleFields)).toHaveLength(2)
  })

  it('offers another try when the rules cannot be loaded', async () => {
    vi.stubGlobal('fetch', () => json('boom', 500))
    wrapper = mountSection()
    await flushPromises()
    expect(wrapper.text()).toContain('Could not load the alert rules.')

    stubAlertApi()
    await press('Try again')

    expect(wrapper.text()).toContain('When to alert')
  })

  it('leaves what is on screen when a refresh fails', async () => {
    await open()

    vi.stubGlobal('fetch', () => json('boom', 500))
    await reload()

    expect(wrapper.text()).toContain('When to alert')
    expect(wrapper.text()).not.toContain('Could not load')
  })

  it('ignores an answer that arrives after a newer one', async () => {
    const answers: ((response: Response) => void)[] = []
    vi.stubGlobal('fetch', () => new Promise<Response>((resolve) => answers.push(resolve)))
    wrapper = mountSection()
    useRefreshStore().bump()
    await flushPromises()

    answers[1](new Response(JSON.stringify(view({ cameras: ['Newer'] }))))
    await flushPromises()
    answers[0](new Response('boom', { status: 500 }))
    await reload()
    await reload()
    answers[3](new Response(JSON.stringify(view({ cameras: ['Newest'] }))))
    await flushPromises()
    answers[2](new Response(JSON.stringify(view({ cameras: ['Older'] }))))
    await flushPromises()

    expect(wrapper.text()).toContain('Newest')
    expect(wrapper.text()).not.toContain('Older')
    expect(wrapper.text()).not.toContain('Could not load')
  })

  it('says when the add-on has no alert rules', async () => {
    await open({ available: false } as AlertRulesView)

    expect(wrapper.text()).toContain('Alert rules are not available right now.')
  })
})
