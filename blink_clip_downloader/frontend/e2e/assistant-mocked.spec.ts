import { test, expect } from './coverage-fixtures'
import type { Page, Route } from '@playwright/test'

// assistant.spec.ts talks to the real server with a stand-in provider, so
// every question is answered and every chat is made by the add-on itself.
// These tests script the endpoints instead, which is the only way to see what
// the tab does when a provider cannot chat, when a chat cannot be opened, or
// when a question comes back with an error.

interface Chat {
  id: string
  title: string
  created_at: string
  updated_at: string
  message_count: number
  messages: Array<Record<string, unknown>>
}

interface Opts {
  status?: Record<string, unknown>
  chats?: Chat[]
  failStatus?: boolean
  failOpen?: boolean
  failCreate?: boolean
  failRename?: boolean
  failDelete?: boolean
  failAsk?: boolean
  models?: unknown
}

function chat(id: string, title: string, messages: Array<Record<string, unknown>> = []): Chat {
  return {
    id,
    title,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    message_count: messages.length,
    messages,
  }
}

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

const STATUS = {
  enabled: true,
  settings: { model: '', days: 7 },
  days_choices: [1, 7, 30],
  chat_limit: 20,
  message_limit: 100,
  provider: 'anthropic',
  default_model: 'claude-test',
  supported: true,
  sends_off_device: true,
}

async function fakeAssistant(page: Page, opts: Opts = {}) {
  const chats = opts.chats ?? []
  const summaries = () => chats.map((chat) => ({ ...chat, messages: undefined }))
  await page.route('**/api/assistant/status', (route) =>
    opts.failStatus ? route.fulfill({ status: 500, body: '' }) : json(route, { ...STATUS, ...opts.status }),
  )
  await page.route('**/api/assistant/models', (route) =>
    json(route, opts.models ?? { enabled: true, models: ['claude-test', 'claude-other'], default: 'claude-test' }),
  )
  await page.route('**/api/assistant/settings', (route) =>
    json(route, { settings: { model: 'claude-other', days: 30 } }),
  )
  await page.route(/\/api\/assistant\/chats(\/[^/]+)?(\/ask)?$/, async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    // Counted from the end of the chats path, because Home Assistant's ingress puts a prefix in front of it.
    const parts = url.pathname
      .replace(/^.*\/api\/assistant\/chats/, '')
      .split('/')
      .filter(Boolean)
    const id = parts[0]
    const ask = parts[1] === 'ask'
    if (!id) {
      if (req.method() === 'POST') {
        if (opts.failCreate) return route.fulfill({ status: 500, body: '' })
        const made = chat(`c${chats.length + 1}`, 'New chat')
        chats.unshift(made)
        return json(route, made)
      }
      return json(route, summaries())
    }
    const found = chats.find((c) => c.id === id)
    if (ask) {
      if (opts.failAsk) return json(route, { error: 'The provider is down.' }, 502)
      const question = (req.postDataJSON() as { question: string }).question
      const messages = [
        { role: 'user', content: question, at: '2026-01-01T00:00:00Z' },
        { role: 'assistant', content: `You asked: ${question}`, at: '2026-01-01T00:00:01Z', model: 'claude-test' },
      ]
      if (found) found.messages.push(...messages)
      return json(route, { messages })
    }
    if (req.method() === 'GET') {
      if (opts.failOpen || !found) return route.fulfill({ status: 404, body: '' })
      return json(route, found)
    }
    if (req.method() === 'PATCH') {
      if (opts.failRename) return route.fulfill({ status: 500, body: '' })
      const title = (req.postDataJSON() as { title: string }).title
      if (found) found.title = title
      return json(route, { id, title })
    }
    if (req.method() === 'DELETE') {
      if (opts.failDelete) return route.fulfill({ status: 500, body: '' })
      const at = chats.findIndex((c) => c.id === id)
      if (at >= 0) chats.splice(at, 1)
      return json(route, { deleted: true })
    }
    return route.fulfill({ status: 405, body: '' })
  })
  return chats
}

async function openTab(page: Page) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="assistant"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="assistant"]')
}

test('a status that cannot be read says the assistant did not load', async ({ page }) => {
  await fakeAssistant(page, { failStatus: true })
  await openTab(page)
  await expect(page.getByText('Failed to load the Security Assistant')).toBeVisible()
})

test('AI analysis switched off shows the not-configured page and no settings button', async ({ page }) => {
  await fakeAssistant(page, { status: { enabled: false } })
  await openTab(page)
  await expect(page.getByText('AI Analysis Not Configured')).toBeVisible()
  await expect(page.getByTestId('assistant-settings-button')).toHaveCount(0)
})

test('a provider that cannot answer questions says so and offers no suggestions', async ({ page }) => {
  await fakeAssistant(page, { status: { supported: false, provider: 'moondream_cloud' } })
  await openTab(page)
  await expect(page.getByTestId('assistant-unsupported')).toBeVisible()
  await expect(page.getByTestId('assistant-suggestion')).toHaveCount(0)
  await expect(page.getByTestId('assistant-input')).toBeDisabled()
})

test('a provider on this network is described as keeping the questions here', async ({ page }) => {
  await fakeAssistant(page, { status: { provider: 'ollama', sends_off_device: false } })
  await openTab(page)
  await expect(page.locator('.assistant-privacy')).toContainText('on your own network')
})

test('a provider off this network is named as the one each question is sent to', async ({ page }) => {
  await fakeAssistant(page)
  await openTab(page)
  await expect(page.locator('.assistant-privacy')).toContainText('Each question sends')
})

test('an answer shows its model, tokens and how far back it looked, and the clips it cites', async ({ page }) => {
  await fakeAssistant(page, {
    chats: [
      chat('c1', 'Overnight', [
        { role: 'user', content: 'What happened?', at: '2026-01-01T00:00:00Z' },
        {
          role: 'assistant',
          content: 'Two clips stood out.',
          at: '2026-01-01T00:00:01Z',
          model: 'claude-test',
          days: 1,
          prompt_tokens: 900,
          completion_tokens: 100,
          clips: [
            { ref: 'C1', id: 'x1', camera: 'Porch', timestamp: '2026-01-01T00:00:00Z', is_suspicious: true },
            { ref: 'C2', id: 'x2', camera: 'Garage', timestamp: '2026-01-01T00:01:00Z', is_suspicious: false },
          ],
        },
        { role: 'assistant', content: 'Nothing else.', at: '2026-01-01T00:00:02Z', days: 7, model: 'claude-test' },
        { role: 'assistant', content: 'Bare answer.', at: '2026-01-01T00:00:03Z' },
      ]),
    ],
  })
  await openTab(page)
  const bubbles = page.getByTestId('assistant-message')
  await expect(bubbles).toHaveCount(4)
  await expect(bubbles.nth(1)).toContainText('claude-test')
  await expect(bubbles.nth(1)).toContainText('1.0K tokens')
  await expect(bubbles.nth(1)).toContainText('last 1 day of activity')
  await expect(bubbles.nth(2)).toContainText('last 7 days of activity')
  await expect(bubbles.nth(2)).not.toContainText('tokens')
  await expect(bubbles.nth(3).locator('.bubble-foot')).toHaveCount(0)
  await expect(page.getByTestId('assistant-clip-chip')).toHaveCount(2)
})

test('a chat that cannot be opened says so', async ({ page }) => {
  await fakeAssistant(page, { chats: [chat('c1', 'First')], failOpen: true })
  await openTab(page)
  await expect(page.getByText('Could not open that chat')).toBeVisible()
})

test('Enter asks, Shift+Enter adds a line, and a blank question asks nothing', async ({ page }) => {
  const chats = await fakeAssistant(page, { chats: [chat('c1', 'First', [{ role: 'user', content: 'Hi', at: 'x' }])] })
  await openTab(page)
  const input = page.getByTestId('assistant-input')

  await input.press('Enter')
  await input.fill('line one')
  await input.press('Shift+Enter')
  await input.type('line two')
  await expect(input).toHaveValue('line one\nline two')

  await input.press('Enter')
  await expect(page.getByText('You asked: line one')).toBeVisible()
  expect(chats[0].messages).toHaveLength(3)
})

test('a question asked with no chat open starts one', async ({ page }) => {
  const chats = await fakeAssistant(page)
  await openTab(page)
  await page.getByTestId('assistant-suggestion').first().click()
  await expect(page.getByText('You asked: What happened overnight?')).toBeVisible()
  expect(chats).toHaveLength(1)
})

test('a question the provider fails on is handed back to be edited', async ({ page }) => {
  await fakeAssistant(page, { chats: [chat('c1', 'First')], failAsk: true })
  await openTab(page)
  const input = page.getByTestId('assistant-input')
  await input.fill('Is the door locked?')
  await page.getByTestId('assistant-send').click()
  await expect(page.getByText('The provider is down.')).toBeVisible()
  await expect(input).toHaveValue('Is the door locked?')
  await expect(page.getByTestId('assistant-message')).toHaveCount(0)
})

test('a failed ask where the chat could not even be created hands the question back', async ({ page }) => {
  await fakeAssistant(page, { failCreate: true })
  await openTab(page)
  const input = page.getByTestId('assistant-input')
  await input.fill('Anything?')
  await page.getByTestId('assistant-send').click()
  await expect(page.getByText('The assistant could not answer')).toBeVisible()
  await expect(input).toHaveValue('Anything?')
})

test('New chat does nothing while the open chat is empty, and says so when it cannot start one', async ({ page }) => {
  const chats = await fakeAssistant(page, { chats: [chat('c1', 'Empty')] })
  await openTab(page)
  await page.getByTestId('assistant-new-chat').click()
  expect(chats).toHaveLength(1)

  // Once the open chat has something in it, a new one is made.
  await page.getByTestId('assistant-input').fill('Hello')
  await page.getByTestId('assistant-send').click()
  await expect(page.getByTestId('assistant-message')).toHaveCount(2)
  await page.getByTestId('assistant-new-chat').click()
  await expect(page.getByTestId('assistant-chat-item')).toHaveCount(2)
})

test('a new chat that cannot be made says so', async ({ page }) => {
  await fakeAssistant(page, {
    chats: [chat('c1', 'Used', [{ role: 'user', content: 'Hi', at: 'x' }])],
    failCreate: true,
  })
  await openTab(page)
  await page.getByTestId('assistant-new-chat').click()
  await expect(page.getByText('Could not start a new chat')).toBeVisible()
})

test('renaming keeps the old name when the add-on refuses, and ignores an unchanged or blank name', async ({
  page,
}) => {
  await fakeAssistant(page, { chats: [chat('c1', 'First')], failRename: true })
  await openTab(page)
  const item = page.getByTestId('assistant-chat-item')

  const startRename = async () => {
    await page.getByTestId('assistant-chat-options').click()
    await page.getByRole('menuitem', { name: 'Rename' }).click()
    return page.getByTestId('assistant-rename-input')
  }
  let input = await startRename()
  await input.fill('First')
  await input.press('Enter')
  await expect(item).toContainText('First')

  input = await startRename()
  await input.fill('   ')
  await input.press('Enter')
  await expect(item).toContainText('First')

  input = await startRename()
  await input.fill('Renamed')
  await input.press('Enter')
  await expect(page.getByText('Could not rename the chat')).toBeVisible()
  await expect(item).toContainText('First')
})

test('deleting asks first, reports a refusal, and moves to the next chat when the open one goes', async ({ page }) => {
  const opts: Opts = { chats: [chat('c1', 'First'), chat('c2', 'Second'), chat('c3', 'Third')], failDelete: true }
  await fakeAssistant(page, opts)
  await openTab(page)
  const remove = async (n: number) => {
    await page.getByTestId('assistant-chat-options').nth(n).click()
    await page.getByRole('menuitem', { name: 'Delete' }).click()
  }

  await remove(0)
  await expect(page.getByText('Delete "First"? Its messages cannot be recovered.')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(page.getByTestId('assistant-chat-item')).toHaveCount(3)

  await remove(0)
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Could not delete the chat')).toBeVisible()

  opts.failDelete = false
  // A chat that is not the open one goes without touching the conversation.
  await remove(2)
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Chat deleted')).toBeVisible()
  await expect(page.getByTestId('assistant-chat-item')).toHaveCount(2)

  // The open chat goes, and the next one is opened in its place.
  await remove(0)
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByTestId('assistant-chat-item')).toHaveCount(1)
  await expect(page.getByTestId('assistant-chat-item')).toContainText('Second')

  // And the last one leaves the welcome.
  await remove(0)
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('No chats yet')).toBeVisible()
})

test('on a phone the chats open in a drawer, which a wider window closes again', async ({ page }) => {
  await fakeAssistant(page, { chats: [chat('c1', 'First'), chat('c2', 'Second')] })
  await openTab(page)
  // Narrowed afterwards: on a phone the tabs are behind the menu button.
  await page.setViewportSize({ width: 600, height: 800 })
  await page.getByTestId('assistant-open-chats').click()
  const drawer = page.locator('.p-drawer')
  await expect(drawer).toBeVisible()
  await drawer.getByTestId('assistant-chat-item').nth(1).click()
  await expect(drawer).toHaveCount(0)

  await page.getByTestId('assistant-open-chats').click()
  await expect(drawer).toBeVisible()
  await page.setViewportSize({ width: 1200, height: 800 })
  await expect(drawer).toHaveCount(0)
  await expect(page.getByTestId('assistant-open-chats')).toHaveCount(0)
})

test('settings offer the provider default alone when its model list cannot be read', async ({ page }) => {
  await fakeAssistant(page, {
    models: { enabled: true, models: [], default: '' },
    status: { default_model: undefined },
  })
  await openTab(page)
  await page.getByTestId('assistant-settings-button').click()
  const dialog = page.getByTestId('assistant-settings')
  await expect(dialog.getByText("The provider's model list could not be loaded")).toBeVisible()
  await dialog.locator('.p-select').click()
  await expect(page.getByRole('option', { name: 'Provider default (not set)' })).toBeVisible()
})
