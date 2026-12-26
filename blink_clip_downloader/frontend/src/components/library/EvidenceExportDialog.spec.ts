import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import Dialog from 'primevue/dialog'
import EvidenceExportDialog from './EvidenceExportDialog.vue'

const saveBlob = vi.hoisted(() => vi.fn())
vi.mock('../backup/saveBlob', () => ({ saveBlob }))

function zipResponse() {
  return {
    ok: true,
    status: 200,
    headers: new Headers({ 'X-Export-Clips': '2', 'X-Export-Left-Out': '{}' }),
    blob: () => Promise.resolve(new Blob(['zip'])),
  } as unknown as Response
}

// The dialog is teleported to <body>, so it is read from there.
async function open() {
  const wrapper = mount(EvidenceExportDialog, { props: { clipIds: ['a', 'b'] }, attachTo: document.body })
  await flushPromises()
  return wrapper
}

const body = () => new DOMWrapper(document.body)

const button = (text: string) =>
  body()
    .findAll('button')
    .find((b) => b.text().includes(text))!

enableAutoUnmount(afterEach)

describe('EvidenceExportDialog', () => {
  const fetchMock = vi.fn()

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    fetchMock.mockReset()
    saveBlob.mockReset()
  })

  const sent = () => JSON.parse(fetchMock.mock.calls[0]![1].body)

  it('sends nothing extra unless asked', async () => {
    fetchMock.mockResolvedValue(zipResponse())
    const wrapper = await open()
    expect(body().text()).toContain('Export evidence for 2 clip(s)')

    await button('Create package').trigger('click')
    await flushPromises()

    expect(fetchMock.mock.calls[0]![0]).toContain('/api/clips/export-evidence')
    expect(sent()).toEqual({ ids: ['a', 'b'], include_ai: false, include_names: false, note: '' })
    expect(saveBlob).toHaveBeenCalledWith(expect.anything(), 'blink-evidence.zip')
    expect(wrapper.emitted('exported')![0]![0]).toMatchObject({ included: 2, leftOut: {} })
  })

  it('sends the note and whatever was ticked', async () => {
    fetchMock.mockResolvedValue(zipResponse())
    await open()
    await body().find('textarea').setValue('Claim 42')
    for (const box of body().findAll('input[type="checkbox"]')) {
      await box.setValue(true)
    }

    await button('Create package').trigger('click')
    await flushPromises()

    expect(sent()).toEqual({ ids: ['a', 'b'], include_ai: true, include_names: true, note: 'Claim 42' })
  })

  it('cannot be closed or changed while the package is being made', async () => {
    let answer!: (response: Response) => void
    fetchMock.mockReturnValue(new Promise<Response>((resolve) => (answer = resolve)))
    const wrapper = await open()

    await button('Create package').trigger('click')

    expect(button('Creating…').attributes('disabled')).toBeDefined()
    expect(button('Cancel').attributes('disabled')).toBeDefined()
    expect(wrapper.findComponent(Dialog).props('closable')).toBe(false)
    answer(zipResponse())
    await flushPromises()
    expect(wrapper.findComponent(Dialog).props('closable')).toBe(true)
  })

  it('shows why it failed and stays open', async () => {
    fetchMock.mockResolvedValue(new Response('No clip files found on disk', { status: 404 }))
    const wrapper = await open()

    await button('Create package').trigger('click')
    await flushPromises()

    expect(body().text()).toContain('No clip files found on disk')
    expect(wrapper.emitted('exported')).toBeUndefined()
    expect(saveBlob).not.toHaveBeenCalled()
  })

  it('closes on Cancel and on the close button', async () => {
    const wrapper = await open()
    await button('Cancel').trigger('click')
    wrapper.findComponent(Dialog).vm.$emit('update:visible', false)
    expect(wrapper.emitted('close')).toHaveLength(2)
  })
})
