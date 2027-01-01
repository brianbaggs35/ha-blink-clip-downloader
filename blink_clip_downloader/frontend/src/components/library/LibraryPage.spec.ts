import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, enableAutoUnmount, mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

// LibraryPage teleports <ClipModal> to <body> (see LibraryPage.vue) so it
// stays visible when another tab is active — VTU's wrapper.find() doesn't
// see teleported nodes, so modal assertions/interactions query body() instead.
function body() {
  return new DOMWrapper(document.body)
}

// PrimeVue's Select opens a teleported (to <body>) overlay on click and
// selects an option on click — see primevue/select's option template.
async function selectOption(wrapper: ReturnType<typeof mountLibrary>, selectId: string, optionLabel: string) {
  await wrapper.find(`#${selectId} .p-select-label`).trigger('click')
  await flushPromises()
  const opt = [...document.body.querySelectorAll('[role="option"]')].find(
    (el) => el.getAttribute('aria-label') === optionLabel,
  ) as HTMLElement
  await new DOMWrapper(opt).trigger('click')
  await flushPromises()
}

// The Video.js 10 elements register themselves with `customElements`; these
// specs only need the modal's own markup.
vi.mock('@videojs/html/video/player', () => ({}))
vi.mock('@videojs/html/video/skin', () => ({}))

import Select from 'primevue/select'
import ClipModal from './ClipModal.vue'
import EvidenceExportDialog from './EvidenceExportDialog.vue'
import LibraryPage from './LibraryPage.vue'
import BulkTagDialog from './BulkTagDialog.vue'
import GDriveUploadModal from '../storage/GDriveUploadModal.vue'
import { useCapabilitiesStore } from '../../stores/capabilities'
import { useConfirmStore } from '../../stores/confirm'
import { useConnectionStore } from '../../stores/connection'
import { useDateFilterStore } from '../../stores/dateFilter'
import { useLibraryStore } from '../../stores/library'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'
import { useClipViewerStore } from '../../stores/clipViewer'

function mountLibrary() {
  return mount(LibraryPage)
}

function lastClipsUrl() {
  const urls = vi.mocked(fetch).mock.calls.map((c) => c[0] as string)
  return urls.filter((u) => u.startsWith('/api/clips?')).at(-1) ?? ''
}

function findByText(wrapper: ReturnType<typeof mountLibrary>, text: string) {
  return wrapper.findAll('button').find((b) => b.text().includes(text))!
}

function clip(overrides: Partial<Record<string, unknown>> = {}) {
  return {
    id: 'c1',
    camera: 'front',
    file_path: '/data/clips/c1.mp4',
    timestamp: '2026-01-05T10:00:00Z',
    size_bytes: 1_000_000,
    duration: 30,
    source: 'pir',
    network_id: 1,
    starred: false,
    tags: [],
    downloaded_at: '2026-01-05T10:01:00Z',
    archived: false,
    archive_path: '',
    gdrive_backed_up: false,
    gdrive_file_id: '',
    gdrive_uploaded_at: '',
    notified: false,
    ...overrides,
  }
}

const CAMERAS = [{ camera: 'front', total: 10, size_bytes: 0, today: 2, this_week: 5, last_seen: '' }]
const STATS = {
  connected: true,
  total_count: 10,
  today_count: 2,
  week_count: 5,
  starred_count: 1,
  recognized_count: 3,
  archived_count: 0,
  total_size_bytes: 1_073_741_824,
}
const AI_STATUS = {
  enabled: false,
  prompt_debug_enabled: false,
  smtp_configured: false,
  analysis_stats: {
    total_analyzed: 0,
    suspicious_count: 0,
    total_frames_analyzed: 0,
    frames_analyzed_today: 0,
    last_analysis: null,
  },
}

function jsonResponse(body: unknown, ok = true) {
  return {
    ok,
    status: ok ? 200 : 500,
    statusText: 'x',
    // A real Response.json() always parses a fresh object from the response
    // body text, never the same reference twice. Cloning here matches that:
    // without it, every test sharing e.g. the module-level STATS fixture
    // would hand components the exact same object, so in-place mutations
    // (like LibraryPage's starred_count += 1) leak across tests.
    json: () => Promise.resolve(structuredClone(body)),
    text: () => Promise.resolve(''),
  } as Response
}

function allDeleted(ids: string[]) {
  return { deleted: ids, missing: [], failed: [], drive_failed: 0 }
}

/** A bulk delete answer in which only *id* stayed, its file being stuck. */
function allBut(id: string) {
  return (_url: string, opts?: RequestInit) => {
    const ids = JSON.parse(opts?.body as string).ids as string[]
    return { ...allDeleted(ids.filter((i) => i !== id)), failed: [{ id, reason: 'file' }] }
  }
}

function mockFetch(overrides: Record<string, unknown> = {}, clips = [clip()]) {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, opts?: RequestInit) => {
      for (const [pattern, body] of Object.entries(overrides)) {
        if (url.startsWith(pattern)) {
          if (typeof body === 'function')
            return Promise.resolve(jsonResponse((body as (u: string, o?: RequestInit) => unknown)(url, opts)))
          return Promise.resolve(jsonResponse(body))
        }
      }
      if (url === '/api/clips/bulk-delete')
        return Promise.resolve(jsonResponse(allDeleted(JSON.parse(opts?.body as string).ids)))
      if (url.startsWith('/api/clips/') && url.includes('/star'))
        return Promise.resolve(jsonResponse({ id: 'c1', starred: true }))
      if (url.startsWith('/api/clips/')) return Promise.resolve(jsonResponse(clips[0]))
      if (url.startsWith('/api/clips')) return Promise.resolve(jsonResponse(clips))
      if (url.startsWith('/api/cameras')) return Promise.resolve(jsonResponse(CAMERAS))
      if (url.startsWith('/api/stats')) return Promise.resolve(jsonResponse(STATS))
      if (url.startsWith('/api/tags')) return Promise.resolve(jsonResponse(['delivery']))
      if (url.startsWith('/api/ai/status')) return Promise.resolve(jsonResponse(AI_STATUS))
      if (url.startsWith('/api/storage/gdrive/status'))
        return Promise.resolve(
          jsonResponse({ configured: false, connected: false, account_email: '', folder_id: '', folder_name: '' }),
        )
      return Promise.reject(new Error(`unexpected fetch ${url} ${opts?.method}`))
    }),
  )
}

// A test that fails before reaching its own wrapper.unmount() used to leave
// its page mounted and its teleported ClipModal in <body>, where every later
// test's body() queries found the stale modal's buttons first — so one
// timing-dependent failure in a loaded full-suite run took the next eight
// modal tests down with it, retries included (reproduced by injecting one
// failing test). Unmounting after every test confines a failure to the test
// that had it, which is what lets `retry` recover it. Not also clearing
// <body>: that breaks dozens of tests, which rely on what PrimeVue leaves
// there between them.
enableAutoUnmount(afterEach)

/** Waits for the Library, then for the viewer's code, which is fetched after it. */
async function settle() {
  await flushPromises()
  await vi.dynamicImportSettled()
  await flushPromises()
}

describe('LibraryPage', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.useRealTimers()
    vi.clearAllMocks()
  })

  it('builds the clip viewer once the Library has loaded, not with it', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    expect(wrapper.findComponent(ClipModal).exists()).toBe(false)
    await settle()
    expect(wrapper.findComponent(ClipModal).props('clipId')).toBeNull()
    wrapper.unmount()
  })

  it('passes the AI status down to the clip viewer, defaulting what an older backend omits', async () => {
    mockFetch({ '/api/ai/status': { enabled: true, prompt_debug_enabled: true } })
    const debugOn = mountLibrary()
    await settle()
    expect(debugOn.findComponent(ClipModal).props()).toMatchObject({ aiEnabled: true, promptDebugEnabled: true })
    debugOn.unmount()

    mockFetch({ '/api/ai/status': {} })
    const older = mountLibrary()
    await settle()
    expect(older.findComponent(ClipModal).props()).toMatchObject({ aiEnabled: false, promptDebugEnabled: false })
    older.unmount()
  })

  it('loads stats, cameras, and clips on mount', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    expect(wrapper.text()).toContain('front')
    expect(wrapper.find('.lib-stat').exists()).toBe(true)
    expect(useConnectionStore().connected).toBe(true)
    wrapper.unmount()
  })

  it('shows the empty state when no clips are returned', async () => {
    mockFetch({}, [])
    const wrapper = mountLibrary()
    await flushPromises()
    expect(wrapper.text()).toContain('No clips found')
    wrapper.unmount()
  })

  it('starts with the search & filters panel collapsed, with Select still usable', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    expect(wrapper.find('.p-panel-toggle-button').attributes('aria-expanded')).toBe('false')
    // Select/Refresh live in the panel's header (#icons slot), not its
    // collapsible content, so they must stay reachable without expanding.
    await findByText(wrapper, 'Select').trigger('click')
    expect(wrapper.text()).toContain('Selecting…')
    wrapper.unmount()
  })

  it('expanding/collapsing the search & filters panel persists the choice across a remount', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await wrapper.find('.p-panel-toggle-button').trigger('click')
    expect(wrapper.find('.p-panel-toggle-button').attributes('aria-expanded')).toBe('true')
    wrapper.unmount()

    const expandedRemount = mountLibrary()
    await flushPromises()
    expect(expandedRemount.find('.p-panel-toggle-button').attributes('aria-expanded')).toBe('true')
    await expandedRemount.find('.p-panel-toggle-button').trigger('click')
    expandedRemount.unmount()

    const collapsedRemount = mountLibrary()
    await flushPromises()
    expect(collapsedRemount.find('.p-panel-toggle-button').attributes('aria-expanded')).toBe('false')
    collapsedRemount.unmount()
  })

  it('debounces filter changes before reloading clips', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    const callsBefore = vi.mocked(fetch).mock.calls.length
    await wrapper.find('#search').setValue('front door')
    expect(vi.mocked(fetch).mock.calls).toHaveLength(callsBefore)
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls.length).toBeGreaterThan(callsBefore)
    const lastCall = vi.mocked(fetch).mock.calls.at(-1)?.[0] as string
    expect(lastCall).toContain('search=front')
    wrapper.unmount()
  })

  it('filters by camera from its own list, with every clip of each counted', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    useLibraryStore().setCameras([
      { camera: 'front', total: 3, size_bytes: 0, today: 0, this_week: 0, last_seen: '' },
      { camera: 'yard', total: 0, size_bytes: 0, today: 0, this_week: 0, last_seen: '' },
    ])
    await flushPromises()
    const select = wrapper.findAllComponents(Select).find((c) => c.element.id === 'camera-filter')!
    expect((select.props('options') as { label: string }[]).map((o) => o.label)).toEqual([
      'All cameras (3)',
      'front (3)',
      'yard (0)',
    ])
    expect(wrapper.find('.lib-camera-chip').exists()).toBe(false)

    await selectOption(wrapper, 'camera-filter', 'front (3)')
    await flushPromises()
    expect(useLibraryStore().currentCamera).toBe('front')
    expect(lastClipsUrl()).toContain('camera=front')
    // The phone's filters are folded away, so the choice is named beside them.
    expect(wrapper.find('.lib-camera-chip').text()).toContain('Camera: front')

    await wrapper.find('.lib-camera-chip button').trigger('click')
    await flushPromises()
    expect(useLibraryStore().currentCamera).toBe('all')
    expect(wrapper.find('.lib-camera-chip').exists()).toBe(false)
    expect(lastClipsUrl()).not.toContain('camera=')
    wrapper.unmount()
  })

  it('offers relevance only while searching, and goes back to newest when the search is cleared', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    // Read from the Select itself: opening and closing its overlay just to look
    // leaves it mid-transition for the pick that follows.
    const sortChoices = () => {
      const select = wrapper.findAllComponents(Select).find((c) => c.element.id === 'sort-order')!
      return (select.props('options') as { label: string }[]).map((o) => o.label)
    }
    expect(sortChoices()).not.toContain('🔎 Relevance')
    await wrapper.find('#search').setValue('package')
    expect(sortChoices()).toContain('🔎 Relevance')
    await selectOption(wrapper, 'sort-order', '🔎 Relevance')
    await vi.advanceTimersByTimeAsync(400)
    expect(lastClipsUrl()).toContain('sort=relevance')

    await wrapper.find('#search').setValue('  ')
    await vi.advanceTimersByTimeAsync(400)
    expect(lastClipsUrl()).toContain('sort=newest')
    expect(lastClipsUrl()).not.toContain('search=')

    // A sort that still makes sense without a search is left alone.
    await wrapper.find('#search').setValue('van')
    await selectOption(wrapper, 'sort-order', '⬇ Oldest')
    await wrapper.find('#search').setValue('')
    await vi.advanceTimersByTimeAsync(400)
    expect(lastClipsUrl()).toContain('sort=oldest')
  })

  it('says a search is limited by the date range, and searches all time on request', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    expect(wrapper.find('[data-testid="search-scope"]').exists()).toBe(false)

    await wrapper.find('#search').setValue('package')
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    const scope = wrapper.find('[data-testid="search-scope"]')
    expect(scope.text()).toContain('Searching only clips from the last 7 days.')

    await scope.find('button').trigger('click')
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    expect(lastClipsUrl()).toContain('search=package')
    expect(lastClipsUrl()).not.toContain('since=')
    expect(wrapper.find('[data-testid="search-scope"]').exists()).toBe(false)
  })

  it('leaves the date range note out when a search found nothing', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mockFetch({}, [])
    const wrapper = mountLibrary()
    await flushPromises()
    await wrapper.find('#search').setValue('unicorn')
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    // The empty state already offers to show all time.
    expect(wrapper.find('[data-testid="search-scope"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('No clips found')
  })

  it('switches camera immediately without debounce', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    const callsBefore = vi.mocked(fetch).mock.calls.length
    useLibraryStore().selectCamera('front')
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls.length).toBeGreaterThan(callsBefore)
    const lastCall = vi.mocked(fetch).mock.calls.at(-1)?.[0] as string
    expect(lastCall).toContain('camera=front')
    wrapper.unmount()
  })

  it('does not let a stale response overwrite a newer one', async () => {
    // Regression test for the request-sequencing race: switching camera
    // (undebounced, fires immediately) then editing the search text within
    // the 380ms debounce window can race. If the camera-switch response
    // happens to resolve *after* the search response, the grid must still
    // reflect the latest-fired request (search), not silently revert to the
    // stale camera-switch response.
    vi.useFakeTimers({ shouldAdvanceTime: true })
    // Distinct camera names (rendered in the card) rather than distinct ids
    // (never rendered) so the assertion below can actually tell which
    // response's data is on screen.
    const cameraClip = clip({ id: 'camera-clip', camera: 'CameraSwitchCam' })
    const searchClip = clip({ id: 'search-clip', camera: 'SearchResultCam' })
    let resolveCameraFetch: (() => void) | undefined
    let resolveSearchFetch: (() => void) | undefined

    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        // Check the more specific (search) request first — once the camera
        // filter is active, the debounced search reload's URL contains
        // *both* camera=front and search=xyz.
        if (url.startsWith('/api/clips') && url.includes('search=xyz')) {
          return new Promise((resolve) => {
            resolveSearchFetch = () => resolve(jsonResponse([searchClip]))
          })
        }
        if (url.startsWith('/api/clips') && url.includes('camera=front')) {
          return new Promise((resolve) => {
            resolveCameraFetch = () => resolve(jsonResponse([cameraClip]))
          })
        }
        if (url.startsWith('/api/clips')) return Promise.resolve(jsonResponse([]))
        if (url.startsWith('/api/cameras')) return Promise.resolve(jsonResponse(CAMERAS))
        if (url.startsWith('/api/stats')) return Promise.resolve(jsonResponse(STATS))
        if (url.startsWith('/api/tags')) return Promise.resolve(jsonResponse(['delivery']))
        if (url.startsWith('/api/ai/status')) return Promise.resolve(jsonResponse(AI_STATUS))
        return Promise.reject(new Error(`unexpected fetch ${url}`))
      }),
    )

    const wrapper = mountLibrary()
    await flushPromises()

    // Camera switch fires immediately (undebounced).
    useLibraryStore().selectCamera('front')
    await flushPromises()
    // Search change fires later but is debounced 380ms.
    await wrapper.find('#search').setValue('xyz')
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()

    expect(resolveCameraFetch).toBeDefined()
    expect(resolveSearchFetch).toBeDefined()

    // Resolve the later-fired (search) request first, then the earlier
    // (camera) one — simulating the stale response arriving last.
    resolveSearchFetch?.()
    await flushPromises()
    resolveCameraFetch?.()
    await flushPromises()

    expect(wrapper.text()).toContain('SearchResultCam')
    expect(wrapper.text()).not.toContain('CameraSwitchCam')
    wrapper.unmount()
  })

  it('refresh button reloads the library and shows a confirmation toast', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    const fetchCallsBeforeRefresh = vi.mocked(fetch).mock.calls.length

    await wrapper.find('button[aria-label="Refresh library"]').trigger('click')
    await flushPromises()

    expect(vi.mocked(fetch).mock.calls.length).toBeGreaterThan(fetchCallsBeforeRefresh)
    const toast = useToastStore()
    expect(toast.message).toBe('Library refreshed')
    expect(toast.visible).toBe(true)
    wrapper.unmount()
  })

  it('select mode: selecting a card shows the bulk bar with a count', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    expect(wrapper.text()).toContain('1 selected')
    wrapper.unmount()
  })

  it('clicking a card checkbox enters select mode and selects it, without opening the modal', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await wrapper.find('.sel-check').trigger('click')
    expect(wrapper.text()).toContain('1 selected')
    // Opening the modal fetches the clip detail via /api/clips/<id> (no
    // trailing segment) — confirm that never happened, i.e. the click on
    // the checkbox didn't also bubble into the card's own modal-opening
    // click handler.
    expect(vi.mocked(fetch)).not.toHaveBeenCalledWith('/api/clips/c1', expect.anything())
    wrapper.unmount()
  })

  it('clicking a card checkbox while already in select mode just toggles selection', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.sel-check').trigger('click')
    expect(wrapper.text()).toContain('1 selected')
    wrapper.unmount()
  })

  it('bulk star stars every selected clip', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    const starBtn = wrapper.findAll('button').find((b) => b.text().includes('Star selected'))!
    await starBtn.trigger('click')
    await flushPromises()
    expect(vi.mocked(fetch)).toHaveBeenCalledWith('/api/clips/c1/star', expect.objectContaining({ method: 'PUT' }))
    wrapper.unmount()
  })

  it('"Select all N" selects every visible clip', async () => {
    mockFetch({}, [clip({ id: 'c1' }), clip({ id: 'c2' })])
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.findAll('.clip-open')[0]!.trigger('click')
    expect(wrapper.text()).toContain('1 selected')
    const selectAllBtn = wrapper.findAll('button').find((b) => b.text().includes('Select all'))!
    await selectAllBtn.trigger('click')
    expect(wrapper.text()).toContain('2 selected')
    wrapper.unmount()
  })

  it('bulk unstar unstars every selected clip', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    await findByText(wrapper, 'Unstar selected').trigger('click')
    await flushPromises()
    expect(vi.mocked(fetch)).toHaveBeenCalledWith(
      '/api/clips/c1/star',
      expect.objectContaining({ method: 'PUT', body: JSON.stringify({ starred: false }) }),
    )
    expect(useToastStore().message).toBe('Unstarred 1 clip(s)')
    wrapper.unmount()
  })

  it('bulk unstar says when a clip could not be unstarred', async () => {
    mockFetch()
    const working = vi.mocked(fetch).getMockImplementation()!
    vi.mocked(fetch).mockImplementation((url, opts) =>
      String(url).endsWith('/star') ? Promise.reject(new Error('boom')) : working(url, opts),
    )
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    await findByText(wrapper, 'Unstar selected').trigger('click')
    await flushPromises()
    expect(useToastStore().message).toBe('Could not unstar 1 clip(s)')
    wrapper.unmount()
  })

  it('Tag selected opens the dialog, and a tagged batch is reported and reloaded', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    await findByText(wrapper, 'Tag selected').trigger('click')
    const dialog = wrapper.findComponent(BulkTagDialog)
    expect(dialog.props('clipIds')).toEqual(['c1'])
    const tagCalls = () => vi.mocked(fetch).mock.calls.filter(([url]) => url === '/api/tags').length
    const before = tagCalls()

    dialog.vm.$emit('tagged', { tagged: ['c1'], missing: [] })
    await flushPromises()

    expect(useToastStore().message).toBe('Tagged 1 clip(s)')
    expect(wrapper.findComponent(BulkTagDialog).exists()).toBe(false)
    expect(wrapper.find('#bulk-bar').exists()).toBe(false)
    expect(tagCalls()).toBe(before + 1)
    wrapper.unmount()
  })

  it('says when clips picked for tagging have gone, and the dialog can be closed', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    await findByText(wrapper, 'Tag selected').trigger('click')
    wrapper.findComponent(BulkTagDialog).vm.$emit('close')
    await flushPromises()
    expect(wrapper.findComponent(BulkTagDialog).exists()).toBe(false)

    await findByText(wrapper, 'Tag selected').trigger('click')
    wrapper.findComponent(BulkTagDialog).vm.$emit('tagged', { tagged: [], missing: ['c1'] })
    await flushPromises()

    expect(useToastStore().message).toBe('1 clip(s) are no longer in the library')
    expect(useToastStore().isError).toBe(true)
    wrapper.unmount()
  })

  it('bulk star reports the ones that worked when another fails', async () => {
    // Promise.all's all-or-nothing rejection used to swallow the whole
    // batch: no toast, selection left open, grid never reloaded — so the
    // clips that *were* starred stayed invisible until a manual refresh.
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/clips/c1/star') return Promise.reject(new Error('boom'))
        if (url === '/api/clips/c2/star') return Promise.resolve(jsonResponse({ id: 'c2', starred: true }))
        if (url.startsWith('/api/clips/')) return Promise.resolve(jsonResponse(clip()))
        if (url.startsWith('/api/clips')) return Promise.resolve(jsonResponse([clip({ id: 'c1' }), clip({ id: 'c2' })]))
        if (url.startsWith('/api/cameras')) return Promise.resolve(jsonResponse(CAMERAS))
        if (url.startsWith('/api/stats')) return Promise.resolve(jsonResponse(STATS))
        if (url.startsWith('/api/tags')) return Promise.resolve(jsonResponse(['delivery']))
        if (url.startsWith('/api/ai/status')) return Promise.resolve(jsonResponse(AI_STATUS))
        if (url.startsWith('/api/storage/gdrive/status'))
          return Promise.resolve(
            jsonResponse({ configured: false, connected: false, account_email: '', folder_id: '', folder_name: '' }),
          )
        return Promise.reject(new Error(`unexpected fetch ${url} ${opts?.method}`))
      }),
    )
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Select all'))!
      .trigger('click')
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Star selected'))!
      .trigger('click')
    await flushPromises()
    expect(vi.mocked(fetch)).toHaveBeenCalledWith('/api/clips/c2/star', expect.anything())
    expect(useToastStore().message).toBe('Could not star 1 clip(s)')
    expect(useToastStore().isError).toBe(true)
    wrapper.unmount()
  })

  it('bulk star reports only the failure when none of them worked', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url.endsWith('/star')) return Promise.reject(new Error('boom'))
        if (url.startsWith('/api/clips/')) return Promise.resolve(jsonResponse(clip()))
        if (url.startsWith('/api/clips')) return Promise.resolve(jsonResponse([clip({ id: 'c1' })]))
        if (url.startsWith('/api/cameras')) return Promise.resolve(jsonResponse(CAMERAS))
        if (url.startsWith('/api/stats')) return Promise.resolve(jsonResponse(STATS))
        if (url.startsWith('/api/tags')) return Promise.resolve(jsonResponse(['delivery']))
        if (url.startsWith('/api/ai/status')) return Promise.resolve(jsonResponse(AI_STATUS))
        if (url.startsWith('/api/storage/gdrive/status'))
          return Promise.resolve(
            jsonResponse({ configured: false, connected: false, account_email: '', folder_id: '', folder_name: '' }),
          )
        return Promise.reject(new Error(`unexpected fetch ${url} ${opts?.method}`))
      }),
    )
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Select all'))!
      .trigger('click')
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Star selected'))!
      .trigger('click')
    await flushPromises()
    expect(useToastStore().message).toBe('Could not star 1 clip(s)')
    wrapper.unmount()
  })

  it('bulk delete requires confirmation before deleting', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    const confirm = useConfirmStore()
    const deleteBtn = wrapper.findAll('button').find((b) => b.text().includes('Delete selected'))!
    const clickPromise = deleteBtn.trigger('click')
    await flushPromises()
    expect(confirm.open).toBe(true)
    confirm.settle(true)
    await clickPromise
    await flushPromises()
    expect(vi.mocked(fetch)).toHaveBeenCalledWith(
      '/api/clips/bulk-delete',
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ ids: ['c1'] }) }),
    )
    expect(useToastStore().message).toBe('Deleted 1 clip(s)')
    expect(wrapper.find('#bulk-bar').exists()).toBe(false)
    wrapper.unmount()
  })

  async function deleteSelected(wrapper: ReturnType<typeof mountLibrary>) {
    const clickPromise = findByText(wrapper, 'Delete selected').trigger('click')
    await flushPromises()
    useConfirmStore().settle(true)
    await clickPromise
    await flushPromises()
  }

  async function selectAll(wrapper: ReturnType<typeof mountLibrary>) {
    await findByText(wrapper, 'Select').trigger('click')
    await findByText(wrapper, 'Select all').trigger('click')
  }

  it('bulk delete says which clips stayed, and keeps them selected', async () => {
    mockFetch({ '/api/clips/bulk-delete': allBut('c2') }, [clip({ id: 'c1' }), clip({ id: 'c2' })])
    const wrapper = mountLibrary()
    await flushPromises()
    await selectAll(wrapper)
    await deleteSelected(wrapper)
    expect(useToastStore().message).toBe(
      'Deleted 1 of 2 clip(s). 1 not deleted and still selected (the video file could not be removed)',
    )
    expect(useToastStore().isError).toBe(true)
    expect(wrapper.find('#sel-count').text()).toBe('1 selected')
    wrapper.unmount()
  })

  it('reloads every page that was showing when a clip stays selected', async () => {
    const full = Array.from({ length: 48 }, (_, i) => clip({ id: `p${i}` }))
    mockFetch({
      '/api/clips?': (url: string) => (url.includes('offset=48') ? [clip({ id: 'last' })] : full),
      '/api/clips/bulk-delete': allBut('last'),
    })
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Load more').trigger('click')
    await flushPromises()
    await selectAll(wrapper)
    vi.mocked(fetch).mockClear()
    await deleteSelected(wrapper)
    const pages = vi
      .mocked(fetch)
      .mock.calls.map((c) => c[0] as string)
      .filter((u) => u.startsWith('/api/clips?'))
    expect(pages.map((u) => u.includes('offset=48'))).toEqual([false, true])
    expect(wrapper.find('.clip-card[data-id="last"]').classes()).toContain('selected')
    wrapper.unmount()
  })

  it('stops reloading pages once something else asks for the list', async () => {
    const full = Array.from({ length: 48 }, (_, i) => clip({ id: `p${i}` }))
    mockFetch({ '/api/clips?': full, '/api/clips/bulk-delete': allBut('p0') })
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Load more').trigger('click')
    await flushPromises()
    await selectAll(wrapper)
    // Hold the reload's first page back while another refresh comes in.
    const answer = vi.mocked(fetch).getMockImplementation()!
    let release = () => {}
    let held = false
    vi.mocked(fetch).mockImplementation((url, opts) => {
      if (!held && String(url).startsWith('/api/clips?')) {
        held = true
        return new Promise((resolve) => (release = () => resolve(answer(url, opts))))
      }
      return answer(url, opts)
    })
    vi.mocked(fetch).mockClear()
    await deleteSelected(wrapper)
    useRefreshStore().bump()
    await flushPromises()
    release()
    await flushPromises()
    const pages = vi
      .mocked(fetch)
      .mock.calls.map((c) => c[0] as string)
      .filter((u) => u.startsWith('/api/clips?'))
    expect(pages.some((u) => u.includes('offset=48'))).toBe(false)
    wrapper.unmount()
  })

  it('does not start a second bulk delete while one is running', async () => {
    let release = () => {}
    mockFetch()
    const answer = vi.mocked(fetch).getMockImplementation()!
    vi.mocked(fetch).mockImplementation((url, opts) =>
      url === '/api/clips/bulk-delete'
        ? new Promise((resolve) => (release = () => resolve(answer(url, opts))))
        : answer(url, opts),
    )
    const wrapper = mountLibrary()
    await flushPromises()
    await selectAll(wrapper)
    await deleteSelected(wrapper)
    const button = findByText(wrapper, 'Deleting')
    expect(button.attributes('disabled')).toBeDefined()
    wrapper.findComponent({ name: 'BulkBar' }).vm.$emit('delete')
    await flushPromises()
    expect(useConfirmStore().open).toBe(false)
    release()
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls.filter((c) => c[0] === '/api/clips/bulk-delete')).toHaveLength(1)
    wrapper.unmount()
  })

  it('bulk analyze requires confirmation, then analyzes every selected clip one at a time', async () => {
    mockFetch({
      '/api/ai/status': { ...AI_STATUS, enabled: true },
      '/api/ai/analyze/': { summary: 'ok', is_suspicious: false, confidence: 0.5 },
    })
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    const confirmStore = useConfirmStore()
    const analyzeBtn = wrapper.findAll('button').find((b) => b.text().includes('Analyze selected'))!
    const clickPromise = analyzeBtn.trigger('click')
    await flushPromises()
    expect(confirmStore.open).toBe(true)
    confirmStore.settle(true)
    await clickPromise
    await flushPromises()
    expect(vi.mocked(fetch)).toHaveBeenCalledWith('/api/ai/analyze/c1', expect.objectContaining({ method: 'POST' }))
    wrapper.unmount()
  })

  it('asks again before bulk analyze once the budget is used up, and stops on "no"', async () => {
    mockFetch({
      '/api/ai/status': { ...AI_STATUS, enabled: true },
      '/api/ai/budget': { enabled: true, paused: true },
    })
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    const confirmStore = useConfirmStore()
    const analyzeBtn = wrapper.findAll('button').find((b) => b.text().includes('Analyze selected'))!
    await analyzeBtn.trigger('click')
    await flushPromises()
    confirmStore.settle(true)
    await flushPromises()
    expect(confirmStore.title).toBe('AI budget used up')
    confirmStore.settle(false)
    await flushPromises()
    expect(vi.mocked(fetch)).not.toHaveBeenCalledWith('/api/ai/analyze/c1', expect.anything())
    wrapper.unmount()
  })

  it('waits for each bulk analysis before starting the next clip', async () => {
    const manyClips = [clip({ id: 'c1' }), clip({ id: 'c2' })]
    mockFetch(
      {
        '/api/ai/status': { ...AI_STATUS, enabled: true },
        '/api/ai/analyze/': { summary: 'ok', is_suspicious: false, confidence: 0.5 },
      },
      manyClips,
    )
    const fallbackFetch = vi.mocked(fetch).getMockImplementation()!
    let resolveFirst!: (response: Response) => void
    const analyzeRequests: string[] = []
    vi.mocked(fetch).mockImplementation((input: URL | RequestInfo, opts?: RequestInit) => {
      const url = String(input)
      if (url.startsWith('/api/ai/analyze/')) {
        analyzeRequests.push(url)
        if (url.endsWith('/c1')) {
          return new Promise<Response>((resolve) => {
            resolveFirst = resolve
          })
        }
      }
      return fallbackFetch(input, opts)
    })

    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Select all'))!
      .trigger('click')
    const confirmStore = useConfirmStore()
    const clickPromise = wrapper
      .findAll('button')
      .find((b) => b.text().includes('Analyze selected'))!
      .trigger('click')
    await flushPromises()
    confirmStore.settle(true)
    await flushPromises()
    expect(analyzeRequests).toEqual(['/api/ai/analyze/c1'])

    resolveFirst(jsonResponse({ summary: 'ok', is_suspicious: false, confidence: 0.5 }))
    await flushPromises()
    expect(analyzeRequests).toEqual(['/api/ai/analyze/c1', '/api/ai/analyze/c2'])
    await clickPromise
    wrapper.unmount()
  })

  it('continues bulk analysis after an individual clip fails', async () => {
    const manyClips = [clip({ id: 'c1' }), clip({ id: 'c2' })]
    mockFetch(
      {
        '/api/ai/status': { ...AI_STATUS, enabled: true },
        '/api/ai/analyze/': { summary: 'ok', is_suspicious: false, confidence: 0.5 },
      },
      manyClips,
    )
    const fallbackFetch = vi.mocked(fetch).getMockImplementation()!
    const analyzeRequests: string[] = []
    vi.mocked(fetch).mockImplementation((input: URL | RequestInfo, opts?: RequestInit) => {
      const url = String(input)
      if (url.startsWith('/api/ai/analyze/')) {
        analyzeRequests.push(url)
        if (url.endsWith('/c1')) return Promise.reject(new Error('temporary provider failure'))
      }
      return fallbackFetch(input, opts)
    })

    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Select all'))!
      .trigger('click')
    const confirmStore = useConfirmStore()
    const clickPromise = wrapper
      .findAll('button')
      .find((b) => b.text().includes('Analyze selected'))!
      .trigger('click')
    await flushPromises()
    confirmStore.settle(true)
    await clickPromise
    await flushPromises()

    expect(analyzeRequests).toEqual(['/api/ai/analyze/c1', '/api/ai/analyze/c2'])
    expect(useToastStore().message).toBe('Analyzed 1/2 clip(s)')
    expect(useToastStore().isError).toBe(true)
    wrapper.unmount()
  })

  it('bulk analyze does nothing without confirmation, and is not offered when AI is disabled', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    // base AI_STATUS has enabled: false, so the button shouldn't even render.
    expect(wrapper.findAll('button').some((b) => b.text().includes('Analyze selected'))).toBe(false)
    wrapper.unmount()
  })

  it('is not offered when Google Drive is not connected', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    expect(wrapper.findAll('button').some((b) => b.text().includes('Upload to Drive'))).toBe(false)
    wrapper.unmount()
  })

  it('bulk analyze caps the confirmation question at BULK_ANALYZE_MAX when more clips are selected', async () => {
    const manyClips = Array.from({ length: 26 }, (_, i) => clip({ id: `c${i}` }))
    mockFetch({ '/api/ai/status': { ...AI_STATUS, enabled: true } }, manyClips)
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    const selectAllBtn = wrapper.findAll('button').find((b) => b.text().includes('Select all'))!
    await selectAllBtn.trigger('click')
    const confirmStore = useConfirmStore()
    const analyzeBtn = wrapper.findAll('button').find((b) => b.text().includes('Analyze selected'))!
    const clickPromise = analyzeBtn.trigger('click')
    await flushPromises()
    expect(confirmStore.message).toBe(
      'Analyze the first 25 of 26 selected clips with AI? This uses real API tokens and may take a while.',
    )
    confirmStore.settle(false)
    await clickPromise
    await flushPromises()
    wrapper.unmount()
  })

  it('bulk analyze does nothing when the confirmation is declined', async () => {
    mockFetch({ '/api/ai/status': { ...AI_STATUS, enabled: true } })
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    const confirmStore = useConfirmStore()
    const callsBefore = vi.mocked(fetch).mock.calls.length
    const analyzeBtn = wrapper.findAll('button').find((b) => b.text().includes('Analyze selected'))!
    const clickPromise = analyzeBtn.trigger('click')
    await flushPromises()
    confirmStore.settle(false)
    await clickPromise
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls).toHaveLength(callsBefore)
    wrapper.unmount()
  })

  it('bulk analyze / upload to drive do nothing with an empty selection', async () => {
    mockFetch({
      '/api/ai/status': { ...AI_STATUS, enabled: true },
      '/api/storage/gdrive/status': {
        configured: true,
        connected: true,
        account_email: 'me@example.com',
        folder_id: 'f1',
        folder_name: 'Blink Clips',
      },
    })
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    const callsBefore = vi.mocked(fetch).mock.calls.length
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Analyze selected'))!
      .trigger('click')
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Upload to Drive'))!
      .trigger('click')
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls).toHaveLength(callsBefore)
    wrapper.unmount()
  })

  it('bulk uploads selected clips to Drive once connected, then exits select mode', async () => {
    mockFetch({
      '/api/storage/gdrive/status': {
        configured: true,
        connected: true,
        account_email: 'me@example.com',
        folder_id: 'f1',
        folder_name: 'Blink Clips',
      },
      '/api/storage/gdrive/folders': { folders: [{ id: 'f1', name: 'Blink Clips', modified_time: '' }] },
      '/api/storage/gdrive/upload': { enqueued: 1 },
    })
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')

    const uploadBtn = wrapper.findAll('button').find((b) => b.text().includes('Upload to Drive'))
    expect(uploadBtn).toBeTruthy()
    await uploadBtn!.trigger('click')
    await flushPromises()

    const dialogBody = body()
    const selectBtn = dialogBody.findAll('button').find((b) => b.text() === 'Select')
    await selectBtn!.trigger('click')
    await flushPromises()

    expect(vi.mocked(fetch)).toHaveBeenCalledWith(
      '/api/storage/gdrive/upload',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ clip_ids: ['c1'], folder_id: 'f1' }),
      }),
    )
    // Bulk bar/select mode is exited once the upload is queued.
    expect(wrapper.findAll('button').some((b) => b.text().includes('Upload to Drive'))).toBe(false)
    wrapper.unmount()
  })

  it('closing the Google Drive upload modal without uploading just hides it', async () => {
    mockFetch({
      '/api/storage/gdrive/status': {
        configured: true,
        connected: true,
        account_email: 'me@example.com',
        folder_id: 'f1',
        folder_name: 'Blink Clips',
      },
    })
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    const uploadBtn = wrapper.findAll('button').find((b) => b.text().includes('Upload to Drive'))!
    await uploadBtn.trigger('click')
    await flushPromises()
    expect(wrapper.findComponent(GDriveUploadModal).exists()).toBe(true)
    wrapper.findComponent(GDriveUploadModal).vm.$emit('close')
    await flushPromises()
    expect(wrapper.findComponent(GDriveUploadModal).exists()).toBe(false)
    wrapper.unmount()
  })

  it('opening a card (outside select mode) opens the clip modal', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await wrapper.find('.clip-open').trigger('click')
    await flushPromises()
    expect(body().find('.modal-bg').classes()).toContain('open')
    wrapper.unmount()
  })

  it('passes the library-wide tag list into the modal for the add-tag typeahead', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await wrapper.find('.clip-open').trigger('click')
    await flushPromises()
    await body().find('.tag-input').trigger('focus')
    const suggestions = body()
      .findAll('.tag-suggestions li')
      .map((el) => el.text())
    // /api/tags (mocked above) is the same distinct-tags list this page's own
    // filter dropdown uses — the modal must reuse it rather than fetching
    // its own copy.
    expect(suggestions).toContain('delivery')
    wrapper.unmount()
  })

  it('deleting from the modal removes the card and closes the modal', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await wrapper.find('.clip-open').trigger('click')
    await flushPromises()
    const confirm = useConfirmStore()
    const deleteBtn = body()
      .findAll('button')
      .find((b) => b.text() === '🗑 Delete')!
    const clickPromise = deleteBtn.trigger('click')
    await flushPromises()
    confirm.settle(true)
    await clickPromise
    await flushPromises()
    expect(wrapper.find('.clip-card').exists()).toBe(false)
    expect(body().find('.modal-bg').classes()).not.toContain('open')
    wrapper.unmount()
  })

  it('starring from the modal patches the grid card in place', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await wrapper.find('.clip-open').trigger('click')
    await flushPromises()
    const starBtn = body()
      .findAll('button')
      .find((b) => b.text().includes('Star'))!
    await starBtn.trigger('click')
    await flushPromises()
    expect(wrapper.find('.clip-card .star-badge').exists()).toBe(true)
    wrapper.unmount()
  })

  it('starring from the modal bumps the ★ Starred stat immediately, without a manual refresh', async () => {
    // Regression test: the count badge only ever loaded once on mount —
    // starring a clip updated the card's own star icon instantly (via
    // onStarred patching the clip in place) but left the aggregate count
    // stale until the whole page was reloaded.
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    const starredStat = () =>
      wrapper.findAll('.lib-stat').find((s) => s.find('.lib-stat-label').text().includes('Starred'))!
    expect(starredStat().find('.lib-stat-value').text()).toBe('1')

    await wrapper.find('.clip-open').trigger('click')
    await flushPromises()
    const starBtn = body()
      .findAll('button')
      .find((b) => b.text().includes('Star'))!
    await starBtn.trigger('click')
    await flushPromises()

    expect(starredStat().find('.lib-stat-value').text()).toBe('2')
    wrapper.unmount()
  })

  it('unstarring from the modal decrements the ★ Starred stat the same way', async () => {
    mockFetch({}, [clip({ starred: true })])
    const wrapper = mountLibrary()
    await flushPromises()
    const starredStat = () =>
      wrapper.findAll('.lib-stat').find((s) => s.find('.lib-stat-label').text().includes('Starred'))!
    expect(starredStat().find('.lib-stat-value').text()).toBe('1')

    await wrapper.find('.clip-open').trigger('click')
    await flushPromises()
    const unstarBtn = body()
      .findAll('button')
      .find((b) => b.text().includes('Starred'))!
    await unstarBtn.trigger('click')
    await flushPromises()

    expect(starredStat().find('.lib-stat-value').text()).toBe('0')
    wrapper.unmount()
  })

  it('shows the 👤 Recognized stat from the stats response', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    const recognizedStat = wrapper
      .findAll('.lib-stat')
      .find((s) => s.find('.lib-stat-label').text().includes('Recognized'))!
    expect(recognizedStat.find('.lib-stat-value').text()).toBe('3')
    wrapper.unmount()
  })

  it('gives the Starred/Recognized/Storage stats an icon plus an accessible (mobile-hideable) label', async () => {
    // The Starred/Recognized/Storage icons read as icon+number only on
    // mobile (no room for the text label at that width — see base.css's
    // .lib-stat-label-hideable), but the label text must still exist in
    // the DOM/accessibility tree, not be removed outright, so a screen
    // reader still announces e.g. "Starred: 3" rather than just "3".
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    const starredStat = wrapper.findAll('.lib-stat').find((s) => s.text().includes('Starred'))!
    const recognizedStat = wrapper.findAll('.lib-stat').find((s) => s.text().includes('Recognized'))!
    const storageStat = wrapper.find('.lib-stat-storage')

    // Same gold used on a starred clip's own badge in the grid (ClipCard's
    // .star-badge), so this stat reads as "the same star" at a glance.
    expect(starredStat.find('.lib-stat-icon-star').text()).toBe('★')
    expect(recognizedStat.find('.lib-stat-icon').text()).toBe('👤')
    expect(storageStat.find('.lib-stat-icon').text()).toBe('💾')

    // Starred/Recognized hide their text label on mobile (icon+number is
    // unambiguous on its own); Storage keeps its visible label even on
    // mobile since it has its own full-width row there with room for it.
    expect(starredStat.find('.lib-stat-label').classes()).toContain('lib-stat-label-hideable')
    expect(recognizedStat.find('.lib-stat-label').classes()).toContain('lib-stat-label-hideable')
    expect(storageStat.find('.lib-stat-label').classes()).not.toContain('lib-stat-label-hideable')

    // The label text itself is unchanged and still present for assistive
    // tech regardless of which viewport's CSS is visually hiding it.
    expect(starredStat.find('.lib-stat-label').text()).toBe('Starred')
    expect(recognizedStat.find('.lib-stat-label').text()).toBe('Recognized')
    wrapper.unmount()
  })

  it('hides the Recognized stat and filter when face recognition is unavailable', async () => {
    mockFetch()
    useCapabilitiesStore().setFaceRecognitionAvailable(false)
    const wrapper = mountLibrary()
    await flushPromises()

    expect(
      wrapper.findAll('.lib-stat').find((s) => s.find('.lib-stat-label').text().includes('Recognized')),
    ).toBeUndefined()
    expect(wrapper.findAll('.lib-check').find((l) => l.text().includes('Recognized'))).toBeUndefined()
    wrapper.unmount()
  })

  it('clears the Recognized filter if it becomes unavailable while checked', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mockFetch()
    const capabilities = useCapabilitiesStore()
    capabilities.setFaceRecognitionAvailable(true)
    const wrapper = mountLibrary()
    await flushPromises()

    await wrapper.findAll('.lib-check input[type="checkbox"]')[2].setValue(true)
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls.at(-1)?.[0] as string).toContain('recognized=1')

    capabilities.setFaceRecognitionAvailable(false)
    await wrapper.vm.$nextTick()
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()

    expect(wrapper.findAll('.lib-check').find((l) => l.text().includes('Recognized'))).toBeUndefined()
    expect(vi.mocked(fetch).mock.calls.at(-1)?.[0] as string).not.toContain('recognized=1')
    wrapper.unmount()
  })

  it('shows a Load more button when a full page is returned and loads the next page on click', async () => {
    const fullPage = Array.from({ length: 48 }, (_, i) => clip({ id: `c${i}` }))
    mockFetch({ '/api/clips?': (url: string) => (url.includes('offset=0') ? fullPage : []) })
    const wrapper = mountLibrary()
    await flushPromises()
    const loadMore = wrapper.findAll('button').find((b) => b.text().includes('Load more'))
    expect(loadMore).toBeTruthy()
    await loadMore!.trigger('click')
    await flushPromises()
    const lastCall = vi.mocked(fetch).mock.calls.at(-1)?.[0] as string
    expect(lastCall).toContain('offset=48')
    wrapper.unmount()
  })

  it('reloads everything when the refresh store ticks', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    const callsBefore = vi.mocked(fetch).mock.calls.length
    useRefreshStore().bump()
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls.length).toBeGreaterThan(callsBefore)
    wrapper.unmount()
  })

  it('keeps the clips "Load more…" added when a silent refresh swaps the first page in (BCD-62)', async () => {
    const page = (ids: string[]) => ids.map((id) => clip({ id }))
    const firstPage = Array.from({ length: 48 }, (_, i) => `a${i}`)
    const secondPage = Array.from({ length: 48 }, (_, i) => `b${i}`)
    // After the refresh a new clip arrives, pushing a47 off the first page.
    const refreshedFirstPage = ['fresh', ...firstPage.slice(0, 47)]
    let refreshed = false
    mockFetch({
      '/api/clips?': (url: string) => {
        if (url.includes('offset=48')) return page(secondPage)
        if (url.includes('offset=97')) return []
        return page(refreshed ? refreshedFirstPage : firstPage)
      },
    })
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Load more').trigger('click')
    await flushPromises()
    expect(wrapper.findAllComponents({ name: 'ClipCard' })).toHaveLength(96)

    refreshed = true
    useRefreshStore().bump()
    await flushPromises()

    // a47 moved to the server's second page, so it must stay on screen.
    expect(shownIds(wrapper)).toEqual(['fresh', ...firstPage, ...secondPage])
    // The next page starts after everything shown.
    await findByText(wrapper, 'Load more').trigger('click')
    await flushPromises()
    expect(lastUrl()).toContain('offset=97')
    wrapper.unmount()
  })

  const shownIds = (wrapper: ReturnType<typeof mountLibrary>) =>
    wrapper.findAllComponents({ name: 'ClipCard' }).map((c) => c.props('clip').id)
  const lastUrl = () => vi.mocked(fetch).mock.calls.at(-1)?.[0] as string
  const numbered = (prefix: string, count: number) => Array.from({ length: count }, (_, i) => `${prefix}${i}`)

  /** The Library over a server list that a test can change, paged by offset. */
  async function mountOverList(server: { ids: string[]; starred?: Set<string> }) {
    mockFetch({
      '/api/clips/': () => ({ deleted: true }),
      '/api/clips?': (url: string) => {
        const offset = Number(new URL(url, 'http://test').searchParams.get('offset'))
        return server.ids
          .slice(offset, offset + 48)
          .map((id) => clip({ id, starred: server.starred?.has(id) ?? false }))
      },
    })
    const wrapper = mountLibrary()
    await settle()
    return wrapper
  }

  async function loadMore(wrapper: ReturnType<typeof mountLibrary>) {
    await findByText(wrapper, 'Load more').trigger('click')
    await flushPromises()
  }

  it('does not skip a clip on "Load more…" after one was deleted (BCD-316)', async () => {
    const server = { ids: numbered('a', 60) }
    const wrapper = await mountOverList(server)
    await wrapper.findAllComponents({ name: 'ClipCard' })[0].trigger('click')
    server.ids = server.ids.filter((id) => id !== 'a0')
    await wrapper.findComponent(ClipModal).vm.$emit('deleted', 'a0')
    await flushPromises()

    await loadMore(wrapper)

    expect(shownIds(wrapper)).toEqual(server.ids)
    wrapper.unmount()
  })

  it('does not repeat clips on "Load more…" after new ones arrived (BCD-316)', async () => {
    const server = { ids: numbered('a', 60) }
    const wrapper = await mountOverList(server)
    server.ids = ['new0', 'new1', ...server.ids]

    await loadMore(wrapper)

    expect(shownIds(wrapper)).toEqual(numbered('a', 60))
    wrapper.unmount()
  })

  it('goes past whole pages of clips already shown (BCD-316)', async () => {
    const server = { ids: numbered('a', 120) }
    const wrapper = await mountOverList(server)
    await loadMore(wrapper)
    server.ids = [...numbered('new', 96), ...server.ids]

    await loadMore(wrapper)

    expect(shownIds(wrapper)).toEqual(numbered('a', 120))
    expect(wrapper.text()).not.toContain('Load more')
    wrapper.unmount()
  })

  it('drops a pending page that went past shown clips when the list is asked for again', async () => {
    const server = { ids: numbered('a', 120) }
    const wrapper = await mountOverList(server)
    await loadMore(wrapper)
    server.ids = [...numbered('new', 96), ...server.ids]
    let release = () => {}
    const fetched = vi.mocked(fetch).getMockImplementation()!
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      if (String(input).includes('offset=144')) await new Promise<void>((resolve) => (release = resolve))
      return fetched(input, init)
    })
    await findByText(wrapper, 'Load more').trigger('click')
    await flushPromises()

    useRefreshStore().bump()
    await flushPromises()
    release()
    await flushPromises()

    expect(shownIds(wrapper)).toEqual(numbered('new', 48))
    wrapper.unmount()
  })

  it('starts over on a refresh when more than a page of clips arrived below "Load more…" (BCD-316)', async () => {
    const server = { ids: numbered('a', 60) }
    const wrapper = await mountOverList(server)
    await loadMore(wrapper)
    server.ids = [...numbered('new', 50), ...server.ids]

    useRefreshStore().bump()
    await flushPromises()

    expect(shownIds(wrapper)).toEqual(numbered('new', 48))
    await loadMore(wrapper)
    expect(shownIds(wrapper)).toEqual(server.ids.slice(0, 96))
    wrapper.unmount()
  })

  it('drops a clip deleted elsewhere from the first page on a refresh (BCD-316)', async () => {
    const server = { ids: numbered('a', 120) }
    const wrapper = await mountOverList(server)
    await loadMore(wrapper)
    server.ids = server.ids.filter((id) => id !== 'a47')

    useRefreshStore().bump()
    await flushPromises()

    expect(shownIds(wrapper)).toEqual(server.ids.slice(0, 95))
    wrapper.unmount()
  })

  it('leaves a clip unstarred under "Starred only" out of the next page\'s start (BCD-316)', async () => {
    const server = { ids: numbered('a', 60), starred: new Set(numbered('a', 60)) }
    const wrapper = await mountOverList(server)
    await wrapper.find('#lib-filter-starred').setValue(true)
    await new Promise((resolve) => setTimeout(resolve, 400))
    await flushPromises()
    await wrapper.findAllComponents({ name: 'ClipCard' })[0].trigger('click')
    await wrapper.findComponent(ClipModal).vm.$emit('starred', 'a0', false)

    await loadMore(wrapper)

    expect(lastUrl()).toContain('offset=47')
    wrapper.unmount()
  })

  it('explains an empty date range instead of looking like lost clips (BCD-61)', async () => {
    mockFetch({ '/api/stats': { ...STATS, total_count: 3561, newest_clip_at: '2026-11-20T10:00:00+00:00' } }, [])
    const wrapper = mountLibrary()
    await flushPromises()
    // Even all time came back empty here, so the chosen range is picked by hand.
    await selectOption(wrapper, 'date-range', 'This week')
    const text = wrapper.text()
    expect(text).toContain('No clips found')
    expect(text).toContain('holds 3,561 clips')
    expect(text).toContain('There are none in the last 7 days.')
    expect(text).toContain(`The newest one is from ${new Date('2026-11-20T10:00:00+00:00').toLocaleString()}.`)
    wrapper.unmount()
  })

  it('names each date range and skips a newest-clip date it cannot read', async () => {
    mockFetch({ '/api/stats': { ...STATS, newest_clip_at: 'not a date' } }, [])
    const wrapper = mountLibrary()
    await flushPromises()
    await selectOption(wrapper, 'date-range', 'Today')
    expect(wrapper.text()).not.toContain('The newest one is from')
    expect(wrapper.text()).toContain('There are none today.')
    wrapper.unmount()
  })

  it('"Show all time" and "Clear all filters" put the filters back and reload', async () => {
    vi.useFakeTimers()
    try {
      mockFetch({ '/api/stats': { ...STATS, total_count: 12 } }, [])
      const wrapper = mountLibrary()
      await flushPromises()
      await vi.advanceTimersByTimeAsync(400)
      await selectOption(wrapper, 'date-range', 'Yesterday')
      await vi.advanceTimersByTimeAsync(400)
      await flushPromises()
      expect(lastClipsUrl()).toContain('since=')

      await findByText(wrapper, 'Show all time').trigger('click')
      await vi.advanceTimersByTimeAsync(400)
      await flushPromises()
      expect(lastClipsUrl()).not.toContain('since=')

      // Another filter is still on, so the way back is "Clear all filters".
      useLibraryStore().selectCamera('front')
      await flushPromises()
      expect(wrapper.text()).toContain('Nothing matches the current filters')
      expect(wrapper.findAll('button').find((b) => b.text().includes('Show all time'))).toBeUndefined()
      await findByText(wrapper, 'Clear all filters').trigger('click')
      await vi.advanceTimersByTimeAsync(400)
      await flushPromises()
      expect(useLibraryStore().currentCamera).toBe('all')
      expect(lastClipsUrl()).not.toContain('camera=')
      wrapper.unmount()
    } finally {
      vi.useRealTimers()
    }
  })

  it('shows older clips when the default This week is empty but the library is not (BCD-61)', async () => {
    vi.useFakeTimers()
    try {
      mockFetch(
        {
          '/api/stats': { ...STATS, total_count: 3591 },
          '/api/clips?': (url: string) => (url.includes('since=') ? [] : [clip({ id: 'older' })]),
        },
        [],
      )
      const wrapper = mountLibrary()
      await flushPromises()
      await vi.advanceTimersByTimeAsync(400)
      await flushPromises()
      expect(lastClipsUrl()).not.toContain('since=')
      expect(wrapper.findAllComponents({ name: 'ClipCard' }).map((c) => c.props('clip').id)).toEqual(['older'])
      expect(wrapper.find('[data-testid="widened-notice"]').text()).toContain('no clips from the last 7 days')

      // Choosing a range by hand is the person's own: the notice goes.
      await selectOption(wrapper, 'date-range', 'This month')
      expect(wrapper.find('[data-testid="widened-notice"]').exists()).toBe(false)
      wrapper.unmount()
    } finally {
      vi.useRealTimers()
    }
  })

  it('also widens when every clip the library holds has moved into a monthly ZIP (BCD-61)', async () => {
    vi.useFakeTimers()
    try {
      mockFetch(
        {
          '/api/stats': { ...STATS, total_count: 0, archived_count: 13288 },
          '/api/clips?': (url: string) => (url.includes('since=') ? [] : [clip({ id: 'zipped', archived: true })]),
        },
        [],
      )
      const wrapper = mountLibrary()
      await flushPromises()
      await vi.advanceTimersByTimeAsync(400)
      await flushPromises()
      expect(lastClipsUrl()).toContain('archived=all')
      expect(wrapper.findAllComponents({ name: 'ClipCard' }).map((c) => c.props('clip').id)).toEqual(['zipped'])
      expect(wrapper.find('[data-testid="widened-notice"]').exists()).toBe(true)
      wrapper.unmount()
    } finally {
      vi.useRealTimers()
    }
  })

  it('counts only saved clips when an older server reports no archived count', async () => {
    mockFetch({ '/api/stats': { ...STATS, total_count: 7, archived_count: undefined } }, [])
    useLibraryStore().selectCamera('front')
    const wrapper = mountLibrary()
    await flushPromises()
    expect(wrapper.text()).toContain('your library holds 7 clips')
    wrapper.unmount()
  })

  it('asks for archived clips as well as saved ones, so a month moving into a ZIP never empties it', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    expect(lastClipsUrl()).toContain('archived=all')
    wrapper.unmount()
  })

  it('leaves a camera or other filter someone already set alone when This week is empty', async () => {
    mockFetch({ '/api/stats': { ...STATS, total_count: 12 } }, [])
    useLibraryStore().selectCamera('front')
    const wrapper = mountLibrary()
    await flushPromises()
    expect(lastClipsUrl()).toContain('since=')
    expect(wrapper.find('[data-testid="widened-notice"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('Nothing matches the current filters')
    wrapper.unmount()
  })

  it('keeps the plain empty message when the library itself is empty', async () => {
    mockFetch({ '/api/stats': { ...STATS, total_count: 0 } }, [])
    const wrapper = mountLibrary()
    await flushPromises()
    expect(wrapper.text()).toContain('Try adjusting filters or tap Sync to fetch new clips.')
    expect(wrapper.findAll('button').find((b) => b.text().includes('Show all time'))).toBeUndefined()
    wrapper.unmount()
  })

  it('keeps existing clips visible while a refresh.tick reload is in flight (no scroll-reset)', async () => {
    // Regression test: refresh.tick fires for reasons unrelated to which
    // clips exist (e.g. AI feedback submitted from a clip's own panel — see
    // ClipAiPanel.vue). loadClips(0) used to unconditionally clear
    // clips.value to [] before refetching, which collapsed the grid (and
    // the page's scroll height) to nothing and back — scrolling a user back
    // to the top mid-browse for a reload they never asked for. A silent
    // reload must never let the grid go empty.
    let resolveSecondFetch: (() => void) | undefined
    const secondFetchGate = new Promise<void>((resolve) => {
      resolveSecondFetch = resolve
    })
    let clipsCalls = 0
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.startsWith('/api/clips')) {
          clipsCalls++
          const body = [clip({ id: 'c1', camera: 'front' })]
          if (clipsCalls === 1) return Promise.resolve(jsonResponse(body))
          return secondFetchGate.then(() => jsonResponse(body))
        }
        if (url.startsWith('/api/cameras')) return Promise.resolve(jsonResponse(CAMERAS))
        if (url.startsWith('/api/stats')) return Promise.resolve(jsonResponse(STATS))
        if (url.startsWith('/api/tags')) return Promise.resolve(jsonResponse(['delivery']))
        if (url.startsWith('/api/ai/status')) return Promise.resolve(jsonResponse(AI_STATUS))
        return Promise.reject(new Error(`unexpected fetch ${url}`))
      }),
    )
    const wrapper = mountLibrary()
    await flushPromises()
    expect(wrapper.text()).toContain('front')

    useRefreshStore().bump()
    await flushPromises()
    // The second /api/clips request is now in flight, gated on
    // secondFetchGate — clips.value must still hold the original clip.
    expect(clipsCalls).toBe(2)
    expect(wrapper.text()).toContain('front')
    expect(wrapper.text()).not.toContain('No clips found')

    resolveSecondFetch?.()
    await flushPromises()
    expect(wrapper.text()).toContain('front')
    wrapper.unmount()
  })

  it('suppresses the error toast when a silent refresh.tick reload fails', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()

    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.startsWith('/api/clips')) return Promise.reject(new Error('down'))
        if (url.startsWith('/api/cameras')) return Promise.resolve(jsonResponse(CAMERAS))
        if (url.startsWith('/api/stats')) return Promise.resolve(jsonResponse(STATS))
        if (url.startsWith('/api/tags')) return Promise.resolve(jsonResponse(['delivery']))
        if (url.startsWith('/api/ai/status')) return Promise.resolve(jsonResponse(AI_STATUS))
        return Promise.reject(new Error(`unexpected fetch ${url}`))
      }),
    )
    useRefreshStore().bump()
    await flushPromises()

    expect(wrapper.text()).not.toContain('Failed to load clips')
    // The clip from the original successful load must still be showing —
    // a failed silent refresh is a no-op, not a blank-out.
    expect(wrapper.text()).toContain('front')
    wrapper.unmount()
  })

  const dayParams = () => new URL(lastClipsUrl(), 'http://x').searchParams
  const clipsCalls = () => vi.mocked(fetch).mock.calls.filter((c) => (c[0] as string).startsWith('/api/clips?')).length
  async function pickDay(date: string) {
    useDateFilterStore().requestDate(date)
    await flushPromises()
  }
  async function afterDebounce() {
    await new Promise((resolve) => setTimeout(resolve, 420))
    await flushPromises()
  }

  it('shows the day picked on the Status tab, as a date for the server to bound', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    const before = clipsCalls()
    await pickDay('2026-01-05')

    expect(dayParams().get('date')).toBe('2026-01-05')
    expect(dayParams().has('since')).toBe(false)
    expect(dayParams().has('until')).toBe(false)
    expect(dayParams().get('archived')).toBe('all')
    const chip = wrapper.find('.lib-day-filter')
    expect(chip.text()).toContain(
      new Date('2026-01-05T12:00:00').toLocaleDateString(undefined, {
        weekday: 'short',
        month: 'short',
        day: 'numeric',
        year: 'numeric',
      }),
    )
    // One request, not a second one from the filter watcher's debounce.
    await afterDebounce()
    expect(clipsCalls()).toBe(before + 1)
  })

  it('clears the other filters for a picked day, so it lists what the chart counted', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    useLibraryStore().selectCamera('front')
    await wrapper.find('#search').setValue('porch')
    await wrapper.find('#lib-filter-starred').setValue(true)
    await afterDebounce()
    expect(dayParams().get('camera')).toBe('front')

    await pickDay('2026-01-05')
    await afterDebounce()

    expect([...dayParams().keys()].sort()).toEqual(['archived', 'date', 'limit', 'offset', 'sort'])
    wrapper.unmount()
  })

  it('keeps the picked day through Load more, sorting, filtering and a refresh', async () => {
    const page = Array.from({ length: 48 }, (_, i) => clip({ id: `p${i}` }))
    // A second page of other clips, so that it is added rather than skipped over.
    const next = Array.from({ length: 48 }, (_, i) => clip({ id: `q${i}` }))
    mockFetch({ '/api/clips?': (url: string) => (url.includes('offset=0') ? page : next) })
    const wrapper = mountLibrary()
    await flushPromises()
    await pickDay('2026-01-05')

    await findByText(wrapper, 'Load more…').trigger('click')
    await flushPromises()
    expect(dayParams().get('date')).toBe('2026-01-05')
    expect(dayParams().get('offset')).toBe('48')

    await selectOption(wrapper, 'sort-order', '⬇ Oldest')
    useLibraryStore().selectCamera('front')
    await afterDebounce()
    expect(dayParams().get('date')).toBe('2026-01-05')
    expect(dayParams().get('sort')).toBe('oldest')
    expect(dayParams().get('camera')).toBe('front')

    const before = clipsCalls()
    useRefreshStore().bump()
    await flushPromises()
    expect(clipsCalls()).toBeGreaterThan(before)
    expect(dayParams().get('date')).toBe('2026-01-05')
  })

  it('returns to all dates when the day chip is removed', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await pickDay('2026-01-05')

    await wrapper.find('button[aria-label="Clear date filter"]').trigger('click')
    await afterDebounce()

    expect(wrapper.find('.lib-day-filter').exists()).toBe(false)
    expect(dayParams().has('date')).toBe(false)
    expect(dayParams().has('since')).toBe(false)

    // Picking the same day again brings the chip back.
    await pickDay('2026-01-05')
    expect(wrapper.find('.lib-day-filter').exists()).toBe(true)
  })

  it('drops the picked day when a date range is chosen instead', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await pickDay('2026-01-05')

    await selectOption(wrapper, 'date-range', 'Today')
    await afterDebounce()

    expect(wrapper.find('.lib-day-filter').exists()).toBe(false)
    expect(dayParams().has('date')).toBe(false)
    expect(dayParams().has('since')).toBe(true)
  })

  it('names the day when nothing matches on it, and offers all time', async () => {
    mockFetch({}, [])
    const wrapper = mountLibrary()
    await flushPromises()
    await pickDay('2026-01-05')

    expect(wrapper.text()).toMatch(/There are none on .*2026/)
    await findByText(wrapper, 'Show all time').trigger('click')
    await afterDebounce()

    expect(wrapper.find('.lib-day-filter').exists()).toBe(false)
    expect(dayParams().has('date')).toBe(false)
  })

  it('does not let a stale response for one day overwrite a newer one', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    const answers: Record<string, (body: unknown) => void> = {}
    const rest = vi.mocked(fetch).getMockImplementation()!
    vi.mocked(fetch).mockImplementation((input, opts) => {
      const date = new URL(input as string, 'http://x').searchParams.get('date')
      if (!date) return rest(input, opts)
      return new Promise((resolve) => {
        answers[date] = (body) => resolve(jsonResponse(body))
      })
    })
    await pickDay('2026-01-05')
    await pickDay('2026-01-06')

    answers['2026-01-06']([clip({ id: 'day2', camera: 'Day2Cam' })])
    await flushPromises()
    answers['2026-01-05']([clip({ id: 'day1', camera: 'Day1Cam' })])
    await flushPromises()

    expect(wrapper.text()).toContain('Day2Cam')
    expect(wrapper.text()).not.toContain('Day1Cam')
  })

  it('polls stats/cameras every 60s while the modal is closed', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    const callsBefore = vi.mocked(fetch).mock.calls.length
    await vi.advanceTimersByTimeAsync(60_000)
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls.length).toBeGreaterThan(callsBefore)
    wrapper.unmount()
  })

  it('does not poll while the modal is open', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await wrapper.find('.clip-open').trigger('click')
    await flushPromises()
    const statsCallsBefore = vi.mocked(fetch).mock.calls.filter((c) => (c[0] as string).startsWith('/api/stats')).length
    await vi.advanceTimersByTimeAsync(60_000)
    await flushPromises()
    const statsCallsAfter = vi.mocked(fetch).mock.calls.filter((c) => (c[0] as string).startsWith('/api/stats')).length
    expect(statsCallsAfter).toBe(statsCallsBefore)
    wrapper.unmount()
  })

  it('exports selected clips as a ZIP and triggers a download', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    const blob = new Blob(['zip'])
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/clips/export-zip')
          return Promise.resolve({
            ok: true,
            status: 200,
            headers: new Headers({ 'X-Export-Clips': '1', 'X-Export-Left-Out': '{}' }),
            blob: () => Promise.resolve(blob),
          } as unknown as Response)
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const createObjectURL = vi.fn().mockReturnValue('blob:fake')
    const revokeObjectURL = vi.fn()
    vi.stubGlobal('URL', { ...URL, createObjectURL, revokeObjectURL })
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    const zipBtn = wrapper.findAll('button').find((b) => b.text().includes('ZIP'))!
    await zipBtn.trigger('click')
    await flushPromises()
    expect(createObjectURL).toHaveBeenCalledWith(blob)
    expect(clickSpy).toHaveBeenCalled()
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:fake')
    clickSpy.mockRestore()
    wrapper.unmount()
  })

  it('opens the evidence export for the selected clips and reports what was packaged', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    const show = vi.spyOn(useToastStore(), 'show')
    expect(wrapper.findComponent(EvidenceExportDialog).exists()).toBe(false)

    await findByText(wrapper, 'Export evidence').trigger('click')

    const dialog = wrapper.findComponent(EvidenceExportDialog)
    expect(dialog.props('clipIds')).toHaveLength(1)
    dialog.vm.$emit('exported', { blob: new Blob(), included: 1, leftOut: {} })
    await flushPromises()
    expect(show.mock.calls[0]!.slice(0, 2)).toEqual(['Downloaded the evidence package for 1 clip(s)', false])
    expect(wrapper.findComponent(EvidenceExportDialog).exists()).toBe(false)

    await findByText(wrapper, 'Export evidence').trigger('click')
    wrapper.findComponent(EvidenceExportDialog).vm.$emit('close')
    await flushPromises()
    expect(wrapper.findComponent(EvidenceExportDialog).exists()).toBe(false)
    wrapper.unmount()
  })

  it.each([
    [
      'the server gives a reason',
      () => Promise.resolve(new Response('No clip files found on disk', { status: 404 })),
      'ZIP export failed: No clip files found on disk',
    ],
    ['the request never gets an answer', () => Promise.reject(new TypeError('offline')), 'ZIP export failed'],
  ])('says the ZIP export failed when %s', async (_case, answer, message) => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    vi.stubGlobal('fetch', vi.fn(answer))
    const show = vi.spyOn(useToastStore(), 'show')
    const zipBtn = wrapper.findAll('button').find((b) => b.text().includes('ZIP'))!
    await zipBtn.trigger('click')
    await flushPromises()
    expect(show).toHaveBeenCalledWith(message, true, 8000)
    expect(wrapper.text()).not.toContain('Zipping')
    wrapper.unmount()
  })

  it('onNav advances to the next clip within bounds', async () => {
    mockFetch({}, [clip({ id: 'c1' }), clip({ id: 'c2' })])
    const wrapper = mountLibrary()
    await flushPromises()
    await wrapper.findAll('.clip-open')[0]!.trigger('click')
    await flushPromises()
    await body().find('.vid-nav-btn:nth-of-type(2)').trigger('click')
    await flushPromises()
    expect(vi.mocked(fetch)).toHaveBeenCalledWith('/api/clips/c2', expect.anything())
    wrapper.unmount()
  })

  it('onNav does nothing past the last clip', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await wrapper.find('.clip-open').trigger('click')
    await flushPromises()
    await body().find('.vid-nav-btn:nth-of-type(2)').trigger('click')
    expect(body().find('.modal-bg').classes()).toContain('open')
    wrapper.unmount()
  })

  describe('Next on the last clip loaded', () => {
    const page = (prefix: string, count: number) =>
      Array.from({ length: count }, (_, i) => clip({ id: `${prefix}${i}` }))

    // 48 clips fill the first page, so there is a second one to read.
    async function openLastLoaded(second: () => unknown = () => page('b', 2)) {
      mockFetch({ '/api/clips?': (url: string) => (url.includes('offset=48') ? second() : page('a', 48)) })
      const wrapper = mountLibrary()
      await flushPromises()
      await wrapper.findAll('.clip-open')[47]!.trigger('click')
      await flushPromises()
      return wrapper
    }
    const shown = (wrapper: ReturnType<typeof mountLibrary>) => wrapper.findComponent(ClipModal).props('clipId')
    const pagesAsked = () => vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes('offset=48')).length

    it('reads the next page once and steps into it', async () => {
      const wrapper = await openLastLoaded()
      const modal = wrapper.findComponent(ClipModal)
      // A second press while the page is still on its way asks for nothing.
      modal.vm.$emit('nav', 1)
      modal.vm.$emit('nav', 1)
      await flushPromises()

      expect(pagesAsked()).toBe(1)
      expect(shown(wrapper)).toBe('b0')
      expect(wrapper.findAllComponents({ name: 'ClipCard' })).toHaveLength(50)

      // That page was short, so the last clip of it really is the last.
      modal.vm.$emit('nav', 1)
      await flushPromises()
      modal.vm.$emit('nav', 1)
      await flushPromises()
      expect(shown(wrapper)).toBe('b1')
      expect(pagesAsked()).toBe(1)
      wrapper.unmount()
    })

    it('Previous on the first clip asks for nothing', async () => {
      const wrapper = await openLastLoaded()
      const modal = wrapper.findComponent(ClipModal)
      for (let i = 0; i < 47; i++) modal.vm.$emit('nav', -1)
      await flushPromises()
      expect(shown(wrapper)).toBe('a0')
      modal.vm.$emit('nav', -1)
      await flushPromises()

      expect(shown(wrapper)).toBe('a0')
      expect(pagesAsked()).toBe(0)
      wrapper.unmount()
    })

    it('stays closed when the viewer was closed while the page was loading', async () => {
      const wrapper = await openLastLoaded()
      const modal = wrapper.findComponent(ClipModal)
      modal.vm.$emit('nav', 1)
      modal.vm.$emit('close')
      await flushPromises()

      expect(body().find('.modal-bg.open').exists()).toBe(false)
      wrapper.unmount()
    })

    it('stays on the clip when the next page cannot be read', async () => {
      const wrapper = await openLastLoaded(() => {
        throw new Error('offline')
      })
      wrapper.findComponent(ClipModal).vm.$emit('nav', 1)
      await flushPromises()

      expect(shown(wrapper)).toBe('a47')
      expect(useToastStore().message).toBe('Failed to load clips')
      wrapper.unmount()
    })
  })

  it('closes the modal when deleting the only remaining clip', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await wrapper.find('.clip-open').trigger('click')
    await flushPromises()
    const confirm = useConfirmStore()
    const deleteBtn = body()
      .findAll('button')
      .find((b) => b.text() === '🗑 Delete')!
    const clickPromise = deleteBtn.trigger('click')
    await flushPromises()
    confirm.settle(true)
    await clickPromise
    await flushPromises()
    expect(body().find('.modal-bg').classes()).not.toContain('open')
    wrapper.unmount()
  })

  it('deleting the last clip in a multi-clip list moves the modal to the new last clip instead of closing', async () => {
    mockFetch({}, [clip({ id: 'c1' }), clip({ id: 'c2' })])
    const wrapper = mountLibrary()
    await flushPromises()
    await wrapper.findAll('.clip-open')[1]!.trigger('click')
    await flushPromises()
    const confirm = useConfirmStore()
    const deleteBtn = body()
      .findAll('button')
      .find((b) => b.text() === '🗑 Delete')!
    const clickPromise = deleteBtn.trigger('click')
    await flushPromises()
    confirm.settle(true)
    await clickPromise
    await flushPromises()
    expect(body().find('.modal-bg').classes()).toContain('open')
    expect(vi.mocked(fetch)).toHaveBeenCalledWith('/api/clips/c1', expect.anything())
    wrapper.unmount()
  })

  it('deleting a clip that a background refresh already dropped from the list just closes the modal', async () => {
    // Race: a cross-tab refresh.tick (or the 60s auto-refresh) can swap
    // clips.value out from under an already-open modal (loadAll(true) is
    // silent and never touches activeClipId). If the open clip isn't in the
    // fresh list, onDeleted's idx lookup comes back -1 -- it must fall
    // through to closing the modal rather than indexing into the list.
    let listCalls = 0
    mockFetch({
      '/api/clips?': () => {
        listCalls++
        return listCalls === 1 ? [clip({ id: 'c1' })] : [clip({ id: 'c2' })]
      },
    })
    const wrapper = mountLibrary()
    await flushPromises()
    await wrapper.find('.clip-open').trigger('click')
    await flushPromises()
    useRefreshStore().bump()
    await flushPromises()
    const confirm = useConfirmStore()
    const deleteBtn = body()
      .findAll('button')
      .find((b) => b.text() === '🗑 Delete')!
    const clickPromise = deleteBtn.trigger('click')
    await flushPromises()
    confirm.settle(true)
    await clickPromise
    await flushPromises()
    expect(body().find('.modal-bg').classes()).not.toContain('open')
    wrapper.unmount()
  })

  it('starring a clip that a background refresh already dropped from the list is a no-op', async () => {
    let listCalls = 0
    mockFetch({
      '/api/clips?': () => {
        listCalls++
        return listCalls === 1 ? [clip({ id: 'c1' })] : [clip({ id: 'c2' })]
      },
    })
    const wrapper = mountLibrary()
    await flushPromises()
    await wrapper.find('.clip-open').trigger('click')
    await flushPromises()
    useRefreshStore().bump()
    await flushPromises()
    const starBtn = body()
      .findAll('button')
      .find((b) => b.text().includes('Star'))!
    await starBtn.trigger('click')
    await flushPromises()
    const starredStat = wrapper.findAll('.lib-stat').find((el) => el.text().includes('Starred'))!
    expect(starredStat.find('.lib-stat-value').text()).toBe('1')
    wrapper.unmount()
  })

  it('always shows the storage stat, even before disk usage has ever been reported', async () => {
    // The default STATS fixture (used by plain mockFetch()) has no `disk`
    // field at all — regression test for the storage stat silently
    // disappearing instead of showing a 0 MB placeholder in that case.
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    expect(wrapper.find('.lib-stat-storage').exists()).toBe(true)
    expect(wrapper.find('.lib-stat-storage').text()).toContain('Storage')
    expect(wrapper.find('.lib-stat-storage').text()).toContain('0 MB')
    expect(wrapper.find('.lib-stat-storage').attributes('title')).toBeUndefined()
    expect(wrapper.findComponent({ name: 'ProgressBar' }).exists()).toBe(false)
    wrapper.unmount()
  })

  it('renders storage info without a quota bar when disk has no quota configured', async () => {
    mockFetch({
      '/api/stats': {
        ...STATS,
        disk: {
          used_bytes: 100,
          used_mb: 1,
          free_bytes: 200,
          free_gb: 1,
          total_bytes: 300,
          total_gb: 1,
          quota_bytes: 0,
          quota_gb: 0,
        },
      },
    })
    const wrapper = mountLibrary()
    await flushPromises()
    expect(wrapper.text()).toContain('1 MB')
    expect(wrapper.text()).not.toContain('GB')
    // Free-disk-space detail lives in the card's hover tooltip, not visible
    // text — there's no room for a second line at this card's width.
    expect(wrapper.find('.lib-stat-storage').attributes('title')).toBe('1 GB free on disk')
    expect(wrapper.findComponent({ name: 'ProgressBar' }).exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows the configured quota, and free disk space in the hover tooltip, when a quota is set', async () => {
    mockFetch({
      '/api/stats': {
        ...STATS,
        disk: {
          used_bytes: 100,
          used_mb: 1,
          free_bytes: 200,
          free_gb: 785.41,
          total_bytes: 300,
          total_gb: 1,
          quota_bytes: 10_737_418_240,
          quota_gb: 10,
        },
      },
    })
    const wrapper = mountLibrary()
    await flushPromises()
    // Regression test: a user could have hundreds of GB free on disk but a
    // much smaller configured quota — the value used to only ever describe
    // free disk space, with quota only implied by the (easy to miss) bar.
    expect(wrapper.text()).toContain('1 MB / 10 GB')
    expect(wrapper.find('.lib-stat-storage').attributes('title')).toBe('785.41 GB free on disk')
    wrapper.unmount()
  })

  it('shows used storage in GB (2 decimals) once it passes 1GB, instead of a large raw MB number', async () => {
    mockFetch({
      '/api/stats': {
        ...STATS,
        disk: {
          used_bytes: 15_259_402_240,
          used_mb: 14552.5,
          free_bytes: 200,
          free_gb: 1,
          total_bytes: 300,
          total_gb: 1,
          quota_bytes: 171_798_691_840,
          quota_gb: 160,
        },
      },
    })
    const wrapper = mountLibrary()
    await flushPromises()
    expect(wrapper.text()).toContain('14.21 GB / 160 GB')
    expect(wrapper.text()).not.toContain('14552.5 MB')
    wrapper.unmount()
  })

  it('keeps used storage in MB just under the 1GB boundary', async () => {
    mockFetch({
      '/api/stats': {
        ...STATS,
        disk: {
          used_bytes: 1,
          used_mb: 1023,
          free_bytes: 200,
          free_gb: 1,
          total_bytes: 300,
          total_gb: 1,
          quota_bytes: 0,
          quota_gb: 0,
        },
      },
    })
    const wrapper = mountLibrary()
    await flushPromises()
    expect(wrapper.text()).toContain('1023 MB')
    wrapper.unmount()
  })

  it('deselecting a card removes it from the selection', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    expect(wrapper.text()).toContain('1 selected')
    await wrapper.find('.clip-open').trigger('click')
    expect(wrapper.text()).toContain('0 selected')
    wrapper.unmount()
  })

  it('bulk star / delete / zip do nothing with an empty selection', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    const callsBefore = vi.mocked(fetch).mock.calls.length
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Star selected'))!
      .trigger('click')
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Delete selected'))!
      .trigger('click')
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('ZIP'))!
      .trigger('click')
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls).toHaveLength(callsBefore)
    wrapper.unmount()
  })

  it('fires a browser notification when the clip count increases and notifications are enabled', async () => {
    localStorage.setItem('blink_notif', '1')
    const NotificationMock = vi.fn()
    // @ts-expect-error test stub
    NotificationMock.permission = 'granted'
    vi.stubGlobal('Notification', NotificationMock)
    let total = 10
    mockFetch({ '/api/stats': () => ({ ...STATS, total_count: total }) })
    const wrapper = mountLibrary()
    await flushPromises()
    total = 12
    useRefreshStore().bump()
    await flushPromises()
    expect(NotificationMock).toHaveBeenCalledWith('🎥 2 new Blink clips', expect.any(Object))
    wrapper.unmount()
  })

  it('uses singular "clip" in the notification when exactly one new clip arrived', async () => {
    localStorage.setItem('blink_notif', '1')
    const NotificationMock = vi.fn()
    // @ts-expect-error test stub
    NotificationMock.permission = 'granted'
    vi.stubGlobal('Notification', NotificationMock)
    let total = 10
    mockFetch({ '/api/stats': () => ({ ...STATS, total_count: total }) })
    const wrapper = mountLibrary()
    await flushPromises()
    total = 11
    useRefreshStore().bump()
    await flushPromises()
    expect(NotificationMock).toHaveBeenCalledWith('🎥 1 new Blink clip', expect.any(Object))
    wrapper.unmount()
  })

  it.each([
    { usageBand: 'above 90% (danger)', usedBytes: 95, freeBytes: 5 },
    { usageBand: 'between 70% and 90% (warn)', usedBytes: 80, freeBytes: 20 },
  ])('shows a quota bar for usage $usageBand', async ({ usedBytes, freeBytes }) => {
    mockFetch({
      '/api/stats': {
        ...STATS,
        disk: {
          used_bytes: usedBytes,
          used_mb: usedBytes,
          free_bytes: freeBytes,
          free_gb: 0,
          total_bytes: 100,
          total_gb: 0,
          quota_bytes: 100,
          quota_gb: 0,
        },
      },
    })
    const wrapper = mountLibrary()
    await flushPromises()
    expect(wrapper.findComponent({ name: 'ProgressBar' }).exists()).toBe(true)
    wrapper.unmount()
  })

  it('shows a quota bar at 0% when a quota is configured but nothing has been used yet', async () => {
    mockFetch({
      '/api/stats': {
        ...STATS,
        disk: {
          used_bytes: 0,
          used_mb: 0,
          free_bytes: 100,
          free_gb: 0,
          total_bytes: 100,
          total_gb: 0,
          quota_bytes: 100,
          quota_gb: 0,
        },
      },
    })
    const wrapper = mountLibrary()
    await flushPromises()
    const bar = wrapper.findComponent({ name: 'ProgressBar' })
    expect(bar.exists()).toBe(true)
    expect(bar.props('value')).toBe(0)
    wrapper.unmount()
  })

  it('falls back to 0 MB in the used-storage label when used_mb is missing from the disk stats', async () => {
    mockFetch({
      '/api/stats': {
        ...STATS,
        disk: {
          used_bytes: 0,
          free_bytes: 100,
          free_gb: 0,
          total_bytes: 100,
          total_gb: 0,
          quota_bytes: 0,
          quota_gb: 0,
        },
      },
    })
    const wrapper = mountLibrary()
    await flushPromises()
    expect(wrapper.text()).toContain('0 MB')
    wrapper.unmount()
  })

  it('applies since= filters for today/yesterday/month date ranges', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    for (const label of ['Today', 'Yesterday', 'This month']) {
      const callsBefore = vi.mocked(fetch).mock.calls.length
      await selectOption(wrapper, 'date-range', label)
      await vi.advanceTimersByTimeAsync(400)
      await flushPromises()
      expect(vi.mocked(fetch).mock.calls.length).toBeGreaterThan(callsBefore)
      const lastCall = vi.mocked(fetch).mock.calls.at(-1)?.[0] as string
      expect(lastCall).toContain('since=')
    }
    wrapper.unmount()
  })

  it('starts each date range at a local midnight, also across a month boundary (BCD-61)', async () => {
    // The first of December, shortly after midnight: "7 days ago" is in the
    // previous month, and the clips from that day's first hours must be listed
    // because the This week count (a local midnight too) includes them.
    vi.useFakeTimers({ shouldAdvanceTime: true })
    vi.setSystemTime(new Date(2026, 11, 1, 2, 34, 30))
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    const since = () => {
      const url = lastClipsUrl()
      expect(url).toContain('since=')
      return decodeURIComponent(url.match(/since=([^&]+)/)![1]!)
    }
    expect(since()).toBe(new Date(2026, 10, 24, 0, 0, 0).toISOString())
    for (const [label, expected] of [
      ['Today', new Date(2026, 11, 1)],
      ['Yesterday', new Date(2026, 10, 30)],
      ['This month', new Date(2026, 10, 1)],
    ] as const) {
      await selectOption(wrapper, 'date-range', label)
      await vi.advanceTimersByTimeAsync(400)
      await flushPromises()
      expect(since()).toBe(expected.toISOString())
    }
    wrapper.unmount()
  })

  it('bounds the "Yesterday" filter with both since= and until=, unlike today/month', async () => {
    // Regression test: "Yesterday" previously only set a lower bound
    // (midnight yesterday) with no upper bound, so it actually returned
    // everything from yesterday onward — including today and beyond —
    // instead of just yesterday.
    vi.useFakeTimers({ shouldAdvanceTime: true })
    vi.setSystemTime(new Date('2024-06-15T12:00:00Z'))
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()

    await selectOption(wrapper, 'date-range', 'Yesterday')
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    const yesterdayCall = new URL(vi.mocked(fetch).mock.calls.at(-1)?.[0] as string, 'http://localhost')
    expect(yesterdayCall.searchParams.get('since')).toBeTruthy()
    expect(yesterdayCall.searchParams.get('until')).toBeTruthy()
    const since = new Date(yesterdayCall.searchParams.get('since')!)
    const until = new Date(yesterdayCall.searchParams.get('until')!)
    expect(until.getTime()).toBeGreaterThan(since.getTime())
    // The bound must not extend into today: less than 24h span.
    expect(until.getTime() - since.getTime()).toBeLessThan(24 * 60 * 60 * 1000)

    await selectOption(wrapper, 'date-range', 'Today')
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    const todayCall = new URL(vi.mocked(fetch).mock.calls.at(-1)?.[0] as string, 'http://localhost')
    expect(todayCall.searchParams.get('until')).toBeNull()

    wrapper.unmount()
  })

  it('applies starred/notified/source/tag filters to the clips request', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()

    await wrapper.find('.lib-check input[type="checkbox"]').setValue(true)
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls.at(-1)?.[0] as string).toContain('starred=1')

    await wrapper.find('.lib-check input[type="checkbox"]').setValue(false)
    await wrapper.findAll('.lib-check input[type="checkbox"]')[1].setValue(true)
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls.at(-1)?.[0] as string).toContain('notified=1')

    await wrapper.findAll('.lib-check input[type="checkbox"]')[1].setValue(false)
    await wrapper.findAll('.lib-check input[type="checkbox"]')[2].setValue(true)
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls.at(-1)?.[0] as string).toContain('recognized=1')

    await selectOption(wrapper, 'source-filter', 'Motion (PIR)')
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls.at(-1)?.[0] as string).toContain('source=pir')

    await selectOption(wrapper, 'source-filter', 'Local Storage')
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls.at(-1)?.[0] as string).toContain('source=local_storage')

    await selectOption(wrapper, 'tag-filter', '#delivery')
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls.at(-1)?.[0] as string).toContain('tag=delivery')
    wrapper.unmount()
  })

  it('says nothing when a load that a newer one replaced fails', async () => {
    mockFetch()
    const working = vi.mocked(fetch).getMockImplementation()!
    let failFirst: ((reason: Error) => void) | undefined
    vi.mocked(fetch).mockImplementation((url, opts) => {
      if (failFirst || !String(url).startsWith('/api/clips?')) return working(url, opts)
      return new Promise((_, reject) => {
        failFirst = reject
      })
    })
    const wrapper = mountLibrary()
    await flushPromises()
    useRefreshStore().bump()
    await flushPromises()
    failFirst!(new Error('late'))
    await flushPromises()

    expect(useToastStore().message).not.toBe('Failed to load clips')
    wrapper.unmount()
  })

  it('shows a toast when loading clips fails', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('network down'))),
    )
    await selectOption(wrapper, 'source-filter', 'Liveview')
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    expect(wrapper.text()).toContain('No clips found')
    wrapper.unmount()
  })

  it('shows a toast when loading a picked day fails', async () => {
    mockFetch()
    mountLibrary()
    await flushPromises()
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('network down'))),
    )
    useDateFilterStore().requestDate('2026-01-05')
    await flushPromises()
    expect(useToastStore().message).toBe('Failed to load clips')
  })

  it('bulk delete does nothing when the confirmation is declined', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    await wrapper.find('.clip-open').trigger('click')
    const confirm = useConfirmStore()
    const callsBefore = vi.mocked(fetch).mock.calls.length
    const deleteBtn = wrapper.findAll('button').find((b) => b.text().includes('Delete selected'))!
    const clickPromise = deleteBtn.trigger('click')
    await flushPromises()
    confirm.settle(false)
    await clickPromise
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls).toHaveLength(callsBefore)
    expect(wrapper.find('.clip-card').exists()).toBe(true)
    wrapper.unmount()
  })

  it('opens the clip modal when the clipViewer store requests a clip', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    useClipViewerStore().requestOpen('c1')
    await flushPromises()
    expect(body().find('.modal-bg').classes()).toContain('open')
    wrapper.unmount()
  })

  it('nav does nothing for a clip that is not in the current list', async () => {
    // The Security tab and the AI tab's suspicious feed both open clips
    // here without touching the Library's own filters; stepping from one
    // would otherwise land on index 0 and teleport to the top of the
    // library, which reads as the modal jumping to a random clip.
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    useClipViewerStore().requestOpen('not-in-this-list')
    await flushPromises()

    await wrapper.findComponent(ClipModal).vm.$emit('nav', 1)
    await flushPromises()
    expect(wrapper.findComponent(ClipModal).props('clipId')).toBe('not-in-this-list')
    wrapper.unmount()
  })

  it("moves through an incident's own clips, not the grid's, and plays them on", async () => {
    mockFetch({}, [clip({ id: 'c1' }), clip({ id: 'c2' })])
    const wrapper = mountLibrary()
    await flushPromises()
    useClipViewerStore().requestOpen('x1', null, ['x1', 'x2'], true)
    await flushPromises()
    const modal = wrapper.findComponent(ClipModal)
    expect(modal.props('playThrough')).toBe(true)

    await modal.vm.$emit('nav', 1)
    await flushPromises()
    expect(modal.props('clipId')).toBe('x2')
    // Past the end of the incident there is nothing to move to.
    await modal.vm.$emit('nav', 1)
    expect(modal.props('clipId')).toBe('x2')
    await modal.vm.$emit('nav', -1)
    expect(modal.props('clipId')).toBe('x1')

    await modal.vm.$emit('close')
    expect(modal.props('playThrough')).toBe(false)
    // A card from the grid is browsed in the grid's order again.
    await wrapper.findAll('.clip-open')[0]!.trigger('click')
    await modal.vm.$emit('nav', 1)
    expect(modal.props('clipId')).toBe('c2')
    wrapper.unmount()
  })

  it('stays within the incident when one of its clips is deleted', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    useClipViewerStore().requestOpen('x1', null, ['x1', 'x2', 'x3'])
    await flushPromises()
    const modal = wrapper.findComponent(ClipModal)

    await modal.vm.$emit('deleted', 'x1')
    await flushPromises()
    expect(modal.props('clipId')).toBe('x2')

    await modal.vm.$emit('nav', 1)
    await modal.vm.$emit('deleted', 'x3')
    await flushPromises()
    expect(modal.props('clipId')).toBe('x2')

    await modal.vm.$emit('deleted', 'x2')
    await flushPromises()
    expect(modal.props('clipId')).toBeNull()
    wrapper.unmount()
  })

  it('does not move from a clip that left the playlist', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    useClipViewerStore().requestOpen('x9', null, ['x1'])
    await flushPromises()
    const modal = wrapper.findComponent(ClipModal)

    await modal.vm.$emit('nav', 1)
    expect(modal.props('clipId')).toBe('x9')
    wrapper.unmount()
  })

  it('nav does nothing while no clip is open', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await settle()
    await body().find('.vid-nav-btn:nth-of-type(2)').trigger('click')
    expect(body().find('.modal-bg').classes()).not.toContain('open')
    wrapper.unmount()
  })

  it('deleting the active clip from a multi-clip list advances to the next clip', async () => {
    mockFetch({}, [clip({ id: 'c1' }), clip({ id: 'c2' })])
    const wrapper = mountLibrary()
    await flushPromises()
    await wrapper.find('.clip-open').trigger('click')
    await flushPromises()
    const confirm = useConfirmStore()
    const deleteBtn = body()
      .findAll('button')
      .find((b) => b.text() === '🗑 Delete')!
    const clickPromise = deleteBtn.trigger('click')
    await flushPromises()
    confirm.settle(true)
    await clickPromise
    await flushPromises()
    expect(body().find('.modal-bg').classes()).toContain('open')
    wrapper.unmount()
  })

  it('shows a plain (no danger/warn) quota bar below 70% usage', async () => {
    mockFetch({
      '/api/stats': {
        ...STATS,
        disk: {
          used_bytes: 30,
          used_mb: 30,
          free_bytes: 70,
          free_gb: 0,
          total_bytes: 100,
          total_gb: 0,
          quota_bytes: 100,
          quota_gb: 0,
        },
      },
    })
    const wrapper = mountLibrary()
    await flushPromises()
    expect(wrapper.findComponent({ name: 'ProgressBar' }).exists()).toBe(true)
    wrapper.unmount()
  })

  it('omits since= entirely for the "All time" date range', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await selectOption(wrapper, 'date-range', 'All time')
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    const lastCall = vi.mocked(fetch).mock.calls.at(-1)?.[0] as string
    expect(lastCall).not.toContain('since=')
    wrapper.unmount()
  })

  it('reloads clips with the new sort order when changed', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    const callsBefore = vi.mocked(fetch).mock.calls.length
    await selectOption(wrapper, 'sort-order', '💾 Size')
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls.length).toBeGreaterThan(callsBefore)
    const lastCall = vi.mocked(fetch).mock.calls.at(-1)?.[0] as string
    expect(lastCall).toContain('sort=size')
    wrapper.unmount()
  })

  it('the bulk bar cancel button exits select mode', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await findByText(wrapper, 'Select').trigger('click')
    expect(wrapper.text()).toContain('Selecting…')
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Cancel'))!
      .trigger('click')
    expect(wrapper.text()).not.toContain('Selecting…')
    wrapper.unmount()
  })

  it('shows a toast and keeps the modal open when deleting from the modal fails', async () => {
    mockFetch()
    const wrapper = mountLibrary()
    await flushPromises()
    await wrapper.find('.clip-open').trigger('click')
    await flushPromises()
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('network down'))),
    )
    const confirm = useConfirmStore()
    const deleteBtn = body()
      .findAll('button')
      .find((b) => b.text() === '🗑 Delete')!
    const clickPromise = deleteBtn.trigger('click')
    await flushPromises()
    confirm.settle(true)
    await clickPromise
    await flushPromises()
    expect(body().find('.modal-bg').classes()).toContain('open')
    wrapper.unmount()
  })
})
