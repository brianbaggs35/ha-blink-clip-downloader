import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h, type Component } from 'vue'
import { lazy } from './lazy'
import { reloadPage } from './reloadPage'

vi.mock('./reloadPage', () => ({ reloadPage: vi.fn() }))

const Page = defineComponent({ render: () => h('p', 'the page') })

/** Vue also reports a failed load; the report is not what is tested here. */
const quiet = { config: { errorHandler: () => {}, warnHandler: () => {} } }

function show(component: Component) {
  return mount(defineComponent({ render: () => h('div', [h(component)]) }), { global: quiet })
}

describe('lazy', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('shows a loading message while a slow load runs, then the component', async () => {
    vi.useFakeTimers()
    let arrive!: (module: { default: typeof Page }) => void
    const wrapper = show(lazy(() => new Promise<{ default: typeof Page }>((resolve) => (arrive = resolve))))

    expect(wrapper.text()).toBe('')
    await vi.advanceTimersByTimeAsync(200)
    expect(wrapper.text()).toContain('Loading…')

    arrive({ default: Page })
    await flushPromises()
    expect(wrapper.text()).toBe('the page')
  })

  it('offers to reload the page when the code cannot be fetched', async () => {
    const failure = new TypeError('Failed to fetch dynamically imported module')
    const wrapper = show(lazy(() => Promise.reject<{ default: typeof Page }>(failure)))
    await flushPromises()

    expect(wrapper.text()).toContain('could not be loaded')
    await wrapper.find('button').trigger('click')
    expect(reloadPage).toHaveBeenCalledOnce()
  })
})
