import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import PageIntro from './PageIntro.vue'

let resized: () => void
const disconnect = vi.fn()

/** jsdom does no layout, so the heights the component compares are set here. */
function setHeights(element: Element, scrollHeight: number, clientHeight: number) {
  Object.defineProperties(element, {
    scrollHeight: { configurable: true, value: scrollHeight },
    clientHeight: { configurable: true, value: clientHeight },
  })
}

describe('PageIntro', () => {
  beforeEach(() => {
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(callback: () => void) {
          resized = callback
        }
        observe() {}
        disconnect = disconnect
      },
    )
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  async function mountIntro(scrollHeight: number, clientHeight: number) {
    const wrapper = mount(PageIntro, { slots: { default: 'About this <strong>tab</strong>.' } })
    setHeights(wrapper.find('p').element, scrollHeight, clientHeight)
    resized()
    await nextTick()
    return wrapper
  }

  it('shows the whole text with no button when nothing is cut off', async () => {
    const wrapper = await mountIntro(60, 60)

    expect(wrapper.text()).toBe('About this tab.')
    expect(wrapper.find('button').exists()).toBe(false)
  })

  it('offers the rest of a cut-off text and cuts it again on request', async () => {
    const wrapper = await mountIntro(160, 60)
    const button = wrapper.find('button')
    const text = wrapper.find('p')

    expect(button.text()).toBe('Show more')
    expect(button.attributes('aria-expanded')).toBe('false')
    expect(button.attributes('aria-controls')).toBe(text.attributes('id'))
    expect(text.classes()).toContain('is-cut')

    await button.trigger('click')
    expect(button.text()).toBe('Show less')
    expect(button.attributes('aria-expanded')).toBe('true')
    expect(text.classes()).not.toContain('is-cut')

    // Opened, the text is as tall as its content: that must not remove the button.
    setHeights(text.element, 160, 160)
    resized()
    await nextTick()
    expect(wrapper.find('button').exists()).toBe(true)

    await button.trigger('click')
    expect(text.classes()).toContain('is-cut')
  })

  it('stops watching once it is gone', async () => {
    const wrapper = await mountIntro(60, 60)

    wrapper.unmount()

    expect(disconnect).toHaveBeenCalled()
  })
})
