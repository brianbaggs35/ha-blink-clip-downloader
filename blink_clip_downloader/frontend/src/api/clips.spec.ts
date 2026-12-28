import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { vi } from 'vitest'
import {
  clipStreamUrl,
  clipThumbUrl,
  deleteClip,
  deleteClips,
  downloadNow,
  exportZip,
  getActivity,
  getCameras,
  getClip,
  getStats,
  getTags,
  listClips,
  setClipNote,
  setClipTags,
  starClip,
} from './clips'

function jsonResponse(body: unknown, ok = true) {
  return {
    ok,
    status: ok ? 200 : 500,
    statusText: ok ? 'OK' : 'Error',
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(JSON.stringify(body)),
  } as Response
}

describe('clips api', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn())
  })
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('listClips(): builds a query string from filters', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse([]))
    await listClips({
      camera: 'front',
      since: '2026-01-01',
      until: '2026-01-02',
      starred: true,
      source: 'pir',
      tag: 'delivery',
      search: 'box',
      sort: 'newest',
      limit: 48,
      offset: 0,
      notified: true,
    })
    const url = vi.mocked(fetch).mock.calls[0][0] as string
    expect(url).toContain('/api/clips?')
    expect(url).toContain('camera=front')
    expect(url).toContain('starred=1')
    expect(url).toContain('notified=1')
    expect(url).toContain('sort=newest')
  })

  it('listClips(): omits unset filters entirely', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse([]))
    await listClips()
    expect(fetch).toHaveBeenCalledWith('/api/clips', {})
  })

  it('listClips(): starred=false is sent explicitly as 0', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse([]))
    await listClips({ starred: false })
    const url = vi.mocked(fetch).mock.calls[0][0] as string
    expect(url).toContain('starred=0')
  })

  it('listClips(): archived=true appends archived=1', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse([]))
    await listClips({ archived: true })
    const url = vi.mocked(fetch).mock.calls[0][0] as string
    expect(url).toContain('archived=1')
  })

  it('listClips(): includeArchived asks for archived=all, and archived=true still wins', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse([]))
    await listClips({ includeArchived: true })
    expect(vi.mocked(fetch).mock.calls[0][0] as string).toContain('archived=all')
    await listClips({ includeArchived: true, archived: true })
    const url = vi.mocked(fetch).mock.calls[1][0] as string
    expect(url).toContain('archived=1')
    expect(url).not.toContain('archived=all')
  })

  it('listClips(): archived omitted when not set', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse([]))
    await listClips()
    const url = vi.mocked(fetch).mock.calls[0][0] as string
    expect(url).not.toContain('archived')
  })

  it('listClips(): forwards until/tag/search/recognized/archivePath', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse([]))
    await listClips({
      until: '2026-01-02',
      tag: 'delivery',
      search: 'box',
      recognized: true,
      archivePath: '/data/archives/2026-01.zip',
    })
    const url = vi.mocked(fetch).mock.calls[0][0] as string
    expect(url).toContain('until=2026-01-02')
    expect(url).toContain('tag=delivery')
    expect(url).toContain('search=box')
    expect(url).toContain('recognized=1')
    expect(url).toContain(`archive_path=${encodeURIComponent('/data/archives/2026-01.zip')}`)
  })

  it('setClipNote() puts the note', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ id: 'c1', note: 'hi' }))
    await expect(setClipNote('c1', 'hi')).resolves.toEqual({ id: 'c1', note: 'hi' })
    expect(fetch).toHaveBeenCalledWith(
      '/api/clips/c1/note',
      expect.objectContaining({ method: 'PUT', body: JSON.stringify({ note: 'hi' }) }),
    )
  })

  it('getClip() / deleteClip() / starClip() / setClipTags()', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({}))
    await getClip('c1')
    expect(fetch).toHaveBeenCalledWith('/api/clips/c1', {})
    await deleteClip('c1')
    expect(fetch).toHaveBeenCalledWith('/api/clips/c1', { method: 'DELETE' })
    await starClip('c1', true)
    expect(fetch).toHaveBeenCalledWith('/api/clips/c1/star', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ starred: true }),
    })
    await setClipTags('c1', ['a', 'b'])
    expect(fetch).toHaveBeenCalledWith('/api/clips/c1/tags', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tags: ['a', 'b'] }),
    })
  })

  it('clipStreamUrl() / clipThumbUrl() build ingress-relative URLs', () => {
    expect(clipStreamUrl('c1')).toBe('/api/clips/c1/stream')
    expect(clipThumbUrl('c1')).toBe('/api/clips/c1/thumb')
  })

  it('getCameras() / getStats() / getTags()', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse([]))
    await getCameras()
    expect(fetch).toHaveBeenCalledWith('/api/cameras', {})
    await getStats()
    expect(fetch).toHaveBeenCalledWith('/api/stats', {})
    await getTags()
    expect(fetch).toHaveBeenCalledWith('/api/tags', {})
  })

  it('getActivity(): defaults to 7 days', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse([]))
    await getActivity()
    expect(fetch).toHaveBeenCalledWith('/api/activity?days=7', {})
    await getActivity(30)
    expect(fetch).toHaveBeenCalledWith('/api/activity?days=30', {})
  })

  it('downloadNow(): POSTs with no body', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ triggered: true }))
    await downloadNow()
    expect(fetch).toHaveBeenCalledWith('/api/download-now', {
      method: 'POST',
      headers: undefined,
      body: undefined,
    })
  })

  function zipResponse(headers: Record<string, string>) {
    return {
      ok: true,
      status: 200,
      headers: new Headers(headers),
      blob: () => Promise.resolve(new Blob(['zip'])),
    } as unknown as Response
  }

  it('exportZip(): POSTs ids and resolves the ZIP with what it holds', async () => {
    vi.mocked(fetch).mockResolvedValue(zipResponse({ 'X-Export-Clips': '1', 'X-Export-Left-Out': '{"no_file":1}' }))
    const result = await exportZip(['a', 'b'])
    expect(result.included).toBe(1)
    expect(result.leftOut).toEqual({ no_file: 1 })
    expect(await result.blob.text()).toBe('zip')
    expect(fetch).toHaveBeenCalledWith('/api/clips/export-zip', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ids: ['a', 'b'] }),
    })
  })

  it('exportZip(): counts every id when the answer carries no counts', async () => {
    vi.mocked(fetch).mockResolvedValue(zipResponse({}))
    await expect(exportZip(['a', 'b'])).resolves.toMatchObject({ included: 2, leftOut: {} })
  })

  it('exportZip(): throws with the reason the server gave', async () => {
    vi.mocked(fetch).mockResolvedValue({
      ok: false,
      status: 400,
      text: () => Promise.resolve('Too many clips'),
    } as unknown as Response)
    await expect(exportZip(['a'])).rejects.toThrow('400: Too many clips')
  })

  it('deleteClips(): sends batches of 50 and adds the answers up', async () => {
    const ids = Array.from({ length: 120 }, (_, i) => `c${i}`)
    vi.mocked(fetch).mockImplementation((_url, opts) => {
      const batch = JSON.parse(opts?.body as string).ids as string[]
      if (batch.includes('c50')) return Promise.reject(new Error('offline'))
      return Promise.resolve(
        jsonResponse({
          deleted: batch.slice(2),
          missing: [batch[0]],
          failed: [{ id: batch[1], reason: 'file' }],
          drive_failed: 1,
        }),
      )
    })
    const result = await deleteClips(ids)
    expect(fetch).toHaveBeenCalledTimes(3)
    expect(result.deleted).toHaveLength(48 + 18)
    expect(result.missing).toEqual(['c0', 'c100'])
    expect(result.failed.filter((f) => f.reason === 'request')).toHaveLength(50)
    expect(result.failed).toContainEqual({ id: 'c101', reason: 'file' })
    expect(result.drive_failed).toBe(2)
  })
})
