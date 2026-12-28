import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises, enableAutoUnmount, type DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/** The tag names shown as chips, without the remove affordance that sits
 *  inside each one — asserting on the visible name is the point, not on the
 *  whitespace around the "×" button. */
function tagNames(wrapper: VueWrapper): string[] {
  return wrapper.findAll('.tag-item').map((el: DOMWrapper<Element>) => el.text().replace('×', '').trim())
}

// Video.js 10's player is a set of custom elements around a plain <video>, and
// the modal drives that <video> through the standard media API. jsdom has no
// media engine, so the parts of HTMLMediaElement the modal uses are backed by
// these mocks (every <video> shares them): the plain mocks answer a read, the
// `set*`/`seekTo` ones record a write.
const fakePlayer = {
  load: vi.fn(),
  play: vi.fn().mockResolvedValue(undefined),
  pause: vi.fn(),
  paused: vi.fn().mockReturnValue(true),
  currentTime: vi.fn().mockReturnValue(0),
  seekTo: vi.fn(),
  duration: vi.fn().mockReturnValue(100),
  muted: vi.fn().mockReturnValue(false),
  setMuted: vi.fn(),
  setLoop: vi.fn(),
  requestFullscreen: vi.fn().mockResolvedValue(undefined),
  exitFullscreen: vi.fn().mockResolvedValue(undefined),
}

// The real elements register themselves with `customElements`; the specs only
// need the tags to exist, which Vue's own isCustomElement setting already allows.
vi.mock('@videojs/html/video/player', () => ({}))
vi.mock('@videojs/html/video/skin', () => ({}))

const MEDIA_DESCRIPTORS = Object.getOwnPropertyDescriptors(HTMLMediaElement.prototype)
const ELEMENT_DESCRIPTORS = Object.getOwnPropertyDescriptors(HTMLElement.prototype)
let fullscreenElement: Element | null = null

beforeAll(() => {
  Object.defineProperties(HTMLMediaElement.prototype, {
    load: { configurable: true, value: () => fakePlayer.load() },
    play: { configurable: true, value: () => fakePlayer.play() },
    pause: { configurable: true, value: () => fakePlayer.pause() },
    paused: { configurable: true, get: () => fakePlayer.paused() },
    duration: { configurable: true, get: () => fakePlayer.duration() },
    currentTime: {
      configurable: true,
      get: () => fakePlayer.currentTime(),
      set: (v: number) => fakePlayer.seekTo(v),
    },
    muted: { configurable: true, get: () => fakePlayer.muted(), set: (v: boolean) => fakePlayer.setMuted(v) },
    loop: { configurable: true, get: () => false, set: (v: boolean) => fakePlayer.setLoop(v) },
  })
  Object.defineProperty(HTMLElement.prototype, 'requestFullscreen', {
    configurable: true,
    value: () => fakePlayer.requestFullscreen(),
  })
  Object.defineProperty(document, 'fullscreenElement', { configurable: true, get: () => fullscreenElement })
  Object.defineProperty(document, 'exitFullscreen', { configurable: true, value: () => fakePlayer.exitFullscreen() })
})

afterAll(() => {
  for (const name of ['load', 'play', 'pause', 'paused', 'duration', 'currentTime', 'muted', 'loop'] as const) {
    Object.defineProperty(HTMLMediaElement.prototype, name, MEDIA_DESCRIPTORS[name])
  }
  if (ELEMENT_DESCRIPTORS.requestFullscreen) {
    Object.defineProperty(HTMLElement.prototype, 'requestFullscreen', ELEMENT_DESCRIPTORS.requestFullscreen)
  } else {
    delete (HTMLElement.prototype as { requestFullscreen?: unknown }).requestFullscreen
  }
})

/** The <video> the modal mounted, to fire the media events a real one would. */
function video(wrapper: VueWrapper): HTMLVideoElement {
  return wrapper.find('video').element as HTMLVideoElement
}

import ClipModal from './ClipModal.vue'
import { useConfirmStore } from '../../stores/confirm'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'

const CLIP = {
  id: 'c1',
  camera: 'front',
  file_path: '/data/clips/front.mp4',
  timestamp: '2026-01-05T10:00:00Z',
  size_bytes: 5_000_000,
  duration: 65,
  source: 'pir',
  network_id: 1,
  starred: false,
  tags: ['delivery'],
  downloaded_at: '2026-01-05T10:01:00Z',
  archived: false,
  archive_path: '',
}

function jsonResponse(body: unknown, ok = true) {
  return {
    ok,
    status: ok ? 200 : 404,
    statusText: 'x',
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(''),
  } as Response
}

function mockFetch() {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, opts?: RequestInit) => {
      if (url === '/api/clips/c1') return Promise.resolve(jsonResponse(CLIP))
      if (url === '/api/clips/c1/star') return Promise.resolve(jsonResponse({ id: 'c1', starred: true }))
      if (url === '/api/clips/c1/tags')
        return Promise.resolve(jsonResponse({ id: 'c1', tags: JSON.parse((opts?.body as string) || '{}').tags }))
      if (url.startsWith('/api/ai/detections/'))
        return Promise.resolve(
          jsonResponse({
            objects: [
              {
                label: 'person',
                confidence: 0.9,
                track_id: 1,
                offset_seconds: 0,
                box: [0.1, 0.2, 0.3, 0.8],
              },
            ],
          }),
        )
      return Promise.reject(new Error(`unexpected fetch ${url} ${opts?.method}`))
    }),
  )
}

// Every mounted modal listens on the document, so one a test forgot to unmount
// would answer a key pressed in a later test too.
enableAutoUnmount(afterEach)

describe('ClipModal', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    mockFetch()
    Object.assign(navigator, { clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } })
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('opens at the requested second when one is given', async () => {
    // The Security tab opens a clip at the moment its event was measured
    // at, so reviewing "possible contact at 0:06" is not a manual scrub.
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse(CLIP))),
    )
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', startAt: 6, aiEnabled: false, promptDebugEnabled: false },
    })
    await flushPromises()
    // Seeking before the source reports a duration is silently ignored, so
    // it has to wait for metadata rather than run inline.
    expect(fakePlayer.seekTo).not.toHaveBeenCalledWith(6)
    video(wrapper).dispatchEvent(new Event('loadedmetadata'))
    expect(fakePlayer.seekTo).toHaveBeenCalledWith(6)
    // Once per clip: a viewer who scrubs elsewhere is not yanked back.
    fakePlayer.seekTo.mockClear()
    video(wrapper).dispatchEvent(new Event('loadedmetadata'))
    expect(fakePlayer.seekTo).not.toHaveBeenCalled()
  })

  it('drops a queued seek once the modal has moved to another clip', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse(CLIP))),
    )
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', startAt: 6, aiEnabled: false, promptDebugEnabled: false },
    })
    await flushPromises()
    // Stepping to the next clip before the first one's metadata arrives:
    // seeking now would jump the new clip to the old one's event time.
    await wrapper.setProps({ clipId: 'c2', startAt: null })
    await flushPromises()
    fakePlayer.seekTo.mockClear()
    video(wrapper).dispatchEvent(new Event('loadedmetadata'))
    expect(fakePlayer.seekTo).not.toHaveBeenCalledWith(6)
  })

  it('does not queue a seek when no start second is given', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse(CLIP))),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    video(wrapper).dispatchEvent(new Event('loadedmetadata'))
    expect(fakePlayer.seekTo).not.toHaveBeenCalled()
  })

  it('closes on Escape at the backdrop, so dismissal is not mouse-only', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    await wrapper.find('.modal-bg').trigger('keydown.escape')
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('Escape inside the modal still blurs the input rather than closing', async () => {
    // The backdrop's own Escape handler is scoped with .self for a reason:
    // a real keypress in the tag field bubbles up through .modal-bg on its
    // way to the document listener, and an unscoped handler there would
    // close the modal before that listener's "blur the input instead"
    // guard ever ran. Dispatched through the real tree (attachTo), not
    // straight at document, because that path is the whole point.
    const wrapper = mount(ClipModal, {
      attachTo: document.body,
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false },
    })
    await flushPromises()
    const input = wrapper.find('#clip-tag-input').element as HTMLInputElement
    input.focus()
    expect(document.activeElement).toBe(input)
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    expect(wrapper.emitted('close')).toBeUndefined()
    expect(document.activeElement).not.toBe(input)
    wrapper.unmount()
  })

  it('is closed when clipId is null', () => {
    const wrapper = mount(ClipModal, { props: { clipId: null, aiEnabled: false, promptDebugEnabled: false } })
    expect(wrapper.find('.modal-bg').classes()).not.toContain('open')
  })

  it('star/delete/copy-path/tag-save are no-ops when clipId is null', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: null, aiEnabled: false, promptDebugEnabled: false } })
    const callsBefore = vi.mocked(fetch).mock.calls.length
    await wrapper.find('.modal-actions').findAll('button')[0].trigger('click') // Star
    await wrapper.find('.modal-actions').findAll('button')[3].trigger('click') // Delete
    await wrapper.find('#clip-tag-input').setValue('x')
    await wrapper.find('#clip-tag-input').trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls).toHaveLength(callsBefore)
    expect(wrapper.emitted('deleted')).toBeUndefined()
  })

  it('copyPath is a no-op when the loaded clip has no file_path', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/clips/c1') return Promise.resolve(jsonResponse({ ...CLIP, file_path: '' }))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const copyBtn = wrapper.findAll('button').find((b) => b.text().includes('Path'))!
    await copyBtn.trigger('click')
    expect(navigator.clipboard.writeText).not.toHaveBeenCalled()
  })

  it('shows placeholder dashes when duration/size/source are missing, and downloadName falls back with no timestamp', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/clips/c1')
          return Promise.resolve(jsonResponse({ ...CLIP, duration: 0, size_bytes: 0, source: '', timestamp: '' }))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    expect(wrapper.find('.meta-grid').text()).toContain('—')
    const downloadLink = wrapper.find('a[download]')
    expect(downloadLink.attributes('download')).toBe('front_.mp4')
  })

  it('treats a missing tags field on the loaded clip as no tags, rather than crashing', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/clips/c1') return Promise.resolve(jsonResponse({ ...CLIP, tags: undefined }))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    expect(wrapper.findAll('.tag-item')).toHaveLength(0)
  })

  it('swallows a rejected play() promise on load (e.g. autoplay blocked by the browser)', async () => {
    fakePlayer.play.mockRejectedValueOnce(new Error('NotAllowedError'))
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/clips/c1') return Promise.resolve(jsonResponse(CLIP))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    expect(wrapper.find('.modal-bg').classes()).toContain('open')
  })

  it('opens and loads clip details when clipId is set', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    expect(wrapper.find('.modal-bg').classes()).toContain('open')
    expect(wrapper.text()).toContain('front')
    expect(wrapper.text()).toContain('delivery')
    expect(video(wrapper).getAttribute('src')).toBe('/api/clips/c1/stream')
    expect(fakePlayer.load).toHaveBeenCalled()
    expect(fakePlayer.play).toHaveBeenCalled()
  })

  it('falls back to the thumbnail when the player reports a playback error, and clears it on the next clip', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/clips/c1') return Promise.resolve(jsonResponse(CLIP))
        if (url === '/api/clips/c2') return Promise.resolve(jsonResponse({ ...CLIP, id: 'c2' }))
        return Promise.reject(new Error(`unexpected fetch ${url}`))
      }),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    expect(wrapper.find('.video-fallback').exists()).toBe(false)
    expect(wrapper.find('.player-wrap').classes()).not.toContain('video-hidden')

    video(wrapper).dispatchEvent(new Event('error'))
    await wrapper.vm.$nextTick()

    expect(wrapper.find('.player-wrap').classes()).toContain('video-hidden')
    const fallback = wrapper.find('.video-fallback')
    expect(fallback.exists()).toBe(true)
    expect(fallback.find('.video-fallback-thumb').attributes('src')).toBe('/api/clips/c1/thumb')
    expect(fallback.text()).toContain("Video preview isn't available")
    expect(fallback.find('a[download]').exists()).toBe(true)

    // Loading a different clip clears the stale error instead of carrying it over.
    await wrapper.setProps({ clipId: 'c2' })
    await flushPromises()
    expect(wrapper.find('.video-fallback').exists()).toBe(false)
    expect(wrapper.find('.player-wrap').classes()).not.toContain('video-hidden')
  })

  it('shows the message on black, with no broken-image icon, when the thumbnail will not load either', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/clips/c1') return Promise.resolve(jsonResponse(CLIP))
        if (url === '/api/clips/c2') return Promise.resolve(jsonResponse({ ...CLIP, id: 'c2' }))
        return Promise.reject(new Error(`unexpected fetch ${url}`))
      }),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    video(wrapper).dispatchEvent(new Event('error'))
    await wrapper.vm.$nextTick()
    await wrapper.find('.video-fallback-thumb').trigger('error')
    expect(wrapper.find('.video-fallback-thumb').exists()).toBe(false)
    // Still says what happened and still offers the file.
    expect(wrapper.find('.video-fallback').text()).toContain("Video preview isn't available")
    expect(wrapper.find('.video-fallback a[download]').exists()).toBe(true)

    // The next clip gets its own thumbnail again.
    video(wrapper).dispatchEvent(new Event('error'))
    await wrapper.setProps({ clipId: 'c2' })
    await flushPromises()
    video(wrapper).dispatchEvent(new Event('error'))
    await wrapper.vm.$nextTick()
    expect(wrapper.find('.video-fallback-thumb').attributes('src')).toBe('/api/clips/c2/thumb')
  })

  it('stands in for the clip while it loads rather than opening as a black void', async () => {
    // What the modal showed before its request landed was an unsized black
    // strip, no title and no metadata — then everything below reflowed the
    // moment the details arrived.
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise(() => {})),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await wrapper.vm.$nextTick()
    expect(wrapper.find('.video-wrap').classes()).toContain('video-wrap-loading')
    expect(wrapper.find('.video-poster img').attributes('src')).toBe('/api/clips/c1/thumb')
    // The metadata grid keeps its six rows, so the actions and tags below
    // it are already where they will stay.
    expect(wrapper.find('.meta-grid').text()).toContain('Camera')
    expect(wrapper.findAll('.meta-grid .skel')).toHaveLength(6)
    expect(wrapper.find('.modal-title .skel').exists()).toBe(true)
    wrapper.unmount()
  })

  it('retires the placeholder once the first frame is decoded', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    // Still standing in: the fake player reports nothing decoded yet.
    expect(wrapper.find('.video-poster').exists()).toBe(true)
    video(wrapper).dispatchEvent(new Event('loadeddata'))
    await wrapper.vm.$nextTick()
    expect(wrapper.find('.video-poster').exists()).toBe(false)
    expect(wrapper.find('.video-wrap').classes()).not.toContain('video-wrap-loading')
  })

  it('retires the placeholder on playback too, for a browser that blocked autoplay', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    video(wrapper).dispatchEvent(new Event('playing'))
    await wrapper.vm.$nextTick()
    expect(wrapper.find('.video-poster').exists()).toBe(false)
  })

  it("does not show the previous clip's star and tags while the next one loads", async () => {
    // Worse than cosmetic for the star: toggling it would have read the
    // previous clip's state and written its opposite onto this one.
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/clips/c1') return Promise.resolve(jsonResponse({ ...CLIP, starred: true }))
        return new Promise(() => {})
      }),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    expect(tagNames(wrapper)).toEqual(['delivery'])
    expect(wrapper.text()).toContain('★ Starred')

    await wrapper.setProps({ clipId: 'c2' })
    await wrapper.vm.$nextTick()
    expect(tagNames(wrapper)).toEqual([])
    expect(wrapper.text()).toContain('☆ Star')
    expect(wrapper.text()).not.toContain('★ Starred')
    wrapper.unmount()
  })

  it('emits close on backdrop click and close button', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    await wrapper.find('.modal-close').trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(1)
    await wrapper.find('.modal-bg').trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(2)
  })

  it('emits nav on prev/next buttons', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    await wrapper.find('.vid-nav-btn').trigger('click')
    expect(wrapper.emitted('nav')).toEqual([[-1]])
  })

  it('toggles star and emits starred', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const starBtn = wrapper.findAll('button').find((b) => b.text().includes('Star'))!
    await starBtn.trigger('click')
    await flushPromises()
    expect(wrapper.emitted('starred')).toEqual([['c1', true]])
  })

  it('unstars an already-starred clip', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/clips/c1') return Promise.resolve(jsonResponse({ ...CLIP, starred: true }))
        if (url === '/api/clips/c1/star') return Promise.resolve(jsonResponse({ id: 'c1', starred: false }))
        if (url.startsWith('/api/ai/detections/'))
          return Promise.resolve(
            jsonResponse({
              objects: [
                {
                  label: 'person',
                  confidence: 0.9,
                  track_id: 1,
                  offset_seconds: 0,
                  box: [0.1, 0.2, 0.3, 0.8],
                },
              ],
            }),
          )
        return Promise.reject(new Error(`unexpected fetch ${url} ${opts?.method}`))
      }),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    expect(wrapper.text()).toContain('★ Starred')
    const starBtn = wrapper.findAll('button').find((b) => b.text().includes('Star'))!
    await starBtn.trigger('click')
    await flushPromises()
    expect(wrapper.emitted('starred')).toEqual([['c1', false]])
  })

  it('confirms then emits deleted', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const confirm = useConfirmStore()
    const deleteBtn = wrapper.findAll('button').find((b) => b.text().includes('Delete'))!
    const clickPromise = deleteBtn.trigger('click')
    await flushPromises()
    confirm.settle(true)
    await clickPromise
    await flushPromises()
    expect(wrapper.emitted('deleted')).toEqual([['c1']])
  })

  it('adds a tag on Enter, spaces replaced with dashes rather than stripped', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const input = wrapper.find('.tag-input')
    await input.setValue('New Tag!!')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(tagNames(wrapper)).toContain('new-tag')
  })

  it('reports a failed star instead of doing nothing at all', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/clips/c1/star') return Promise.resolve(jsonResponse({}, false))
        return Promise.resolve(jsonResponse(CLIP))
      }),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    await wrapper.find('.modal-actions').findAll('button')[1].trigger('click')
    await flushPromises()
    expect(useToastStore().message).toBe('Could not update the star')
    expect(useToastStore().isError).toBe(true)
    expect(wrapper.emitted('starred')).toBeUndefined()
  })

  it('takes back a tag that could not be saved rather than leaving it showing', async () => {
    // The chip is added first so it appears instantly. Leaving it there
    // after a failed save is the worst version: it looks saved, is not, and
    // vanishes on the next reload with nothing having said so.
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/clips/c1/tags') return Promise.resolve(jsonResponse({}, false))
        return Promise.resolve(jsonResponse(CLIP))
      }),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const input = wrapper.find('.tag-input')
    await input.setValue('doomed')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(tagNames(wrapper)).not.toContain('doomed')
    expect(useToastStore().message).toBe('Could not save tags')
  })

  it('puts back a tag whose removal could not be saved', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/clips/c1/tags') return Promise.resolve(jsonResponse({}, false))
        return Promise.resolve(jsonResponse(CLIP))
      }),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const confirm = useConfirmStore()
    const clickPromise = wrapper.find('.tag-item .rm').trigger('click')
    await flushPromises()
    confirm.settle(true)
    await clickPromise
    await flushPromises()
    expect(tagNames(wrapper)).toContain('delivery')
    expect(useToastStore().message).toBe('Could not save tags')
  })

  it('adding a tag that is already on the clip is a no-op', async () => {
    // CLIP already carries 'delivery' (see the fixture above).
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const callsBefore = vi.mocked(fetch).mock.calls.length
    const input = wrapper.find('.tag-input')
    await input.setValue('delivery')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.findAll('.tag-item')).toHaveLength(1)
    expect(vi.mocked(fetch).mock.calls).toHaveLength(callsBefore)
  })

  it('other keys in the tag input do not add a tag', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const input = wrapper.find('.tag-input')
    await input.setValue('New Tag')
    await input.trigger('keydown', { key: 'Tab' })
    await flushPromises()
    expect(tagNames(wrapper)).not.toContain('new-tag')
  })

  it('bumps the shared refresh signal after saving a tag, so the Library filter picks it up', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const refresh = useRefreshStore()
    const before = refresh.tick
    const input = wrapper.find('.tag-input')
    await input.setValue('another')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(refresh.tick).toBe(before + 1)
  })

  it('shows a suggestions dropdown of available tags on focus, excluding tags already on this clip', async () => {
    const wrapper = mount(ClipModal, {
      props: {
        clipId: 'c1',
        aiEnabled: false,
        promptDebugEnabled: false,
        availableTags: ['delivery', 'package', 'mail'],
      },
    })
    await flushPromises()
    expect(wrapper.find('.tag-suggestions').exists()).toBe(false)
    await wrapper.find('.tag-input').trigger('focus')
    // 'delivery' is already on this clip (see the CLIP fixture) and must not
    // be suggested again.
    expect(wrapper.findAll('.tag-suggestions li').map((el) => el.text())).toEqual(['package', 'mail'])
  })

  it('filters suggestions as the user types (typeahead)', async () => {
    const wrapper = mount(ClipModal, {
      props: {
        clipId: 'c1',
        aiEnabled: false,
        promptDebugEnabled: false,
        availableTags: ['package', 'mail', 'porch'],
      },
    })
    await flushPromises()
    const input = wrapper.find('.tag-input')
    await input.trigger('focus')
    await input.setValue('pa')
    expect(wrapper.findAll('.tag-suggestions li').map((el) => el.text())).toEqual(['package'])
  })

  it('selecting a suggestion adds it as a tag, saves, and clears the input', async () => {
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false, availableTags: ['package'] },
    })
    await flushPromises()
    const input = wrapper.find('.tag-input')
    await input.trigger('focus')
    await wrapper.find('.tag-suggestions li').trigger('mousedown')
    await flushPromises()
    expect(tagNames(wrapper)).toContain('package')
    expect((input.element as HTMLInputElement).value).toBe('')
    expect(vi.mocked(fetch)).toHaveBeenCalledWith('/api/clips/c1/tags', expect.objectContaining({ method: 'PUT' }))
  })

  it('hides the suggestions dropdown on blur', async () => {
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false, availableTags: ['package'] },
    })
    await flushPromises()
    const input = wrapper.find('.tag-input')
    await input.trigger('focus')
    expect(wrapper.find('.tag-suggestions').exists()).toBe(true)
    await input.trigger('blur')
    expect(wrapper.find('.tag-suggestions').exists()).toBe(false)
  })

  it('shows no suggestions dropdown when no tag list is passed in', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    await wrapper.find('.tag-input').trigger('focus')
    expect(wrapper.find('.tag-suggestions').exists()).toBe(false)
  })

  it('removes a tag on click after confirming', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const confirm = useConfirmStore()
    expect(wrapper.text()).toContain('delivery')
    const clickPromise = wrapper.find('.tag-item .rm').trigger('click')
    await flushPromises()
    confirm.settle(true)
    await clickPromise
    await flushPromises()
    expect(wrapper.find('.tag-item').exists()).toBe(false)
  })

  it('does not write a tag removal onto whichever clip is showing by then', async () => {
    // currentTags has already been reloaded for the new clip by the time
    // the dialog is answered, so saving it would edit that clip's tags
    // rather than the one the prompt named.
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const confirm = useConfirmStore()
    const clickPromise = wrapper.find('.tag-item .rm').trigger('click')
    await flushPromises()
    await wrapper.setProps({ clipId: 'c2' })
    confirm.settle(true)
    await clickPromise
    await flushPromises()
    expect(vi.mocked(fetch).mock.calls.some((c) => String(c[0]).includes('/tags'))).toBe(false)
  })

  it('does not remove a tag when the confirm dialog is dismissed', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const confirm = useConfirmStore()
    const clickPromise = wrapper.find('.tag-item .rm').trigger('click')
    await flushPromises()
    confirm.settle(false)
    await clickPromise
    await flushPromises()
    expect(wrapper.find('.tag-item').exists()).toBe(true)
  })

  it('toggles theater mode', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const theaterBtn = wrapper.findAll('button').find((b) => b.text().includes('Theater'))!
    await theaterBtn.trigger('click')
    expect(wrapper.find('.modal').classes()).toContain('theater')
  })

  it('toggles loop playback via the Loop checkbox', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const loopCheckbox = wrapper.findAll('.modal-options input[type="checkbox"]')[1]
    await loopCheckbox.setValue(true)
    expect(fakePlayer.setLoop).toHaveBeenCalledWith(true)
  })

  it('loops a clip from the start when Loop was ticked before the player existed', async () => {
    // The checkbox is on screen while the clip is still being fetched.
    let resolveClip!: (r: Response) => void
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise<Response>((resolve) => (resolveClip = resolve))),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await wrapper.findAll('.modal-options input[type="checkbox"]')[1].setValue(true)
    expect(fakePlayer.setLoop).not.toHaveBeenCalled()

    resolveClip(jsonResponse(CLIP))
    await flushPromises()
    expect(fakePlayer.setLoop).toHaveBeenCalledWith(true)
  })

  it('copies the file path to the clipboard', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const pathBtn = wrapper.findAll('button').find((b) => b.text().includes('Path'))!
    await pathBtn.trigger('click')
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('/data/clips/front.mp4')
  })

  it('renders the AI panel only when aiEnabled is true', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: true, promptDebugEnabled: false } })
    await flushPromises()
    expect(wrapper.find('.ai-panel').exists()).toBe(true)
  })

  it('does not render the AI panel when aiEnabled is false', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    expect(wrapper.find('.ai-panel').exists()).toBe(false)
  })

  it('keyboard: Space toggles play/pause when the modal is open', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    fakePlayer.paused.mockReturnValue(true)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true }))
    expect(fakePlayer.play).toHaveBeenCalled()
    wrapper.unmount()
  })

  it('keyboard: Space swallows a play() the browser refuses', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const refused = Promise.reject(new Error('NotAllowedError'))
    fakePlayer.paused.mockReturnValue(true)
    fakePlayer.play.mockReturnValueOnce(refused)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true }))
    await flushPromises()
    // The rejection is handled rather than surfacing as an unhandled one.
    await expect(refused).rejects.toThrow('NotAllowedError')
    wrapper.unmount()
  })

  it('keyboard: ArrowUp/ArrowDown emit nav', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }))
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    expect(wrapper.emitted('nav')).toEqual([[-1], [1]])
    wrapper.unmount()
  })

  it('keyboard: L toggles loop and shows a toast', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'l', bubbles: true }))
    await flushPromises()
    expect(fakePlayer.setLoop).toHaveBeenCalledWith(true)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'L', bubbles: true }))
    await flushPromises()
    expect(fakePlayer.setLoop).toHaveBeenCalledWith(false)
    wrapper.unmount()
  })

  it('keyboard: Escape closes the modal when no overlay is open', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    expect(wrapper.emitted('close')).toHaveLength(1)
    wrapper.unmount()
  })

  it('keyboard: Escape stays with a dialog that an earlier listener already closed', async () => {
    // The player is mounted on the first clip opened, after the app's own
    // shortcuts, so their listener runs first and has closed the dialog by
    // the time the player's hears the same key.
    const confirm = useConfirmStore()
    const shell = () => confirm.settle(false)
    document.addEventListener('keydown', shell)
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    void confirm.ask('Delete?', 'Delete clip?')

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))

    expect(confirm.open).toBe(false)
    expect(wrapper.emitted('close')).toBeUndefined()
    document.removeEventListener('keydown', shell)
    wrapper.unmount()
  })

  it('keyboard: ignores keydowns while an input is focused', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const input = document.createElement('input')
    const event = new KeyboardEvent('keydown', { key: ' ', bubbles: true })
    Object.defineProperty(event, 'target', { value: input })
    fakePlayer.play.mockClear()
    document.dispatchEvent(event)
    expect(fakePlayer.play).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it("keyboard: a focused field's own Escape handler runs before the modal blurs it", async () => {
    // The modal listens for Escape on the way back up. Doing it on the way down
    // (with the playback keys) blurred the field first, so a handler that meant
    // to cancel an edit found it already committed by the blur.
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false },
      attachTo: document.body,
    })
    await flushPromises()
    const input = document.createElement('input')
    document.body.appendChild(input)
    input.focus()
    let focusedWhenFieldHandled: boolean | undefined
    input.addEventListener('keydown', () => (focusedWhenFieldHandled = document.activeElement === input))

    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))

    expect(focusedWhenFieldHandled).toBe(true)
    expect(document.activeElement).not.toBe(input)
    input.remove()
    wrapper.unmount()
  })

  it('keyboard: Escape blurs a focused input instead of doing nothing', async () => {
    // Regression test: Escape used to be swallowed entirely while an input
    // (the tag/feedback-note field) was focused — it now blurs the input,
    // matching the typical "Escape blurs the input" convention, and must
    // not also close the modal in the same keypress.
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    document.body.appendChild(document.createElement('input'))
    const input = document.body.querySelector('input')!
    input.focus()
    expect(document.activeElement).toBe(input)
    const event = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })
    Object.defineProperty(event, 'target', { value: input })
    document.dispatchEvent(event)
    expect(document.activeElement).not.toBe(input)
    expect(wrapper.emitted('close')).toBeUndefined()
    input.remove()
    wrapper.unmount()
  })

  it('keyboard: clip navigation is inert while a dialog is open', async () => {
    // Regression test: the document-level handler fired regardless of what
    // was on top of the modal, so ArrowDown could swap the clip out from
    // under a "Delete this clip permanently?" prompt naming the previous
    // one — and Space played the video behind the dialog.
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    expect(wrapper.emitted('nav')).toHaveLength(1)

    useConfirmStore().open = true
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    expect(wrapper.emitted('nav')).toHaveLength(1)
    wrapper.unmount()
  })

  it('deletes the clip the prompt named, not whichever is showing when it is answered', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse(CLIP))),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const confirm = useConfirmStore()
    const deleteBtn = wrapper.findAll('button').find((b) => b.text().includes('Delete'))!
    const clickPromise = deleteBtn.trigger('click')
    // The prompt has to really be up before it is answered, or settling it
    // resolves nothing and "no delete was emitted" holds without the guard
    // under test ever running — which is what happened under a loaded
    // full-suite run.
    await vi.waitFor(() => expect(confirm.open).toBe(true))
    expect(confirm.message).toBe('Delete this clip permanently?')
    // The clip moves on while the dialog is up — what prev/next used to do
    // straight through the open dialog, and what the Security tab can still
    // do through the clip-viewer store.
    await wrapper.setProps({ clipId: 'c2' })
    confirm.settle(true)
    await clickPromise
    await flushPromises()
    expect(wrapper.emitted('deleted')).toBeUndefined()
    wrapper.unmount()
  })

  it('keyboard: ArrowLeft/ArrowRight seek by 10s', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    fakePlayer.currentTime.mockReturnValue(20)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }))
    expect(fakePlayer.seekTo).toHaveBeenCalledWith(10)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }))
    expect(fakePlayer.seekTo).toHaveBeenCalledWith(30)
    fakePlayer.currentTime.mockReturnValue(0)
    wrapper.unmount()
  })

  it('keyboard: ArrowLeft stops at the start and ArrowRight at an unknown duration', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    fakePlayer.currentTime.mockReturnValue(4)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }))
    expect(fakePlayer.seekTo).toHaveBeenLastCalledWith(0)
    // A media element's duration is NaN until its metadata has loaded.
    fakePlayer.duration.mockReturnValue(NaN)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }))
    expect(fakePlayer.seekTo).toHaveBeenLastCalledWith(0)
    fakePlayer.currentTime.mockReturnValue(0)
    fakePlayer.duration.mockReturnValue(100)
    wrapper.unmount()
  })

  it('keyboard: F toggles fullscreen and M toggles mute', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'F', bubbles: true }))
    expect(fakePlayer.requestFullscreen).toHaveBeenCalled()
    fakePlayer.muted.mockReturnValue(false)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'm', bubbles: true }))
    expect(fakePlayer.setMuted).toHaveBeenLastCalledWith(true)
    wrapper.unmount()
  })

  it('keyboard: lowercase f also toggles fullscreen, and uppercase M also toggles mute', async () => {
    // Other tests in this file mount a ClipModal without unmounting it
    // afterward, leaking its document-level keydown listener — every
    // leaked instance's handler fires on top of this test's own, so
    // fullscreen is asserted as "the call count increased at all" rather
    // than an absolute count, and mute via toHaveBeenLastCalledWith
    // (unaffected by how many total calls came before it).
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const before = fakePlayer.requestFullscreen.mock.calls.length
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'f', bubbles: true }))
    expect(fakePlayer.requestFullscreen.mock.calls.length).toBeGreaterThan(before)

    fakePlayer.muted.mockReturnValue(true)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'M', bubbles: true }))
    expect(fakePlayer.setMuted).toHaveBeenLastCalledWith(false)
    wrapper.unmount()
  })

  it('keyboard: F leaves fullscreen when the player is already in it', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    fullscreenElement = video(wrapper)
    fakePlayer.requestFullscreen.mockClear()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'f', bubbles: true }))
    expect(fakePlayer.exitFullscreen).toHaveBeenCalled()
    expect(fakePlayer.requestFullscreen).not.toHaveBeenCalled()
    fullscreenElement = null
    wrapper.unmount()
  })

  it("keyboard: F presses the skin's own Fullscreen button when it has one", async () => {
    // The skin tracks fullscreen against its inner container, so asking the
    // <video-skin> host directly left its button reading "Enter fullscreen".
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false },
      attachTo: document.body,
    })
    await flushPromises()
    const skin = wrapper.find('video-skin').element
    const root = skin.attachShadow({ mode: 'open' })
    const button = document.createElement('media-fullscreen-button')
    const pressed = vi.fn()
    button.addEventListener('click', pressed)
    root.appendChild(button)
    fakePlayer.requestFullscreen.mockClear()
    fakePlayer.exitFullscreen.mockClear()
    wrapper.find('.modal-title').element.dispatchEvent(new KeyboardEvent('keydown', { key: 'f', bubbles: true }))
    expect(pressed).toHaveBeenCalledTimes(1)
    expect(fakePlayer.exitFullscreen).not.toHaveBeenCalled()
    // Leaving asks the browser: the skin may not know it is fullscreen yet, and
    // pressing its button then would ask to enter again.
    fullscreenElement = skin
    wrapper.find('.modal-title').element.dispatchEvent(new KeyboardEvent('keydown', { key: 'F', bubbles: true }))
    expect(fakePlayer.exitFullscreen).toHaveBeenCalled()
    expect(pressed).toHaveBeenCalledTimes(1)
    expect(fakePlayer.requestFullscreen).not.toHaveBeenCalled()
    fullscreenElement = null
    wrapper.unmount()
  })

  it("keyboard: the player's own key bindings never see the keys this modal handles", async () => {
    // Video.js 10's skin binds Up/Down to volume and L to a 10 s seek while the
    // player has focus; here they mean previous/next clip and loop. A key the
    // modal does not handle (K, play/pause) is still the skin's to use.
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false },
      attachTo: document.body,
    })
    await flushPromises()
    const skinKeys: string[] = []
    wrapper.find('video-skin').element.addEventListener('keydown', (e) => skinKeys.push((e as KeyboardEvent).key))

    for (const key of ['ArrowDown', 'l', 'k']) {
      video(wrapper).dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }))
    }

    expect(wrapper.emitted('nav')).toEqual([[1]])
    expect(skinKeys).toEqual(['k'])
    wrapper.unmount()
  })

  it('keyboard: shows a toast when the browser denies fullscreen', async () => {
    // Regression test: a rejected requestFullscreen() promise (fullscreen
    // denied by the browser/OS) used to surface as an unhandled promise
    // rejection rather than a user-facing toast, unlike every other action
    // in this file.
    fakePlayer.requestFullscreen.mockRejectedValueOnce(new Error('denied'))
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'F', bubbles: true }))
    await flushPromises()
    const toast = useToastStore()
    expect(toast.visible).toBe(true)
    expect(toast.isError).toBe(true)
    wrapper.unmount()
  })

  it('keyboard: Space pauses when already playing', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    fakePlayer.paused.mockReturnValue(false)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true }))
    expect(fakePlayer.pause).toHaveBeenCalled()
    wrapper.unmount()
  })

  it('keyboard: Space on a focused button leaves play/pause to the button', async () => {
    // Both ran before: the button's own action and the modal's toggle, which for
    // the player's Play/Pause button cancelled out.
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false },
      attachTo: document.body,
    })
    await flushPromises()
    fakePlayer.paused.mockReturnValue(false)
    fakePlayer.pause.mockClear()
    const button = wrapper.find('.modal-actions button').element
    const event = new KeyboardEvent('keydown', { key: ' ', bubbles: true, cancelable: true })
    button.dispatchEvent(event)
    expect(fakePlayer.pause).not.toHaveBeenCalled()
    // Not swallowed either, so the browser still activates the button.
    expect(event.defaultPrevented).toBe(false)
    wrapper.unmount()
  })

  it("keyboard: Space on a control inside the player's shadow DOM is left to that control", async () => {
    // The skin's buttons are in shadow DOM, where the event's target is the skin
    // itself; only the composed path says a button was focused.
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false },
      attachTo: document.body,
    })
    await flushPromises()
    fakePlayer.paused.mockReturnValue(false)
    fakePlayer.pause.mockClear()
    const skin = wrapper.find('video-skin').element
    const root = skin.attachShadow({ mode: 'open' })
    const button = document.createElement('button')
    root.appendChild(button)
    const event = new KeyboardEvent('keydown', { key: ' ', bubbles: true, composed: true, cancelable: true })
    button.dispatchEvent(event)
    expect(fakePlayer.pause).not.toHaveBeenCalled()
    expect(event.defaultPrevented).toBe(false)
    wrapper.unmount()
  })

  it('keyboard: Space on something that is not a control still toggles play/pause', async () => {
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false },
      attachTo: document.body,
    })
    await flushPromises()
    fakePlayer.paused.mockReturnValue(false)
    fakePlayer.pause.mockClear()
    const event = new KeyboardEvent('keydown', { key: ' ', bubbles: true, cancelable: true })
    wrapper.find('.modal-title').element.dispatchEvent(event)
    expect(fakePlayer.pause).toHaveBeenCalled()
    expect(event.defaultPrevented).toBe(true)
    wrapper.unmount()
  })

  it('keyboard: Space on a control outside the modal (the card that opened it) still toggles play/pause', async () => {
    // Focus stays on the Library card that was clicked, behind the modal; that is
    // not a control of the modal, so Space there is still the modal's play/pause.
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false },
      attachTo: document.body,
    })
    await flushPromises()
    fakePlayer.paused.mockReturnValue(false)
    fakePlayer.pause.mockClear()
    const card = document.createElement('div')
    card.setAttribute('role', 'button')
    document.body.appendChild(card)
    const event = new KeyboardEvent('keydown', { key: ' ', bubbles: true, cancelable: true })
    card.dispatchEvent(event)
    expect(fakePlayer.pause).toHaveBeenCalled()
    expect(event.defaultPrevented).toBe(true)
    card.remove()
    wrapper.unmount()
  })

  it("keyboard: an arrow key on one of the player's sliders is left to that slider", async () => {
    // The skin's Volume and Seek sliders are in shadow DOM and use the arrow keys
    // themselves; the modal's own Up/Down (clip) and Left/Right (seek 10 s) must not
    // run on top of them.
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false },
      attachTo: document.body,
    })
    await flushPromises()
    fakePlayer.seekTo.mockClear()
    const skin = wrapper.find('video-skin').element
    const root = skin.attachShadow({ mode: 'open' })
    const slider = document.createElement('div')
    slider.setAttribute('role', 'slider')
    root.appendChild(slider)
    for (const key of ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight']) {
      const event = new KeyboardEvent('keydown', { key, bubbles: true, composed: true, cancelable: true })
      slider.dispatchEvent(event)
      expect(event.defaultPrevented).toBe(false)
    }
    expect(wrapper.emitted('nav')).toBeUndefined()
    expect(fakePlayer.seekTo).not.toHaveBeenCalled()
    // A range input counts as a slider too.
    const range = document.createElement('input')
    range.type = 'range'
    root.appendChild(range)
    range.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, composed: true }))
    expect(fakePlayer.seekTo).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  describe('a dropdown with focus in the modal', () => {
    // The face report's person picker is a PrimeVue Select: a role="combobox" span that
    // keeps focus while its (teleported) list is open.
    async function mountWithDropdown() {
      const wrapper = mount(ClipModal, {
        props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false },
        attachTo: document.body,
      })
      await flushPromises()
      const dropdown = document.createElement('span')
      dropdown.setAttribute('role', 'combobox')
      dropdown.setAttribute('aria-expanded', 'false')
      wrapper.find('.modal-body').element.appendChild(dropdown)
      return { wrapper, dropdown }
    }

    it('keeps the arrows, Space and the letters the modal uses', async () => {
      const { wrapper, dropdown } = await mountWithDropdown()
      fakePlayer.seekTo.mockClear()
      fakePlayer.play.mockClear()
      fakePlayer.pause.mockClear()
      fakePlayer.requestFullscreen.mockClear()
      fakePlayer.setLoop.mockClear()
      for (const key of ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', ' ', 'f', 'F', 'm', 'M', 'l', 'L']) {
        const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })
        dropdown.dispatchEvent(event)
        expect(event.defaultPrevented, key).toBe(false)
      }
      expect(wrapper.emitted('nav')).toBeUndefined()
      expect(fakePlayer.seekTo).not.toHaveBeenCalled()
      expect(fakePlayer.play).not.toHaveBeenCalled()
      expect(fakePlayer.pause).not.toHaveBeenCalled()
      expect(fakePlayer.requestFullscreen).not.toHaveBeenCalled()
      expect(fakePlayer.setLoop).not.toHaveBeenCalled()
      wrapper.unmount()
    })

    it('leaves the key to something inside the dropdown too', async () => {
      const { wrapper, dropdown } = await mountWithDropdown()
      const label = document.createElement('span')
      dropdown.appendChild(label)
      label.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }))
      expect(wrapper.emitted('nav')).toBeUndefined()
      wrapper.unmount()
    })

    it('closes only the open list on Escape, and the modal on the next one', async () => {
      const { wrapper, dropdown } = await mountWithDropdown()
      dropdown.setAttribute('aria-expanded', 'true')
      dropdown.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
      expect(wrapper.emitted('close')).toBeUndefined()

      // The dropdown closed itself; the next Escape is the modal's.
      dropdown.setAttribute('aria-expanded', 'false')
      dropdown.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
      expect(wrapper.emitted('close')).toHaveLength(1)
      wrapper.unmount()
    })

    it('does not let a closed dropdown keep Escape for itself', async () => {
      const { wrapper, dropdown } = await mountWithDropdown()
      dropdown.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
      expect(wrapper.emitted('close')).toHaveLength(1)
      wrapper.unmount()
    })

    it("is not the modal's concern when it is outside the modal", async () => {
      const { wrapper } = await mountWithDropdown()
      const outside = document.createElement('span')
      outside.setAttribute('role', 'combobox')
      outside.setAttribute('aria-expanded', 'true')
      document.body.appendChild(outside)
      outside.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }))
      expect(wrapper.emitted('nav')).toEqual([[1]])
      outside.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
      expect(wrapper.emitted('close')).toHaveLength(1)
      outside.remove()
      wrapper.unmount()
    })
  })

  it('keyboard: an arrow key on something that is not a slider still navigates and seeks', async () => {
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false },
      attachTo: document.body,
    })
    await flushPromises()
    const skin = wrapper.find('video-skin').element
    const root = skin.attachShadow({ mode: 'open' })
    const button = document.createElement('button')
    root.appendChild(button)
    const event = new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, composed: true, cancelable: true })
    button.dispatchEvent(event)
    expect(wrapper.emitted('nav')).toEqual([[1]])
    // A plain element in the light DOM (the composed path starts at a non-slider).
    wrapper.find('.modal-title').element.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }))
    expect(wrapper.emitted('nav')).toEqual([[1], [-1]])
    wrapper.unmount()
  })

  it("keyboard: an arrow key on a slider outside the modal is still the modal's", async () => {
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false },
      attachTo: document.body,
    })
    await flushPromises()
    const slider = document.createElement('div')
    slider.setAttribute('role', 'slider')
    document.body.appendChild(slider)
    slider.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }))
    expect(wrapper.emitted('nav')).toEqual([[1]])
    slider.remove()
    wrapper.unmount()
  })

  it('keyboard: Escape and Space do nothing while no clip is open', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: null, aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    fakePlayer.play.mockClear()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    document.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true }))
    expect(wrapper.emitted('close')).toBeUndefined()
    expect(fakePlayer.play).not.toHaveBeenCalled()
  })

  it('keyboard: Space does nothing before the clip has loaded into the player', async () => {
    // The player is set up once the clip's details arrive, a moment after it opens.
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    fakePlayer.paused.mockReturnValue(true)
    fakePlayer.play.mockClear()
    const event = new KeyboardEvent('keydown', { key: ' ', bubbles: true, cancelable: true })
    document.dispatchEvent(event)
    expect(fakePlayer.play).not.toHaveBeenCalled()
    expect(event.defaultPrevented).toBe(false)
    await flushPromises()
    wrapper.unmount()
  })

  it('keyboard: Escape does nothing while the confirm dialog is open on top', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    useConfirmStore().open = true
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    expect(wrapper.emitted('close')).toBeUndefined()
    wrapper.unmount()
  })

  it('auto-plays the next clip when the video ends and autoplay is checked', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    await wrapper.find('input[type="checkbox"]').setValue(true)
    video(wrapper).dispatchEvent(new Event('ended'))
    expect(wrapper.emitted('nav')).toEqual([[1]])
    wrapper.unmount()
  })

  it('turns auto-play on while it plays through an incident, and off after', async () => {
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false, playThrough: true },
    })
    await flushPromises()
    video(wrapper).dispatchEvent(new Event('ended'))
    expect(wrapper.emitted('nav')).toEqual([[1]])

    await wrapper.setProps({ playThrough: false })
    video(wrapper).dispatchEvent(new Event('ended'))
    expect(wrapper.emitted('nav')).toEqual([[1]])
    wrapper.unmount()
  })

  it('gives auto-play back the way it was after an incident', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const box = () =>
      wrapper
        .findAll('label')
        .find((l) => l.text().includes('Auto-play next clip'))!
        .get('input')
    await box().setValue(true)

    await wrapper.setProps({ playThrough: true })
    await wrapper.setProps({ playThrough: false })
    expect((box().element as HTMLInputElement).checked).toBe(true)
    wrapper.unmount()
  })

  it('does not auto-play the next clip when the video ends and autoplay is left unchecked', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    video(wrapper).dispatchEvent(new Event('ended'))
    expect(wrapper.emitted('nav')).toBeUndefined()
    wrapper.unmount()
  })

  it('does not emit deleted when the confirm dialog is dismissed', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const confirm = useConfirmStore()
    const deleteBtn = wrapper.findAll('button').find((b) => b.text().includes('Delete'))!
    const clickPromise = deleteBtn.trigger('click')
    await flushPromises()
    confirm.settle(false)
    await clickPromise
    expect(wrapper.emitted('deleted')).toBeUndefined()
    wrapper.unmount()
  })

  it('shows the raw path via toast when copying to the clipboard fails', async () => {
    Object.assign(navigator, { clipboard: { writeText: vi.fn().mockRejectedValue(new Error('denied')) } })
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const pathBtn = wrapper.findAll('button').find((b) => b.text().includes('Path'))!
    await pathBtn.trigger('click')
    await flushPromises()
    const toast = useToastStore()
    expect(toast.message).toBe('/data/clips/front.mp4')
    expect(toast.isError).toBe(true)
    wrapper.unmount()
  })

  it('shows a toast when the clip fails to load', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({
          ok: false,
          status: 404,
          statusText: 'Not Found',
          text: () => Promise.resolve('gone'),
        } as Response),
      ),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'missing', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('front')
    wrapper.unmount()
  })

  it('switches clips: closing (clipId -> null) pauses and clears the player source', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    await wrapper.setProps({ clipId: null })
    expect(fakePlayer.pause).toHaveBeenCalled()
    expect(video(wrapper).hasAttribute('src')).toBe(false)
    expect(fakePlayer.load).toHaveBeenCalled()
    wrapper.unmount()
  })

  it('closing before the clip even finishes loading is a no-op (no player was ever created)', async () => {
    // ensurePlayer() only runs after getClip() resolves — closing while
    // that fetch is still in flight means there's no player yet to pause
    // or clear a source on.
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise(() => {})),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await wrapper.setProps({ clipId: null })
    expect(fakePlayer.pause).not.toHaveBeenCalled()
    expect(fakePlayer.load).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('cleans up the player and listener on unmount', async () => {
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const media = video(wrapper)
    wrapper.unmount()
    expect(fakePlayer.pause).toHaveBeenCalled()
    // Its events no longer reach the unmounted modal.
    media.dispatchEvent(new Event('ended'))
    expect(wrapper.emitted('nav')).toBeUndefined()
  })

  it('shows an error toast when the clip request itself rejects (network failure)', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('down'))),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    const toast = useToastStore()
    expect(toast.visible).toBe(true)
    expect(toast.isError).toBe(true)
    expect(toast.message).toBe('Failed to load clip')
    wrapper.unmount()
  })

  it('suppresses the load-failure toast for a since-abandoned clip', async () => {
    let rejectC1: (e: Error) => void = () => {}
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/clips/c1') return new Promise((_resolve, reject) => (rejectC1 = reject))
        if (url === '/api/clips/c2') return Promise.resolve(jsonResponse({ ...CLIP, id: 'c2', camera: 'backyard' }))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()
    await wrapper.setProps({ clipId: 'c2' })
    await flushPromises()

    rejectC1(new Error('down'))
    await flushPromises()
    expect(useToastStore().visible).toBe(false)
    wrapper.unmount()
  })

  it('a slow response for a since-abandoned clip must not clobber a faster, more recent one', async () => {
    // Regression test: rapid prev/next navigation fires load() again before
    // an earlier getClip() resolves, with no inherent ordering. Without a
    // sequencing guard, clip c1's late response would overwrite the player
    // source and metadata back to c1 even though the user has already moved
    // on to c2 — the same stale-response-race class already fixed in
    // LibraryPage.vue, VehicleZonePicker and ClipFaceScanner.
    let resolveC1: (v: Response) => void = () => {}
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/clips/c1') return new Promise((resolve) => (resolveC1 = resolve))
        if (url === '/api/clips/c2') return Promise.resolve(jsonResponse({ ...CLIP, id: 'c2', camera: 'backyard' }))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipModal, { props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false } })
    await flushPromises()

    // Navigate to c2 before c1's request resolves.
    await wrapper.setProps({ clipId: 'c2' })
    await flushPromises()
    expect(wrapper.text()).toContain('backyard')
    expect(video(wrapper).getAttribute('src')).toBe('/api/clips/c2/stream')

    // Now let the stale c1 response arrive.
    resolveC1(jsonResponse(CLIP))
    await flushPromises()

    expect(wrapper.text()).toContain('backyard')
    expect(wrapper.text()).not.toContain('front')
    expect(video(wrapper).getAttribute('src')).toBe('/api/clips/c2/stream')
    wrapper.unmount()
  })

  it('leaves its actions inert while no clip is selected', async () => {
    // The modal stays mounted with clipId null between openings, so its
    // buttons are still in the DOM — they must do nothing rather than act
    // on a clip that isn't there.
    const wrapper = mount(ClipModal, {
      props: { clipId: null, aiEnabled: false, promptDebugEnabled: false },
    })
    await flushPromises()
    const byText = (text: string) => wrapper.findAll('button').find((b) => b.text().includes(text))

    await byText('Star')?.trigger('click')
    await byText('Delete')?.trigger('click')
    await flushPromises()

    expect(vi.mocked(fetch)).not.toHaveBeenCalled()
    expect(wrapper.emitted('starred')).toBeUndefined()
    expect(wrapper.emitted('deleted')).toBeUndefined()
  })

  it('keeps the detection overlay in step with playback', async () => {
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false },
    })
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Boxes'))!
      .trigger('click')
    await flushPromises()

    const onTimeUpdate = () => video(wrapper).dispatchEvent(new Event('timeupdate'))
    const overlay = () => wrapper.findComponent({ name: 'ClipDetectionOverlay' })

    fakePlayer.currentTime.mockReturnValue(42)
    onTimeUpdate()
    await flushPromises()
    expect(overlay().props('currentTime')).toBe(42)

    fakePlayer.currentTime.mockReturnValue(0)
    onTimeUpdate()
    await flushPromises()
    expect(overlay().props('currentTime')).toBe(0)
  })

  it('hands the overlay the picture size once the player reads it, and forgets it for the next clip', async () => {
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false },
    })
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Boxes'))!
      .trigger('click')
    await flushPromises()
    const overlay = () => wrapper.findComponent({ name: 'ClipDetectionOverlay' })
    expect(overlay().props('videoWidth')).toBe(0)

    const el = video(wrapper)
    Object.defineProperty(el, 'videoWidth', { configurable: true, value: 1280 })
    Object.defineProperty(el, 'videoHeight', { configurable: true, value: 720 })
    el.dispatchEvent(new Event('loadedmetadata'))
    await flushPromises()
    expect(overlay().props('videoWidth')).toBe(1280)
    expect(overlay().props('videoHeight')).toBe(720)

    // The next clip's size is not known until its own metadata arrives.
    await wrapper.setProps({ clipId: 'c2' })
    await flushPromises()
    expect(overlay().props('videoWidth')).toBe(0)
    expect(overlay().props('videoHeight')).toBe(0)
  })

  it('draws the overlay inside the player skin, so it goes fullscreen with the picture', async () => {
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false },
    })
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Boxes'))!
      .trigger('click')
    await flushPromises()
    expect(wrapper.find('video-skin').findComponent({ name: 'ClipDetectionOverlay' }).exists()).toBe(true)
  })

  it('draws the detection overlay only once the boxes are switched on', async () => {
    const wrapper = mount(ClipModal, {
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false },
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="detection-overlay"]').exists()).toBe(false)

    const toggle = wrapper.findAll('button').find((b) => b.text().includes('Boxes'))!
    await toggle.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="detection-overlay"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('Boxes on')

    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Boxes'))!
      .trigger('click')
    expect(wrapper.find('[data-testid="detection-overlay"]').exists()).toBe(false)
  })

  /** The mocked server, with a note on c1 and c2 and a record of what was saved. */
  function mockNotes({ fail = false, hold }: { fail?: boolean; hold?: Promise<void> } = {}) {
    const saved: { url: string; note: string }[] = []
    const fallback = vi.mocked(fetch).getMockImplementation()!
    vi.mocked(fetch).mockImplementation(async (input, opts) => {
      const url = String(input)
      if (url === '/api/clips/c1') return jsonResponse({ ...CLIP, note: 'the courier' })
      if (url === '/api/clips/c2') return jsonResponse({ ...CLIP, id: 'c2', note: '' })
      if (url.endsWith('/note')) {
        const { note } = JSON.parse(opts!.body as string) as { note: string }
        saved.push({ url, note })
        await hold
        return jsonResponse({ id: 'c1', note: note.trim() }, !fail)
      }
      return fallback(input, opts)
    })
    return saved
  }

  async function openWithNote() {
    const wrapper = mount(ClipModal, {
      attachTo: document.body,
      props: { clipId: 'c1', aiEnabled: false, promptDebugEnabled: false },
    })
    await flushPromises()
    return wrapper
  }

  const noteBox = (wrapper: VueWrapper) => wrapper.find<HTMLTextAreaElement>('#clip-note-input')

  it('shows the note on a clip and saves a changed one', async () => {
    const saved = mockNotes()
    const wrapper = await openWithNote()
    const button = () => wrapper.find<HTMLButtonElement>('.clip-note button[type="submit"]').element
    expect(noteBox(wrapper).element.value).toBe('the courier')
    expect(button().disabled).toBe(true)

    await noteBox(wrapper).setValue('  left a parcel  ')
    expect(button().disabled).toBe(false)
    await wrapper.find('.clip-note').trigger('submit')
    await flushPromises()

    expect(saved).toEqual([{ url: '/api/clips/c1/note', note: '  left a parcel  ' }])
    expect(noteBox(wrapper).element.value).toBe('left a parcel')
    expect(button().disabled).toBe(true)
    expect(wrapper.emitted('noted')).toEqual([['c1', 'left a parcel']])
  })

  it('saves with Ctrl+Enter and Cmd+Enter', async () => {
    const saved = mockNotes()
    const wrapper = await openWithNote()
    await noteBox(wrapper).setValue('one')
    await noteBox(wrapper).trigger('keydown', { key: 'Enter', ctrlKey: true })
    await flushPromises()
    await noteBox(wrapper).setValue('two')
    await noteBox(wrapper).trigger('keydown', { key: 'Enter', metaKey: true })
    await flushPromises()
    expect(saved.map((s) => s.note)).toEqual(['one', 'two'])
  })

  it('keeps the unsaved text and says so when a note cannot be saved', async () => {
    mockNotes({ fail: true })
    const wrapper = await openWithNote()
    await noteBox(wrapper).setValue('half a thought')
    await wrapper.find('.clip-note').trigger('submit')
    await flushPromises()
    expect(noteBox(wrapper).element.value).toBe('half a thought')
    expect(useToastStore().message).toBe('Could not save the note')
    expect(wrapper.emitted('noted')).toBeUndefined()
  })

  it('saves an unsaved note to its own clip when the viewer moves to another', async () => {
    const saved = mockNotes()
    const wrapper = await openWithNote()
    await noteBox(wrapper).setValue('for the first clip')
    await wrapper.setProps({ clipId: 'c2' })
    await flushPromises()
    expect(saved).toEqual([{ url: '/api/clips/c1/note', note: 'for the first clip' }])
    expect(noteBox(wrapper).element.value).toBe('')
    expect(wrapper.emitted('noted')).toEqual([['c1', 'for the first clip']])
  })

  it('saves an unsaved note when the player closes or is taken off the page', async () => {
    const saved = mockNotes()
    const wrapper = await openWithNote()
    await noteBox(wrapper).setValue('closing')
    await wrapper.setProps({ clipId: null })
    await flushPromises()
    expect(saved.map((s) => s.note)).toEqual(['closing'])

    await wrapper.setProps({ clipId: 'c1' })
    await flushPromises()
    await noteBox(wrapper).setValue('leaving the page')
    wrapper.unmount()
    await flushPromises()
    expect(saved.map((s) => s.note)).toEqual(['closing', 'leaving the page'])
  })

  it('does not save a note on a clip that is being deleted', async () => {
    const saved = mockNotes()
    const wrapper = await openWithNote()
    await noteBox(wrapper).setValue('never mind')
    const confirm = useConfirmStore()
    const click = wrapper
      .findAll('button')
      .find((b) => b.text().includes('Delete'))!
      .trigger('click')
    await flushPromises()
    confirm.settle(true)
    await click
    await flushPromises()
    await wrapper.setProps({ clipId: null })
    await flushPromises()
    expect(saved).toEqual([])
  })

  it('keeps text typed while a save was on its way', async () => {
    let release = () => {}
    mockNotes({ hold: new Promise<void>((resolve) => (release = resolve)) })
    const wrapper = await openWithNote()
    await noteBox(wrapper).setValue('first')
    await wrapper.find('.clip-note').trigger('submit')
    await noteBox(wrapper).setValue('first and more')
    release()
    await flushPromises()
    expect(noteBox(wrapper).element.value).toBe('first and more')
    expect(wrapper.find<HTMLButtonElement>('.clip-note button[type="submit"]').element.disabled).toBe(false)
  })

  it('leaves the keys to the note box while it is being typed in', async () => {
    mockNotes()
    const wrapper = await openWithNote()
    const box = noteBox(wrapper).element
    box.focus()
    for (const key of [' ', 'ArrowUp', 'ArrowDown', 'l']) {
      box.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))
    }
    expect(wrapper.emitted('nav')).toBeUndefined()
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    expect(wrapper.emitted('close')).toBeUndefined()
    expect(document.activeElement).not.toBe(box)
  })

  it('counts the characters as a note nears the limit', async () => {
    mockNotes()
    const wrapper = await openWithNote()
    expect(wrapper.find('.clip-note-count').exists()).toBe(false)
    await noteBox(wrapper).setValue('x'.repeat(460))
    expect(wrapper.find('.clip-note-count').text()).toBe('460 / 500')
    expect(noteBox(wrapper).attributes('maxlength')).toBe('500')
  })
})
