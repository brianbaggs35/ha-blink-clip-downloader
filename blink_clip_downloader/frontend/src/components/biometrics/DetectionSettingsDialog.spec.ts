import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import InputNumber from 'primevue/inputnumber'
import Select from 'primevue/select'
import ToggleSwitch from 'primevue/toggleswitch'
import { ApiError } from '../../api/client'
import type { DetectionSettings, DetectionSettingsResponse } from '../../api/detectionSettings'
import * as api from '../../api/detectionSettings'
import { useToastStore } from '../../stores/toast'
import DetectionSettingsDialog from './DetectionSettingsDialog.vue'

const DEFAULTS: DetectionSettings = {
  face_bypass_enabled: true,
  strict_stranger_check: true,
  min_face_sightings: 1,
  ignore_unclear_faces: false,
  name_people_in_summaries: true,
  routine_door_use: false,
  alert_min_confidence: 0.5,
  risk_alert_threshold: 75,
}

function response(over: Partial<DetectionSettingsResponse> = {}): DetectionSettingsResponse {
  return {
    settings: { ...DEFAULTS },
    defaults: { ...DEFAULTS },
    changed: [],
    max_face_sightings: 5,
    face_recognition_enabled: true,
    analysis_enabled: true,
    object_detection_enabled: true,
    routine_door_blockers: [],
    ...over,
  }
}

// Dialog teleports its content to document.body.
const body = () => new DOMWrapper(document.body)
const button = (label: string) =>
  body()
    .findAll('button')
    .find((b) => b.text().trim() === label)!

let wrappers: VueWrapper[] = []

async function open(result: DetectionSettingsResponse = response()) {
  const get = vi.spyOn(api, 'getDetectionSettings').mockResolvedValue(result)
  const wrapper = mount(DetectionSettingsDialog, {
    props: { visible: true, 'onUpdate:visible': (v: boolean) => wrapper.setProps({ visible: v }) },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return { wrapper, get }
}

const toggle = (wrapper: VueWrapper, id: string) =>
  wrapper.findAllComponents(ToggleSwitch).find((c) => c.props('inputId') === id)!
const number = (wrapper: VueWrapper, id: string) =>
  wrapper.findAllComponents(InputNumber).find((c) => c.props('inputId') === id)!

async function set(component: { vm: unknown }, value: unknown) {
  ;(component.vm as { $emit: (event: string, value: unknown) => void }).$emit('update:modelValue', value)
  await flushPromises()
}

describe('DetectionSettingsDialog', () => {
  beforeEach(() => setActivePinia(createPinia()))
  afterEach(() => {
    wrappers.forEach((w) => w.unmount())
    wrappers = []
    vi.restoreAllMocks()
    document.body.innerHTML = ''
  })

  it('loads the settings each time it opens, and not before', async () => {
    const get = vi.spyOn(api, 'getDetectionSettings').mockResolvedValue(response())
    const wrapper = mount(DetectionSettingsDialog, { props: { visible: false } })
    wrappers.push(wrapper)
    await flushPromises()
    expect(get).not.toHaveBeenCalled()

    await wrapper.setProps({ visible: true })
    await flushPromises()
    expect(body().text()).toContain('Clear a clip when an approved face is recognized')
    await wrapper.setProps({ visible: false })
    await wrapper.setProps({ visible: true })
    await flushPromises()
    expect(get).toHaveBeenCalledTimes(2)
  })

  it('shows a skeleton while loading', async () => {
    vi.spyOn(api, 'getDetectionSettings').mockReturnValue(new Promise(() => {}))
    wrappers.push(mount(DetectionSettingsDialog, { props: { visible: true } }))
    await flushPromises()
    expect(body().find('.settings-loading').exists()).toBe(true)
    expect(button('Use defaults')).toBeUndefined()
  })

  it('offers to try again when the settings cannot be loaded', async () => {
    const get = vi.spyOn(api, 'getDetectionSettings').mockRejectedValueOnce(new Error('offline'))
    wrappers.push(mount(DetectionSettingsDialog, { props: { visible: true } }))
    await flushPromises()
    expect(body().text()).toContain("Couldn't load the settings")

    get.mockResolvedValue(response())
    await button('Try again').trigger('click')
    await flushPromises()
    expect(body().text()).toContain('Name recognized people in summaries')
  })

  it('ignores an older load that answers late', async () => {
    let finishFirst!: (value: DetectionSettingsResponse) => void
    let failSecond!: (reason: Error) => void
    vi.spyOn(api, 'getDetectionSettings')
      .mockReturnValueOnce(new Promise((resolve) => (finishFirst = resolve)))
      .mockReturnValueOnce(new Promise((_resolve, reject) => (failSecond = reject)))
      .mockResolvedValue(response({ analysis_enabled: false }))
    const wrapper = mount(DetectionSettingsDialog, { props: { visible: true } })
    wrappers.push(wrapper)
    for (let i = 0; i < 2; i++) {
      await wrapper.setProps({ visible: false })
      await wrapper.setProps({ visible: true })
    }
    await flushPromises()
    finishFirst(response({ face_recognition_enabled: false }))
    failSecond(new Error('late'))
    await flushPromises()
    expect(body().text()).toContain("AI analysis isn't configured")
    expect(body().text()).not.toContain('Face recognition is off')
    expect(body().text()).not.toContain("Couldn't load")
  })

  it('saves only what was changed, then closes and says so', async () => {
    const save = vi.spyOn(api, 'saveDetectionSettings').mockResolvedValue(response())
    const { wrapper } = await open()
    expect(button('Save').attributes('disabled')).toBeDefined()
    expect(button('Use defaults').attributes('disabled')).toBeDefined()

    await set(toggle(wrapper, 'setting-face-bypass'), false)
    await set(toggle(wrapper, 'setting-strict-check'), false)
    await set(toggle(wrapper, 'setting-strict-check'), true)
    await set(toggle(wrapper, 'setting-names'), false)
    await set(toggle(wrapper, 'setting-door-use'), true)
    await set(toggle(wrapper, 'setting-ignore-unclear'), true)
    await set(number(wrapper, 'setting-confidence'), 62.5)
    await set(number(wrapper, 'setting-confidence'), null)
    await set(number(wrapper, 'setting-risk'), 40)
    await set(number(wrapper, 'setting-risk'), null)
    await button('Save').trigger('click')
    await flushPromises()

    expect(save).toHaveBeenCalledWith({
      face_bypass_enabled: false,
      name_people_in_summaries: false,
      routine_door_use: true,
      ignore_unclear_faces: true,
      alert_min_confidence: 0.625,
      risk_alert_threshold: 40,
    })
    expect(wrapper.props('visible')).toBe(false)
    expect(wrapper.emitted('saved')).toHaveLength(1)
    expect(useToastStore().message).toBe('Detection settings saved')
  })

  it('asks for more sightings from the list the server allows', async () => {
    const save = vi.spyOn(api, 'saveDetectionSettings').mockResolvedValue(response())
    const { wrapper } = await open()
    const select = wrapper.findComponent(Select)
    expect(select.props('options')).toHaveLength(5)
    expect((select.props('options') as { label: string }[]).map((o) => o.label).slice(0, 2)).toEqual([
      '1 frame',
      '2 frames',
    ])
    await set(select, 3)
    await button('Save').trigger('click')
    await flushPromises()
    expect(save).toHaveBeenCalledWith({ min_face_sightings: 3 })
  })

  it('stays open and explains when saving fails', async () => {
    vi.spyOn(api, 'saveDetectionSettings').mockRejectedValue(new ApiError(500, '500: x', 'Could not save'))
    const { wrapper } = await open()
    await set(toggle(wrapper, 'setting-names'), false)
    await button('Save').trigger('click')
    await flushPromises()

    expect(wrapper.props('visible')).toBe(true)
    expect(wrapper.emitted('saved')).toBeUndefined()
    expect(useToastStore().message).toBe('Failed to save: Could not save')
  })

  it('discards the changes on Cancel', async () => {
    const save = vi.spyOn(api, 'saveDetectionSettings')
    const { wrapper } = await open()
    await set(toggle(wrapper, 'setting-names'), false)
    await button('Cancel').trigger('click')
    expect(wrapper.props('visible')).toBe(false)
    expect(save).not.toHaveBeenCalled()
  })

  it('closes from its own close button', async () => {
    const { wrapper } = await open()
    await body().find('.p-dialog-close-button').trigger('click')
    expect(wrapper.props('visible')).toBe(false)
  })

  it('says where a changed value comes from and can go back to it', async () => {
    const changed: DetectionSettings = {
      ...DEFAULTS,
      ignore_unclear_faces: true,
      routine_door_use: true,
      alert_min_confidence: 0.8,
      risk_alert_threshold: 30,
    }
    const save = vi.spyOn(api, 'saveDetectionSettings').mockResolvedValue(response())
    await open(response({ settings: changed }))
    const text = body().text()
    expect(text).toContain('Changed from the add-on configuration (off)')
    expect(text).toContain('Changed from the add-on configuration (50%)')
    expect(text).toContain('Changed from the add-on configuration (75)')

    for (const link of body().findAll('.link-button')) await link.trigger('click')
    expect(body().findAll('.setting-source')).toHaveLength(0)
    await button('Save').trigger('click')
    await flushPromises()
    expect(save).toHaveBeenCalledWith({
      ignore_unclear_faces: false,
      routine_door_use: false,
      alert_min_confidence: 0.5,
      risk_alert_threshold: 75,
    })
  })

  it('words an add-on value that is on, or a threshold that is off', async () => {
    const defaults = { ...DEFAULTS, ignore_unclear_faces: true, risk_alert_threshold: 0 }
    await open(response({ defaults }))
    const text = body().text()
    expect(text).toContain('Changed from the add-on configuration (on)')
    expect(text).toContain('Changed from the add-on configuration (off)')
  })

  it('goes back to every default at once', async () => {
    const save = vi.spyOn(api, 'saveDetectionSettings').mockResolvedValue(response())
    await open(response({ settings: { ...DEFAULTS, strict_stranger_check: false, min_face_sightings: 4 } }))
    await button('Use defaults').trigger('click')
    await button('Save').trigger('click')
    await flushPromises()
    expect(save).toHaveBeenCalledWith({ strict_stranger_check: true, min_face_sightings: 1 })
  })

  it('explains what the configuration is missing', async () => {
    const { wrapper } = await open(
      response({
        face_recognition_enabled: false,
        object_detection_enabled: false,
        routine_door_blockers: ['ai_enhanced_detection_enabled', 'ai_security_events_enabled'],
      }),
    )
    const text = body().text()
    expect(text).toContain('Face recognition is off')
    expect(text).toContain('only faces are checked')
    expect(text).toContain('Needs ai_enhanced_detection_enabled, ai_security_events_enabled')
    expect(toggle(wrapper, 'setting-door-use').props('disabled')).toBe(true)
  })

  it('can still switch off a door rule the configuration cannot run', async () => {
    const { wrapper } = await open(
      response({ settings: { ...DEFAULTS, routine_door_use: true }, routine_door_blockers: ['x'] }),
    )
    expect(toggle(wrapper, 'setting-door-use').props('disabled')).toBe(false)
  })

  it('does not ask for sightings while nothing can be cleared', async () => {
    const { wrapper } = await open(response({ settings: { ...DEFAULTS, face_bypass_enabled: false } }))
    expect(wrapper.findComponent(Select).props('disabled')).toBe(true)
  })
})
