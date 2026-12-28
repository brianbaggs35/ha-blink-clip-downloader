import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import InputNumber from 'primevue/inputnumber'
import ArchiveAgeLimit from './ArchiveAgeLimit.vue'
import { useConfirmStore } from '../../stores/confirm'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'

const URL = '/api/storage/archive/retention'
const NOTHING = { archives: 0, clips: 0, bytes: 0, kept_archives: 0 }
const DUE = { archives: 2, clips: 40, bytes: 3_221_225_472, kept_archives: 0 }
const OFF = { available: true, retention_days: 0, keep_suspicious: false, due: NOTHING }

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
  limit?: unknown
  limitOk?: boolean
  preview?: unknown
  previewOk?: boolean
  saveOk?: boolean
}

function server(options: Server = {}) {
  const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
    if (url === `${URL}/preview`)
      return Promise.resolve(jsonResponse(options.preview ?? NOTHING, options.previewOk ?? true))
    if (opts?.method === 'PUT') return Promise.resolve(jsonResponse({ saved: true }, options.saveOk ?? true))
    return Promise.resolve(jsonResponse(options.limit ?? OFF, options.limitOk ?? true))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

async function mountCard() {
  const wrapper = mount(ArchiveAgeLimit)
  await flushPromises()
  return wrapper
}

async function save(wrapper: VueWrapper, days: number | null) {
  wrapper.findComponent(InputNumber).vm.$emit('update:modelValue', days)
  await flushPromises()
  await wrapper.find('button.p-button').trigger('click')
  await flushPromises()
}

function calls(fetchMock: ReturnType<typeof server>, method: string): unknown[] {
  return fetchMock.mock.calls
    .filter(([, opts]) => opts?.method === method)
    .map(([, opts]) => JSON.parse(String(opts!.body)))
}

describe('ArchiveAgeLimit', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('says that every archive is kept without a limit', async () => {
    server()
    const wrapper = await mountCard()
    expect(wrapper.text()).toContain('Every archive is kept.')
  })

  it('shows the saved limit, what it deletes next and what it keeps', async () => {
    server({ limit: { ...OFF, retention_days: 90, due: { ...DUE, kept_archives: 3 } } })
    const wrapper = await mountCard()

    expect(wrapper.findComponent(InputNumber).props('modelValue')).toBe(90)
    expect(wrapper.text()).toContain('2 monthly archive(s) (40 clip(s), 3.00 GB) will be deleted at the next check')
    expect(wrapper.text()).toContain('Older archive(s) kept: 3. Each holds a starred clip,')
  })

  it('names suspicious clips when they are kept, with nothing due', async () => {
    server({
      limit: { ...OFF, retention_days: 90, keep_suspicious: true, due: { ...NOTHING, kept_archives: 1 } },
    })
    const wrapper = await mountCard()

    expect(wrapper.text()).toContain('No archive is due for deletion.')
    expect(wrapper.text()).toContain('a starred or suspicious clip')
  })

  it('saves a limit that deletes nothing without asking', async () => {
    const fetchMock = server()
    const wrapper = await mountCard()

    await save(wrapper, 90)

    expect(useConfirmStore().open).toBe(false)
    expect(calls(fetchMock, 'POST')).toEqual([{ retention_days: 90 }])
    expect(calls(fetchMock, 'PUT')).toEqual([{ retention_days: 90 }])
    expect(useToastStore().message).toBe('Archive age limit saved')
  })

  it('saves an emptied box as no limit, without a preview', async () => {
    const fetchMock = server()
    const wrapper = await mountCard()

    await save(wrapper, null)

    expect(calls(fetchMock, 'POST')).toEqual([])
    expect(calls(fetchMock, 'PUT')).toEqual([{ retention_days: 0 }])
  })

  it.each([true, false])('asks before a limit that deletes, and saves only if agreed: %s', async (answer) => {
    const fetchMock = server({ preview: { ...DUE, bytes: 0 } })
    const wrapper = await mountCard()
    const confirm = useConfirmStore()

    await save(wrapper, 30)
    expect(confirm.title).toBe('Delete old archives?')
    expect(confirm.message).toContain('2 monthly archive(s) (40 clip(s), 0 KB)')
    expect(calls(fetchMock, 'PUT')).toEqual([])
    confirm.settle(answer)
    await flushPromises()

    expect(calls(fetchMock, 'PUT')).toEqual(answer ? [{ retention_days: 30 }] : [])
  })

  it.each(['previewOk', 'saveOk'] as const)('reports a failure to save (%s)', async (which) => {
    const fetchMock = server({ [which]: false })
    const wrapper = await mountCard()

    await save(wrapper, 30)

    expect(useToastStore().message).toBe('Could not save the archive age limit')
    if (which === 'previewOk') expect(calls(fetchMock, 'PUT')).toEqual([])
  })

  it('keeps a typed value that is not saved yet through a refresh', async () => {
    server({ limit: { ...OFF, retention_days: 60 } })
    const wrapper = await mountCard()
    const box = () => wrapper.findComponent(InputNumber)
    box().vm.$emit('update:modelValue', 90)

    server({ limit: { ...OFF, retention_days: 30 } })
    useRefreshStore().tick++
    await flushPromises()
    expect(box().props('modelValue')).toBe(90)

    // Untouched, it follows the saved limit.
    box().vm.$emit('update:modelValue', 30)
    server({ limit: { ...OFF, retention_days: 45 } })
    useRefreshStore().tick++
    await flushPromises()
    expect(box().props('modelValue')).toBe(45)
  })

  it('says when the library is off', async () => {
    server({ limit: { available: false } })
    const wrapper = await mountCard()

    expect(wrapper.text()).toContain('needs the clip library')
    expect(wrapper.findComponent(InputNumber).exists()).toBe(false)
  })

  it('says when the limit could not be loaded, and loads it on refresh', async () => {
    server({ limitOk: false })
    const wrapper = await mountCard()
    expect(wrapper.text()).toContain('Could not load the archive age limit.')

    server()
    useRefreshStore().tick++
    await flushPromises()

    expect(wrapper.text()).toContain('Every archive is kept.')
  })
})
