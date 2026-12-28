import { test, expect } from './coverage-fixtures'

// The device is set to light here; the other specs run on a dark one (see
// playwright.config.ts).
test.use({ colorScheme: 'light' })

test('the theme follows the device until the button picks the other one', async ({ page }) => {
  await page.goto('/?tab=library')
  const body = page.locator('body')
  await expect(body).toHaveClass(/light/)
  await page.emulateMedia({ colorScheme: 'dark' })
  await expect(body).toHaveClass(/dark/)

  // A picked look stays when the device changes, and after a reload.
  await page.getByRole('button', { name: 'Switch to light theme' }).click()
  await page.reload()
  await expect(body).toHaveClass(/light/)

  // Pressing back to the device's look starts following again.
  await page.getByRole('button', { name: 'Switch to dark theme' }).click()
  await expect(body).toHaveClass(/dark/)
  await page.emulateMedia({ colorScheme: 'light' })
  await expect(body).toHaveClass(/light/)
})

// A stand-in for the page Home Assistant frames the add-on in. The real one
// is covered by the Home Assistant integration job (e2e/ha_integration_smoke.mjs).
const HOME_ASSISTANT = `<!doctype html>
<html style="background-color: #111111">
  <body>
    <home-assistant></home-assistant>
    <iframe src="/" style="width: 1100px; height: 700px"></iframe>
  </body>
</html>`

test('@standalone inside Home Assistant the theme follows the colour it paints', async ({ page }) => {
  await page.route('**/stand-in-home-assistant', (route) =>
    route.fulfill({ contentType: 'text/html', body: HOME_ASSISTANT }),
  )
  await page.goto('/stand-in-home-assistant')
  const body = page.frameLocator('iframe').locator('body')
  // Dark, although the device is set to light.
  await expect(body).toHaveClass(/dark/)

  await page.evaluate(() => {
    document.documentElement.style.backgroundColor = '#fafafa'
  })
  await expect(body).toHaveClass(/light/)
})
