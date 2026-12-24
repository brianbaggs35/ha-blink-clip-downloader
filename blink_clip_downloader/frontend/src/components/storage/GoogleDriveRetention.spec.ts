import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import InputNumber from 'primevue/inputnumber'
import Select from 'primevue/select'
import GoogleDriveRetention from './GoogleDriveRetention.vue'
import { useConfirmStore } from '../../stores/confirm'
import { useToastStore } from '../../stores/toast'

const URL_PREVIEW = '/api/storage/gdrive/retention/preview'
const OFF = { retention_days: 0, max_size_gb: 0, limit_action: 'stop', usage: null, last_cleanup: null }

function jsonResponse(body: unknown, ok = true) {
  return {
    ok,
    status: ok ? 200 : 500,
    statusText: 'x',
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(''),
  } as Response
}

interface Server {
  rules?: unknown
  rulesOk?: boolean
  preview?: unknown
  previewOk?: boolean
  saveOk?: boolean
}

function server(options: Server = {}) {
  const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
    if (url === URL_PREVIEW)
      return Promise.resolve(jsonResponse(options.preview ?? { available: true }, options.previewOk ?? true))
    if (opts?.method === 'PUT') return Promise.resolve(jsonResponse({ saved: true }, options.saveOk ?? true))
    return Promise.resolve(jsonResponse(options.rules ?? OFF, options.rulesOk ?? true))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

async function mountSection(limitReached = false) {
  const wrapper = mount(GoogleDriveRetention, { props: { limitReached } })
  await flushPromises()
  return wrapper
}

async function enter(wrapper: VueWrapper, days: number | null, gb: number | null, action?: string) {
  const [daysInput, sizeInput] = wrapper.findAllComponents(InputNumber)
  daysInput!.vm.$emit('update:modelValue', days)
  sizeInput!.vm.$emit('update:modelValue', gb)
  if (action) wrapper.findComponent(Select).vm.$emit('update:modelValue', action)
  await flushPromises()
}

async function save(wrapper: VueWrapper) {
  await wrapper
    .findAll('button')
    .find((b) => b.text() === 'Save Cleanup Rules')!
    .trigger('click')
  await flushPromises()
}

function saved(fetchMock: ReturnType<typeof server>): unknown[] {
  return fetchMock.mock.calls
    .filter(([, opts]) => opts?.method === 'PUT')
    .map(([, opts]) => JSON.parse(String(opts!.body)))
}

describe('GoogleDriveRetention', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('says when the backup folder could not be read, and shows no limit warning', async () => {
    server()
    const wrapper = await mountSection()
    expect(wrapper.text()).toContain('The backup folder could not be read just now.')
    expect(wrapper.text()).not.toContain('The size limit is reached')
    expect(wrapper.text()).not.toContain('Last cleanup')
  })

  it('shows what the backups use, the starred ones and the last cleanup', async () => {
    server({
      rules: {
        ...OFF,
        usage: { files: 4, bytes: 3_221_225_472, protected_files: 1, protected_bytes: 5_242_880 },
        last_cleanup: { at: '2026-12-20T10:00:00+00:00', files: 2, bytes: 2_097_152 },
      },
    })
    const wrapper = await mountSection(true)
    expect(wrapper.text()).toContain('Backups in this folder: 4 file(s), 3.00 GB.')
    expect(wrapper.text()).toContain('1 of them (5.0 MB) belong to protected clips and are never deleted.')
    expect(wrapper.text()).toContain("Last cleanup moved 2 backup(s) (2.0 MB) to Drive's trash")
    expect(wrapper.text()).toContain('The size limit is reached')
  })

  it('shows an empty folder as nothing used', async () => {
    server({ rules: { ...OFF, usage: { files: 0, bytes: 0, protected_files: 0, protected_bytes: 0 } } })
    const wrapper = await mountSection()
    expect(wrapper.text()).toContain('Backups in this folder: 0 file(s), 0 KB.')
    expect(wrapper.text()).not.toContain('protected clips and are never deleted.')
  })

  it('reports rules that cannot be loaded', async () => {
    server({ rulesOk: false })
    const wrapper = await mountSection()
    expect(wrapper.text()).toContain('Could not load the cleanup rules.')
  })

  it('saves rules that delete nothing without asking, treating an empty box as off', async () => {
    const fetchMock = server()
    const wrapper = await mountSection()
    await enter(wrapper, null, null)
    await save(wrapper)
    await enter(wrapper, 0, 5)
    await save(wrapper)

    expect(saved(fetchMock)).toEqual([
      { retention_days: 0, max_size_gb: 0, limit_action: 'stop' },
      { retention_days: 0, max_size_gb: 5, limit_action: 'stop' },
    ])
    expect(fetchMock.mock.calls.some(([url]) => url === URL_PREVIEW)).toBe(false)
    expect(useToastStore().message).toBe('Cleanup rules saved')
  })

  it('asks before deleting, and saves nothing when told no', async () => {
    const fetchMock = server({ preview: { available: true, delete_files: 3, delete_bytes: 1_048_576 } })
    const wrapper = await mountSection()
    await enter(wrapper, 30, 0)
    await save(wrapper)

    const confirm = useConfirmStore()
    expect(confirm.message).toContain("Saving moves 3 backup(s) (1.0 MB) to Google Drive's trash now.")
    confirm.settle(false)
    await flushPromises()
    expect(saved(fetchMock)).toEqual([])

    await save(wrapper)
    confirm.settle(true)
    await flushPromises()
    expect(saved(fetchMock)).toEqual([{ retention_days: 30, max_size_gb: 0, limit_action: 'stop' }])
  })

  it('counts a preview with no size as nothing', async () => {
    server({ preview: { available: true, delete_files: 1 } })
    const wrapper = await mountSection()
    await enter(wrapper, 30, 0)
    await save(wrapper)
    expect(useConfirmStore().message).toContain('Saving moves 1 backup(s) (0 KB)')
  })

  it('does not ask when deleting the oldest would delete nothing yet', async () => {
    const fetchMock = server({ preview: { available: true, delete_files: 0, delete_bytes: 0 } })
    const wrapper = await mountSection()
    await enter(wrapper, 0, 10, 'delete_oldest')
    await save(wrapper)

    expect(useConfirmStore().open).toBe(false)
    expect(saved(fetchMock)).toEqual([{ retention_days: 0, max_size_gb: 10, limit_action: 'delete_oldest' }])
  })

  it('asks when there is no count of what would be deleted', async () => {
    const fetchMock = server({ preview: { available: false } })
    const wrapper = await mountSection()
    await enter(wrapper, 7, 0)
    await save(wrapper)

    const confirm = useConfirmStore()
    expect(confirm.message).toContain('there is no count of what these rules would delete')
    confirm.settle(true)
    await flushPromises()
    expect(saved(fetchMock)).toHaveLength(1)
  })

  it('saves nothing when the preview fails', async () => {
    const fetchMock = server({ previewOk: false })
    const wrapper = await mountSection()
    await enter(wrapper, 7, 0)
    await save(wrapper)

    expect(saved(fetchMock)).toEqual([])
    expect(useToastStore().message).toBe('Could not save the cleanup rules')
  })

  it('reports a save that fails', async () => {
    server({ saveOk: false })
    const wrapper = await mountSection()
    await save(wrapper)
    expect(useToastStore().message).toBe('Could not save the cleanup rules')
  })
})
