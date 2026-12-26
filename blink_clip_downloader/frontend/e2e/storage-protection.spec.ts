import { appApiUrl, test, expect } from './coverage-fixtures'
import type { Page } from '@playwright/test'

// The Storage tab's Protected Clips card. The figures come from the real
// server (ClipProtection over the seeded library); only the delete_oldest
// setting, which is add-on configuration, is answered for it.

const SCRATCH_CLIP = 'e2e-scratch-star'

async function openStorage(page: Page) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="storage"]').click()
  return page.locator('.protection-card')
}

async function starredCount(page: Page): Promise<number> {
  const summary = (await (await page.request.get(appApiUrl('/api/storage/protection'))).json()) as {
    starred: { count: number }
  }
  return summary.starred.count
}

async function star(page: Page, starred: boolean) {
  const response = await page.request.put(appApiUrl(`/api/clips/${SCRATCH_CLIP}/star`), { data: { starred } })
  expect(response.ok()).toBe(true)
}

test('a starred clip is counted as protected from cleanup @standalone', async ({ page }) => {
  const clips = (await (await page.request.get(appApiUrl('/api/clips?limit=500'))).json()) as
    { id: string; starred: boolean }[] | { items: { id: string; starred: boolean }[] }
  const list = Array.isArray(clips) ? clips : clips.items
  const wasStarred = list.find((clip) => clip.id === SCRATCH_CLIP)?.starred ?? false
  await star(page, false)
  const before = await starredCount(page)

  try {
    await star(page, true)
    const card = await openStorage(page)

    await expect(card).toContainText('protected from cleanup')
    await expect(card).toContainText(`Always kept (${before + 1} clip`)
    await expect(card).toContainText('Pause downloading; nothing is deleted')
    await expect(card.getByRole('progressbar')).toBeVisible()
  } finally {
    await star(page, wasStarred)
  }
})

test('deleting the oldest clips at the limit is shown with its warning', async ({ page }) => {
  await page.route('**/api/storage/protection', (route) =>
    route.fulfill({
      json: {
        available: true,
        keep_suspicious: true,
        full_action: 'delete_oldest',
        quota_bytes: 10 * 1024 ** 3,
        used_bytes: 9 * 1024 ** 3,
        protected: { count: 3, bytes: 1024 ** 3 },
        starred: { count: 2, bytes: 1024 ** 2 },
        suspicious: { count: 1, bytes: 1024 ** 2 },
        pending_upload: { count: 1, bytes: 1024 ** 2 },
      },
    }),
  )

  const card = await openStorage(page)

  await expect(card).toContainText('9.00 GB of 10.00 GB')
  await expect(card).toContainText('Kept (1 clip, 1.0 MB)')
  await expect(card).toContainText('Kept until uploaded (1 clip, 1.0 MB)')
  await expect(card).toContainText('Delete the oldest unprotected clips')
  await expect(card).toContainText('Clips deleted to make room are gone for good')
})
