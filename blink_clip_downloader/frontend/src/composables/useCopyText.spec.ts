import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { copyText } from './useCopyText'
import { useToastStore } from '../stores/toast'

describe('copyText', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('writes the text to the clipboard and confirms with a toast', async () => {
    const writeText = vi.fn(() => Promise.resolve())
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    const toast = useToastStore()

    expect(await copyText('boom', 'Copied')).toBe(true)

    expect(writeText).toHaveBeenCalledWith('boom')
    expect(toast.message).toBe('Copied')
    expect(toast.isError).toBe(false)
    vi.unstubAllGlobals()
  })

  it('shows the text in an error toast when the clipboard refuses', async () => {
    vi.stubGlobal('navigator', { clipboard: { writeText: vi.fn(() => Promise.reject(new Error('denied'))) } })
    const toast = useToastStore()

    expect(await copyText('boom', 'Copied')).toBe(false)

    expect(toast.message).toBe('boom')
    expect(toast.isError).toBe(true)
    vi.unstubAllGlobals()
  })
})
