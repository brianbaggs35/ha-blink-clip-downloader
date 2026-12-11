import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import ErrorDetailDialog from './ErrorDetailDialog.vue'
import { useToastStore } from '../../stores/toast'

describe('ErrorDetailDialog', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    document.body.innerHTML = ''
  })

  function bodyText() {
    return new DOMWrapper(document.body).text()
  }

  it('shows the header, every fact and the whole error text', async () => {
    const error = 'line one\n  indented line two'
    mount(ErrorDetailDialog, {
      props: {
        header: 'Analysis failed',
        error,
        details: [
          { label: 'Camera', value: 'Front Door' },
          { label: 'Retries', value: '2' },
        ],
      },
    })
    await flushPromises()
    const body = new DOMWrapper(document.body)
    expect(bodyText()).toContain('Analysis failed')
    expect(bodyText()).toContain('Camera')
    expect(bodyText()).toContain('Front Door')
    expect(bodyText()).toContain('Retries')
    // Shown as written: the pre keeps its line breaks and indentation.
    expect(body.find('pre.error-detail-text').element.textContent).toBe(error)
  })

  it('leaves out the facts list when there are none', async () => {
    mount(ErrorDetailDialog, { props: { header: 'Oops', error: 'boom' } })
    await flushPromises()
    expect(document.body.querySelector('.error-detail-facts')).toBeNull()
  })

  it('copies exactly the error text and confirms with the given message', async () => {
    const writeText = vi.fn(() => Promise.resolve())
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    mount(ErrorDetailDialog, {
      props: { header: 'Oops', error: 'the full\nerror', copiedMessage: 'Copied it' },
    })
    await flushPromises()
    const copy = new DOMWrapper(document.body).findAll('button').find((b) => b.text().includes('Copy error'))
    await copy!.trigger('click')
    await Promise.resolve()
    expect(writeText).toHaveBeenCalledWith('the full\nerror')
    expect(useToastStore().message).toBe('Copied it')
  })

  it('uses a default confirmation message', async () => {
    vi.stubGlobal('navigator', { clipboard: { writeText: vi.fn(() => Promise.resolve()) } })
    mount(ErrorDetailDialog, { props: { header: 'Oops', error: 'boom' } })
    await flushPromises()
    const copy = new DOMWrapper(document.body).findAll('button').find((b) => b.text().includes('Copy error'))
    await copy!.trigger('click')
    await Promise.resolve()
    expect(useToastStore().message).toBe('Error copied')
  })

  it('emits close when the dialog is dismissed', async () => {
    const wrapper = mount(ErrorDetailDialog, { props: { header: 'Oops', error: 'boom' } })
    await wrapper.findComponent({ name: 'Dialog' }).vm.$emit('update:visible', false)
    expect(wrapper.emitted('close')).toHaveLength(1)
  })
})
