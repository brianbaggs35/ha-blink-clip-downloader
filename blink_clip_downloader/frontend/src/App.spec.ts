import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia } from 'pinia'
import ToastService from 'primevue/toastservice'
import App from './App.vue'
import { useClipDeepLink } from './composables/useClipDeepLink'
import { useDateFilterStore } from './stores/dateFilter'

vi.mock('./composables/useClipDeepLink', async (importOriginal) => {
  const real = await importOriginal<typeof import('./composables/useClipDeepLink')>()
  return { ...real, useClipDeepLink: vi.fn(real.useClipDeepLink) }
})

function mountApp() {
  return mount(App, { global: { plugins: [createPinia(), ToastService] } })
}

/** A tab's code is fetched when it is first opened, then it asks for its data. */
async function settle() {
  await flushPromises()
  await vi.dynamicImportSettled()
  await flushPromises()
}

describe('App', () => {
  beforeEach(() => {
    // The endpoint-aware mock below, not one object for every URL: the
    // Library tab is always mounted, and a `{ state }` answer to /api/tags
    // or /api/clips crashed its render whenever that response landed late —
    // an unhandled error reported against whichever test ran next.
    mockArrayAwareFetch()
    document.body.className = ''
    // A picked look, so the class asserted below does not depend on the device.
    localStorage.setItem('blink_theme', 'dark')
  })
  afterEach(() => {
    localStorage.removeItem('blink_theme')
    vi.unstubAllGlobals()
    // The kiosk tests below drive the URL through history.replaceState;
    // put it back so nothing inherits a query string.
    window.history.replaceState({}, '', '/')
  })

  it('applies the theme class to <body> and switches tabs via the sidebar', async () => {
    const wrapper = mountApp()
    await wrapper.vm.$nextTick()
    expect(document.body.classList.contains('dark')).toBe(true)

    expect(wrapper.find('#page-dashboard').classes()).toContain('active')
    expect(wrapper.find('#page-automations').classes()).not.toContain('active')

    await wrapper.find('[data-tab="automations"]').trigger('click')
    await settle()
    expect(wrapper.find('#page-automations').classes()).toContain('active')
    expect(wrapper.find('#page-dashboard').classes()).not.toContain('active')
    expect(wrapper.text()).toContain('Home Assistant')

    wrapper.unmount()
  })

  function mockArrayAwareFetch() {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        const arrayEndpoints = [
          '/api/cameras',
          '/api/activity',
          '/api/clips',
          '/api/tags',
          '/api/ai/camera-configs',
          '/api/sync-modules',
        ]
        let body: unknown = { state: 'connected', enabled: false }
        if (arrayEndpoints.some((p) => url.startsWith(p))) body = []
        else if (url.startsWith('/api/battery/status')) body = []
        else if (url.startsWith('/api/camera-health')) body = { devices: [] }
        else if (url.startsWith('/api/dashboard')) {
          body = {
            days: [1, 2].map((n) => ({ date: `2026-01-0${n}`, clips: 0, attention: 0, people: 0, household: 0 })),
            today: { attention: 0, noted: 0, clear: 0, unchecked: 0 },
            hours: [],
            attention: [],
            detection: false,
          }
        } else if (url.startsWith('/api/liveview/cameras')) body = { cameras: [] }
        else if (url.startsWith('/api/liveview/status')) body = { active: false }
        else if (url.startsWith('/api/vehicle/settings')) body = { car_description: '' }
        else if (url.startsWith('/api/assets/activity')) body = { days: 7, activity: [] }
        else if (url.startsWith('/api/assets')) {
          body = {
            assets: [],
            limits: { per_camera: 12, name: 48, description: 160 },
            analysis_enabled: false,
            detection_enabled: false,
          }
        } else if (url.startsWith('/api/ai/faces/bypass-stats')) {
          body = { total_bypassed: 0, by_name: [], recent: [] }
        } else if (url.startsWith('/api/ai/faces')) body = { available: true, faces: [] }
        else if (url.startsWith('/api/backup/preview')) {
          body = {
            tables: [],
            files: [],
            clip_folder: '/share/blink-clips',
            gdrive: { state: 'unavailable', folder: '' },
          }
        }
        return Promise.resolve({ ok: true, json: () => Promise.resolve(body), text: () => Promise.resolve('') })
      }),
    )
  }

  // SonarQube's S5976 groups the next 3 tests as "replace with a single
  // parameterized test" -- the first two (Live View, Status) do share a
  // shape, but the third (below) exercises a genuinely different scenario
  // (a cross-tab date-filter redirect, not just "switch tab, check active
  // class"). Forcing all three into one data-driven test via a callback
  // parameter would trade three plainly-named, linear tests for one with
  // an extra layer of indirection, for a two-case saving -- not a win.
  it(/* NOSONAR */ 'switches to the Live View tab and mounts LiveViewPage', async () => {
    mockArrayAwareFetch()
    const wrapper = mountApp()
    await wrapper.find('[data-tab="liveview"]').trigger('click')
    await settle()
    expect(wrapper.find('#page-liveview').classes()).toContain('active')
    expect(wrapper.text()).toContain('No cameras found')
    wrapper.unmount()
  })

  it('switches to the Status tab and mounts StatusPage', async () => {
    mockArrayAwareFetch()
    const wrapper = mountApp()
    await wrapper.find('[data-tab="status"]').trigger('click')
    await settle()
    expect(wrapper.find('#page-status').classes()).toContain('active')
    expect(wrapper.find('#status-grid').exists()).toBe(true)
    wrapper.unmount()
  })

  it('builds Automations and Models when first opened, and keeps them after', async () => {
    mockArrayAwareFetch()
    const wrapper = mountApp()
    await settle()
    expect(wrapper.find('#page-automations').element.children).toHaveLength(0)
    expect(wrapper.find('#page-models').element.children).toHaveLength(0)

    await wrapper.find('[data-tab="models"]').trigger('click')
    await settle()
    await wrapper.find('[data-tab="automations"]').trigger('click')
    await settle()

    expect(wrapper.find('#page-models').text()).toContain('AI Providers')
    await wrapper.find('[data-tab="library"]').trigger('click')
    await settle()
    expect(wrapper.find('#page-automations').text()).toContain('Home Assistant')
    wrapper.unmount()
  })

  it('switches to Library when the Status tab requests a date filter', async () => {
    mockArrayAwareFetch()
    const wrapper = mountApp()
    await wrapper.find('[data-tab="automations"]').trigger('click')
    expect(wrapper.find('#page-automations').classes()).toContain('active')
    useDateFilterStore().requestDate('2026-01-05')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('#page-library').classes()).toContain('active')
    wrapper.unmount()
  })

  it('does not switch tabs for a non-positive dateFilter.seq', async () => {
    // seq only ever increments from 0 via requestDate(), so seq > 0 is
    // always true in real usage — this pins down the guard itself in case
    // that invariant ever changes (e.g. a future reset action).
    mockArrayAwareFetch()
    const wrapper = mountApp()
    await wrapper.find('[data-tab="automations"]').trigger('click')
    useDateFilterStore().seq = -1
    await wrapper.vm.$nextTick()
    expect(wrapper.find('#page-automations').classes()).toContain('active')
    expect(wrapper.find('#page-library').classes()).not.toContain('active')
    wrapper.unmount()
  })

  it('switches to the AI tab', async () => {
    mockArrayAwareFetch()
    const wrapper = mountApp()
    await wrapper.find('[data-tab="ai"]').trigger('click')
    await settle()
    expect(wrapper.find('#page-ai').classes()).toContain('active')
    wrapper.unmount()
  })

  it('switches to the Usage tab', async () => {
    mockArrayAwareFetch()
    const wrapper = mountApp()
    await wrapper.find('[data-tab="usage"]').trigger('click')
    await settle()
    expect(wrapper.find('#page-usage').classes()).toContain('active')
    wrapper.unmount()
  })

  it('switches to the Models tab', async () => {
    const wrapper = mountApp()
    await wrapper.find('[data-tab="models"]').trigger('click')
    await settle()
    expect(wrapper.find('#page-models').classes()).toContain('active')
    expect(wrapper.text()).toContain('AI Providers')
    wrapper.unmount()
  })

  it('switches to the Security tab and mounts SecurityPage', async () => {
    mockArrayAwareFetch()
    const wrapper = mountApp()
    await wrapper.find('[data-tab="security"]').trigger('click')
    await settle()
    expect(wrapper.find('#page-security').classes()).toContain('active')
    expect(wrapper.text()).toContain('Security Events')
    wrapper.unmount()
  })

  it('switches to the Vehicles tab and mounts VehiclesPage', async () => {
    mockArrayAwareFetch()
    const wrapper = mountApp()
    await wrapper.find('[data-tab="vehicles"]').trigger('click')
    await settle()
    expect(wrapper.find('#page-vehicles').classes()).toContain('active')
    expect(wrapper.text()).toContain('Protected Vehicle Description')
    wrapper.unmount()
  })

  it('switches to the Assets tab and mounts AssetsPage', async () => {
    mockArrayAwareFetch()
    const wrapper = mountApp()
    await wrapper.find('[data-tab="assets"]').trigger('click')
    await settle()
    expect(wrapper.find('#page-assets').classes()).toContain('active')
    expect(wrapper.find('#page-assets').text()).toContain('Mark the things you most want protected')
    wrapper.unmount()
  })

  it('switches to the Biometrics tab and mounts BiometricsPage', async () => {
    mockArrayAwareFetch()
    const wrapper = mountApp()
    await wrapper.find('[data-tab="biometrics"]').trigger('click')
    await settle()
    expect(wrapper.find('#page-biometrics').classes()).toContain('active')
    expect(wrapper.text()).toContain('stays local')
    wrapper.unmount()
  })

  it('switches to the Security Feed tab and mounts SecurityFeedPage', async () => {
    mockArrayAwareFetch()
    const wrapper = mountApp()
    await wrapper.find('[data-tab="securityfeed"]').trigger('click')
    await settle()
    expect(wrapper.find('#page-securityfeed').classes()).toContain('active')
    expect(wrapper.text()).toContain('Security Feed')
    wrapper.unmount()
  })

  it('switches to the Sync Module tab and mounts SyncModulePage', async () => {
    mockArrayAwareFetch()
    const wrapper = mountApp()
    await wrapper.find('[data-tab="syncmodule"]').trigger('click')
    await settle()
    expect(wrapper.find('#page-syncmodule').classes()).toContain('active')
    expect(wrapper.text()).toContain('Sync Module')
    wrapper.unmount()
  })

  it('switches to the Security Assistant tab and mounts AssistantPage', async () => {
    const wrapper = mountApp()
    await wrapper.find('[data-tab="assistant"]').trigger('click')
    await settle()
    expect(wrapper.find('#page-assistant').classes()).toContain('active')
    expect(wrapper.find('#page-assistant').text()).toContain('Security Assistant')
    wrapper.unmount()
  })

  it('switches to the Storage tab and mounts StoragePage', async () => {
    mockArrayAwareFetch()
    const wrapper = mountApp()
    await wrapper.find('[data-tab="storage"]').trigger('click')
    await settle()
    expect(wrapper.find('#page-storage').classes()).toContain('active')
    expect(wrapper.text()).toContain('Storage')
    wrapper.unmount()
  })

  it('switches to the Backup & Restore tab, which is not built until it is opened', async () => {
    mockArrayAwareFetch()
    const wrapper = mountApp()
    expect(wrapper.find('#page-backup .backup-page').exists()).toBe(false)

    const tab = wrapper.find('[data-tab="backup"]')
    expect(tab.text()).toContain('Backup & Restore')
    await tab.trigger('click')
    await settle()

    expect(wrapper.find('#page-backup').classes()).toContain('active')
    expect(wrapper.find('#page-storage').classes()).not.toContain('active')
    expect(wrapper.find('#page-backup h2').text()).toBe('Backup & Restore')
    wrapper.unmount()
  })

  it('switches to the Settings tab, which is not built until it is opened', async () => {
    mockArrayAwareFetch()
    const wrapper = mountApp()
    expect(wrapper.find('#page-settings .settings-page').exists()).toBe(false)

    const tab = wrapper.find('[data-tab="settings"]')
    expect(tab.text()).toContain('Settings')
    await tab.trigger('click')
    await settle()

    expect(wrapper.find('#page-settings').classes()).toContain('active')
    expect(wrapper.find('#page-settings h2').text()).toBe('Settings')
    wrapper.unmount()
  })

  it('switches to the Insights tab, whose steps open the page to finish them', async () => {
    mockArrayAwareFetch()
    const wrapper = mountApp()

    await wrapper.find('[data-tab="insights"]').trigger('click')
    await settle()
    expect(wrapper.find('#page-insights h2').text()).toBe('Insights')

    await wrapper.find('#page-insights [data-step="car"]').trigger('click')
    await settle()
    expect(wrapper.find('#page-vehicles').classes()).toContain('active')
    wrapper.unmount()
  })

  it('toggling the help overlay from the sidebar opens HelpOverlay', async () => {
    const wrapper = mountApp()
    const helpOverlay = wrapper.findAll('.modal-bg').find((el) => el.text().includes('Keyboard Shortcuts'))
    expect(helpOverlay?.classes()).not.toContain('open')

    await wrapper.find('[title="Keyboard shortcuts (?)"]').trigger('click')
    expect(helpOverlay?.classes()).toContain('open')
    wrapper.unmount()
  })

  it('closes the help overlay via its own close button', async () => {
    mockArrayAwareFetch()
    const wrapper = mountApp()
    await settle()
    await wrapper.find('[title="Keyboard shortcuts (?)"]').trigger('click')
    const helpOverlay = wrapper.findAll('.modal-bg').find((el) => el.text().includes('Keyboard Shortcuts'))!
    await helpOverlay.find('.modal-close').trigger('click')
    expect(helpOverlay.classes()).not.toContain('open')
    wrapper.unmount()
  })

  // ── Kiosk mode (?kiosk=1&tab=…) ──────────────────────────
  //
  // How a Home Assistant dashboard embeds one tab in an iframe card. Read
  // once at setup, so each test mounts with its own location stubbed.

  // jsdom will not let `location` be replaced, but it does follow
  // history.replaceState — which is also closer to how the real URL arrives.
  function stubSearch(search: string) {
    window.history.replaceState({}, '', `/${search}`)
  }

  it('opens the tab named in the query string', async () => {
    mockArrayAwareFetch()
    stubSearch('?tab=securityfeed')
    const wrapper = mountApp()
    await settle()
    expect(wrapper.find('#page-securityfeed').classes()).toContain('active')
    wrapper.unmount()
  })

  it('ignores a tab name that is not one of ours', async () => {
    mockArrayAwareFetch()
    stubSearch('?tab=../../etc/passwd')
    const wrapper = mountApp()
    await settle()
    expect(wrapper.find('#page-dashboard').classes()).toContain('active')
    wrapper.unmount()
  })

  it('lands on the Library when the link is to one clip', async () => {
    stubSearch('?clip=c1')
    const wrapper = mountApp()
    await settle()
    expect(wrapper.find('#page-library').classes()).toContain('active')
    wrapper.unmount()
  })

  it('shows the Library for a clip Home Assistant asks for while the panel is open', async () => {
    const wrapper = mountApp()
    await settle()
    // What useClipDeepLink.spec.ts shows is called for a panel route's clip.
    vi.mocked(useClipDeepLink).mock.lastCall![0]!()
    await settle()

    expect(wrapper.find('#page-library').classes()).toContain('active')
    wrapper.unmount()
  })

  it('goes where the Dashboard sends it', async () => {
    const wrapper = mountApp()
    await settle()
    const page = wrapper.findComponent({ name: 'DashboardPage' })

    page.vm.$emit('navigate', 'status')
    await settle()

    expect(wrapper.find('#page-status').classes()).toContain('active')
    wrapper.unmount()
  })

  it('hides the navigation in kiosk mode and marks <body> for the page styles', async () => {
    mockArrayAwareFetch()
    stubSearch('?tab=securityfeed&kiosk=1')
    const wrapper = mountApp()
    await settle()
    expect(wrapper.find('.app-nav').exists()).toBe(false)
    expect(document.body.classList.contains('kiosk')).toBe(true)
    wrapper.unmount()
  })

  it('keeps the navigation for a normal visit', async () => {
    mockArrayAwareFetch()
    stubSearch('')
    const wrapper = mountApp()
    await settle()
    expect(wrapper.find('.app-nav').exists()).toBe(true)
    expect(document.body.classList.contains('kiosk')).toBe(false)
    wrapper.unmount()
  })
})
