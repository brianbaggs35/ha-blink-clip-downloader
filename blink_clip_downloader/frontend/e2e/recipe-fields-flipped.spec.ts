import type { Locator, Page } from '@playwright/test'
import { test, expect } from './coverage-fixtures'
import { AUTOMATION_RECIPES } from '../src/components/automations/recipes/automations'
import { SCRIPT_RECIPES } from '../src/components/automations/recipes/scripts'
import type { Recipe, RecipeField } from '../src/components/automations/recipes/types'

// automations-builders.spec.ts flips the options it knows change a recipe's
// shape. A recipe's generator reads each of its fields with a fallback, and
// a recipe grows a new field far more often than anyone writes a test for
// it, so this does what no one has to remember to: for every recipe, every
// field is emptied, then set to something else, and the YAML must still
// render, with nothing in it that is not YAML. A field the generator reads
// without a fallback shows here as an `undefined` or `NaN` in the preview.

const preview = (page: Page) => page.locator('.code-block')

async function openTab(page: Page, name: string) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="automations"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="automations"]')
  if (name !== 'Automations') await page.getByRole('tab', { name }).click()
}

async function pick(page: Page, recipe: Recipe) {
  await page.locator('.recipe-listbox').getByText(recipe.name, { exact: true }).click()
  await expect(page.locator('.recipe-title')).toContainText(recipe.name)
}

async function setField(page: Page, field: RecipeField, pass: 'empty' | 'filled') {
  const wrap: Locator = page.locator(`.recipe-field-${field.key}`)
  if ((await wrap.count()) === 0) return
  const input = page.locator(`#recipe-field-${field.key}`)
  switch (field.type) {
    case 'toggle':
      await wrap.getByRole('switch').click()
      break
    case 'number':
      await input.fill(pass === 'empty' ? '0' : String(field.max ?? field.min ?? 7))
      await input.blur()
      break
    case 'time':
      await input.fill(pass === 'empty' ? '' : '12:34')
      await input.blur()
      break
    case 'text':
      await input.fill(pass === 'empty' ? '' : 'x.y')
      await input.blur()
      break
    case 'select': {
      await wrap.locator('.p-select').click()
      const options = page.locator('.p-select-overlay [role="option"]')
      const count = await options.count()
      if (count > 0) await options.nth(pass === 'empty' ? 0 : count - 1).click()
      else await page.keyboard.press('Escape')
      await expect(page.locator('.p-select-overlay')).toHaveCount(0)
      break
    }
    case 'multiselect': {
      await wrap.locator('.p-multiselect').click()
      const options = page.locator('.p-multiselect-overlay [role="option"]')
      if ((await options.count()) > 0 && pass === 'filled') await options.first().click()
      await page.keyboard.press('Escape')
      await expect(page.locator('.p-multiselect-overlay')).toHaveCount(0)
      break
    }
  }
}

async function flipAll(page: Page, recipes: Recipe[]) {
  for (const recipe of recipes) {
    await pick(page, recipe)
    for (const pass of ['empty', 'filled'] as const) {
      for (const field of recipe.fields) await setField(page, field, pass)
      const yaml = await preview(page).first().innerText()
      expect(yaml, `${recipe.name} (${pass})`).not.toContain('undefined')
      expect(yaml, `${recipe.name} (${pass})`).not.toContain('NaN')
    }
  }
}

test('every automation recipe still builds when each of its fields is emptied and then filled', async ({ page }) => {
  test.setTimeout(300_000)
  page.setDefaultTimeout(10_000)
  await openTab(page, 'Automations')
  await flipAll(page, AUTOMATION_RECIPES)
})

test('every script recipe still builds when each of its fields is emptied and then filled', async ({ page }) => {
  test.setTimeout(300_000)
  page.setDefaultTimeout(10_000)
  await openTab(page, 'Scripts')
  await flipAll(page, SCRIPT_RECIPES)
})
