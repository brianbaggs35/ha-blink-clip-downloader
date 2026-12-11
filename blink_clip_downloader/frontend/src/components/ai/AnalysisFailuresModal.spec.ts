import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import AnalysisFailuresModal from './AnalysisFailuresModal.vue'
import ErrorDetailDialog from '../layout/ErrorDetailDialog.vue'
import { useToastStore } from '../../stores/toast'

function jsonResponse(body: unknown) {
  return {
    ok: true,
    status: 200,
    statusText: 'OK',
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(JSON.stringify(body)),
  } as Response
}

describe('AnalysisFailuresModal', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    // Dialog teleports its content to document.body -- without clearing it,
    // an unmounted-but-never-explicitly-unmounted previous test's dialog
    // content lingers and pollutes body.text() assertions in later tests.
    document.body.innerHTML = ''
  })

  it('fetches the failed queue on mount', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse([])))
    vi.stubGlobal('fetch', fetchMock)
    mount(AnalysisFailuresModal)
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledWith('/api/ai/queue/failed', {})
  })

  it('shows a loading indicator before the fetch resolves', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise(() => {})),
    )
    mount(AnalysisFailuresModal)
    await flushPromises()
    const body = new DOMWrapper(document.body)
    expect(body.text()).toContain('Loading')
    expect(body.text()).not.toContain('No failed analyses')
  })

  it('shows an empty state when there are no failed analyses', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse([]))),
    )
    mount(AnalysisFailuresModal)
    await flushPromises()
    const body = new DOMWrapper(document.body)
    expect(body.text()).toContain('No failed analyses.')
  })

  it('shows an empty state when the fetch fails, rather than crashing', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('network down'))),
    )
    mount(AnalysisFailuresModal)
    await flushPromises()
    const body = new DOMWrapper(document.body)
    expect(body.text()).toContain('No failed analyses.')
  })

  it('lists each failure with its camera, timestamp, error message, and retry count', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse([
            {
              clip_id: 'c1',
              camera: 'Front Door',
              clip_path: '/clips/c1.mp4',
              error_message: 'Ollama timeout after 30s',
              completed_at: '2026-01-05T10:00:00Z',
              retry_count: 2,
            },
          ]),
        ),
      ),
    )
    mount(AnalysisFailuresModal)
    await flushPromises()
    const body = new DOMWrapper(document.body)
    expect(body.text()).toContain('Front Door')
    expect(body.text()).toContain('Ollama timeout after 30s')
    expect(body.text()).toContain(new Date('2026-01-05T10:00:00Z').toLocaleString())
    expect(body.text()).toContain('Retried 2×')
  })

  it('falls back to "Unknown error" when error_message is empty', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse([
            {
              clip_id: 'c1',
              camera: 'Backyard',
              clip_path: '/clips/c1.mp4',
              error_message: '',
              completed_at: '2026-01-05T10:00:00Z',
              retry_count: 0,
            },
          ]),
        ),
      ),
    )
    mount(AnalysisFailuresModal)
    await flushPromises()
    const body = new DOMWrapper(document.body)
    expect(body.text()).toContain('Unknown error')
  })

  it('omits the retry note when retry_count is 0', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse([
            {
              clip_id: 'c1',
              camera: 'Backyard',
              clip_path: '/clips/c1.mp4',
              error_message: 'boom',
              completed_at: '2026-01-05T10:00:00Z',
              retry_count: 0,
            },
          ]),
        ),
      ),
    )
    mount(AnalysisFailuresModal)
    await flushPromises()
    const body = new DOMWrapper(document.body)
    expect(body.text()).not.toContain('Retried')
  })

  const longError = `RuntimeError: Ollama returned an empty response. What it reported: ${'x'.repeat(300)}\nsecond line`

  function failuresFetch(error_message: string) {
    return vi.fn(() =>
      Promise.resolve(
        jsonResponse([
          {
            clip_id: 'clip-77',
            camera: 'Front Door',
            clip_path: '/clips/c77.mp4',
            error_message,
            completed_at: '2026-01-05T10:00:00Z',
            retry_count: 3,
          },
        ]),
      ),
    )
  }

  it('shows only the first line of a long error in the list, shortened', async () => {
    vi.stubGlobal('fetch', failuresFetch(longError))
    const wrapper = mount(AnalysisFailuresModal)
    await flushPromises()
    const summary = new DOMWrapper(document.body).find('.failure-summary').text()
    expect(summary.endsWith('…')).toBe(true)
    expect(summary).toHaveLength(140)
    expect(summary).not.toContain('second line')
    wrapper.unmount()
  })

  it('skips leading blank lines when summarizing', async () => {
    vi.stubGlobal('fetch', failuresFetch('\n  \n  actual cause\nmore'))
    mount(AnalysisFailuresModal)
    await flushPromises()
    expect(new DOMWrapper(document.body).find('.failure-summary').text()).toBe('actual cause')
  })

  it('opens the full error with the clip details when a summary is clicked', async () => {
    vi.stubGlobal('fetch', failuresFetch(longError))
    mount(AnalysisFailuresModal)
    await flushPromises()
    const body = new DOMWrapper(document.body)
    expect(body.find('pre.error-detail-text').exists()).toBe(false)

    await body.find('button.failure-message').trigger('click')

    expect(body.find('pre.error-detail-text').element.textContent).toBe(longError)
    const text = body.text()
    expect(text).toContain('Analysis failed — Front Door')
    expect(text).toContain('clip-77')
    expect(text).toContain(new Date('2026-01-05T10:00:00Z').toLocaleString())
    expect(text).toMatch(/Retries\s*3/)
  })

  it('copies the full error from the details dialog', async () => {
    const writeText = vi.fn(() => Promise.resolve())
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    vi.stubGlobal('fetch', failuresFetch(longError))
    mount(AnalysisFailuresModal)
    await flushPromises()
    const body = new DOMWrapper(document.body)
    await body.find('button.failure-message').trigger('click')
    await body
      .findAll('button')
      .find((b) => b.text().includes('Copy error'))!
      .trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith(longError)
    expect(useToastStore().message).toBe('Error copied')
  })

  it('says "Unknown error" in the details dialog for a failure with no message', async () => {
    vi.stubGlobal('fetch', failuresFetch(''))
    mount(AnalysisFailuresModal)
    await flushPromises()
    const body = new DOMWrapper(document.body)
    await body.find('button.failure-message').trigger('click')
    expect(body.find('pre.error-detail-text').text()).toBe('Unknown error')
  })

  it('returns to the list when the details dialog is closed', async () => {
    vi.stubGlobal('fetch', failuresFetch(longError))
    const wrapper = mount(AnalysisFailuresModal)
    await flushPromises()
    const body = new DOMWrapper(document.body)
    await body.find('button.failure-message').trigger('click')
    expect(body.find('pre.error-detail-text').exists()).toBe(true)

    wrapper.findComponent(ErrorDetailDialog).vm.$emit('close')
    await flushPromises()

    expect(body.find('pre.error-detail-text').exists()).toBe(false)
    // The list underneath is untouched and still not closed.
    expect(body.find('button.failure-message').exists()).toBe(true)
    expect(wrapper.emitted('close')).toBeUndefined()
  })

  it('emits close when the dialog is dismissed', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse([]))),
    )
    const wrapper = mount(AnalysisFailuresModal)
    await flushPromises()
    await wrapper.findComponent({ name: 'Dialog' }).vm.$emit('update:visible', false)
    expect(wrapper.emitted('close')).toHaveLength(1)
  })
})
