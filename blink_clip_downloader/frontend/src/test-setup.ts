import { config } from '@vue/test-utils'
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
