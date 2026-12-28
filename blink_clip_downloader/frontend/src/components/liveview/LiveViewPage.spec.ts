import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import SelectButton from 'primevue/selectbutton'

let fakePlayerErrorValue: { message: string } | null = null
const mountedWrappers: Array<ReturnType<typeof mount>> = []

// Video.js 10's live player is <hlsjs-video>, a media element. jsdom has no
// media engine (and treats the tag as a plain element), so what the page calls
// on it is backed by these mocks: `src` records each source assigned.
const fakePlayer = {
  src: vi.fn(),
  play: vi.fn().mockResolvedValue(undefined),
  pause: vi.fn(),
}

// The real elements register themselves with `customElements`; the spec only
// needs the page's own markup.
vi.mock('@videojs/html/live-video/player', () => ({}))
vi.mock('@videojs/html/live-video/skin', () => ({}))
vi.mock('@videojs/html/media/hlsjs-video', () => ({}))

const ELEMENT_DESCRIPTORS = Object.getOwnPropertyDescriptors(HTMLElement.prototype)
const PLAYER_MEMBERS = ['play', 'pause', 'source', 'error'] as const

beforeAll(() => {
  Object.defineProperties(HTMLElement.prototype, {
    play: { configurable: true, value: () => fakePlayer.play() },
    pause: { configurable: true, value: () => fakePlayer.pause() },
    source: { configurable: true, get: () => null, set: (v: unknown) => fakePlayer.src(v) },
    error: { configurable: true, get: () => fakePlayerErrorValue },
  })
})

afterAll(() => {
  for (const name of PLAYER_MEMBERS) {
    if (ELEMENT_DESCRIPTORS[name]) Object.defineProperty(HTMLElement.prototype, name, ELEMENT_DESCRIPTORS[name])
    else delete (HTMLElement.prototype as unknown as Record<string, unknown>)[name]
  }
})

/** Fire a media event on the page's player, as the browser would. */
function fire(name: 'error' | 'playing' | 'loadedmetadata') {
  mountedWrappers.at(-1)!.find('hlsjs-video').element.dispatchEvent(new Event(name))
}

import LiveViewPage from './LiveViewPage.vue'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'
import type { LiveViewStatus } from '../../api/types'

function jsonResponse(body: unknown, ok = true) {
  return {
    ok,
    status: ok ? 200 : 500,
    statusText: 'x',
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(JSON.stringify(body)),
  } as Response
}

const INACTIVE: LiveViewStatus = { active: false }

interface Routes {
  cameras?: string[]
  camerasFail?: boolean
  status?: LiveViewStatus
  startResult?: LiveViewStatus
  startFail?: boolean
}

function routedFetch(routes: Routes) {
  return vi.fn((url: string, opts?: RequestInit) => {
    const method = opts?.method
    if (url === '/api/liveview/cameras') {
      if (routes.camerasFail) return Promise.resolve(jsonResponse({}, false))
      return Promise.resolve(jsonResponse({ cameras: routes.cameras ?? [] }))
    }
    if (url === '/api/liveview/status') {
      return Promise.resolve(jsonResponse(routes.status ?? INACTIVE))
    }
    if (url === '/api/liveview/start' && method === 'POST') {
      if (routes.startFail) return Promise.resolve(jsonResponse({}, false))
      return Promise.resolve(jsonResponse(routes.startResult ?? INACTIVE))
    }
    if (url === '/api/liveview/stop' && method === 'POST') {
      return Promise.resolve(jsonResponse({ stopped: true }))
    }
    if (url === '/api/liveview/heartbeat' && method === 'POST') {
      return Promise.resolve(jsonResponse({ ok: true }))
    }
    return Promise.resolve(jsonResponse({}))
  })
}

function mountPage() {
  const wrapper = mount(LiveViewPage)
  mountedWrappers.push(wrapper)
  return wrapper
}

describe('LiveViewPage', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })
  afterEach(() => {
    for (const wrapper of mountedWrappers.splice(0)) {
      if (wrapper.exists()) wrapper.unmount()
    }
    vi.unstubAllGlobals()
    vi.useRealTimers()
    vi.clearAllMocks()
    fakePlayerErrorValue = null
  })

  it('loads and renders the camera list', async () => {
    vi.stubGlobal('fetch', routedFetch({ cameras: ['Front Door', 'Backyard'] }))
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('Front Door')
    expect(wrapper.text()).toContain('Backyard')
  })

  it('shows an empty state with zero cameras', async () => {
    vi.stubGlobal('fetch', routedFetch({ cameras: [] }))
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('No cameras found')
  })

  it('shows a toast if loading the camera list fails, without crashing', async () => {
    vi.stubGlobal('fetch', routedFetch({ camerasFail: true }))
    const wrapper = mountPage()
    await flushPromises()

    const toast = useToastStore()
    expect(toast.isError).toBe(true)
    expect(toast.message).toContain('Failed to load cameras')
    expect(wrapper.text()).toContain('No cameras found')
  })

  it('adopts an already-active session on mount instead of showing an empty picker', async () => {
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountPage()
    await flushPromises()

    expect(fakePlayer.src).toHaveBeenCalledWith({
      src: '/api/liveview/hls/s1/stream.m3u8',
      type: 'application/vnd.apple.mpegurl',
      preferPlayback: 'mse',
    })
    expect(wrapper.findComponent(SelectButton).props('modelValue')).toBe('Front Door')
  })

  it('unmounting while the initial camera list is still loading skips the adoption check entirely', async () => {
    let resolveCameras!: (v: { cameras: string[] }) => void
    const camerasDeferred = new Promise<{ cameras: string[] }>((resolve) => {
      resolveCameras = resolve
    })
    const fetchMock = vi.fn((url: string) => {
      if (url === '/api/liveview/cameras') return camerasDeferred.then((v) => jsonResponse(v))
      if (url === '/api/liveview/status')
        return Promise.resolve(jsonResponse({ active: true, session_id: 's1', camera: 'Front Door', state: 'live' }))
      return Promise.resolve(jsonResponse({}))
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountPage()
    await flushPromises()

    wrapper.unmount()
    resolveCameras({ cameras: ['Front Door'] })
    await flushPromises()

    // onMounted bailed out on `unmounted` right after the camera list
    // resolved, so it never went on to check for an adoptable session.
    expect(fetchMock.mock.calls.some((c) => c[0] === '/api/liveview/status')).toBe(false)
  })

  it('unmounting while the initial adoption check is in flight does not start timers on the dead instance', async () => {
    vi.useFakeTimers()
    let resolveStatus!: (v: LiveViewStatus) => void
    const deferred = new Promise<LiveViewStatus>((resolve) => {
      resolveStatus = resolve
    })
    const fetchMock = vi.fn((url: string) => {
      if (url === '/api/liveview/cameras') return Promise.resolve(jsonResponse({ cameras: ['Front Door'] }))
      if (url === '/api/liveview/status') return deferred.then((v) => jsonResponse(v))
      return Promise.resolve(jsonResponse({}))
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountPage()
    await flushPromises()

    wrapper.unmount()
    // This session pre-existed us (adoption, not creation) — resolving
    // after teardown must not start a heartbeat for a session we don't
    // own, but also must not call stop, since we didn't create it either.
    resolveStatus({ active: true, session_id: 's1', camera: 'Front Door', state: 'live' })
    await flushPromises()

    expect(fetchMock.mock.calls.find(([url]) => url === '/api/liveview/stop')).toBeFalsy()

    await vi.advanceTimersByTimeAsync(15000)
    await flushPromises()
    expect(fetchMock.mock.calls.find(([url]) => url === '/api/liveview/heartbeat')).toBeFalsy()
  })

  it("asks for hls.js rather than the browser's own HLS player everywhere but Safari", async () => {
    // Chromium ships a built-in HLS player now, so canPlayType() answers
    // "maybe" there. Trusting it handed this live MPEG-TS playlist to that
    // native player, which fails the whole source with
    // MEDIA_ERR_SRC_NOT_SUPPORTED over a stream that was working fine.
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    mountPage()
    await flushPromises()

    expect(fakePlayer.src).toHaveBeenCalledWith({
      src: '/api/liveview/hls/s1/stream.m3u8',
      type: 'application/vnd.apple.mpegurl',
      preferPlayback: 'mse',
    })
  })

  it('leaves Safari to its own HLS player, the only one that works on iOS', async () => {
    const agent = vi
      .spyOn(navigator, 'userAgent', 'get')
      .mockReturnValue(
        'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15',
      )
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    mountPage()
    await flushPromises()

    expect(fakePlayer.src).toHaveBeenCalledWith(expect.objectContaining({ preferPlayback: 'native' }))
    agent.mockRestore()
  })

  it('shows a toast when the player itself reports an error', async () => {
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    mountPage()
    await flushPromises()

    fire('error')
    fire('error')

    const toast = useToastStore()
    expect(toast.isError).toBe(true)
    expect(toast.message).toBe('Live view playback error')
  })

  it('shows a useful fallback when the player does not provide an error message', async () => {
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountPage()
    await flushPromises()

    fakePlayerErrorValue = null
    fire('error')
    await wrapper.vm.$nextTick()

    expect(wrapper.text()).toContain('Live view playback failed. The stream could not be decoded by this browser.')
  })

  it('sources a live session once while it plays, without re-loading the HLS URL', async () => {
    vi.useFakeTimers()
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    mountPage()
    await flushPromises()

    expect(fakePlayer.src).toHaveBeenCalledTimes(1)

    // The HLS tech owns manifest refreshes once a source is playing —
    // reassigning the same URL on every status poll would start a second
    // load loop and can make a healthy Blink session look throttled.
    await vi.advanceTimersByTimeAsync(12000)
    await flushPromises()
    expect(fakePlayer.src).toHaveBeenCalledTimes(1)
  })

  it('retries a failed playback against the same live session, then gives up', async () => {
    // A source the player has errored on is not retried, so without this the
    // first failure would leave a dead player for the rest of the session
    // even though the stream itself recovers a segment or two later.
    vi.useFakeTimers()
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountPage()
    await flushPromises()

    expect(fakePlayer.src).toHaveBeenCalledTimes(1)
    fakePlayerErrorValue = { message: 'The media could not be loaded' }

    for (let attempt = 0; attempt < 3; attempt++) {
      fire('error')
      await wrapper.vm.$nextTick()
      expect(wrapper.text()).toContain('Live view playback failed: The media could not be loaded')
      await vi.advanceTimersByTimeAsync(4000)
      await flushPromises()
      expect(fakePlayer.src).toHaveBeenCalledTimes(attempt + 2)
    }

    // Four failures in a row is the stream's final answer — stop re-loading
    // it and leave the error on screen.
    fire('error')
    await vi.advanceTimersByTimeAsync(12000)
    await flushPromises()
    expect(fakePlayer.src).toHaveBeenCalledTimes(4)
    expect(wrapper.text()).toContain('Live view playback failed: The media could not be loaded')
  })

  it('polls quickly while a session is still starting, then backs off', async () => {
    // A Blink live view runs about 30 seconds, so a 4s poll could spend a
    // tenth of the whole session showing a spinner over a stream that was
    // already playable. Poll fast until it goes live, then settle down.
    vi.useFakeTimers()
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'starting' },
    }
    const fetchMock = routedFetch(routes)
    vi.stubGlobal('fetch', fetchMock)
    mountPage()
    await flushPromises()

    const statusCalls = () => fetchMock.mock.calls.filter((c) => c[0] === '/api/liveview/status').length

    const whileStarting = statusCalls()
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()
    // Four 500ms polls in two seconds, not the single one a 4s interval
    // would have managed.
    expect(statusCalls() - whileStarting).toBeGreaterThanOrEqual(3)
    expect(fakePlayer.src).not.toHaveBeenCalled()

    routes.status = { active: true, session_id: 's1', camera: 'Front Door', state: 'live' }
    await vi.advanceTimersByTimeAsync(600)
    await flushPromises()
    expect(fakePlayer.src).toHaveBeenCalledTimes(1)

    // Now live, it backs off: well under a second's worth of polls in 3s.
    const whileLive = statusCalls()
    await vi.advanceTimersByTimeAsync(3000)
    await flushPromises()
    expect(statusCalls() - whileLive).toBeLessThanOrEqual(1)
  })

  it('stops polling once the server has ended the session', async () => {
    // How a Blink live view normally ends: nobody presses Stop, the server
    // hits the session's idle timeout or hard cap and reports it inactive.
    // The poll chain has to notice, because an inactive status is not
    // `live` and so would otherwise re-arm at the *starting* interval —
    // leaving the tab polling twice a second for as long as it stayed open.
    vi.useFakeTimers()
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    const fetchMock = routedFetch(routes)
    vi.stubGlobal('fetch', fetchMock)
    mountPage()
    await flushPromises()
    await vi.advanceTimersByTimeAsync(600)
    await flushPromises()

    routes.status = INACTIVE
    await vi.advanceTimersByTimeAsync(8000)
    await flushPromises()

    const statusCalls = () => fetchMock.mock.calls.filter((c) => c[0] === '/api/liveview/status').length
    const afterEnd = statusCalls()
    await vi.advanceTimersByTimeAsync(30000)
    await flushPromises()
    expect(statusCalls()).toBe(afterEnd)
  })

  it('clears a playback error once the stream actually plays', async () => {
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountPage()
    await flushPromises()

    fakePlayerErrorValue = { message: 'The media could not be loaded' }
    fire('error')
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('Live view playback failed')

    fire('playing')
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).not.toContain('Live view playback failed')
  })

  it('swallows a rejected play() promise when a live session source is applied (e.g. autoplay blocked)', async () => {
    fakePlayer.play.mockRejectedValueOnce(new Error('NotAllowedError'))
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountPage()
    await flushPromises()
    fire('loadedmetadata')
    await flushPromises()

    expect(fakePlayer.play).toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('undefined')
  })

  it('starts playback once the new source has loaded, not straight after assigning it', async () => {
    // <hlsjs-video> loads a new source a microtask after it is assigned, and
    // that load resets the element: a play() made before it was dropped, and a
    // stream whose first segment does not start at 0 then never started.
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    mountPage()
    await flushPromises()

    expect(fakePlayer.src).toHaveBeenCalledTimes(1)
    expect(fakePlayer.play).not.toHaveBeenCalled()

    fire('loadedmetadata')
    await flushPromises()
    expect(fakePlayer.play).toHaveBeenCalledTimes(1)
  })

  it('does not restart a stopped session when its source finishes loading afterwards', async () => {
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountPage()
    await flushPromises()

    routes.status = INACTIVE
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Stop'))!
      .trigger('click')
    await flushPromises()

    fire('loadedmetadata')
    await flushPromises()
    expect(fakePlayer.play).not.toHaveBeenCalled()
  })

  it("does not play a previous camera's stream when it loads after a switch", async () => {
    const routes: Routes = {
      cameras: ['Front Door', 'Backyard'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountPage()
    await flushPromises()

    routes.startResult = { active: true, session_id: 's2', camera: 'Backyard', state: 'live' }
    await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Backyard')
    await flushPromises()

    // Both sessions' listeners are waiting; one load event is the new source's.
    fire('loadedmetadata')
    await flushPromises()
    expect(fakePlayer.play).toHaveBeenCalledTimes(1)
  })

  it('a failed stop-on-unmount request from onUnmounted is swallowed rather than crashing', async () => {
    const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
      if (url === '/api/liveview/cameras') return Promise.resolve(jsonResponse({ cameras: ['Front Door'] }))
      if (url === '/api/liveview/status')
        return Promise.resolve(jsonResponse({ active: true, session_id: 's1', camera: 'Front Door', state: 'live' }))
      if (url === '/api/liveview/stop' && opts?.method === 'POST') return Promise.reject(new Error('network down'))
      return Promise.resolve(jsonResponse({}))
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountPage()
    await flushPromises()

    wrapper.unmount()
    await flushPromises()

    expect(fetchMock.mock.calls.some((c) => c[0] === '/api/liveview/stop')).toBe(true)
  })

  it('takes a playback error off the page on Stop', async () => {
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountPage()
    await flushPromises()
    fire('error')
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('Live view playback failed')

    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Stop'))!
      .trigger('click')
    await flushPromises()

    expect(wrapper.text()).not.toContain('Live view playback failed')
  })

  it('ignores a playback error that arrives after Stop', async () => {
    // The player can report the stream it was just told to drop; that is not
    // a failure of anything the person is still watching.
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountPage()
    await flushPromises()

    const stopBtn = wrapper.findAll('button').find((b) => b.text().includes('Stop'))
    await stopBtn!.trigger('click')
    await flushPromises()

    fakePlayer.src.mockClear()
    fire('error')
    await flushPromises()
    expect(useToastStore().isError).toBe(false)
    expect(wrapper.text()).not.toContain('Live view playback failed')
    expect(fakePlayer.src).not.toHaveBeenCalled()
  })

  it('selecting a camera starts a session and shows a starting placeholder', async () => {
    let resolveStart!: (v: LiveViewStatus) => void
    const deferred = new Promise<LiveViewStatus>((resolve) => {
      resolveStart = resolve
    })
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/liveview/cameras') return Promise.resolve(jsonResponse({ cameras: ['Front Door'] }))
        if (url === '/api/liveview/status') return Promise.resolve(jsonResponse(INACTIVE))
        if (url === '/api/liveview/start' && opts?.method === 'POST') return deferred.then((v) => jsonResponse(v))
        return Promise.resolve(jsonResponse({}))
      }),
    )
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Front Door')
    await wrapper.vm.$nextTick()

    expect(wrapper.text()).toContain('Starting live view')

    resolveStart({ active: true, session_id: 's1', camera: 'Front Door', state: 'starting' })
    await flushPromises()
  })

  it('keeps the video element hidden while starting, even though the session is already active', async () => {
    const routes: Routes = {
      cameras: ['Front Door'],
      status: INACTIVE,
      startResult: { active: true, session_id: 's1', camera: 'Front Door', state: 'starting' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Front Door')
    await flushPromises()

    expect(wrapper.find('.player-wrap').classes()).toContain('video-hidden')
    expect(fakePlayer.src).not.toHaveBeenCalled()
  })

  it('does not toast a start failure for a selectCamera call that has since been superseded by a newer selection', async () => {
    let rejectStart!: (e: Error) => void
    const deferred = new Promise<LiveViewStatus>((_resolve, reject) => {
      rejectStart = reject
    })
    const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
      if (url === '/api/liveview/cameras') return Promise.resolve(jsonResponse({ cameras: ['Front Door', 'Backyard'] }))
      if (url === '/api/liveview/status') return Promise.resolve(jsonResponse(INACTIVE))
      if (url === '/api/liveview/start' && opts?.method === 'POST') {
        const body = JSON.parse(opts.body as string)
        if (body.camera === 'Front Door') return deferred.then((v) => jsonResponse(v))
        return Promise.resolve(jsonResponse({ active: true, session_id: 's2', camera: 'Backyard', state: 'starting' }))
      }
      if (url === '/api/liveview/stop' && opts?.method === 'POST')
        return Promise.resolve(jsonResponse({ stopped: true }))
      return Promise.resolve(jsonResponse({}))
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Front Door')
    await wrapper.vm.$nextTick()
    await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Backyard')
    await flushPromises()

    rejectStart(new Error('camera offline'))
    await flushPromises()

    const toast = useToastStore()
    expect(toast.visible).toBe(false)
  })

  it('does not toast a stop failure once the component has already been unmounted', async () => {
    let rejectStop!: (e: Error) => void
    const deferred = new Promise<{ stopped: boolean }>((_resolve, reject) => {
      rejectStop = reject
    })
    const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
      if (url === '/api/liveview/cameras') return Promise.resolve(jsonResponse({ cameras: ['Front Door'] }))
      if (url === '/api/liveview/status')
        return Promise.resolve(jsonResponse({ active: true, session_id: 's1', camera: 'Front Door', state: 'live' }))
      if (url === '/api/liveview/stop' && opts?.method === 'POST') return deferred
      return Promise.resolve(jsonResponse({}))
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountPage()
    await flushPromises()

    const stopBtn = wrapper.findAll('button').find((b) => b.text().includes('Stop'))!
    await stopBtn.trigger('click')
    await flushPromises()

    wrapper.unmount()
    rejectStop(new Error('network down'))
    await flushPromises()

    const toast = useToastStore()
    expect(toast.visible).toBe(false)
  })

  it('unmounting while a start request is still in flight stops the session it just created, without leaking a heartbeat timer', async () => {
    vi.useFakeTimers()
    let resolveStart!: (v: LiveViewStatus) => void
    const deferred = new Promise<LiveViewStatus>((resolve) => {
      resolveStart = resolve
    })
    const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
      if (url === '/api/liveview/cameras') return Promise.resolve(jsonResponse({ cameras: ['Front Door'] }))
      if (url === '/api/liveview/status') return Promise.resolve(jsonResponse(INACTIVE))
      if (url === '/api/liveview/start' && opts?.method === 'POST') return deferred.then((v) => jsonResponse(v))
      if (url === '/api/liveview/stop' && opts?.method === 'POST')
        return Promise.resolve(jsonResponse({ stopped: true }))
      return Promise.resolve(jsonResponse({}))
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Front Door')
    await wrapper.vm.$nextTick()

    wrapper.unmount()
    // Nothing to stop yet from onUnmounted's own point of view — the
    // session this component is about to create doesn't exist until the
    // deferred /start response below resolves.
    expect(fetchMock.mock.calls.find(([url]) => url === '/api/liveview/stop')).toBeFalsy()

    resolveStart({ active: true, session_id: 's1', camera: 'Front Door', state: 'starting' })
    await flushPromises()

    const stopCall = fetchMock.mock.calls.find(([url]) => url === '/api/liveview/stop')
    expect(stopCall).toBeTruthy()
    expect(JSON.parse((stopCall![1] as RequestInit).body as string)).toEqual({ session_id: 's1' })

    // Prove there's no orphaned heartbeat timer keeping the session (that
    // we just told the backend to stop) alive in the background.
    await vi.advanceTimersByTimeAsync(15000)
    await flushPromises()
    expect(fetchMock.mock.calls.find(([url]) => url === '/api/liveview/heartbeat')).toBeFalsy()
  })

  // A camera left mid-start and picked again from the reopened tab: the server
  // answers both requests with one session, so the old page must leave it be.
  it.each([
    { next: 'Front Door', stopped: [] as string[], what: 'leaves alone the session a reopened tab joined' },
    { next: 'Backyard', stopped: ['s1'], what: 'stops its session when the reopened tab asked for another camera' },
  ])('a start that lands after the tab was reopened $what', async ({ next, stopped }) => {
    const starts: Array<(v: LiveViewStatus) => void> = []
    const stops: string[] = []
    const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
      if (url === '/api/liveview/cameras') return Promise.resolve(jsonResponse({ cameras: ['Front Door', 'Backyard'] }))
      if (url === '/api/liveview/status') return Promise.resolve(jsonResponse(INACTIVE))
      if (url === '/api/liveview/start')
        return new Promise<LiveViewStatus>((resolve) => starts.push(resolve)).then((v) => jsonResponse(v))
      if (url === '/api/liveview/stop') stops.push(JSON.parse(opts!.body as string).session_id)
      return Promise.resolve(jsonResponse({ stopped: true }))
    })
    vi.stubGlobal('fetch', fetchMock)

    const first = mountPage()
    await flushPromises()
    await first.findComponent(SelectButton).vm.$emit('update:modelValue', 'Front Door')
    first.unmount()

    const reopened = mountPage()
    await flushPromises()
    await reopened.findComponent(SelectButton).vm.$emit('update:modelValue', next)

    starts[0]({ active: true, session_id: 's1', camera: 'Front Door', state: 'starting' })
    await flushPromises()
    expect(stops).toEqual(stopped)
  })

  it('a status poll transitions starting to live and sets the player source', async () => {
    vi.useFakeTimers()
    const routes: Routes = {
      cameras: ['Front Door'],
      status: INACTIVE,
      startResult: { active: true, session_id: 's1', camera: 'Front Door', state: 'starting' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Front Door')
    await flushPromises()
    expect(fakePlayer.src).not.toHaveBeenCalled()

    routes.status = { active: true, session_id: 's1', camera: 'Front Door', state: 'live' }
    await vi.advanceTimersByTimeAsync(4000)
    await flushPromises()

    expect(fakePlayer.src).toHaveBeenCalledWith({
      src: '/api/liveview/hls/s1/stream.m3u8',
      type: 'application/vnd.apple.mpegurl',
      preferPlayback: 'mse',
    })
  })

  it('surfaces an error message reported by the status poll', async () => {
    vi.useFakeTimers()
    const routes: Routes = {
      cameras: ['Front Door'],
      status: INACTIVE,
      startResult: { active: true, session_id: 's1', camera: 'Front Door', state: 'starting' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Front Door')
    await flushPromises()

    routes.status = {
      active: true,
      session_id: 's1',
      camera: 'Front Door',
      state: 'error',
      error: 'ffmpeg exited unexpectedly',
    }
    await vi.advanceTimersByTimeAsync(4000)
    await flushPromises()

    expect(wrapper.text()).toContain('ffmpeg exited unexpectedly')
  })

  describe('a session that has ended with a reason', () => {
    const ENDED: LiveViewStatus = {
      active: true,
      session_id: 's1',
      camera: 'Front Door',
      state: 'error',
      error: 'The live view stream ended.',
    }

    async function mountThenEnd() {
      vi.useFakeTimers()
      const routes: Routes = {
        cameras: ['Front Door'],
        status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
      }
      const fetchMock = routedFetch(routes)
      vi.stubGlobal('fetch', fetchMock)
      const wrapper = mountPage()
      await flushPromises()
      routes.status = ENDED
      await vi.advanceTimersByTimeAsync(4000)
      await flushPromises()
      return { wrapper, routes, fetchMock }
    }

    const calls = (fetchMock: ReturnType<typeof routedFetch>, url: string) =>
      fetchMock.mock.calls.filter((c) => c[0] === url).length

    it('goes back to the picker and stops asking about it', async () => {
      const { wrapper, fetchMock } = await mountThenEnd()
      const polls = calls(fetchMock, '/api/liveview/status')

      await vi.advanceTimersByTimeAsync(30000)
      await flushPromises()

      expect(calls(fetchMock, '/api/liveview/status')).toBe(polls)
      expect(calls(fetchMock, '/api/liveview/heartbeat')).toBe(0)
      expect(wrapper.findComponent(SelectButton).props('modelValue')).toBeNull()
      expect(wrapper.text()).toContain('The live view stream ended.')
      expect(wrapper.text()).toContain('Select a camera above to start watching.')
    })

    it('clears the reason when a camera is picked', async () => {
      const { wrapper, routes } = await mountThenEnd()
      routes.startResult = { active: true, session_id: 's2', camera: 'Front Door', state: 'starting' }
      routes.status = routes.startResult

      await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Front Door')
      await flushPromises()

      expect(wrapper.text()).not.toContain('The live view stream ended.')
    })

    it('shows the reason for one already ended when the tab opens, without polling it', async () => {
      vi.useFakeTimers()
      const fetchMock = routedFetch({ cameras: ['Front Door'], status: { ...ENDED, error: undefined } })
      vi.stubGlobal('fetch', fetchMock)
      const wrapper = mountPage()
      await flushPromises()
      await vi.advanceTimersByTimeAsync(5000)
      await flushPromises()

      expect(wrapper.text()).toContain('Live view stopped unexpectedly.')
      expect(calls(fetchMock, '/api/liveview/status')).toBe(1)
    })
  })

  describe("a session's stream once the session is over", () => {
    // A paused hls.js live source keeps reloading its playlist, which 404s
    // once the session is gone; its final error used to land on the next
    // camera while that one was still starting.
    const LIVE: LiveViewStatus = { active: true, session_id: 's1', camera: 'Front Door', state: 'live' }

    it('is unloaded when Stop is pressed', async () => {
      vi.stubGlobal('fetch', routedFetch({ cameras: ['Front Door'], status: LIVE }))
      const wrapper = mountPage()
      await flushPromises()
      expect(fakePlayer.src).toHaveBeenLastCalledWith(
        expect.objectContaining({ src: '/api/liveview/hls/s1/stream.m3u8' }),
      )

      await wrapper
        .findAll('button')
        .find((b) => b.text().includes('Stop'))!
        .trigger('click')
      await flushPromises()
      expect(fakePlayer.src).toHaveBeenLastCalledWith(null)
    })

    it('is unloaded when the server ends the session', async () => {
      vi.useFakeTimers()
      const routes: Routes = { cameras: ['Front Door'], status: LIVE }
      vi.stubGlobal('fetch', routedFetch(routes))
      mountPage()
      await flushPromises()

      routes.status = INACTIVE
      await vi.advanceTimersByTimeAsync(4000)
      await flushPromises()
      expect(fakePlayer.src).toHaveBeenLastCalledWith(null)
    })

    it('is unloaded before the next camera starts', async () => {
      const routes: Routes = { cameras: ['Front Door', 'Backyard'], status: LIVE }
      vi.stubGlobal(
        'fetch',
        vi.fn((url: string, opts?: RequestInit) => {
          if (url === '/api/liveview/start') return new Promise<Response>(() => {})
          return routedFetch(routes)(url, opts)
        }),
      )
      const wrapper = mountPage()
      await flushPromises()

      await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Backyard')
      await flushPromises()
      expect(fakePlayer.src).toHaveBeenLastCalledWith(null)
    })

    it('cannot report its failure as the next camera failing while that one starts', async () => {
      const routes: Routes = {
        cameras: ['Front Door', 'Backyard'],
        status: LIVE,
        startResult: { active: true, session_id: 's2', camera: 'Backyard', state: 'starting' },
      }
      vi.stubGlobal('fetch', routedFetch(routes))
      const wrapper = mountPage()
      await flushPromises()

      await wrapper
        .findAll('button')
        .find((b) => b.text().includes('Stop'))!
        .trigger('click')
      await flushPromises()
      await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Backyard')
      await flushPromises()
      expect(wrapper.text()).toContain('Starting live view')

      fakePlayerErrorValue = { message: 'This media could not be loaded due to a network or server issue.' }
      fire('error')
      await flushPromises()
      expect(useToastStore().isError).toBe(false)
      expect(wrapper.text()).not.toContain('Live view playback failed')
    })
  })

  describe('a camera switch that fails', () => {
    const OLD: LiveViewStatus = { active: true, session_id: 's1', camera: 'Front Door', state: 'live' }

    /** A live Front Door session whose switch to Backyard fails. *status* answers
     * every status request after the failure. */
    async function failASwitch(status: () => Promise<Response>, start?: () => Promise<Response>) {
      let failed = false
      const fetchMock = vi.fn((url: string) => {
        if (url === '/api/liveview/cameras')
          return Promise.resolve(jsonResponse({ cameras: ['Front Door', 'Backyard'] }))
        if (url === '/api/liveview/status') return failed ? status() : Promise.resolve(jsonResponse(OLD))
        if (url === '/api/liveview/start') {
          failed = true
          return start ? start() : Promise.resolve(jsonResponse({}, false))
        }
        return Promise.resolve(jsonResponse({ ok: true }))
      })
      vi.stubGlobal('fetch', fetchMock)
      vi.useFakeTimers()
      const wrapper = mountPage()
      await flushPromises()
      fakePlayer.src.mockClear()

      wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Backyard')
      await flushPromises()
      const calls = (path: string) => fetchMock.mock.calls.filter((c) => c[0] === path).length
      return { wrapper, calls }
    }

    function expectPickerState(wrapper: ReturnType<typeof mountPage>) {
      expect(wrapper.text()).toContain('Select a camera above to start watching.')
      expect(wrapper.text()).not.toContain('Stop')
      expect(wrapper.find('.player-wrap').classes()).toContain('video-hidden')
      expect(wrapper.findComponent(SelectButton).props('modelValue')).toBeNull()
    }

    it('goes back to the picker when the server has nothing running', async () => {
      const { wrapper, calls } = await failASwitch(() => Promise.resolve(jsonResponse(INACTIVE)))

      expectPickerState(wrapper)
      expect(useToastStore().isError).toBe(true)
      await vi.advanceTimersByTimeAsync(60000)
      expect(calls('/api/liveview/status')).toBe(2)
      expect(calls('/api/liveview/heartbeat')).toBe(0)
    })

    it('shows the old stream again, polled and kept alive, when the request never arrived', async () => {
      const { wrapper, calls } = await failASwitch(
        () => Promise.resolve(jsonResponse(OLD)),
        () => Promise.reject(new TypeError('Failed to fetch')),
      )

      expect(fakePlayer.src).toHaveBeenCalledWith(expect.objectContaining({ src: '/api/liveview/hls/s1/stream.m3u8' }))
      expect(wrapper.find('.player-wrap').classes()).not.toContain('video-hidden')
      expect(wrapper.findComponent(SelectButton).props('modelValue')).toBe('Front Door')
      expect(calls('/api/liveview/heartbeat')).toBe(1)
      await vi.advanceTimersByTimeAsync(15000)
      expect(calls('/api/liveview/heartbeat')).toBe(2)
      expect(calls('/api/liveview/status')).toBeGreaterThan(2)
    })

    it('goes back to the picker when the server cannot be reached at all', async () => {
      const { wrapper } = await failASwitch(() => Promise.reject(new TypeError('Failed to fetch')))

      expectPickerState(wrapper)
    })

    it('leaves Stop in charge when it is pressed while the status is being checked', async () => {
      let answer!: (r: Response) => void
      const { wrapper, calls } = await failASwitch(() => new Promise<Response>((resolve) => (answer = resolve)))

      await wrapper
        .findAll('button')
        .find((b) => b.text().includes('Stop'))!
        .trigger('click')
      answer(jsonResponse(OLD))
      await flushPromises()

      expectPickerState(wrapper)
      expect(fakePlayer.src).not.toHaveBeenCalledWith(expect.objectContaining({ type: expect.any(String) }))
      expect(calls('/api/liveview/heartbeat')).toBe(0)
    })
  })

  describe('the camera picker after a session ends', () => {
    // The picker has no empty choice, so clicking the option that is already
    // selected emits nothing: a camera left selected could not be started again.
    const cameraButton = (wrapper: ReturnType<typeof mount>, name: string) =>
      wrapper.findAll('.camera-toggle [role="button"], .camera-toggle button').find((b) => b.text() === name)!
    const startCalls = (fetchMock: ReturnType<typeof routedFetch>) =>
      fetchMock.mock.calls.filter(([url]) => url === '/api/liveview/start').length

    it('lets the stopped camera be started again', async () => {
      const routes: Routes = {
        cameras: ['Front Door', 'Backyard'],
        startResult: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
      }
      const fetchMock = routedFetch(routes)
      vi.stubGlobal('fetch', fetchMock)
      const wrapper = mountPage()
      await flushPromises()

      await cameraButton(wrapper, 'Front Door').trigger('click')
      await flushPromises()
      expect(startCalls(fetchMock)).toBe(1)

      await wrapper
        .findAll('button')
        .find((b) => b.text().includes('Stop'))!
        .trigger('click')
      await flushPromises()
      expect(wrapper.findComponent(SelectButton).props('modelValue')).toBeNull()

      await cameraButton(wrapper, 'Front Door').trigger('click')
      await flushPromises()
      expect(startCalls(fetchMock)).toBe(2)
    })

    it('lets a camera whose start failed be tried again', async () => {
      const routes: Routes = { cameras: ['Front Door'], startFail: true }
      const fetchMock = routedFetch(routes)
      vi.stubGlobal('fetch', fetchMock)
      const wrapper = mountPage()
      await flushPromises()

      await cameraButton(wrapper, 'Front Door').trigger('click')
      await flushPromises()
      expect(wrapper.findComponent(SelectButton).props('modelValue')).toBeNull()

      await cameraButton(wrapper, 'Front Door').trigger('click')
      await flushPromises()
      expect(startCalls(fetchMock)).toBe(2)
    })

    it('lets the camera be started again once the server has ended its session', async () => {
      vi.useFakeTimers()
      const routes: Routes = {
        cameras: ['Front Door'],
        status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
      }
      const fetchMock = routedFetch(routes)
      vi.stubGlobal('fetch', fetchMock)
      const wrapper = mountPage()
      await flushPromises()
      expect(wrapper.findComponent(SelectButton).props('modelValue')).toBe('Front Door')

      routes.status = INACTIVE
      await vi.advanceTimersByTimeAsync(4000)
      await flushPromises()
      expect(wrapper.findComponent(SelectButton).props('modelValue')).toBeNull()

      await cameraButton(wrapper, 'Front Door').trigger('click')
      await flushPromises()
      expect(startCalls(fetchMock)).toBe(1)
    })
  })

  it('shows a toast when starting a session fails', async () => {
    const routes: Routes = { cameras: ['Front Door'], status: INACTIVE, startFail: true }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Front Door')
    await flushPromises()

    const toast = useToastStore()
    expect(toast.isError).toBe(true)
  })

  it('a status poll still in flight when Stop is pressed cannot resurrect the stream', async () => {
    // The poll is issued before Stop and answers after it, describing a
    // session the server has by then torn down. Acting on that answer
    // re-sources the player from a dead playlist and the stream the user
    // just stopped appears to come back.
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const live: LiveViewStatus = { active: true, session_id: 's1', camera: 'Front Door', state: 'live' }
    let releasePoll: (() => void) | undefined
    let statusCalls = 0
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/liveview/cameras') return Promise.resolve(jsonResponse({ cameras: ['Front Door'] }))
        if (url === '/api/liveview/status') {
          statusCalls += 1
          if (statusCalls === 1) return Promise.resolve(jsonResponse(live))
          return new Promise<Response>((resolve) => {
            releasePoll = () => resolve(jsonResponse(live))
          })
        }
        return Promise.resolve(jsonResponse({ stopped: true }))
      }),
    )
    const wrapper = mountPage()
    await flushPromises()
    expect(wrapper.text()).not.toContain('Select a camera above to start watching')

    vi.advanceTimersByTime(4000)
    await flushPromises()
    expect(releasePoll).toBeDefined()

    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Stop'))!
      .trigger('click')
    await flushPromises()
    fakePlayer.src.mockClear()

    releasePoll?.()
    await flushPromises()
    expect(fakePlayer.src).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Select a camera above to start watching')
  })

  it('Stop calls stopLiveView with the current session id and resets to picker state', async () => {
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    const fetchMock = routedFetch(routes)
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountPage()
    await flushPromises()

    const stopBtn = wrapper.findAll('button').find((b) => b.text().includes('Stop'))
    expect(stopBtn).toBeTruthy()
    await stopBtn!.trigger('click')
    await flushPromises()

    const stopCall = fetchMock.mock.calls.find(([url]) => url === '/api/liveview/stop')
    expect(stopCall).toBeTruthy()
    expect(JSON.parse((stopCall![1] as RequestInit).body as string)).toEqual({ session_id: 's1' })
    expect(wrapper.text()).toContain('Select a camera above to start watching')
    expect(fakePlayer.pause).toHaveBeenCalled()
  })

  it('sends a heartbeat on its own interval while a session is active', async () => {
    vi.useFakeTimers()
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    const fetchMock = routedFetch(routes)
    vi.stubGlobal('fetch', fetchMock)
    mountPage()
    await flushPromises()

    await vi.advanceTimersByTimeAsync(15000)
    await flushPromises()

    const heartbeatCall = fetchMock.mock.calls.find(([url]) => url === '/api/liveview/heartbeat')
    expect(heartbeatCall).toBeTruthy()
    expect(JSON.parse((heartbeatCall![1] as RequestInit).body as string)).toEqual({ session_id: 's1' })
  })

  it('switching cameras while live starts a new session and swaps the player source', async () => {
    const routes: Routes = {
      cameras: ['Front Door', 'Backyard'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountPage()
    await flushPromises()

    routes.startResult = { active: true, session_id: 's2', camera: 'Backyard', state: 'live' }
    await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Backyard')
    await flushPromises()

    expect(fakePlayer.src).toHaveBeenLastCalledWith({
      src: '/api/liveview/hls/s2/stream.m3u8',
      type: 'application/vnd.apple.mpegurl',
      preferPlayback: 'mse',
    })
    expect(wrapper.findComponent(SelectButton).props('modelValue')).toBe('Backyard')
  })

  it('hides the old camera stream while switching cameras, until the new one is live', async () => {
    let resolveStart!: (v: LiveViewStatus) => void
    const deferred = new Promise<LiveViewStatus>((resolve) => {
      resolveStart = resolve
    })
    const routes: Routes = {
      cameras: ['Front Door', 'Backyard'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/liveview/start' && opts?.method === 'POST') return deferred.then((v) => jsonResponse(v))
        return routedFetch(routes)(url, opts)
      }),
    )
    const wrapper = mountPage()
    await flushPromises()
    expect(wrapper.find('.player-wrap').classes()).not.toContain('video-hidden')

    await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Backyard')
    await wrapper.vm.$nextTick()

    // Mid-switch: `status` still reports the old camera as active/live
    // (it hasn't changed yet), but the video must stay hidden rather than
    // keep showing Front Door's stream next to the "starting" placeholder.
    expect(wrapper.find('.player-wrap').classes()).toContain('video-hidden')

    resolveStart({ active: true, session_id: 's2', camera: 'Backyard', state: 'live' })
    await flushPromises()
    expect(wrapper.find('.player-wrap').classes()).not.toContain('video-hidden')
  })

  it('pressing stop while switching cameras resets immediately and stops the new session once it arrives', async () => {
    let resolveStart!: (v: LiveViewStatus) => void
    const deferred = new Promise<LiveViewStatus>((resolve) => {
      resolveStart = resolve
    })
    const routes: Routes = {
      cameras: ['Front Door', 'Backyard'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
      if (url === '/api/liveview/start' && opts?.method === 'POST') return deferred.then((v) => jsonResponse(v))
      return routedFetch(routes)(url, opts)
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Backyard')
    await wrapper.vm.$nextTick()

    const stopBtn = wrapper.findAll('button').find((b) => b.text().includes('Stop'))
    expect(stopBtn).toBeTruthy()
    await stopBtn!.trigger('click')
    await flushPromises()

    // Stop must take effect immediately -- not get stuck showing "Starting
    // live view..." just because a select() it superseded hasn't resolved
    // yet -- and must stop the *old* (Front Door) session right away.
    expect(wrapper.text()).toContain('Select a camera above to start watching')
    const stopCallsSoFar = fetchMock.mock.calls.filter(([url]) => url === '/api/liveview/stop')
    expect(stopCallsSoFar).toHaveLength(1)
    expect(JSON.parse((stopCallsSoFar[0][1] as RequestInit).body as string)).toEqual({ session_id: 's1' })

    resolveStart({ active: true, session_id: 's2', camera: 'Backyard', state: 'live' })
    await flushPromises()

    // The belated Backyard session must also get cleaned up rather than
    // resurrecting the player after Stop was already pressed.
    const stopCalls = fetchMock.mock.calls.filter(([url]) => url === '/api/liveview/stop')
    expect(stopCalls).toHaveLength(2)
    expect(JSON.parse((stopCalls[1][1] as RequestInit).body as string)).toEqual({ session_id: 's2' })
    expect(wrapper.text()).toContain('Select a camera above to start watching')
    // s1 (Front Door) was legitimately sourced back on mount, when it was
    // still live — what must never happen is s2 (Backyard) getting sourced
    // after Stop was pressed.
    expect(fakePlayer.src).not.toHaveBeenCalledWith({
      src: '/api/liveview/hls/s2/stream.m3u8',
      type: 'application/vnd.apple.mpegurl',
      preferPlayback: 'mse',
    })
  })

  it('unmounting stops the active session and the player', async () => {
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    const fetchMock = routedFetch(routes)
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountPage()
    await flushPromises()

    wrapper.unmount()
    await flushPromises()

    const stopCall = fetchMock.mock.calls.find(([url]) => url === '/api/liveview/stop')
    expect(stopCall).toBeTruthy()
    expect(fakePlayer.pause).toHaveBeenCalled()
  })

  it('navigating away and back before the stop request lands does not re-select the stopped camera', async () => {
    // Regression test: onUnmounted's stop call is fire-and-forget (Vue
    // can't block unmount on it), so quickly navigating away and back used
    // to race a fresh mount's own status check against that still-in-flight
    // stop request — the fresh mount could see the old session as still
    // active and re-select its camera moments before the delayed stop
    // finally landed. pendingStop (module-scoped, shared across this
    // component's own mount/unmount cycles) closes that race by making the
    // new mount wait for it first.
    let resolveStop!: (v: { stopped: boolean }) => void
    const stopDeferred = new Promise<{ stopped: boolean }>((resolve) => {
      resolveStop = resolve
    })
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    let statusCallCount = 0
    const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
      if (url === '/api/liveview/status') statusCallCount++
      if (url === '/api/liveview/stop' && opts?.method === 'POST') {
        return stopDeferred.then((v) => jsonResponse(v))
      }
      return routedFetch(routes)(url, opts)
    })
    vi.stubGlobal('fetch', fetchMock)

    const wrapper1 = mountPage()
    await flushPromises()
    expect(statusCallCount).toBe(1) // the initial adoption check

    wrapper1.unmount() // fires the (still-unresolved) stop request

    const wrapper2 = mountPage() // navigated back before it landed
    await flushPromises()

    // wrapper2's own status check must not have run yet — it's waiting on
    // the pending stop — so it can't have adopted (or shown selected) a
    // session that's a moment away from being torn down.
    expect(statusCallCount).toBe(1)
    expect(wrapper2.findComponent(SelectButton).props('modelValue')).toBeNull()

    // The stop now lands for real, and the session is genuinely gone.
    routes.status = { active: false }
    resolveStop({ stopped: true })
    await flushPromises()

    expect(statusCallCount).toBe(2) // wrapper2 proceeded once unblocked
    expect(wrapper2.findComponent(SelectButton).props('modelValue')).toBeNull()

    wrapper2.unmount()
  })

  it('unmounting again while still waiting on a pending stop from a previous mount does not adopt or start timers', async () => {
    vi.useFakeTimers()
    let resolveStop!: (v: { stopped: boolean }) => void
    const stopDeferred = new Promise<{ stopped: boolean }>((resolve) => {
      resolveStop = resolve
    })
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
      if (url === '/api/liveview/stop' && opts?.method === 'POST') {
        return stopDeferred.then((v) => jsonResponse(v))
      }
      return routedFetch(routes)(url, opts)
    })
    vi.stubGlobal('fetch', fetchMock)

    const wrapper1 = mountPage()
    await flushPromises()
    wrapper1.unmount() // pendingStop now set, unresolved

    const wrapper2 = mountPage()
    await flushPromises() // wrapper2's onMounted is now blocked awaiting pendingStop
    wrapper2.unmount() // ...torn down again before that ever resolves

    resolveStop({ stopped: true })
    await flushPromises()

    // Neither adoption nor a heartbeat timer must have started for the
    // now-doubly-dead wrapper2 instance.
    await vi.advanceTimersByTimeAsync(15000)
    await flushPromises()
    expect(fetchMock.mock.calls.find(([url]) => url === '/api/liveview/heartbeat')).toBeFalsy()
  })

  it('unmounting without an active session does not call stop', async () => {
    const routes: Routes = { cameras: ['Front Door'], status: INACTIVE }
    const fetchMock = routedFetch(routes)
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountPage()
    await flushPromises()

    wrapper.unmount()
    await flushPromises()

    const stopCall = fetchMock.mock.calls.find(([url]) => url === '/api/liveview/stop')
    expect(stopCall).toBeFalsy()
    expect(fakePlayer.pause).not.toHaveBeenCalled()
  })

  it('a status poll reporting the session ended resets to picker state', async () => {
    vi.useFakeTimers()
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountPage()
    await flushPromises()

    // Session ended on its own (idle timeout, hard cap, or another tab
    // switching cameras) -- the next status poll must notice and reset.
    routes.status = INACTIVE
    await vi.advanceTimersByTimeAsync(4000)
    await flushPromises()

    expect(wrapper.text()).toContain('Select a camera above to start watching')
    expect(fakePlayer.pause).toHaveBeenCalled()
  })

  it('shows a toast if the stop request itself fails', async () => {
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/liveview/stop') return Promise.resolve(jsonResponse({}, false))
        return routedFetch(routes)(url, opts)
      }),
    )
    const wrapper = mountPage()
    await flushPromises()

    const stopBtn = wrapper.findAll('button').find((b) => b.text().includes('Stop'))
    await stopBtn!.trigger('click')
    await flushPromises()

    const toast = useToastStore()
    expect(toast.isError).toBe(true)
    expect(toast.message).toContain('Failed to stop live view')
  })

  it('falls back to a generic message when start rejects with a non-Error value', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/liveview/cameras') return Promise.resolve(jsonResponse({ cameras: ['Front Door'] }))
        if (url === '/api/liveview/status') return Promise.resolve(jsonResponse(INACTIVE))
        if (url === '/api/liveview/start') return Promise.reject('boom')
        return Promise.resolve(jsonResponse({}))
      }),
    )
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Front Door')
    await flushPromises()

    const toast = useToastStore()
    expect(toast.isError).toBe(true)
    expect(toast.message).toBe('Failed to start live view')
  })

  it('falls back to a generic message when the error status has no error text', async () => {
    vi.useFakeTimers()
    const routes: Routes = {
      cameras: ['Front Door'],
      status: INACTIVE,
      startResult: { active: true, session_id: 's1', camera: 'Front Door', state: 'starting' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Front Door')
    await flushPromises()

    routes.status = { active: true, session_id: 's1', camera: 'Front Door', state: 'error' }
    await vi.advanceTimersByTimeAsync(4000)
    await flushPromises()

    expect(wrapper.text()).toContain('Live view stopped unexpectedly.')
  })

  it('sendHeartbeat is a no-op if the active session has no session id', async () => {
    vi.useFakeTimers()
    // Malformed/defensive case: active with no session_id shouldn't happen
    // from the real backend, but must not crash the heartbeat timer. status
    // must keep reporting active (matching startResult), or the 4s status
    // poll would see "inactive" first and stop the timers before the 15s
    // heartbeat interval ever gets a chance to fire.
    const activeNoId: LiveViewStatus = { active: true, camera: 'Front Door', state: 'starting' }
    const routes: Routes = {
      cameras: ['Front Door'],
      status: activeNoId,
      startResult: activeNoId,
    }
    const fetchMock = routedFetch(routes)
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Front Door')
    await flushPromises()

    await vi.advanceTimersByTimeAsync(15000)
    await flushPromises()

    const heartbeatCall = fetchMock.mock.calls.find(([url]) => url === '/api/liveview/heartbeat')
    expect(heartbeatCall).toBeFalsy()
  })

  it('selecting no camera (SelectButton emitting null) is a no-op', async () => {
    const routes: Routes = { cameras: ['Front Door'], status: INACTIVE }
    const fetchMock = routedFetch(routes)
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', null)
    await flushPromises()

    expect(fetchMock.mock.calls.find(([url]) => url === '/api/liveview/start')).toBeFalsy()
  })

  it('reloads the camera list on a shared refresh tick and clears a stale, inactive selection', async () => {
    const routes: Routes = { cameras: ['Front Door'], status: INACTIVE }
    // The start request stays in flight, so a camera is selected while no
    // session is active yet (a start that comes back inactive unselects it).
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/liveview/start') return new Promise<Response>(() => {})
        return routedFetch(routes)(url, opts)
      }),
    )
    const wrapper = mountPage()
    await flushPromises()
    expect(wrapper.findComponent(SelectButton).props('modelValue')).toBeNull()

    await wrapper.findComponent(SelectButton).vm.$emit('update:modelValue', 'Front Door')
    await flushPromises()
    expect(wrapper.findComponent(SelectButton).props('modelValue')).toBe('Front Door')

    // No active session, so a rename that drops "Front Door" from the list
    // must clear the now-stale picker selection.
    routes.cameras = ['Entryway']
    useRefreshStore().bump()
    await flushPromises()

    expect(wrapper.text()).toContain('Entryway')
    expect(wrapper.findComponent(SelectButton).props('modelValue')).toBeNull()
  })

  it('does not clear the picker selection for an active session when a refresh tick updates the camera list', async () => {
    const routes: Routes = {
      cameras: ['Front Door'],
      status: { active: true, session_id: 's1', camera: 'Front Door', state: 'live' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountPage()
    await flushPromises()
    expect(wrapper.findComponent(SelectButton).props('modelValue')).toBe('Front Door')

    // The active session's own status poll (not this refresh tick) is what
    // follows a rename -- a stale/racing camera-list reload must not blank
    // the picker out from under a stream that's still playing.
    routes.cameras = ['Entryway']
    useRefreshStore().bump()
    await flushPromises()

    expect(wrapper.text()).toContain('Entryway')
    expect(wrapper.findComponent(SelectButton).props('modelValue')).toBe('Front Door')
  })

  it('does not let a stale loadCameras response overwrite a newer camera list', async () => {
    let resolveStale!: (cameras: string[]) => void
    const stale = new Promise<string[]>((resolve) => {
      resolveStale = resolve
    })
    let call = 0
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/liveview/cameras') {
          call++
          if (call === 1) return stale.then((cameras) => jsonResponse({ cameras }))
          return Promise.resolve(jsonResponse({ cameras: ['Entryway'] }))
        }
        if (url === '/api/liveview/status') return Promise.resolve(jsonResponse(INACTIVE))
        return Promise.resolve(jsonResponse({}))
      }),
    )
    const wrapper = mountPage()
    // The mount-time loadCameras() call is in flight (call 1, deferred).
    // A refresh tick fires a second one, which resolves immediately.
    useRefreshStore().bump()
    await flushPromises()
    expect(wrapper.text()).toContain('Entryway')

    // The stale first call resolves last, with a camera list that no
    // longer contains "Entryway" at all.
    resolveStale(['Front Door'])
    await flushPromises()

    expect(wrapper.text()).toContain('Entryway')
    expect(wrapper.text()).not.toContain('Front Door')
  })

  it('does not show a stale loadCameras error after a newer call already succeeded', async () => {
    let rejectStale!: (err: Error) => void
    const stale = new Promise<never>((_resolve, reject) => {
      rejectStale = reject
    })
    let call = 0
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/liveview/cameras') {
          call++
          if (call === 1) return stale
          return Promise.resolve(jsonResponse({ cameras: ['Front Door'] }))
        }
        if (url === '/api/liveview/status') return Promise.resolve(jsonResponse(INACTIVE))
        return Promise.resolve(jsonResponse({}))
      }),
    )
    const wrapper = mountPage()
    useRefreshStore().bump()
    await flushPromises()
    expect(wrapper.text()).toContain('Front Door')

    rejectStale(new Error('network down'))
    await flushPromises()

    expect(wrapper.text()).toContain('Front Door')
    expect(wrapper.text()).not.toContain('Failed to load cameras')
  })
})
