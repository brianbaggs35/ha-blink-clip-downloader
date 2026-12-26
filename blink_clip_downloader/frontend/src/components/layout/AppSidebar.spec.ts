import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import AppSidebar from './AppSidebar.vue'
import { NAV_SECTIONS, TAB_NAMES, type TabName } from './tabs'
import { useThemeStore } from '../../stores/theme'
import { useConnectionStore } from '../../stores/connection'
import { useLibraryStore } from '../../stores/library'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'
import { useCapabilitiesStore } from '../../stores/capabilities'
import { useAccessStore } from '../../stores/access'

function jsonResponse(body: unknown, ok = true) {
  return { ok, json: () => Promise.resolve(body), text: () => Promise.resolve('') } as Response
}

function stubAccess(via: string) {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) =>
      Promise.resolve(
        jsonResponse(
          url === '/api/access'
            ? { login_enabled: via !== 'open', via, user: 'brian', access_token: 'tok' }
            : { connected: true, available: true, faces: [] },
        ),
      ),
    ),
  )
}

function mountSidebar(modelValue: TabName = 'library') {
  return mount(AppSidebar, {
    props: { modelValue },
    global: {},
  })
}

function findByText(wrapper: ReturnType<typeof mountSidebar>, text: string) {
  // Excludes nav-tab buttons (class app-nav-tab, tested via their own
  // [data-tab] selector elsewhere in this file) so a substring match like
  // 'Sync' can't accidentally resolve to the "Sync Module" nav tab instead
  // of the bottom "Sync" (download-now) action button.
  return wrapper
    .findAll('button')
    .filter((b) => !b.classes('app-nav-tab'))
    .find((b) => b.text().includes(text))!
}

// PrimeVue's Dialog teleports to <body> by default (same pattern as
// ConfirmDialog.spec.ts) — assertions/interactions on the About dialog query
// body() rather than the mounted wrapper.
function body() {
  return new DOMWrapper(document.body)
}

describe('AppSidebar', () => {
  beforeEach(() => {
    localStorage.clear()
    // Start in the dark look, so what the theme button offers is known.
    localStorage.setItem('blink_theme', 'dark')
    setActivePinia(createPinia())
  })

  it('says on every tab that alerts are muted, and opens the settings from there', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) =>
        Promise.resolve(
          jsonResponse(
            url === '/api/settings/alert-mutes'
              ? { mutes: [{ camera: 'Porch', until: '2026-12-26T23:00:00+00:00' }] }
              : { connected: true, available: true, faces: [] },
          ),
        ),
      ),
    )
    const wrapper = mountSidebar('library')
    await flushPromises()

    await wrapper.get('[data-testid="mute-indicator"]').trigger('click')

    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['settings'])
    wrapper.unmount()
    vi.unstubAllGlobals()
  })

  it('marks the active tab via data-tab/.active, matching the e2e smoke test contract', async () => {
    const wrapper = mountSidebar('library')

    const statusTab = wrapper.find('[data-tab="status"]')
    expect(statusTab.classes()).not.toContain('active')

    await statusTab.trigger('click')

    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['status'])
  })

  it('groups the tabs under headings, with Dashboard on top and Settings at the bottom', () => {
    const wrapper = mountSidebar()

    const groups = wrapper.findAll('.app-nav-group').map((group) => ({
      heading: group.find('.app-nav-group-toggle').exists() ? group.find('.app-nav-group-toggle').text() : null,
      tabs: group.findAll('.app-nav-tab').map((tab) => tab.text()),
    }))

    expect(groups).toEqual([
      { heading: null, tabs: ['Dashboard'] },
      { heading: 'Watch', tabs: ['Library', 'Live View', 'Security Feed'] },
      { heading: 'Security', tabs: ['Security Events', 'Security Assistant', 'Vehicles', 'Assets', 'Biometrics'] },
      { heading: 'System', tabs: ['Status', 'Sync Module', 'Automations'] },
      { heading: 'Artificial Intelligence', tabs: ['AI', 'AI Usage', 'Models'] },
      { heading: 'Storage', tabs: ['Storage', 'Backup & Restore'] },
      { heading: null, tabs: ['Settings'] },
    ])
  })

  it('puts every tab in exactly one menu section', () => {
    const inMenu = NAV_SECTIONS.flatMap((section) => section.tabs.map((tab) => tab.name))
    expect([...inMenu].sort()).toEqual([...TAB_NAMES].sort())
  })

  it('closes a section from its heading, keeps it closed, and marks where you are', async () => {
    const wrapper = mountSidebar('library')
    const watch = wrapper.get('[data-section="watch"]')
    const heading = watch.get('.app-nav-group-toggle')
    expect(heading.attributes('aria-expanded')).toBe('true')
    expect(heading.classes()).not.toContain('current')

    await heading.trigger('click')

    expect(heading.attributes('aria-expanded')).toBe('false')
    expect(heading.classes()).toContain('current')
    expect(watch.get('.app-nav-group-tabs').attributes('style')).toContain('display: none')
    expect(localStorage.getItem('blink_nav_closed_sections')).toBe('watch')
    wrapper.unmount()

    // A fresh start remembers it.
    setActivePinia(createPinia())
    const again = mountSidebar('library')
    expect(again.get('[data-section="watch"] .app-nav-group-toggle').attributes('aria-expanded')).toBe('false')
  })

  it('opens a closed section when one of its tabs is opened from elsewhere', async () => {
    localStorage.setItem('blink_nav_closed_sections', 'security')
    const wrapper = mountSidebar('library')
    const heading = wrapper.get('[data-section="security"] .app-nav-group-toggle')
    expect(heading.attributes('aria-expanded')).toBe('false')

    await wrapper.setProps({ modelValue: 'vehicles' })

    expect(heading.attributes('aria-expanded')).toBe('true')
    // A name that is in no section changes nothing.
    await wrapper.setProps({ modelValue: 'nowhere' as TabName })
    expect(heading.attributes('aria-expanded')).toBe('true')
  })

  it('shows every tab by icon and name on hover when the sidebar is collapsed', async () => {
    localStorage.setItem('blink_nav_closed_sections', 'security')
    const wrapper = mountSidebar()

    await wrapper.get('[data-testid="nav-collapse-toggle"]').trigger('click')

    expect(wrapper.find('.app-nav-group-toggle').exists()).toBe(false)
    const tab = wrapper.get('[data-tab="vehicles"]')
    expect(tab.attributes('title')).toBe('Vehicles')
    expect(tab.attributes('aria-label')).toBe('Vehicles')
    expect(tab.text()).toBe('')
    expect(wrapper.get('[data-section="security"] .app-nav-group-tabs').attributes('style') ?? '').not.toContain(
      'display: none',
    )
  })

  it('has a Security Assistant tab that opens the assistant page', async () => {
    const wrapper = mountSidebar('library')
    const tab = wrapper.find('[data-tab="assistant"]')
    expect(tab.text()).toContain('Security Assistant')
    await tab.trigger('click')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['assistant'])
  })

  it('emits help when the help button is clicked', async () => {
    const wrapper = mountSidebar()
    await wrapper.find('[title="Keyboard shortcuts (?)"]').trigger('click')
    expect(wrapper.emitted('help')).toHaveLength(1)
  })

  it('theme button toggles the theme store', async () => {
    const wrapper = mountSidebar()
    const theme = useThemeStore()
    expect(theme.isDark).toBe(true)
    await wrapper.find('[title="Toggle dark/light theme"]').trigger('click')
    expect(theme.isDark).toBe(false)
  })

  it('reflects the connection store across all three states', async () => {
    const wrapper = mountSidebar()
    const connection = useConnectionStore()
    const tag = () => wrapper.findComponent({ name: 'Tag' })

    expect(tag().text()).toBe('Unknown')

    connection.setConnected(true)
    await wrapper.vm.$nextTick()
    expect(tag().text()).toBe('Connected')
    expect(tag().props('severity')).toBe('success')

    connection.setConnected(false)
    await wrapper.vm.$nextTick()
    expect(tag().text()).toBe('Disconnected')
    expect(tag().props('severity')).toBe('danger')
  })

  it('refresh button bumps the refresh store and emits refresh', async () => {
    const wrapper = mountSidebar()
    const refresh = useRefreshStore()
    await findByText(wrapper, 'Refresh').trigger('click')
    expect(refresh.tick).toBe(1)
    expect(wrapper.emitted('refresh')).toHaveLength(1)
  })

  it('shows the camera list on every tab once cameras have loaded, not just Library', async () => {
    const library = useLibraryStore()
    library.setCameras([{ camera: 'front', total: 3, size_bytes: 0, today: 0, this_week: 0, last_seen: '' }])
    const wrapper = mountSidebar('library')
    expect(wrapper.find('[data-camera="front"]').exists()).toBe(true)
    expect(wrapper.find('[data-camera="all"]').exists()).toBe(true)

    // It's a persistent sidebar element (like Sync/Refresh/the connection
    // badge), not gated to the Library tab — switching away must not hide
    // it, or the camera activity counts are only ever visible on one tab.
    await wrapper.setProps({ modelValue: 'status' })
    expect(wrapper.find('[data-camera="front"]').exists()).toBe(true)
  })

  it('hides the camera list entirely until cameras have actually loaded', () => {
    const wrapper = mountSidebar('status')
    expect(wrapper.find('[data-camera="all"]').exists()).toBe(false)
  })

  it('shows 0 (not blank) for a camera with no clips yet', async () => {
    const library = useLibraryStore()
    library.setCameras([{ camera: 'front', total: 0, size_bytes: 0, today: 0, this_week: 0, last_seen: '' }])
    const wrapper = mountSidebar('library')
    expect(wrapper.find('[data-camera="front"]').text()).toContain('0')
    expect(wrapper.find('[data-camera="all"]').text()).toContain('0')
  })

  it('selecting a camera updates the shared library store', async () => {
    const library = useLibraryStore()
    library.setCameras([{ camera: 'front', total: 3, size_bytes: 0, today: 0, this_week: 0, last_seen: '' }])
    const wrapper = mountSidebar('library')
    await wrapper.find('[data-camera="front"]').trigger('click')
    expect(library.currentCamera).toBe('front')
  })

  it('selecting "All Cameras" switches back from a specific camera', async () => {
    const library = useLibraryStore()
    library.setCameras([{ camera: 'front', total: 3, size_bytes: 0, today: 0, this_week: 0, last_seen: '' }])
    library.selectCamera('front')
    const wrapper = mountSidebar('library')
    await wrapper.find('[data-camera="all"]').trigger('click')
    expect(library.currentCamera).toBe('all')
  })

  it('selecting a camera from a non-Library tab switches to Library too', async () => {
    const library = useLibraryStore()
    library.setCameras([{ camera: 'front', total: 3, size_bytes: 0, today: 0, this_week: 0, last_seen: '' }])
    const wrapper = mountSidebar('status')
    await wrapper.find('[data-camera="front"]').trigger('click')
    expect(library.currentCamera).toBe('front')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['library'])
  })

  describe('connection polling', () => {
    beforeEach(() => {
      vi.useFakeTimers()
    })
    afterEach(() => {
      vi.useRealTimers()
      vi.unstubAllGlobals()
    })

    it('picks up the connection state on its own, without Library/Status ever mounting', async () => {
      // Regression test: the badge used to only update as a side effect of
      // Library's or Status's own /api/stats polling — if the app opened
      // straight to a different tab while Blink auth was still connecting,
      // the badge stayed stuck until the user happened to visit one of
      // those two tabs or reloaded the page.
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ connected: true })))
      mountSidebar('ai')
      const connection = useConnectionStore()
      expect(connection.connected).toBeNull()

      await vi.advanceTimersByTimeAsync(0)
      expect(connection.connected).toBe(true)
    })

    it('re-polls periodically and reflects a state change with no manual trigger', async () => {
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ connected: false }))
      vi.stubGlobal('fetch', fetchMock)
      mountSidebar('ai')
      const connection = useConnectionStore()

      await vi.advanceTimersByTimeAsync(0)
      expect(connection.connected).toBe(false)

      fetchMock.mockResolvedValue(jsonResponse({ connected: true }))
      await vi.advanceTimersByTimeAsync(10000)
      expect(connection.connected).toBe(true)
    })

    it('leaves the badge at its last known state when a poll fails', async () => {
      vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('network')))
      mountSidebar('ai')
      const connection = useConnectionStore()

      await vi.advanceTimersByTimeAsync(0)
      expect(connection.connected).toBeNull()
    })

    it('refreshes camera navigation and dependent tabs after a rename', async () => {
      let cameras = [{ camera: 'Front Door', total: 3, size_bytes: 0, today: 0, this_week: 0, last_seen: '' }]
      const fetchMock = vi.fn((url: string) =>
        Promise.resolve(
          jsonResponse(url === '/api/cameras' ? cameras : { connected: true, available: true, faces: [] }),
        ),
      )
      vi.stubGlobal('fetch', fetchMock)
      const wrapper = mountSidebar('ai')
      const library = useLibraryStore()
      const refresh = useRefreshStore()

      await vi.advanceTimersByTimeAsync(0)
      expect(library.cameras[0].camera).toBe('Front Door')
      library.selectCamera('Front Door')

      cameras = [{ ...cameras[0], camera: 'Entryway' }]
      await vi.advanceTimersByTimeAsync(10000)

      expect(library.cameras[0].camera).toBe('Entryway')
      expect(library.currentCamera).toBe('Entryway')
      expect(refresh.tick).toBe(1)
      wrapper.unmount()
    })

    it('does not refresh dependent tabs when only clip totals change', async () => {
      let cameras = [{ camera: 'Front Door', total: 3, size_bytes: 0, today: 0, this_week: 0, last_seen: '' }]
      const fetchMock = vi.fn((url: string) =>
        Promise.resolve(
          jsonResponse(url === '/api/cameras' ? cameras : { connected: true, available: true, faces: [] }),
        ),
      )
      vi.stubGlobal('fetch', fetchMock)
      const wrapper = mountSidebar('ai')
      const library = useLibraryStore()
      const refresh = useRefreshStore()

      await vi.advanceTimersByTimeAsync(0)
      cameras = [{ ...cameras[0], total: 4 }]
      await vi.advanceTimersByTimeAsync(10000)

      expect(library.cameras[0].total).toBe(4)
      expect(refresh.tick).toBe(0)
      wrapper.unmount()
    })

    it('refreshes dependent tabs when a rename changes only casing', async () => {
      let cameras = [{ camera: 'front door', total: 3, size_bytes: 0, today: 0, this_week: 0, last_seen: '' }]
      const fetchMock = vi.fn((url: string) =>
        Promise.resolve(
          jsonResponse(url === '/api/cameras' ? cameras : { connected: true, available: true, faces: [] }),
        ),
      )
      vi.stubGlobal('fetch', fetchMock)
      const wrapper = mountSidebar('ai')
      const refresh = useRefreshStore()

      await vi.advanceTimersByTimeAsync(0)
      cameras = [{ ...cameras[0], camera: 'Front Door' }]
      await vi.advanceTimersByTimeAsync(10000)

      expect(refresh.tick).toBe(1)
      wrapper.unmount()
    })

    it('does not let a stale pollCameras response overwrite a newer camera list', async () => {
      let resolveStale!: (body: unknown) => void
      const stale = new Promise((resolve) => {
        resolveStale = resolve
      })
      let call = 0
      const fetchMock = vi.fn((url: string) => {
        if (url === '/api/cameras') {
          call++
          if (call === 1) return stale.then((cameras) => jsonResponse(cameras))
          return Promise.resolve(
            jsonResponse([{ camera: 'Entryway', total: 1, size_bytes: 0, today: 0, this_week: 0, last_seen: '' }]),
          )
        }
        return Promise.resolve(jsonResponse({ connected: true, available: true, faces: [] }))
      })
      vi.stubGlobal('fetch', fetchMock)
      const wrapper = mountSidebar('ai')
      const library = useLibraryStore()

      // The mount-time pollCameras() call is in flight (call 1, deferred).
      // Advancing past the poll interval fires a second one, which resolves
      // immediately with a different camera.
      await vi.advanceTimersByTimeAsync(10000)
      expect(library.cameras[0]?.camera).toBe('Entryway')

      resolveStale([{ camera: 'Front Door', total: 1, size_bytes: 0, today: 0, this_week: 0, last_seen: '' }])
      await vi.advanceTimersByTimeAsync(0)

      expect(library.cameras[0]?.camera).toBe('Entryway')
      wrapper.unmount()
    })

    it('falls back to "all" when the selected camera disappears without a single unambiguous replacement', async () => {
      let cameras = [
        { camera: 'Front Door', total: 3, size_bytes: 0, today: 0, this_week: 0, last_seen: '' },
        { camera: 'Backyard', total: 1, size_bytes: 0, today: 0, this_week: 0, last_seen: '' },
      ]
      const fetchMock = vi.fn((url: string) =>
        Promise.resolve(
          jsonResponse(url === '/api/cameras' ? cameras : { connected: true, available: true, faces: [] }),
        ),
      )
      vi.stubGlobal('fetch', fetchMock)
      const wrapper = mountSidebar('ai')
      const library = useLibraryStore()

      await vi.advanceTimersByTimeAsync(0)
      library.selectCamera('Front Door')

      // Front Door is gone and there's no single unambiguous replacement --
      // two new cameras appeared at once -- so this can't be read as a rename.
      cameras = [
        { camera: 'Entryway', total: 3, size_bytes: 0, today: 0, this_week: 0, last_seen: '' },
        { camera: 'Side Yard', total: 0, size_bytes: 0, today: 0, this_week: 0, last_seen: '' },
        cameras[1],
      ]
      await vi.advanceTimersByTimeAsync(10000)

      expect(library.currentCamera).toBe('all')
      wrapper.unmount()
    })
  })

  describe('biometrics tab visibility', () => {
    beforeEach(() => {
      vi.useFakeTimers()
    })
    afterEach(() => {
      vi.useRealTimers()
      vi.unstubAllGlobals()
    })

    it('shows Biometrics before the availability check resolves', () => {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ connected: null })))
      const wrapper = mountSidebar()
      expect(wrapper.find('[data-tab="biometrics"]').exists()).toBe(true)
    })

    it('hides Biometrics once the CPU/dependency check reports unavailable', async () => {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ connected: true, available: false, faces: [] })))
      const wrapper = mountSidebar()
      expect(wrapper.find('[data-tab="biometrics"]').exists()).toBe(true)

      await vi.advanceTimersByTimeAsync(0)
      await wrapper.vm.$nextTick()

      expect(wrapper.find('[data-tab="biometrics"]').exists()).toBe(false)
    })

    it('leaves Biometrics visible when face recognition is available', async () => {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ connected: true, available: true, faces: [] })))
      const wrapper = mountSidebar()
      await vi.advanceTimersByTimeAsync(0)
      await wrapper.vm.$nextTick()

      expect(wrapper.find('[data-tab="biometrics"]').exists()).toBe(true)
    })

    it('leaves Biometrics visible when the availability check fails', async () => {
      vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('network')))
      const wrapper = mountSidebar()
      await vi.advanceTimersByTimeAsync(0)
      await wrapper.vm.$nextTick()

      expect(wrapper.find('[data-tab="biometrics"]').exists()).toBe(true)
    })

    it('redirects away if the user is already on Biometrics when it becomes unavailable', async () => {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ connected: true, available: false, faces: [] })))
      const wrapper = mountSidebar('biometrics')

      await vi.advanceTimersByTimeAsync(0)
      await wrapper.vm.$nextTick()

      expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['library'])
    })

    it('does not redirect away from Biometrics when it stays available', async () => {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ connected: true, available: true, faces: [] })))
      const wrapper = mountSidebar('biometrics')
      const capabilities = useCapabilitiesStore()

      await vi.advanceTimersByTimeAsync(0)
      await wrapper.vm.$nextTick()

      expect(capabilities.faceRecognitionAvailable).toBe(true)
      expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    })
  })

  describe('sync', () => {
    beforeEach(() => {
      vi.useFakeTimers()
      vi.stubGlobal('fetch', vi.fn())
    })
    afterEach(() => {
      vi.useRealTimers()
      vi.unstubAllGlobals()
    })

    it('triggers a download, toasts, and bumps refresh after 10s', async () => {
      vi.mocked(fetch).mockResolvedValue(jsonResponse({}))
      const wrapper = mountSidebar()
      const refresh = useRefreshStore()
      const syncBtn = findByText(wrapper, 'Sync')

      await syncBtn.trigger('click')
      await vi.advanceTimersByTimeAsync(0)
      expect(useToastStore().message).toContain('Download triggered')

      await vi.advanceTimersByTimeAsync(10000)
      expect(refresh.tick).toBe(1)
    })

    it('toasts an error if the download-now request fails', async () => {
      vi.mocked(fetch).mockRejectedValue(new Error('network'))
      const wrapper = mountSidebar()
      const syncBtn = findByText(wrapper, 'Sync')

      await syncBtn.trigger('click')
      await vi.advanceTimersByTimeAsync(0)
      expect(useToastStore().isError).toBe(true)
      expect(useToastStore().message).toBe('Sync failed')
    })
  })

  describe('notifications', () => {
    afterEach(() => {
      vi.unstubAllGlobals()
    })

    it('hides the notification button when unsupported', () => {
      const wrapper = mountSidebar()
      expect(wrapper.find('[title*="notification"]').exists()).toBe(false)
    })

    it('requests permission and enables notifications when granted', async () => {
      vi.stubGlobal('Notification', { requestPermission: vi.fn().mockResolvedValue('granted') })
      const wrapper = mountSidebar()
      await wrapper.find('[title="Enable browser notifications"]').trigger('click')
      expect(localStorage.getItem('blink_notif')).toBe('1')
      expect(useToastStore().message).toContain('enabled')
    })

    it('shows a denial toast when permission is refused', async () => {
      vi.stubGlobal('Notification', { requestPermission: vi.fn().mockResolvedValue('denied') })
      const wrapper = mountSidebar()
      await wrapper.find('[title="Enable browser notifications"]').trigger('click')
      expect(useToastStore().isError).toBe(true)
    })

    it('disables notifications on a second click', async () => {
      localStorage.setItem('blink_notif', '1')
      vi.stubGlobal('Notification', { requestPermission: vi.fn() })
      const wrapper = mountSidebar()
      await wrapper.find('[title="Notifications ON (click to disable)"]').trigger('click')
      expect(localStorage.getItem('blink_notif')).toBeNull()
      expect(useToastStore().message).toBe('Notifications disabled')
    })
  })

  describe('sidebar collapse', () => {
    it('defaults to expanded with no stored preference', () => {
      const wrapper = mountSidebar()
      expect(wrapper.find('.app-nav').classes()).not.toContain('collapsed')
      expect(wrapper.find('.app-nav-brand-text').exists()).toBe(true)
      expect(wrapper.find('[data-tab="library"] span').exists()).toBe(true)
    })

    it('toggling the button collapses the sidebar and persists the preference', async () => {
      const wrapper = mountSidebar()
      const toggle = wrapper.find('[data-testid="nav-collapse-toggle"]')
      expect(toggle.attributes('title')).toBe('Collapse sidebar')

      await toggle.trigger('click')

      expect(wrapper.find('.app-nav').classes()).toContain('collapsed')
      expect(localStorage.getItem('blink_nav_collapsed')).toBe('1')
      expect(wrapper.find('[data-testid="nav-collapse-toggle"]').attributes('title')).toBe('Expand sidebar')
    })

    it('starts collapsed when a prior session left it collapsed', () => {
      localStorage.setItem('blink_nav_collapsed', '1')
      const wrapper = mountSidebar()
      expect(wrapper.find('.app-nav').classes()).toContain('collapsed')
    })

    it('hides tab labels but keeps icons and data-tab, so nav-by-click still works', async () => {
      const wrapper = mountSidebar()
      await wrapper.find('[data-testid="nav-collapse-toggle"]').trigger('click')

      const statusTab = wrapper.find('[data-tab="status"]')
      expect(statusTab.find('span').exists()).toBe(false)
      expect(statusTab.findComponent({ name: 'AppIcon' }).exists()).toBe(true)
      expect(statusTab.attributes('title')).toBe('Status')

      await statusTab.trigger('click')
      expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['status'])
    })

    it('hides the brand text and the camera list while collapsed', async () => {
      const library = useLibraryStore()
      library.setCameras([{ camera: 'Front Door', total: 5, size_bytes: 0, today: 0, this_week: 0, last_seen: '' }])
      const wrapper = mountSidebar()
      await wrapper.find('[data-testid="nav-collapse-toggle"]').trigger('click')

      expect(wrapper.find('.app-nav-brand-text').exists()).toBe(false)
      expect(wrapper.find('.app-nav-cameras').exists()).toBe(false)
    })

    it('drops the Refresh/Sync button labels while collapsed, keeping their icons', async () => {
      const wrapper = mountSidebar()
      await wrapper.find('[data-testid="nav-collapse-toggle"]').trigger('click')

      const refreshButton = wrapper.findAll('.app-nav-action-row .p-button')[0]
      expect(refreshButton.findComponent({ name: 'AppIcon' }).exists()).toBe(true)
      expect(refreshButton.find('.p-button-label').exists()).toBe(false)
    })

    it('replaces the connection Tag with a colored dot while collapsed', async () => {
      const wrapper = mountSidebar()
      const connection = useConnectionStore()
      connection.setConnected(true)
      await wrapper.vm.$nextTick()

      await wrapper.find('[data-testid="nav-collapse-toggle"]').trigger('click')

      expect(wrapper.findComponent({ name: 'Tag' }).exists()).toBe(false)
      const dot = wrapper.find('.app-nav-conn-dot')
      expect(dot.exists()).toBe(true)
      expect(dot.classes()).toContain('success')
      expect(dot.attributes('title')).toBe('Connected')
    })

    it('shows a gray dot for the unknown connection state while collapsed', async () => {
      const wrapper = mountSidebar()
      await wrapper.find('[data-testid="nav-collapse-toggle"]').trigger('click')

      const dot = wrapper.find('.app-nav-conn-dot')
      expect(dot.classes()).toContain('secondary')
      expect(dot.attributes('title')).toBe('Unknown')
    })

    it('shows a red dot for the disconnected state while collapsed', async () => {
      const wrapper = mountSidebar()
      const connection = useConnectionStore()
      connection.setConnected(false)
      await wrapper.vm.$nextTick()

      await wrapper.find('[data-testid="nav-collapse-toggle"]').trigger('click')

      const dot = wrapper.find('.app-nav-conn-dot')
      expect(dot.classes()).toContain('danger')
      expect(dot.attributes('title')).toBe('Disconnected')
    })
  })

  describe('on a phone', () => {
    let widthChanged: (event: { matches: boolean }) => void
    const removeListener = vi.fn()

    beforeEach(() => {
      vi.stubGlobal('matchMedia', (query: string) => ({
        matches: query === '(max-width: 600px)',
        media: query,
        addListener() {},
        removeListener() {},
        addEventListener: (_type: string, listener: typeof widthChanged) => {
          if (query === '(max-width: 600px)') widthChanged = listener
        },
        removeEventListener: removeListener,
      }))
    })

    afterEach(() => {
      vi.unstubAllGlobals()
      // The About dialog teleports to <body>; don't leave it for the next test.
      document.body.innerHTML = ''
    })

    function toggle(wrapper: ReturnType<typeof mountSidebar>) {
      return wrapper.find('.app-nav-menu-toggle')
    }

    async function openMenu(wrapper: ReturnType<typeof mountSidebar>) {
      await toggle(wrapper).trigger('click')
      expect(wrapper.find('.app-nav').classes()).toContain('menu-open')
    }

    const isOpen = (wrapper: ReturnType<typeof mountSidebar>) => wrapper.find('.app-nav').classes('menu-open')

    it('names the current tab and opens and closes the menu with one button', async () => {
      const wrapper = mountSidebar('security')
      expect(wrapper.find('.app-nav-current').text()).toBe('Security Events')
      expect(isOpen(wrapper)).toBe(false)
      expect(toggle(wrapper).attributes('aria-label')).toBe('Menu')
      expect(toggle(wrapper).attributes('aria-expanded')).toBe('false')

      await openMenu(wrapper)
      expect(toggle(wrapper).attributes('aria-label')).toBe('Close menu')
      expect(toggle(wrapper).attributes('aria-expanded')).toBe('true')

      await toggle(wrapper).trigger('click')
      expect(isOpen(wrapper)).toBe(false)
    })

    it('closes the menu when a tab, a camera, the shortcuts or About is chosen', async () => {
      const library = useLibraryStore()
      library.setCameras([{ camera: 'Front Door', total: 5, size_bytes: 0, today: 0, this_week: 0, last_seen: '' }])
      const wrapper = mountSidebar()

      for (const selector of [
        '[data-tab="library"]',
        '[data-camera="Front Door"]',
        '[title="Keyboard shortcuts (?)"]',
        '[title="About this app"]',
      ]) {
        await openMenu(wrapper)
        await wrapper.find(selector).trigger('click')
        expect(isOpen(wrapper), selector).toBe(false)
      }
      expect(wrapper.emitted('help')).toHaveLength(1)
    })

    it('closes on Escape and gives the button the focus back', async () => {
      const wrapper = mountSidebar()
      document.body.appendChild(wrapper.element)

      // Escape with nothing open is left alone.
      await wrapper.find('.app-nav').trigger('keydown', { key: 'Escape' })
      expect(document.activeElement).not.toBe(toggle(wrapper).element)

      await openMenu(wrapper)
      await wrapper.find('[data-tab="status"]').trigger('keydown', { key: 'Escape' })
      expect(isOpen(wrapper)).toBe(false)
      expect(document.activeElement).toBe(toggle(wrapper).element)
      wrapper.unmount()
    })

    it('closes when focus moves out of the menu, not when it moves within it', async () => {
      const wrapper = mountSidebar()
      await openMenu(wrapper)
      const tab = wrapper.find('[data-tab="status"]')

      await tab.trigger('focusout', { relatedTarget: wrapper.find('[data-tab="ai"]').element })
      expect(isOpen(wrapper)).toBe(true)
      await tab.trigger('focusout', { relatedTarget: null })
      expect(isOpen(wrapper)).toBe(true)
      await tab.trigger('focusout', { relatedTarget: document.body })
      expect(isOpen(wrapper)).toBe(false)
    })

    it('names every button in the menu and ignores a collapsed sidebar', () => {
      localStorage.setItem('blink_nav_collapsed', '1')
      const wrapper = mountSidebar()
      expect(wrapper.find('.app-nav').classes()).not.toContain('collapsed')
      expect(wrapper.find('[data-tab="status"]').text()).toBe('Status')
      expect(wrapper.find('[title="Toggle dark/light theme"]').text()).toBe('Light theme')
      expect(wrapper.find('[title="Keyboard shortcuts (?)"]').text()).toBe('Shortcuts')
      expect(wrapper.find('[title="About this app"]').text()).toBe('About')
      expect(wrapper.find('.app-nav-conn-dot').exists()).toBe(true)
    })

    it('labels the theme, notification and sign-out buttons too', async () => {
      vi.stubGlobal('Notification', { requestPermission: vi.fn() })
      stubAccess('session')
      const theme = useThemeStore()
      theme.toggle()
      const wrapper = mountSidebar()
      await flushPromises()

      expect(wrapper.find('[title="Toggle dark/light theme"]').text()).toBe('Dark theme')
      expect(wrapper.find('[aria-label="Enable browser notifications"]').text()).toBe('Notifications')
      expect(wrapper.find('[data-testid="sign-out"]').text()).toBe('Sign out')
      wrapper.unmount()
    })

    it('goes back to the sidebar when the screen gets wide, and stops listening', async () => {
      const wrapper = mountSidebar()
      await openMenu(wrapper)

      widthChanged({ matches: false })
      await flushPromises()

      expect(isOpen(wrapper)).toBe(false)
      expect(wrapper.find('[title="About this app"]').text()).toBe('')
      wrapper.unmount()
      expect(removeListener).toHaveBeenCalledWith('change', widthChanged)
    })
  })

  describe('About dialog', () => {
    it('is not shown until the About button is clicked', () => {
      mountSidebar()
      expect(body().find('.p-dialog').exists()).toBe(false)
    })

    it('opens on click and shows the author, repo link, and blinkpy credit', async () => {
      const wrapper = mountSidebar()
      await wrapper.find('[title="About this app"]').trigger('click')

      expect(body().text()).toContain('About Blink Clips')
      expect(body().text()).toContain('Brian Baggs')

      const repoLink = body()
        .findAll('a')
        .find((a) => a.attributes('href') === 'https://github.com/brianbaggs35/ha-blink-clip-downloader')
      expect(repoLink).toBeTruthy()

      const blinkpyLink = body()
        .findAll('a')
        .find((a) => a.attributes('href') === 'https://github.com/fronzbot/blinkpy')
      expect(blinkpyLink).toBeTruthy()
      expect(blinkpyLink!.text()).toBe('blinkpy')
      expect(body().text()).toContain('Built on blinkpy')
    })

    it('closes when the dialog emits update:visible(false), e.g. via its close button', async () => {
      const wrapper = mountSidebar()
      await wrapper.find('[title="About this app"]').trigger('click')
      const dialog = wrapper.findComponent({ name: 'Dialog' })
      expect(dialog.props('visible')).toBe(true)

      await dialog.vm.$emit('update:visible', false)
      expect(dialog.props('visible')).toBe(false)
    })
  })
})

describe('AppSidebar sign-out', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('offers Sign out to a browser signed in on the direct port', async () => {
    stubAccess('session')
    const wrapper = mountSidebar()
    await flushPromises()
    const button = wrapper.find('[data-testid="sign-out"]')
    expect(button.exists()).toBe(true)
    expect(button.attributes('title')).toBe('Sign out (brian)')

    const access = useAccessStore()
    const signOut = vi.spyOn(access, 'signOut').mockResolvedValue()
    await button.trigger('click')
    expect(signOut).toHaveBeenCalled()
  })

  it.each(['ingress', 'open'])('has no Sign out when reached via %s', async (via) => {
    stubAccess(via)
    const wrapper = mountSidebar()
    await flushPromises()
    expect(wrapper.find('[data-testid="sign-out"]').exists()).toBe(false)
  })
})
