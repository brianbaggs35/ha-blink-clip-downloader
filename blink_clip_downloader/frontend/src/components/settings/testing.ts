// Fixtures shared by the Settings specs. Not a spec itself.
import { vi } from 'vitest'
import type { AlertRule, AlertRulesView } from '../../api/types'

export function rule(overrides: Partial<AlertRule> = {}): AlertRule {
  return {
    quiet_enabled: false,
    quiet_start: '22:00',
    quiet_end: '07:00',
    away_only: false,
    min_severity: '',
    critical_always: true,
    ...overrides,
  }
}

export function view(overrides: Partial<AlertRulesView> = {}): AlertRulesView {
  return {
    available: true,
    rules: { default: rule(), cameras: {}, people: [] },
    load_failed: false,
    cameras: ['Front Door', 'Garage'],
    people: [{ entity_id: 'person.sam', name: 'Sam', state: 'home' }],
    mutes: [],
    held: [],
    severity_available: true,
    clock: { now: '21:45', timezone: 'CET' },
    alerts_configured: true,
    mute_button: true,
    ...overrides,
  }
}

export function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(typeof body === 'string' ? body : JSON.stringify(body), { status }))
}

export interface Sent {
  url: string
  body: Record<string, unknown>
}

/** Answers the alert rule endpoints from *state* and records every PUT. */
export function stubAlertApi(state: AlertRulesView = view(), put?: () => Promise<Response>) {
  const sent: Sent[] = []
  let current = state
  const fetch = vi.fn((url: string, init?: RequestInit) => {
    if (init?.method !== 'PUT') {
      return json(url === '/api/settings/alert-mutes' ? { mutes: current.mutes } : current)
    }
    const body = JSON.parse(init.body as string)
    sent.push({ url, body })
    if (put) return put()
    if (url === '/api/settings/alert-mutes') {
      const others = current.mutes.filter((mute) => mute.camera !== body.camera)
      const added = body.minutes ? [{ camera: body.camera, until: '2026-12-26T23:00:00+00:00' }] : []
      current = { ...current, mutes: [...others, ...added] }
      return json({ mutes: current.mutes })
    }
    current = { ...current, rules: body }
    return json(current)
  })
  vi.stubGlobal('fetch', fetch)
  return { sent, fetch, set: (next: AlertRulesView) => (current = next) }
}
