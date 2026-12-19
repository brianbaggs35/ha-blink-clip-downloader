import { appApiUrl, test, expect } from './coverage-fixtures'

// Two camera-name rules the Security Events and Vehicles tabs share with the
// rest of the add-on, checked against the real server and seeded database:
// a camera is matched case-insensitively, and a protected-vehicle zone can
// only be drawn on a frame from its own camera. Both run over HTTP with the
// page's own request context -- there is nothing to look at, and no
// navigation to throw the test's coverage away.

interface TimelineEvent {
  clip_id: string
  camera: string
}

async function timeline(request: import('@playwright/test').APIRequestContext, query = ''): Promise<TimelineEvent[]> {
  const res = await request.get(appApiUrl(`/api/security/timeline?limit=200${query}`))
  expect(res.ok()).toBe(true)
  return ((await res.json()) as { events: TimelineEvent[] }).events
}

test('the security timeline finds a camera whatever its capitalisation', async ({ request }) => {
  const all = await timeline(request)
  expect(all.length).toBeGreaterThan(0)
  const camera = all[0].camera
  const expected = all.filter((e) => e.camera === camera).map((e) => e.clip_id)

  const lower = await timeline(request, `&camera=${encodeURIComponent(camera.toLowerCase())}`)
  const upper = await timeline(request, `&camera=${encodeURIComponent(camera.toUpperCase())}`)
  expect(lower.map((e) => e.clip_id)).toEqual(expected)
  expect(upper.map((e) => e.clip_id)).toEqual(expected)
})

test('a protected-vehicle zone refuses a frame from another camera', async ({ request }) => {
  const all = await timeline(request)
  const foreign = all.find((e) => e.camera !== 'Test Scratch')
  expect(foreign).toBeDefined()

  const res = await request.put(appApiUrl('/api/vehicle/zone/Test%20Scratch'), {
    data: {
      zone: { shape: 'rect', x_min: 0.1, y_min: 0.1, x_max: 0.5, y_max: 0.5 },
      clip_id: foreign!.clip_id,
    },
  })
  expect(res.status()).toBe(400)
  expect(await res.text()).toContain('different camera')
})
