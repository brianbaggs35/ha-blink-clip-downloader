import { afterEach, describe, expect, it, vi } from 'vitest'
import { getAlertMutes, getAlertRules, saveAlertRules, setAlertMute } from './alertRules'
import type { AlertRuleSet } from './types'

describe('alert rules api', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  function stubFetch() {
    const fetch = vi.fn<typeof globalThis.fetch>(() => Promise.resolve(new Response('{}')))
    vi.stubGlobal('fetch', fetch)
    return fetch
  }

  it('reads the rules and the mutes', async () => {
    const fetch = stubFetch()

    await getAlertRules()
    await getAlertMutes()

    expect(fetch.mock.calls.map(([url]) => url)).toEqual(['/api/settings/alert-rules', '/api/settings/alert-mutes'])
  })

  it('saves the whole rule set', async () => {
    const fetch = stubFetch()
    const rules = { default: {}, cameras: {}, people: ['person.sam'] } as unknown as AlertRuleSet

    await saveAlertRules(rules)

    const [url, opts] = fetch.mock.calls[0]
    expect(url).toBe('/api/settings/alert-rules')
    expect(opts!.method).toBe('PUT')
    expect(JSON.parse(opts!.body as string)).toEqual(rules)
  })

  it('mutes a camera', async () => {
    const fetch = stubFetch()

    await setAlertMute('Front Door', 60)

    const [url, opts] = fetch.mock.calls[0]
    expect(url).toBe('/api/settings/alert-mutes')
    expect(JSON.parse(opts!.body as string)).toEqual({ camera: 'Front Door', minutes: 60 })
  })
})
