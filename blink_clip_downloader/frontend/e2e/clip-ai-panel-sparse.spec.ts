import type { Page, Route } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// clip-modal-ai.spec.ts and library-modal.spec.ts show the panel on a complete
// verdict. This scripts the answers the panel can be given when the analysis is
// thin (written by an older release, or by a detector that was off), what face
// recognition made of a clip in each of its outcomes, and the reports someone
// can make about it. The modal is the real one, opened on a seeded clip.

const CLIP = 'e2e-clip-004'

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

interface Script {
  result: Record<string, unknown> | null
  people: string[]
  facesFail: boolean
  reportFails: boolean
  reports: Record<string, unknown>[]
}

async function openPanel(page: Page, first: Script['result'], extra: Partial<Script> = {}) {
  const script: Script = { result: first, people: [], facesFail: false, reportFails: false, reports: [], ...extra }
  await page.route(`**/api/ai/results/${CLIP}`, (route) => json(route, script.result))
  await page.route(`**/api/ai/analyze/${CLIP}`, (route) => json(route, {}))
  await page.route(`**/api/ai/feedback/${CLIP}`, (route) => json(route, null))
  await page.route('**/api/ai/faces', (route) =>
    script.facesFail
      ? route.fulfill({ status: 500, body: '' })
      : json(route, { faces: script.people.map((name, i) => ({ id: `f${i}`, name })) }),
  )
  await page.route(`**/api/ai/faces/feedback/${CLIP}`, (route) => {
    script.reports.push(route.request().postDataJSON() as Record<string, unknown>)
    return script.reportFails ? route.fulfill({ status: 500, body: '' }) : json(route, { saved: true })
  })
  await page.goto('/?tab=library')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
  await page.locator(`.clip-card[data-id="${CLIP}"]`).click()
  const modal = page.locator('.modal-bg.open')
  await expect(modal).toBeVisible()
  // The clip's tags are drawn above the panel once its details arrive, pushing
  // the header down by about its own height. A click made as they land misses
  // it and leaves the panel closed.
  await expect(modal.locator('.tag-item', { hasText: 'delivery' })).toBeVisible()
  await modal.locator('.ai-panel-hdr').click()
  await expect(modal.locator('.ai-panel-hdr')).toHaveClass(/\bopen\b/)
  return { modal, script }
}

const base = {
  clip_id: CLIP,
  camera: 'Front Door',
  model: 'llava',
  is_suspicious: false,
  confidence: 0.5,
  summary: 'Nothing unusual.',
  frame_count: 3,
  analyzed_at: '2026-01-05T10:00:00Z',
  response_text: '',
  detected_objects: [],
  audio_labels: [],
  security_events: [],
}

test('an analysis with almost nothing in it still reads, and an unknown label gets a fallback picture', async ({
  page,
}) => {
  const { modal } = await openPanel(page, {
    clip_id: CLIP,
    is_suspicious: false,
    detected_objects: [{ label: 'kite', count: 1, detections: 0, max_confidence: 0.4 }],
    audio_labels: [{ label: 'Mystery noise', score: 0.5 }],
  })
  await expect(modal.getByText('Model: —')).toBeVisible()
  await expect(modal.locator('.ai-verdict-confidence')).toHaveText('0% confidence')
  await expect(modal.locator('.ai-verdict-summary')).toHaveCount(0)
  await expect(modal.locator('.detection-chip', { hasText: '📦 1 kite' })).toBeVisible()
  await expect(modal.locator('.detection-chip', { hasText: '🔊 Mystery noise' })).toBeVisible()
})

test('a security assessment with no scores shows a routine band, and says when the layer or a visit changed the verdict', async ({
  page,
}) => {
  const { modal } = await openPanel(page, {
    ...base,
    security_events: [
      { id: 2, event_type: 'door_used', severity: 'routine', detail: 'Used the door.', start_offset: 3 },
      { id: 1, event_type: 'contact_candidate', severity: 'suspicious', detail: 'Touched the car.', start_offset: 5 },
      { id: 3, event_type: 'loitering', severity: 'suspicious', detail: 'Stayed a while.', start_offset: 2 },
    ],
  })
  const section = modal.getByTestId('ai-security')
  await expect(section).toContainText('Routine · risk 0')
  await expect(section).toContainText('0%')
  await expect(section.locator('.ai-security-list li').first()).toContainText('Stayed a while.')
})

test('overrides are explained: flagged on detection evidence, and cleared as routine door use', async ({ page }) => {
  const { modal, script } = await openPanel(page, {
    ...base,
    severity: 'suspicious',
    risk_score: 80,
    evidence_quality: 0.9,
    risk_override_applied: true,
    security_events: [
      { id: 1, event_type: 'contact_candidate', severity: 'suspicious', detail: 'Touched.', start_offset: 1 },
    ],
  })
  await expect(modal.getByText('Flagged on detection evidence')).toBeVisible()
  script.result = {
    ...base,
    severity: 'routine',
    risk_score: 10,
    evidence_quality: 0.5,
    routine_visit_applied: true,
    security_events: [{ id: 1, event_type: 'door_used', severity: 'routine', detail: 'Door.', start_offset: 1 }],
  }
  await modal.getByRole('button', { name: '↺ Re-analyze' }).click()
  await expect(modal.getByTestId('ai-routine-visit')).toBeVisible()
  await expect(modal.getByText('Flagged on detection evidence')).toHaveCount(0)
})

test('what recognition made of the clip is said in a sentence for each outcome, with the faces counted when there were some', async ({
  page,
}) => {
  const { modal, script } = await openPanel(page, { ...base, face_outcome: 'no_faces', faces_seen: 0 })
  const line = modal.getByTestId('ai-face-outcome')
  await expect(line).toContainText('No face was found')
  const cases: [string, number, number | undefined, string][] = [
    ['recognized', 1, 1, 'Everyone whose face was seen is an approved household member. (1 face seen, 1 matched.)'],
    ['set_aside', 3, undefined, '(3 faces seen, 0 matched.)'],
    ['unfamiliar', 2, 0, 'matched nobody enrolled'],
    ['too_small', 0, 0, 'too small to identify'],
    ['not_approved', 0, 0, 'not approved for clearing alerts'],
    ['unexamined', 0, 0, "couldn't be checked for faces"],
    ['unclear', 0, 0, 'Faces too blurred, cut off or small to tell, with no household member'],
    ['unclear_ignorable', 0, 0, 'Ignore Unclear Faces'],
    ['extra_people', 0, 0, 'More people were in view'],
  ]
  for (const [outcome, seen, matched, words] of cases) {
    script.result = { ...base, face_outcome: outcome, faces_seen: seen, faces_matched: matched }
    await modal.getByRole('button', { name: '↺ Re-analyze' }).click()
    await expect(line).toContainText(words)
  }
  script.result = { ...base, face_outcome: 'something_new', faces_seen: 1 }
  await modal.getByRole('button', { name: '↺ Re-analyze' }).click()
  await expect(line).toHaveCount(0)
})

test('a face match that was wrong can be reported by the names on the verdict, and a refused report says so', async ({
  page,
}) => {
  const { modal, script } = await openPanel(
    page,
    { ...base, face_bypass_applied: true, face_bypass_names: 'Sam' },
    { reportFails: true },
  )
  await expect(modal.getByText('Face match (Sam) — correct?')).toBeVisible()
  await modal.getByRole('button', { name: /Wrong match/ }).click()
  await expect(page.getByText('Failed to save the report')).toBeVisible()
  script.reportFails = false
  await modal.getByRole('button', { name: /Wrong match/ }).click()
  await expect(modal.getByText('✓ Reported — thanks')).toBeVisible()
  expect(script.reports.at(-1)).toMatchObject({ report_type: 'false_positive', person_name: 'Sam' })
})

test('with two people enrolled a wrong match asks who, and can be cancelled; one person is attached without asking; none sends no name', async ({
  page,
}) => {
  const { modal, script } = await openPanel(page, { ...base }, { people: ['Alex', 'Sam'] })
  await modal.getByRole('button', { name: /Wrong match/ }).click()
  await expect(modal.getByText('Submit report')).toBeVisible()
  await modal.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(modal.getByRole('button', { name: /Wrong match/ })).toBeVisible()

  await modal.getByRole('button', { name: /Wrong match/ }).click()
  await modal.locator('#clip-ai-face-report-name').click()
  await page.getByRole('option', { name: 'Sam' }).click()
  await modal.getByRole('button', { name: /Submit report/ }).click()
  await expect(modal.getByText('✓ Reported — thanks')).toBeVisible()
  expect(script.reports.at(-1)).toMatchObject({ report_type: 'false_positive', person_name: 'Sam' })

  // One person enrolled: no question.
  script.people = ['Alex']
  await modal.getByRole('button', { name: '↺ Re-analyze' }).click()
  await modal.getByRole('button', { name: /Report a missed face match/ }).click()
  await expect(modal.getByText('✓ Reported — thanks')).toBeVisible()
  expect(script.reports.at(-1)).toMatchObject({ report_type: 'false_negative', person_name: 'Alex' })

  // Nobody enrolled, or the list of people cannot be read: the report goes with no name.
  script.people = []
  script.facesFail = true
  await modal.getByRole('button', { name: '↺ Re-analyze' }).click()
  await modal.getByRole('button', { name: /Report a missed face match/ }).click()
  await expect(modal.getByText('✓ Reported — thanks')).toBeVisible()
  expect(script.reports.at(-1)).toMatchObject({ report_type: 'false_negative', person_name: '' })
})

test('a closed panel cannot be tabbed into or pressed, so no report is sent before the names are read', async ({
  page,
}) => {
  const { modal, script } = await openPanel(page, { ...base }, { people: ['Alex', 'Sam'] })
  const header = modal.locator('.ai-panel-hdr')
  const wrongMatch = modal.getByRole('button', { name: /Wrong match/ })
  await expect(wrongMatch).toBeVisible()
  await header.click()

  await expect(wrongMatch.click({ timeout: 1000 })).rejects.toThrow()
  await header.focus()
  await page.keyboard.press('Tab')
  await expect(modal.locator('.ai-panel-body :focus')).toHaveCount(0)
  expect(script.reports).toEqual([])
})

test('a clip nobody analyzed says so and offers to; a failed analysis keeps the prompt', async ({ page }) => {
  const { modal, script } = await openPanel(page, null)
  await expect(modal.getByText('Not analyzed yet')).toBeVisible()
  await page.route(`**/api/ai/analyze/${CLIP}`, (route) => route.fulfill({ status: 500, body: '' }))
  await modal.getByRole('button', { name: /Analyze Now/ }).click()
  await expect(page.getByText('Analysis failed')).toBeVisible()
  await expect(modal.getByText('Not analyzed yet')).toBeVisible()
  expect(script.result).toBeNull()
})

test('a button pressed while the panel is still opening stays under the pointer', async ({ page }) => {
  const { modal } = await openPanel(page, { ...base }, { people: ['Alex', 'Sam'] })
  const header = modal.locator('.ai-panel-hdr')
  await header.click()
  // Slowed so the press below is certain to land during the animation.
  await page.addStyleTag({ content: '.ai-panel-body { transition-duration: 3s !important; }' })
  await header.click()
  // Held down for a moment, as on a slow machine: a button that moved meanwhile
  // never gets the click.
  await modal.getByRole('button', { name: /Wrong match/ }).click({ delay: 300 })
  await expect(modal.getByText('Submit report')).toBeVisible()
})
