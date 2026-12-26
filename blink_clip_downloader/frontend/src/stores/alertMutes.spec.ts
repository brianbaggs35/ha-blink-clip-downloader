import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useAlertMutesStore } from './alertMutes'

const MUTE = { camera: 'Porch', until: '2026-12-26T12:00:00+00:00' }

function answer(body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body)))
}

describe('alert mutes store', () => {
  beforeEach(() => setActivePinia(createPinia()))
  afterEach(() => vi.unstubAllGlobals())

  it('reads the running mutes', async () => {
    vi.stubGlobal('fetch', () => answer({ mutes: [MUTE] }))
    const store = useAlertMutesStore()

    await store.load()

    expect(store.mutes).toEqual([MUTE])
  })

  it('keeps the last answer when a read fails, and none when there is no list', async () => {
    const fetch = vi.fn()
    fetch.mockReturnValueOnce(answer({ mutes: [MUTE] }))
    fetch.mockReturnValueOnce(Promise.reject(new Error('offline')))
    fetch.mockReturnValueOnce(answer({}))
    vi.stubGlobal('fetch', fetch)
    const store = useAlertMutesStore()

    await store.load()
    await store.load()
    expect(store.mutes).toEqual([MUTE])

    await store.load()
    expect(store.mutes).toEqual([])
  })

  it('does not let a slow read undo a change', async () => {
    let finishRead!: (response: Response) => void
    const fetch = vi.fn()
    fetch.mockReturnValueOnce(new Promise<Response>((resolve) => (finishRead = resolve)))
    fetch.mockReturnValueOnce(answer({ mutes: [MUTE] }))
    vi.stubGlobal('fetch', fetch)
    const store = useAlertMutesStore()

    const reading = store.load()
    await store.set('Porch', 60)
    finishRead(new Response(JSON.stringify({ mutes: [] })))
    await reading

    expect(store.mutes).toEqual([MUTE])
  })
})
