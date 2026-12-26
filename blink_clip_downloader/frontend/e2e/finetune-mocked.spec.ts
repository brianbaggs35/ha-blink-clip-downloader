import type { Page, Route } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// mocked-integrations.spec.ts walks the fine-tuning card through one good
// round trip. This scripts the rest: a list that cannot be loaded, a name left
// blank, every call the add-on refuses, a fine-tune with only an id, training
// that finds nothing to learn from, and a fine-tune with nothing saved yet.

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

interface Script {
  list: { status?: number; body?: unknown }
  untrained: { status?: number; body?: unknown }
  calls: string[]
  fail: Set<string>
  train: Record<string, unknown>
  save: Record<string, unknown>
  checkpoints: unknown[]
}

async function openCard(page: Page, over: Partial<Script> = {}) {
  const s: Script = {
    list: { body: { enabled: true, finetunes: [{ finetune_id: 'ft-1' }, { id: 'ft-2', name: 'Named' }, {}] } },
    untrained: { body: {} },
    calls: [],
    fail: new Set(),
    train: { trained: 0 },
    save: { saved: false },
    checkpoints: [],
    ...over,
  }
  await page.route('**/api/ai/status', async (route) => {
    const response = await route.fetch()
    const status = await response.json()
    await route.fulfill({ response, json: { ...status, enabled: true, provider: 'moondream_cloud' } })
  })
  await page.route('**/api/ai/feedback/untrained-count', (route) =>
    json(route, s.untrained.body ?? {}, s.untrained.status ?? 200),
  )
  await page.route(/\/api\/ai\/finetune(\/.*)?$/, (route) => {
    const method = route.request().method()
    const path = new URL(route.request().url()).pathname.replace(/^.*\/api\/ai\/finetune/, '')
    const key = `${method} ${path || '/'}`
    s.calls.push(key)
    if (key === 'GET /') return json(route, s.list.body ?? {}, s.list.status ?? 200)
    if (s.fail.has(key)) return route.fulfill({ status: 500, body: '' })
    if (path.endsWith('/train')) return json(route, s.train)
    if (path.endsWith('/save-checkpoint')) return json(route, s.save)
    if (path.endsWith('/checkpoints')) return json(route, { enabled: true, checkpoints: s.checkpoints })
    if (path.endsWith('/activate')) return json(route, { activated: true, model: 'm' })
    if (method === 'POST') return json(route, { finetune_id: 'new' })
    return json(route, { deleted: true })
  })
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')
  const card = page.locator('.p-card').filter({ has: page.locator('h3', { hasText: 'Fine-Tuning' }) })
  await expect(card).toBeVisible()
  return { s, card }
}

test('a list that cannot be loaded says so, and a reply with no list is an empty one', async ({ page }) => {
  const { card } = await openCard(page, { list: { status: 500, body: {} } })
  await expect(card).toContainText('Failed to load fine-tunes')
})

test('a reply with nothing in it shows no fine-tunes and a pending count of zero', async ({ page }) => {
  const { card } = await openCard(page, { list: { body: {} } })
  await expect(card).toContainText('No fine-tunes yet')
})

test('fine-tunes known only by an id, or by nothing, are still listed; the feedback count failing costs nothing', async ({
  page,
}) => {
  const { card } = await openCard(page, { untrained: { status: 500, body: {} } })
  await expect(card).toContainText('ft-1')
  await expect(card).toContainText('Named')
  await expect(card).toContainText('—')
  await expect(card.getByRole('button', { name: /Train from Feedback \(0\)/ }).first()).toBeVisible()
})

test('a blank name is turned away, a refused create says so, and a created one clears the field', async ({ page }) => {
  const { s, card } = await openCard(page)
  await card.getByRole('button', { name: '+ New Fine-tune' }).click()
  await expect(page.getByText('Enter a name for the fine-tune')).toBeVisible()
  expect(s.calls).not.toContain('POST /')

  await card.locator('#finetune-new-name').fill('  Mine  ')
  await card.locator('#finetune-new-rank').click()
  await page.getByRole('option', { name: 'Rank 32' }).click()
  s.fail.add('POST /')
  await card.getByRole('button', { name: '+ New Fine-tune' }).click()
  await expect(page.getByText('Failed to create fine-tune')).toBeVisible()
  await expect(card.locator('#finetune-new-name')).toHaveValue('  Mine  ')

  s.fail.clear()
  await card.getByRole('button', { name: '+ New Fine-tune' }).click()
  await expect(page.getByText('Fine-tune created')).toBeVisible()
  await expect(card.locator('#finetune-new-name')).toHaveValue('')
})

test('training that learns nothing, that says why, and that fails are each reported', async ({ page }) => {
  const { s, card } = await openCard(page)
  const train = card.getByRole('button', { name: /Train from Feedback/ }).first()
  await train.click()
  await expect(page.getByText('No new feedback to train on')).toBeVisible()
  s.train = { trained: 0, message: 'Nothing new since the last run.' }
  await train.click()
  await expect(page.getByText('Nothing new since the last run.')).toBeVisible()
  s.fail.add('POST /ft-1/train')
  await train.click()
  await expect(page.getByText('Training failed')).toBeVisible()
})

test('saving a checkpoint can report that it was not saved, and can fail', async ({ page }) => {
  const { s, card } = await openCard(page)
  const save = card.getByRole('button', { name: '💾 Save Checkpoint' }).first()
  await save.click()
  await expect(page.getByText('Failed to save checkpoint').last()).toBeVisible()
  s.save = { saved: true }
  await save.click()
  await expect(page.getByText('Checkpoint saved')).toBeVisible()
  s.fail.add('POST /ft-1/save-checkpoint')
  await save.click()
  await expect(page.getByText('Failed to save checkpoint').last()).toBeVisible()
})

test('a fine-tune with no checkpoints says so, one that cannot be read says that, and activating can fail', async ({
  page,
}) => {
  const { s, card } = await openCard(page)
  const checkpoints = card.getByRole('button', { name: 'Checkpoints' }).first()
  await checkpoints.click()
  await expect(page.getByText('No checkpoints saved yet for this fine-tune')).toBeVisible()
  s.fail.add('GET /ft-1/checkpoints')
  await checkpoints.click()
  await expect(page.getByText('Failed to load checkpoints')).toBeVisible()

  s.fail.clear()
  s.checkpoints = [{ step: 4 }]
  s.fail.add('POST /ft-1/activate')
  await checkpoints.click()
  await expect(card).toContainText('Step 4')
  await card.getByRole('button', { name: 'Activate' }).click()
  await expect(page.getByText('Failed to activate checkpoint')).toBeVisible()
})

test('deleting can be declined and can fail', async ({ page }) => {
  const { s, card } = await openCard(page)
  await card.locator('button').filter({ hasText: '🗑' }).first().click()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(s.calls).not.toContain('DELETE /ft-1')
  s.fail.add('DELETE /ft-1')
  await card.locator('button').filter({ hasText: '🗑' }).first().click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Failed to delete fine-tune')).toBeVisible()
})
