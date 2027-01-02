import { afterEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import BulkTagDialog from './BulkTagDialog.vue'

enableAutoUnmount(afterEach)
afterEach(() => vi.unstubAllGlobals())

function body() {
  return new DOMWrapper(document.body)
}

function button(label: string) {
  return body()
    .findAll('button')
    .find((b) => b.text() === label)!
}

function render(availableTags: string[] = []) {
  return mount(BulkTagDialog, { props: { clipIds: ['c1', 'c2'], availableTags }, attachTo: document.body })
}

const input = () => body().find<HTMLInputElement>('#bulk-tag-input')

function answer(response: Partial<Response> & { json: () => Promise<unknown> }) {
  const fetchMock = vi.fn(() => Promise.resolve(response as Response))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

const ok = () => answer({ ok: true, status: 200, json: () => Promise.resolve({ tagged: ['c1', 'c2'], missing: [] }) })

describe('BulkTagDialog', () => {
  it('sends the tidied tag for every selected clip and reports the result', async () => {
    const fetchMock = ok()
    const wrapper = render()
    await flushPromises()
    expect(body().text()).toContain('Tag 2 clip(s)')
    expect(button('Add tag').attributes('disabled')).toBeDefined()

    await input().setValue('Parcel Drop')
    await button('Add tag').trigger('click')
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/clips/bulk-tag',
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ ids: ['c1', 'c2'], tag: 'parcel-drop' }) }),
    )
    expect(wrapper.emitted('tagged')).toEqual([[{ tagged: ['c1', 'c2'], missing: [] }]])
  })

  it('adds with Enter, and fills the box from an existing tag', async () => {
    const fetchMock = ok()
    const wrapper = render(['delivery', 'night'])
    await flushPromises()

    await button('night').trigger('click')
    expect(input().element.value).toBe('night')
    await input().trigger('keydown.enter')
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(wrapper.emitted('tagged')).toHaveLength(1)
  })

  it('does nothing with a tag that tidies away to nothing', async () => {
    const fetchMock = ok()
    render()
    await flushPromises()

    await input().setValue('!!')
    await input().trigger('keydown.enter')

    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('says why when the request fails, and stays open', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('offline'))),
    )
    const wrapper = render()
    await flushPromises()

    await input().setValue('parcel')
    await button('Add tag').trigger('click')
    await flushPromises()

    expect(body().find('.p-message').exists()).toBe(true)
    expect(wrapper.emitted('tagged')).toBeUndefined()
    expect(wrapper.emitted('close')).toBeUndefined()
    expect(button('Add tag').attributes('disabled')).toBeUndefined()
  })

  it('closes from Cancel and from the dialog close button', async () => {
    const wrapper = render()
    await flushPromises()

    await button('Cancel').trigger('click')
    await body().find('.p-dialog-close-button').trigger('click')

    expect(wrapper.emitted('close')).toHaveLength(2)
  })
})
