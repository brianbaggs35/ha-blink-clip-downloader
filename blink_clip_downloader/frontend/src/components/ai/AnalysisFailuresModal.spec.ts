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

  function retryFetch(response: () => Promise<Response>) {
    const failure = (clip_id: string, camera: string) => ({
      clip_id,
      camera,
      clip_path: `/clips/${clip_id}.mp4`,
      error_message: 'boom',
      completed_at: '2026-01-05T10:00:00Z',
      retry_count: 0,
    })
    let lists = 0
    return vi.fn((url: string) => {
      if (url === '/api/ai/queue/retry') return response()
      lists += 1
      return Promise.resolve(
        jsonResponse(lists === 1 ? [failure('c1', 'Front Door'), failure('c2', 'Garage')] : [failure('c2', 'Garage')]),
      )
    })
  }

  async function retryWith(result: { retried: number; missing: number }, label: string) {
    const fetchMock = retryFetch(() => Promise.resolve(jsonResponse(result)))
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mount(AnalysisFailuresModal)
    await flushPromises()
    const body = new DOMWrapper(document.body)
    await body
      .findAll('button')
      .find((b) => b.attributes('aria-label') === label || b.text() === label)!
      .trigger('click')
    await flushPromises()
    return { fetchMock, wrapper, body, toast: useToastStore() }
  }

  it('retries one failed analysis, reloads the list and says it was queued', async () => {
    const { fetchMock, wrapper, body, toast } = await retryWith(
      { retried: 1, missing: 0 },
      'Retry the analysis for Front Door',
    )
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/ai/queue/retry',
      expect.objectContaining({ body: JSON.stringify({ clip_id: 'c1' }) }),
    )
    expect(body.findAll('.failure-row')).toHaveLength(1)
    expect(toast.message).toBe('Queued 1 clip for analysis')
    expect(wrapper.emitted('retried')).toHaveLength(1)
  })

  it('retries every failed analysis with no clip id', async () => {
    const { fetchMock, toast } = await retryWith({ retried: 2, missing: 0 }, 'Retry All')
    expect(fetchMock).toHaveBeenCalledWith('/api/ai/queue/retry', expect.objectContaining({ body: undefined }))
    expect(toast.message).toBe('Queued 2 clips for analysis')
  })

  it('says which clips could not be retried because the video is gone', async () => {
    const { toast } = await retryWith({ retried: 2, missing: 1 }, 'Retry All')
    expect(toast.message).toBe(
      'Queued 2 clips for analysis. 1 clip could not be retried: the video is no longer on disk (archived or deleted)',
    )
    expect(toast.isError).toBe(false)
  })

  it('reports an error when nothing could be retried for that reason', async () => {
    const { toast } = await retryWith({ retried: 0, missing: 2 }, 'Retry All')
    expect(toast.message).toBe('2 clips could not be retried: the video is no longer on disk (archived or deleted)')
    expect(toast.isError).toBe(true)
  })

  it('says so when the row had already left the failed list', async () => {
    const { toast } = await retryWith({ retried: 0, missing: 0 }, 'Retry All')
    expect(toast.message).toBe('Nothing to retry — it is no longer in the failed list')
  })

  it("shows the server's reason when a retry fails, and keeps the list", async () => {
    vi.stubGlobal(
      'fetch',
      retryFetch(() =>
        Promise.resolve({
          ok: false,
          status: 400,
          statusText: 'Bad Request',
          text: () => Promise.resolve(JSON.stringify({ error: 'AI analysis not configured' })),
        } as Response),
      ),
    )
    const wrapper = mount(AnalysisFailuresModal)
    await flushPromises()
    const body = new DOMWrapper(document.body)
    await body
      .findAll('button')
      .find((b) => b.text() === 'Retry All')!
      .trigger('click')
    await flushPromises()
    expect(useToastStore().message).toBe('AI analysis not configured')
    expect(body.findAll('.failure-row')).toHaveLength(2)
    expect(wrapper.emitted('retried')).toBeUndefined()
  })
})
