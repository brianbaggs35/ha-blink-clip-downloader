import { config } from '@vue/test-utils'
import { vi } from 'vitest'
import { defineComponent, h } from 'vue'
import PrimeVue from 'primevue/config'
import { primeVueOptions } from './theme'

// Match the production PrimeVue bootstrap so component tests register the
// license before any spec-specific PrimeVue plugin installation runs.
config.global.plugins = [[PrimeVue, primeVueOptions]]

// jsdom doesn't implement matchMedia — PrimeVue's Select (and other overlay
// components) call it internally to react to viewport orientation, which
// throws in every test that mounts one without this polyfill.
if (!window.matchMedia) {
  window.matchMedia = (query: string): MediaQueryList =>
    ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList
}

// jsdom doesn't implement ResizeObserver — PrimeVue's Textarea (autoResize)
// and other size-reactive components use it internally, which throws in
// every test that mounts one without this polyfill.
if (!window.ResizeObserver) {
  window.ResizeObserver = class ResizeObserver {
    // Takes the callback the real one does, and never calls it.
    readonly callback: ResizeObserverCallback
    constructor(callback: ResizeObserverCallback) {
      this.callback = callback
    }
    observe() {
      // Intentional no-op — this polyfill only needs to exist, not react.
    }
    unobserve() {
      // Intentional no-op — this polyfill only needs to exist, not react.
    }
    disconnect() {
      // Intentional no-op — this polyfill only needs to exist, not react.
    }
  }
}

// jsdom has no media engine: play(), pause() and load() only log "not
// implemented". The player components drive a real <video>, so give it inert
// versions; a spec that cares what was called spies on these.
HTMLMediaElement.prototype.load = () => {}
HTMLMediaElement.prototype.pause = () => {}
HTMLMediaElement.prototype.play = () => Promise.resolve()

// jsdom's media element carries `audioTracks`, `videoTracks` and `textTracks`
// as plain arrays, where a browser has event targets. Video.js 10 binds
// "addtrack"/"removetrack"/"change" listeners on whichever it finds, so every
// spec that left a real <video> inside a <video-player> (App mounts the
// Library's clip player, among others) logged "[vjs-store] TypeError:
// target.addEventListener is not a function" to stderr for each one — noise
// in CI, with the tests passing regardless. Give each list the three
// EventTarget methods the first time it is read, so the player attaches as it
// does in a browser and a real failure is no longer lost among the noise.
for (const name of ['audioTracks', 'videoTracks', 'textTracks'] as const) {
  const original = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, name)
  if (!original?.get) continue
  Object.defineProperty(HTMLMediaElement.prototype, name, {
    configurable: true,
    enumerable: original.enumerable,
    get() {
      const list = original.get!.call(this) as unknown
      if (list && typeof (list as EventTarget).addEventListener !== 'function') {
        const target = new EventTarget()
        for (const method of ['addEventListener', 'removeEventListener', 'dispatchEvent'] as const) {
          Object.defineProperty(list, method, { value: target[method].bind(target) })
        }
      }
      return list
    },
  })
}

// jsdom 31.3 implements pointer capture and, like a browser, throws
// NotFoundError for a pointer id that is not active. The specs dispatch
// synthetic PointerEvents (id 0), which never are, so the zone-drawing
// components' setPointerCapture() call threw before the rest of their
// pointer-down handler ran. A real pointer is always active, so inert versions
// keep the specs about what they set out to test.
Element.prototype.setPointerCapture = () => {}
Element.prototype.releasePointerCapture = () => {}
Element.prototype.hasPointerCapture = () => false

// jsdom has no canvas, so chart.js cannot draw. A spec reads what a chart was
// given from the stub's props instead.
vi.mock('primevue/chart', () => ({
  default: defineComponent({
    name: 'ChartStub',
    props: {
      type: { type: String, default: '' },
      data: { type: Object, default: null },
      options: { type: Object, default: null },
      canvasProps: { type: Object, default: null },
    },
    setup: (props) => () => h('canvas', props.canvasProps as Record<string, unknown>),
  }),
}))
