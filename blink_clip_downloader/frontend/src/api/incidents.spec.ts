import { afterEach, describe, expect, it, vi } from 'vitest'
import { getIncidents, getIncidentSettings, saveIncidentSettings } from './incidents'

function stubFetch() {
  const fetch = vi.fn<typeof globalThis.fetch>(() => Promise.resolve(new Response('{}')))
  vi.stubGlobal('fetch', fetch)
  return fetch
}

describe('incidents api', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('asks for incidents with only the filters that are set', async () => {
    const fetch = stubFetch()

    await getIncidents()
    await getIncidents({ limit: 20, offset: 40, camera: 'Back Door', severity: 'critical', period: 'week' })

    expect(fetch.mock.calls[0][0]).toBe('/api/security/incidents')
    expect(fetch.mock.calls[1][0]).toBe(
      '/api/security/incidents?limit=20&offset=40&camera=Back+Door&severity=critical&period=week',
    )
  })

  it('reads and saves the settings', async () => {
    const fetch = stubFetch()
    const settings = { enabled: false, gap_minutes: 5, max_minutes: 45 }

    await getIncidentSettings()
    await saveIncidentSettings(settings)

    expect(fetch.mock.calls[0][0]).toBe('/api/settings/incidents')
    expect(fetch.mock.calls[1][1]?.method).toBe('PUT')
    expect(JSON.parse(fetch.mock.calls[1][1]?.body as string)).toEqual(settings)
  })
})
