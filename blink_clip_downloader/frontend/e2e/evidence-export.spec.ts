import { createHash } from 'node:crypto'
import { readFile, writeFile } from 'node:fs/promises'
import { inflateRawSync } from 'node:zlib'
import { pathToFileURL } from 'node:url'
import { test, expect } from './coverage-fixtures'

// The evidence export against the real server: the downloaded ZIP is opened
// here, its checksums recomputed and its report shown with the network off.
// Nothing is changed, so the clips it reads are free for other specs to use.
const WITH_VIDEO = 'e2e-biometrics-source'
// Seeded with a path that has no file behind it.
const WITHOUT_VIDEO = 'e2e-clip-000'

/** The members of a ZIP, read from its central directory. */
function unzip(data: Buffer): Map<string, Buffer> {
  const end = data.lastIndexOf(Buffer.from('PK\x05\x06', 'latin1'))
  const count = data.readUInt16LE(end + 10)
  let at = data.readUInt32LE(end + 16)
  const members = new Map<string, Buffer>()
  for (let i = 0; i < count; i++) {
    const method = data.readUInt16LE(at + 10)
    const size = data.readUInt32LE(at + 20)
    const nameLength = data.readUInt16LE(at + 28)
    const skip = data.readUInt16LE(at + 30) + data.readUInt16LE(at + 32)
    const local = data.readUInt32LE(at + 42)
    const name = data.toString('utf8', at + 46, at + 46 + nameLength)
    const from = local + 30 + data.readUInt16LE(local + 26) + data.readUInt16LE(local + 28)
    const stored = data.subarray(from, from + size)
    members.set(name, method === 0 ? stored : inflateRawSync(stored))
    at += 46 + nameLength + skip
  }
  return members
}

test.beforeEach(async ({ page }) => {
  await page.goto('/?tab=library')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
})

test('downloads a package whose checksums hold and whose report opens offline', async ({ page, context }, testInfo) => {
  for (const id of [WITH_VIDEO, WITHOUT_VIDEO]) {
    await page.locator(`.clip-card[data-id="${id}"] .sel-check`).click()
  }
  await page.getByRole('button', { name: 'Export evidence' }).click()
  const dialog = page.getByRole('dialog', { name: 'Export evidence for 2 clip(s)' })
  await expect(dialog.getByLabel('Include AI descriptions')).not.toBeChecked()
  await expect(dialog.getByLabel('Include names of recognized household members')).not.toBeChecked()
  await dialog.getByLabel('Notes to put in the report').fill('Claim 42 <b>broken gate</b>')

  const download = page.waitForEvent('download')
  await dialog.getByRole('button', { name: 'Create package' }).click()
  const zip = await download
  expect(zip.suggestedFilename()).toBe('blink-evidence.zip')
  await expect(dialog).toHaveCount(0)
  await expect(page.getByText('Downloaded an evidence package for 1 of 2 clip(s).')).toBeVisible()

  const members = unzip(await readFile(await zip.path()))
  const sums = members.get('checksums.txt')!.toString('utf8')
  const listed = sums.split('\n').filter((line) => line && !line.startsWith('#'))
  expect(listed.map((line) => line.slice(66)).sort()).toEqual(
    [...members.keys()].filter((name) => name !== 'checksums.txt').sort(),
  )
  for (const line of listed) {
    const [digest, name] = [line.slice(0, 64), line.slice(66)]
    expect(createHash('sha256').update(members.get(name)!).digest('hex'), name).toBe(digest)
  }
  expect([...members.keys()].some((name) => name.startsWith('videos/') && name.endsWith('.mp4'))).toBe(true)
  expect([...members.keys()].some((name) => name.startsWith('keyframes/') && name.endsWith('.jpg'))).toBe(true)

  const report = testInfo.outputPath('report.html')
  await writeFile(report, members.get('report.html')!)
  // A second page, so the app page keeps what it has counted for coverage.
  const viewer = await context.newPage()
  await context.setOffline(true)
  await viewer.goto(pathToFileURL(report).href)
  // The note is shown as typed, not read as HTML.
  await expect(viewer.getByText('Claim 42 <b>broken gate</b>')).toBeVisible()
  await expect(viewer.getByText('Selected but not included')).toBeVisible()
  await expect(viewer.locator('img')).toHaveCount(1)
  expect(await viewer.locator('img').evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0)
  await context.setOffline(false)
  await viewer.close()
  await page.getByRole('button', { name: '✕ Cancel' }).click()
})

test('says why when no selected clip has a video to package', async ({ page }) => {
  await page.locator(`.clip-card[data-id="${WITHOUT_VIDEO}"] .sel-check`).click()
  await page.getByRole('button', { name: 'Export evidence' }).click()
  const dialog = page.getByRole('dialog', { name: 'Export evidence for 1 clip(s)' })
  await dialog.getByRole('button', { name: 'Create package' }).click()

  await expect(dialog.getByText('No clip files found on disk')).toBeVisible()
  await dialog.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(dialog).toHaveCount(0)
  await page.getByRole('button', { name: '✕ Cancel' }).click()
})
