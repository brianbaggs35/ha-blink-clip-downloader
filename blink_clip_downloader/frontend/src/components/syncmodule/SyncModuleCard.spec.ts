import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import SyncModuleCard from './SyncModuleCard.vue'
import SyncModuleCameraCard from './SyncModuleCameraCard.vue'
import ClipCard from '../library/ClipCard.vue'
import type { ClipListItem, SyncModuleInfo } from '../../api/types'
import { cameraKey } from './cameraKey'

const CLIP: ClipListItem = {
  id: 'c1',
  camera: 'Front Door',
  file_path: '/data/clips/front.mp4',
  timestamp: '2026-01-05T10:00:00Z',
  size_bytes: 5_000_000,
  duration: 65,
  source: 'local_storage',
  network_id: 1,
  starred: false,
  tags: [],
  note: '',
  downloaded_at: '2026-01-05T10:01:00Z',
  archived: false,
  archive_path: '',
  gdrive_backed_up: false,
  gdrive_file_id: '',
  gdrive_uploaded_at: '',
  notified: false,
  face_recognized: false,
}

function makeModule(overrides: Partial<SyncModuleInfo> = {}): SyncModuleInfo {
  return {
    name: 'Home',
    network_id: 12345,
    serial: 'ABCDEF123',
    version: '2.13.30',
    status: 'online',
    online: true,
    armed: true,
    region_id: 'u001',
    local_storage: false,
    cameras: [
      {
        name: 'Front Door',
        id: 'cam-front',
        armed: true,
        online: true,
        battery_state: 'ok',
        battery_level: 3,
        wifi_strength: -55,
        type: 'catalina',
      },
    ],
    ...overrides,
  }
}

function mountCard(
  module: SyncModuleInfo,
  pending = false,
  pendingCameras = new Set<string>(),
  localStorageClips: ClipListItem[] = [],
) {
  return mount(SyncModuleCard, {
    props: { module, pending, pendingCameras, localStorageClips },
    global: {},
  })
}

describe('SyncModuleCard', () => {
  it('shows the module name, online badge, armed state, firmware, and serial', () => {
    const wrapper = mountCard(makeModule())
    expect(wrapper.text()).toContain('Home')
    expect(wrapper.text()).toContain('Online')
    expect(wrapper.text()).toContain('Armed')
    expect(wrapper.text()).toContain('Firmware 2.13.30')
    expect(wrapper.text()).toContain('Serial ABCDEF123')
    expect(wrapper.find('.sync-module-card').classes()).toContain('sync-module-armed')
  })

  it('shows Offline and Disarmed for an offline, disarmed module', () => {
    const wrapper = mountCard(makeModule({ online: false, armed: false }))
    expect(wrapper.text()).toContain('Offline')
    expect(wrapper.text()).toContain('Disarmed')
    expect(wrapper.find('.sync-module-card').classes()).toContain('sync-module-disarmed')
  })

  it('says the status is unknown rather than Offline when Blink does not say', () => {
    const wrapper = mountCard(makeModule({ online: null, status: 'unknown', cameras: [] }))
    expect(wrapper.text()).toContain('Status unknown')
    expect(wrapper.text()).not.toContain('Offline')
  })

  it('shows "Local Storage active" only when local_storage is true', () => {
    expect(mountCard(makeModule({ local_storage: true })).text()).toContain('Local Storage active')
    expect(mountCard(makeModule({ local_storage: false })).text()).not.toContain('Local Storage active')
  })

  it('says the USB drive is full, and what to do about it', () => {
    const wrapper = mountCard(makeModule({ local_storage: true, local_storage_full: true }))
    expect(wrapper.text()).toContain('Local Storage full')
    expect(wrapper.text()).not.toContain('Local Storage active')
    expect(wrapper.text()).toContain('USB drive is full')
    // Clips already on the drive are still listed.
    expect(wrapper.text()).toContain('Local Storage Clips (0)')
  })

  it('shows no full-drive warning for a drive with room', () => {
    const wrapper = mountCard(makeModule({ local_storage: true, local_storage_full: false }))
    expect(wrapper.text()).not.toContain('USB drive is full')
  })

  it('says how full the USB drive is, where the module reports it', () => {
    const wrapper = mountCard(makeModule({ local_storage: true, usb_storage_used: 42 }))
    expect(wrapper.text()).toContain('USB drive 42% used')
    expect(wrapper.text()).not.toContain('nearly full')
  })

  it('shows an empty drive as 0% used', () => {
    const wrapper = mountCard(makeModule({ local_storage: true, usb_storage_used: 0 }))
    expect(wrapper.text()).toContain('USB drive 0% used')
  })

  it.each([undefined, null])('shows no usage when the module reports none (%s)', (usb_storage_used) => {
    const wrapper = mountCard(makeModule({ local_storage: true, usb_storage_used }))
    expect(wrapper.text()).not.toContain('% used')
  })

  it('warns when the USB drive is nearly full', () => {
    const wrapper = mountCard(
      makeModule({ local_storage: true, usb_storage_used: 93, local_storage_nearly_full: true }),
    )
    expect(wrapper.text()).toContain('USB drive is nearly full')
  })

  it('warns once, not twice, about a full drive', () => {
    const wrapper = mountCard(
      makeModule({ local_storage: true, local_storage_full: true, local_storage_nearly_full: true }),
    )
    expect(wrapper.findAll('.sm-usb-full')).toHaveLength(1)
    expect(wrapper.text()).not.toContain('nearly full')
  })

  it("omits firmware/serial lines when the backend doesn't have them", () => {
    const wrapper = mountCard(makeModule({ version: null, serial: null }))
    expect(wrapper.text()).not.toContain('Firmware')
    expect(wrapper.text()).not.toContain('Serial')
  })

  it('shows an empty-state message when the module has no cameras', () => {
    const wrapper = mountCard(makeModule({ cameras: [] }))
    expect(wrapper.text()).toContain('No cameras on this sync module')
    expect(wrapper.findComponent(SyncModuleCameraCard).exists()).toBe(false)
  })

  it('renders one SyncModuleCameraCard per camera', () => {
    const wrapper = mountCard(
      makeModule({
        cameras: [
          {
            name: 'Front Door',
            id: 'cam-front',
            armed: true,
            online: true,
            battery_state: 'ok',
            battery_level: 3,
            wifi_strength: -55,
            type: 'catalina',
          },
          {
            name: 'Backyard',
            id: 'cam-back',
            armed: false,
            online: true,
            battery_state: 'low',
            battery_level: 1,
            wifi_strength: -60,
            type: 'catalina',
          },
        ],
      }),
    )
    expect(wrapper.findAllComponents(SyncModuleCameraCard)).toHaveLength(2)
  })

  it('emits toggle-module when the module toggle is switched', async () => {
    const wrapper = mountCard(makeModule({ armed: true }))
    const moduleToggle = wrapper.find('.sm-module-arm input[type="checkbox"]')
    await moduleToggle.setValue(false)
    expect(wrapper.emitted('toggle-module')).toEqual([[false]])
  })

  it('emits toggle-camera with the whole camera (so its id goes along) and the new value', async () => {
    const module = makeModule()
    const wrapper = mountCard(module)
    wrapper.findComponent(SyncModuleCameraCard).vm.$emit('update:armed', false)
    expect(wrapper.emitted('toggle-camera')).toEqual([[module.cameras[0], false]])
  })

  it('disables the module toggle and shows an "Updating…" spinner instead of the armed badge while pending', () => {
    const wrapper = mountCard(makeModule({ armed: true }), true)
    expect(wrapper.find('.sm-module-arm input[type="checkbox"]').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('Updating…')
    expect(wrapper.find('.sync-module-card').classes()).toContain('sync-module-pending')
    expect(wrapper.findComponent({ name: 'ProgressSpinner' }).exists()).toBe(true)
    expect(wrapper.find('.sm-module-arm').findComponent({ name: 'Tag' }).exists()).toBe(false)
  })

  it("passes each camera's own pending state through from the pendingCameras set", () => {
    const wrapper = mountCard(
      makeModule({
        cameras: [
          {
            name: 'Front Door',
            id: 'cam-front',
            armed: true,
            online: true,
            battery_state: 'ok',
            battery_level: 3,
            wifi_strength: -55,
            type: 'catalina',
          },
          {
            name: 'Backyard',
            id: 'cam-back',
            armed: true,
            online: true,
            battery_state: 'ok',
            battery_level: 3,
            wifi_strength: -55,
            type: 'catalina',
          },
        ],
      }),
      false,
      new Set([cameraKey('Home', 'Backyard')]),
    )
    const cards = wrapper.findAllComponents(SyncModuleCameraCard)
    expect(cards[0]!.props('pending')).toBe(false)
    expect(cards[1]!.props('pending')).toBe(true)
  })

  it("does not show a camera as pending for a same-named camera's toggle on another sync module", () => {
    const wrapper = mountCard(makeModule(), false, new Set([cameraKey('Garage', 'Front Door')]))
    expect(wrapper.findAllComponents(SyncModuleCameraCard)[0]!.props('pending')).toBe(false)
  })

  describe('local storage clips panel', () => {
    it('is not rendered at all when the module has no local storage', () => {
      const wrapper = mountCard(makeModule({ local_storage: false }))
      expect(wrapper.findComponent({ name: 'Panel' }).exists()).toBe(false)
    })

    it('shows an empty-state hint mentioning the config option when there are no clips yet', () => {
      const wrapper = mountCard(makeModule({ local_storage: true }), false, new Set(), [])
      expect(wrapper.text()).toContain('Local Storage Clips (0)')
      expect(wrapper.text()).toContain('No local-storage clips found yet')
      expect(wrapper.text()).toContain('download_local_storage')
      expect(wrapper.findComponent(ClipCard).exists()).toBe(false)
    })

    it('renders one non-selectable ClipCard per clip, with the count in the header', () => {
      const clips = [CLIP, { ...CLIP, id: 'c2', camera: 'Backyard' }]
      const wrapper = mountCard(makeModule({ local_storage: true }), false, new Set(), clips)
      expect(wrapper.text()).toContain('Local Storage Clips (2)')
      const cards = wrapper.findAllComponents(ClipCard)
      expect(cards).toHaveLength(2)
      expect(cards[0]!.props('selectable')).toBe(false)
    })

    it('emits clip-click with the clip when a card is clicked', async () => {
      const wrapper = mountCard(makeModule({ local_storage: true }), false, new Set(), [CLIP])
      await wrapper.findComponent(ClipCard).vm.$emit('click')
      expect(wrapper.emitted('clip-click')).toEqual([[CLIP]])
    })
  })
})
