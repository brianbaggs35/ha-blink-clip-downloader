import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import ProtectedClipsSection from './ProtectedClipsSection.vue'
import { getProtectionSummary, type ProtectionSummary } from '../../api/protection'
import { useRefreshStore } from '../../stores/refresh'

vi.mock('../../api/protection', () => ({ getProtectionSummary: vi.fn() }))

const GB = 1024 ** 3

function summary(overrides: Partial<ProtectionSummary> = {}): ProtectionSummary {
  return {
    available: true,
    keep_suspicious: false,
    full_action: 'stop',
    quota_bytes: 10 * GB,
    used_bytes: 8 * GB,
    protected: { count: 1, bytes: GB },
    starred: { count: 1, bytes: GB },
    suspicious: { count: 0, bytes: 0 },
    pending_upload: { count: 0, bytes: 0 },
    ...overrides,
  }
}

async function show(value: ProtectionSummary) {
  vi.mocked(getProtectionSummary).mockResolvedValue(value)
  const wrapper = mount(ProtectedClipsSection)
  await flushPromises()
  return wrapper
}

describe('ProtectedClipsSection', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.mocked(getProtectionSummary).mockReset()
  })
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('shows what is protected and that nothing is deleted at the limit by default', async () => {
    const wrapper = await show(summary())

    const text = wrapper.text()
    expect(text).toContain('Download folder: 8.00 GB of 10.00 GB · 1.00 GB protected from cleanup')
    expect(text).toContain('Always kept (1 clip, 1.00 GB)')
    expect(text).toContain('Not kept')
    expect(text).toContain('Pause downloading; nothing is deleted')
    expect(text).not.toContain('Waiting for Google Drive')
    expect(text).not.toContain('gone for good')
    expect(wrapper.find('[role="progressbar"]').attributes('aria-valuenow')).toBe('80')
  })

  it('warns that deleting the oldest clips cannot be undone', async () => {
    const wrapper = await show(
      summary({
        full_action: 'delete_oldest',
        keep_suspicious: true,
        suspicious: { count: 2, bytes: 5 * 1024 ** 2 },
        pending_upload: { count: 3, bytes: 1024 ** 2 },
      }),
    )

    const text = wrapper.text()
    expect(text).toContain('Kept (2 clips, 5.0 MB)')
    expect(text).toContain('Kept until uploaded (3 clips, 1.0 MB)')
    expect(text).toContain('Delete the oldest unprotected clips')
    expect(text).toContain('Clips deleted to make room are gone for good')
  })

  it('says when there is no size limit, with no bar and no warning', async () => {
    const wrapper = await show(
      summary({
        full_action: 'delete_oldest',
        quota_bytes: 0,
        used_bytes: 0,
        starred: { count: 0, bytes: 0 },
        protected: { count: 0, bytes: 0 },
      }),
    )

    const text = wrapper.text()
    expect(text).toContain('Download folder: 0 MB · 0 MB protected from cleanup')
    expect(text).toContain('No size limit is set')
    expect(text).not.toContain('gone for good')
    expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)
  })

  it('says protection needs the clip library', async () => {
    const wrapper = await show(summary({ available: false }))

    expect(wrapper.text()).toContain('needs the clip library')
    expect(wrapper.text()).not.toContain('Starred clips')
  })

  it('says when it cannot load, and tries again on refresh', async () => {
    vi.mocked(getProtectionSummary).mockRejectedValueOnce(new Error('offline'))
    const wrapper = mount(ProtectedClipsSection)
    await flushPromises()
    expect(wrapper.text()).toContain('Could not load what is protected')

    vi.mocked(getProtectionSummary).mockResolvedValue(summary())
    useRefreshStore().bump()
    await flushPromises()
    expect(wrapper.text()).toContain('Always kept')
  })
})
