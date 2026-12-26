import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import Button from 'primevue/button'
import Select from 'primevue/select'
import MuteCard from './MuteCard.vue'
import { useAlertMutesStore } from '../../stores/alertMutes'
import { useToastStore } from '../../stores/toast'
import { json, stubAlertApi, view } from './testing'

function mountCard(phoneButton = true) {
  return mount(MuteCard, { props: { cameras: ['all', 'Porch'], phoneButton } })
}

async function press(wrapper: ReturnType<typeof mountCard>, label: string) {
  const button = wrapper.findAllComponents(Button).find((b) => (b.attributes('aria-label') ?? b.text()) === label)!
  await button.trigger('click')
  await flushPromises()
}

describe('MuteCard', () => {
  beforeEach(() => setActivePinia(createPinia()))
  afterEach(() => vi.unstubAllGlobals())

  it('mutes every camera for an hour unless told otherwise', async () => {
    const api = stubAlertApi()
    const wrapper = mountCard()
    expect(wrapper.text()).toContain('Nothing is muted.')

    await press(wrapper, 'Mute')

    expect(api.sent).toEqual([{ url: '/api/settings/alert-mutes', body: { camera: '', minutes: 60 } }])
    expect(useToastStore().message).toBe('Alerts muted for all cameras')
    expect(wrapper.text()).toContain('All cameras muted until')
  })

  it('mutes the chosen camera, even one named like the all-cameras choice, and unmutes it', async () => {
    const api = stubAlertApi()
    const wrapper = mountCard()
    const [camera, duration] = wrapper.findAllComponents(Select)

    await camera.vm.$emit('update:modelValue', 'camera:all')
    await duration.vm.$emit('update:modelValue', 240)
    await press(wrapper, 'Mute')
    expect(api.sent[0].body).toEqual({ camera: 'all', minutes: 240 })

    await press(wrapper, 'Unmute all')
    expect(api.sent[1].body).toEqual({ camera: 'all', minutes: 0 })
    expect(useToastStore().message).toBe('Alerts back on for all')
    expect(useAlertMutesStore().mutes).toEqual([])
  })

  it('unmutes a mute of every camera', async () => {
    const api = stubAlertApi(view({ mutes: [{ camera: '', until: '2026-12-26T23:00:00+00:00' }] }))
    useAlertMutesStore().replace([{ camera: '', until: '2026-12-26T23:00:00+00:00' }])
    const wrapper = mountCard()

    await press(wrapper, 'Unmute all cameras')

    expect(api.sent[0].body).toEqual({ camera: '', minutes: 0 })
    expect(useToastStore().message).toBe('Alerts back on for all cameras')
  })

  it('says why a mute was not kept', async () => {
    stubAlertApi(view(), () => json('Could not write the settings', 500))
    const wrapper = mountCard(false)

    await press(wrapper, 'Mute')

    expect(useToastStore().message).toBe('Could not write the settings')
    expect(useToastStore().isError).toBe(true)
    expect(wrapper.text()).toContain('Nothing is muted.')
    expect(wrapper.text()).not.toContain('Phone alerts also have')
  })
})
