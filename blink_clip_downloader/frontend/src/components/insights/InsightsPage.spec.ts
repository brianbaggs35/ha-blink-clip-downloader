import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import ToggleSwitch from 'primevue/toggleswitch'
import InsightsPage from './InsightsPage.vue'
import * as ai from '../../api/ai'
import * as assets from '../../api/assets'
import * as faces from '../../api/faces'
import * as vehicle from '../../api/vehicle'
import type { CameraConfig } from '../../api/types'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'

const camera = (name: string, extra: Partial<CameraConfig> = {}): CameraConfig => ({
  camera: name,
  description: '',
  custom_prompt: '',
  is_car_camera: false,
  car_zone: null,
  ...extra,
})

const CONFIGS = [
  camera('Front Door', { description: 'Porch and front step' }),
  camera('Garage', { description: 'Driveway', is_car_camera: true, auto_analyze: false }),
]

const person = (name: string, approved = true) => ({ name, approved })

function answers() {
  vi.spyOn(ai, 'getAiStatus').mockResolvedValue({
    enabled: true,
    ai_online: true,
    provider: 'openai',
    model: 'gpt-x',
  } as never)
  vi.spyOn(ai, 'getCameraConfigs').mockImplementation(async () => structuredClone(CONFIGS))
  vi.spyOn(vehicle, 'getVehicleSettings').mockResolvedValue({ car_description: 'Silver sedan' })
  vi.spyOn(faces, 'listFaces').mockResolvedValue({
    available: true,
    faces: [person('Amy'), person('Amy'), person('Jo Bloggs'), person('Riley', false), person('Sam')],
  } as never)
  vi.spyOn(assets, 'listAssets').mockResolvedValue({
    assets: [{ camera: 'Front Door' }, { camera: 'Front Door' }],
  } as never)
}

/** Stand in for the save: run the change over *latest* as the server's copy. */
function saves(latest: CameraConfig[] = CONFIGS) {
  return vi.spyOn(ai, 'updateCameraConfigs').mockImplementation(async (build) => {
    const configs = build(structuredClone(latest), {})
    return { saved: true, count: configs.length, configs }
  })
}

let wrapper: VueWrapper

async function show() {
  wrapper = mount(InsightsPage)
  await flushPromises()
  return wrapper
}

const card = (key: string) => wrapper.find(`[data-card="${key}"]`)
const button = (text: string) => wrapper.findAll('button').find((b) => b.text() === text)!
const flip = (label: string) => wrapper.find(`input[aria-label="${label}"]`)
const switchFor = (label: string) =>
  wrapper.findAllComponents(ToggleSwitch).find((s) => s.find(`input[aria-label="${label}"]`).exists())!

describe('InsightsPage', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    answers()
  })
  afterEach(() => {
    wrapper.unmount()
    vi.restoreAllMocks()
  })

  it('shows how far the set-up is and what each part holds', async () => {
    await show()

    expect(wrapper.text()).toContain('Set-up: 3 of 4 done')
    expect(wrapper.find('[data-step="car"]').text()).toContain('to do')
    expect(card('people').text()).toContain('3 household members')
    expect(card('people').text()).toContain('+1')
    expect(card('vehicles').text()).toContain('Silver sedan · Garage')
    expect(card('assets').text()).toContain('2 marked · Front Door')
    expect(card('ai').text()).toContain('OpenAI (GPT) · gpt-x')
    expect(card('ai').text()).toContain('Online')
    expect(wrapper.text()).toContain('Porch and front step')
    expect(wrapper.text()).not.toContain('No camera is chosen')
  })

  it('takes each step, card and pencil to the page that changes it', async () => {
    await show()

    await wrapper.find('[data-step="faces"]').trigger('click')
    for (const name of ['Add person', 'Edit zone', 'Mark asset', 'Change', 'Test on a clip']) {
      await button(name).trigger('click')
    }
    await wrapper.find('button[aria-label="Edit Garage\'s description"]').trigger('click')

    expect(wrapper.emitted('navigate')?.flat()).toEqual([
      'biometrics',
      'biometrics',
      'vehicles',
      'assets',
      'ai',
      'ai',
      'ai',
    ])
  })

  it('says what is missing on a new install', async () => {
    vi.spyOn(ai, 'getAiStatus').mockResolvedValue({ enabled: false } as never)
    vi.spyOn(ai, 'getCameraConfigs').mockResolvedValue([])
    vi.spyOn(vehicle, 'getVehicleSettings').mockResolvedValue({ car_description: '' })
    vi.spyOn(faces, 'listFaces').mockResolvedValue({ available: true, faces: [] } as never)
    vi.spyOn(assets, 'listAssets').mockResolvedValue({ assets: [] } as never)
    await show()

    expect(wrapper.text()).toContain('Set-up: 0 of 4 done')
    expect(card('people').text()).toContain('Nobody added yet')
    expect(card('vehicles').text()).toContain('No vehicle described yet')
    expect(card('assets').text()).toContain('Nothing marked yet')
    expect(card('ai').text()).toContain('AI analysis is not set up')
    expect(wrapper.text()).toContain('No cameras found yet')
  })

  it('leaves faces out where face recognition cannot run', async () => {
    vi.spyOn(faces, 'listFaces').mockResolvedValue({ available: false, faces: [] } as never)
    await show()

    expect(wrapper.text()).toContain('of 3 done')
    expect(card('people').text()).toContain('Not available on this device')
    expect(card('people').find('button').exists()).toBe(false)
  })

  it('says the car is watched everywhere when no camera is chosen', async () => {
    vi.spyOn(ai, 'getCameraConfigs').mockResolvedValue([camera('Front Door')])
    await show()

    expect(wrapper.text()).toContain('your car is watched for on all of them')
    expect(card('vehicles').text()).toContain('Silver sedan')
    expect(card('vehicles').text()).not.toContain('·')
  })

  it('shows what it can when part of it cannot be read, and tries again on Refresh', async () => {
    vi.spyOn(assets, 'listAssets').mockRejectedValueOnce(new Error('boom'))
    await show()
    expect(wrapper.text()).toContain('Some of this page could not be loaded.')
    expect(card('assets').text()).toContain('Nothing marked yet')

    useRefreshStore().bump()
    await flushPromises()
    expect(wrapper.text()).not.toContain('could not be loaded')
    expect(card('assets').text()).toContain('2 marked')
  })

  it('shows the other cards when the faces cannot be read', async () => {
    vi.spyOn(faces, 'listFaces').mockRejectedValue(new Error('boom'))
    await show()

    expect(card('people').text()).toContain('Nobody added yet')
    expect(card('assets').text()).toContain('2 marked')
  })

  it('saves a switch by changing only that field of a fresh copy', async () => {
    const newer = [camera('front door', { description: 'Changed elsewhere' }), CONFIGS[1]!]
    const save = saves(newer)
    await show()

    switchFor('AI analysis for Front Door').vm.$emit('update:modelValue', false)
    await flushPromises()

    const result = await save.mock.results[0]!.value
    expect(result.configs[0]).toMatchObject({ description: 'Changed elsewhere', auto_analyze: false })
    expect(result.configs[1]).toEqual(CONFIGS[1])
    expect(wrapper.text()).toContain('Changed elsewhere')
    expect(useToastStore().message).toBe('Front Door saved')
  })

  it('puts the switch back and reloads when a change cannot be saved', async () => {
    vi.spyOn(ai, 'updateCameraConfigs').mockRejectedValue(new Error('full disk'))
    await show()

    switchFor('Watch the car on Front Door').vm.$emit('update:modelValue', true)
    await flushPromises()

    expect((flip('Watch the car on Front Door').element as HTMLInputElement).checked).toBe(false)
    expect(useToastStore().message).toBe('Could not save that change')
    expect(ai.getCameraConfigs).toHaveBeenCalledTimes(2)
  })

  it('does not save over a camera that is no longer there', async () => {
    saves([CONFIGS[1]!])
    await show()

    switchFor('AI analysis for Front Door').vm.$emit('update:modelValue', false)
    await flushPromises()

    expect(useToastStore().message).toBe('Could not save that change')
  })

  it('does not reload over a switch that is still being saved', async () => {
    let finish: () => void = () => {}
    vi.spyOn(ai, 'updateCameraConfigs').mockReturnValue(
      new Promise((resolve) => (finish = () => resolve({ saved: true, count: 2, configs: CONFIGS }))),
    )
    await show()

    switchFor('AI analysis for Front Door').vm.$emit('update:modelValue', false)
    useRefreshStore().bump()
    await flushPromises()
    expect(ai.getCameraConfigs).toHaveBeenCalledTimes(1)

    finish()
    await flushPromises()
  })

  it('ignores an answer that arrives after a newer one', async () => {
    let finishFirst: (value: CameraConfig[]) => void = () => {}
    vi.spyOn(ai, 'getCameraConfigs').mockReturnValueOnce(new Promise((resolve) => (finishFirst = resolve)))
    wrapper = mount(InsightsPage)
    useRefreshStore().bump()
    await flushPromises()

    finishFirst([camera('Old name')])
    await flushPromises()
    expect(wrapper.text()).not.toContain('Old name')
    expect(wrapper.text()).toContain('Front Door')
  })
})
