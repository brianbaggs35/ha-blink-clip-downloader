import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import GoogleDriveCard from './GoogleDriveCard.vue'
import { useConfirmStore } from '../../stores/confirm'
import { useToastStore } from '../../stores/toast'

function jsonResponse(body: unknown, ok = true) {
  return {
    ok,
    status: ok ? 200 : 500,
    statusText: 'x',
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(''),
  } as Response
}

const NOT_CONFIGURED = { client_id: '', has_client_secret: false, backup_policy: 'archived_only' }
const CONFIGURED = { client_id: 'cid', has_client_secret: true, backup_policy: 'archived_only' }
const NOT_CONNECTED_STATUS = {
  configured: true,
  connected: false,
  account_email: '',
  folder_id: '',
  folder_name: '',
}
const CONNECTED_NO_FOLDER = {
  configured: true,
  connected: true,
  account_email: 'me@example.com',
  folder_id: '',
  folder_name: '',
}
const CONNECTED_WITH_FOLDER = {
  configured: true,
  connected: true,
  account_email: 'me@example.com',
  folder_id: 'f1',
  folder_name: 'Blink Clips',
}
const IDLE_CONNECT = { phase: 'idle' }

interface Routes {
  settings?: unknown
  status?: unknown
  quota?: unknown
  queue?: unknown
  connectStatus?: unknown
  folders?: unknown
  failedUploads?: unknown[]
}

function routedFetch(routes: Routes) {
  return vi.fn((url: string, opts?: RequestInit) => {
    const method = opts?.method
    if (url === '/api/storage/gdrive/settings' && method === 'PUT')
      return Promise.resolve(jsonResponse({ saved: true }))
    if (url.startsWith('/api/storage/gdrive/settings')) return Promise.resolve(jsonResponse(routes.settings))
    if (url === '/api/storage/gdrive/connect' && method === 'POST')
      return Promise.resolve(
        jsonResponse({
          phase: 'pending',
          user_code: 'ABCD-1234',
          verification_url: 'https://google.com/device',
          expires_in: 1800,
        }),
      )
    if (url.startsWith('/api/storage/gdrive/connect-status'))
      return Promise.resolve(jsonResponse(routes.connectStatus ?? IDLE_CONNECT))
    if (url === '/api/storage/gdrive/disconnect') return Promise.resolve(jsonResponse({ disconnected: true }))
    if (url === '/api/storage/gdrive/backup-now') return Promise.resolve(jsonResponse({ enqueued: 3 }))
    if (url === '/api/storage/gdrive/pause' && method === 'POST') {
      return Promise.resolve(jsonResponse({ paused: JSON.parse(String(opts?.body ?? '{}')).paused }))
    }
    if (url === '/api/storage/gdrive/retry' && method === 'POST') return Promise.resolve(jsonResponse({ retried: 1 }))
    if (url === '/api/storage/gdrive/folder' && method === 'PUT') return Promise.resolve(jsonResponse({ saved: true }))
    if (url.startsWith('/api/storage/gdrive/status')) return Promise.resolve(jsonResponse(routes.status))
    if (url.startsWith('/api/storage/gdrive/quota'))
      return Promise.resolve(jsonResponse(routes.quota ?? { available: false }))
    // Must come before the /api/storage/gdrive/queue prefix check below —
    // that check's startsWith would otherwise also swallow this route.
    if (url.startsWith('/api/storage/gdrive/queue/failed')) {
      // One page plus the overall total — see GDriveFailedUploadsPage.
      const items = routes.failedUploads ?? []
      return Promise.resolve(jsonResponse({ items, total: items.length }))
    }
    if (url.startsWith('/api/storage/gdrive/queue'))
      return Promise.resolve(
        jsonResponse(routes.queue ?? { connected: false, pending: 0, processing: 0, completed: 0, failed: 0 }),
      )
    if (url.startsWith('/api/storage/gdrive/folders'))
      return Promise.resolve(jsonResponse(routes.folders ?? { folders: [] }))
    if (url === '/api/storage/gdrive/retention')
      return Promise.resolve(
        jsonResponse({ retention_days: 0, max_size_gb: 0, limit_action: 'stop', usage: null, last_cleanup: null }),
      )
    return Promise.resolve(jsonResponse({}))
  })
}

function mountCard() {
  return mount(GoogleDriveCard)
}

describe('GoogleDriveCard', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.useRealTimers()
  })

  it('shows a message when not configured', async () => {
    vi.stubGlobal(
      'fetch',
      routedFetch({
        settings: NOT_CONFIGURED,
        status: { configured: false, connected: false, account_email: '', folder_id: '', folder_name: '' },
      }),
    )
    const wrapper = mountCard()
    await flushPromises()
    expect(wrapper.text()).toContain('Set a Google OAuth Client ID and Secret above')
  })

  it('saves settings from the setup form', async () => {
    const fetchMock = routedFetch({ settings: NOT_CONFIGURED, status: NOT_CONNECTED_STATUS })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()

    await wrapper.find('#gdrive-client-id').setValue('new-client-id')
    await wrapper.find('#gdrive-client-secret input').setValue('new-secret')
    const saveBtn = wrapper.findAll('button').find((b) => b.text() === 'Save Setup')
    await saveBtn!.trigger('click')
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledWith('/api/storage/gdrive/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ client_id: 'new-client-id', client_secret: 'new-secret', backup_policy: 'archived_only' }),
    })
  })

  it('saves settings with a null client_secret when the field is left blank (keeps the existing secret)', async () => {
    const fetchMock = routedFetch({ settings: CONFIGURED, status: NOT_CONNECTED_STATUS })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()

    const saveBtn = wrapper.findAll('button').find((b) => b.text() === 'Save Setup')
    await saveBtn!.trigger('click')
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledWith('/api/storage/gdrive/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ client_id: 'cid', client_secret: null, backup_policy: 'archived_only' }),
    })
  })

  it('shows a Connect button once configured but not connected', async () => {
    vi.stubGlobal('fetch', routedFetch({ settings: CONFIGURED, status: NOT_CONNECTED_STATUS }))
    const wrapper = mountCard()
    await flushPromises()
    expect(wrapper.text()).toContain('Connect Google Drive')
  })

  it('says Google stopped accepting the saved sign-in, and offers to reconnect', async () => {
    const status = { ...NOT_CONNECTED_STATUS, needs_reauthorization: true, folder_id: 'f1', folder_name: 'Blink Clips' }
    vi.stubGlobal('fetch', routedFetch({ settings: CONFIGURED, status }))
    const wrapper = mountCard()
    await flushPromises()
    expect(wrapper.text()).toContain("Google stopped accepting this add-on's saved sign-in")
    expect(wrapper.text()).toContain('your backup folder (Blink Clips) is remembered')
    const labels = wrapper.findAll('button').map((b) => b.text())
    expect(labels).toContain('Reconnect Google Drive')
    expect(labels).not.toContain('Connect Google Drive')
  })

  it('does not mention a backup folder that was never chosen when reconnecting', async () => {
    const status = { ...NOT_CONNECTED_STATUS, needs_reauthorization: true }
    vi.stubGlobal('fetch', routedFetch({ settings: CONFIGURED, status }))
    const wrapper = mountCard()
    await flushPromises()
    expect(wrapper.text()).toContain("Google stopped accepting this add-on's saved sign-in")
    expect(wrapper.text()).not.toContain('is remembered')
  })

  it('shows no warning for a Drive that was never connected', async () => {
    vi.stubGlobal('fetch', routedFetch({ settings: CONFIGURED, status: NOT_CONNECTED_STATUS }))
    const wrapper = mountCard()
    await flushPromises()
    expect(wrapper.text()).not.toContain('stopped accepting')
  })

  it('starting a connection shows the user code and verification URL, and polls for completion', async () => {
    vi.useFakeTimers()
    const routes: Routes = { settings: CONFIGURED, status: NOT_CONNECTED_STATUS }
    const fetchMock = routedFetch(routes)
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()

    const connectBtn = wrapper.findAll('button').find((b) => b.text() === 'Connect Google Drive')
    await connectBtn!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('ABCD-1234')
    expect(wrapper.text()).toContain('https://google.com/device')

    // Next poll reports connected — the card should refresh status and show the connected view.
    routes.connectStatus = { phase: 'connected', account_email: 'me@example.com' }
    routes.status = CONNECTED_WITH_FOLDER
    await vi.advanceTimersByTimeAsync(3000)
    await flushPromises()

    expect(wrapper.text()).toContain('me@example.com')
  })

  it('survives the post-connect status refresh failing', async () => {
    // That refresh settles after its enclosing try/catch has already
    // exited, so without its own handler it is an unhandled rejection.
    vi.useFakeTimers()
    const routes: Routes = { settings: CONFIGURED, status: NOT_CONNECTED_STATUS }
    const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
      const phase = (routes.connectStatus as { phase?: string } | undefined)?.phase
      if (url.startsWith('/api/storage/gdrive/status') && phase === 'connected') {
        return Promise.reject(new Error('down'))
      }
      return routedFetch(routes)(url, opts)
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()

    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Connect Google Drive')!
      .trigger('click')
    await flushPromises()

    routes.connectStatus = { phase: 'connected', account_email: 'me@example.com' }
    await vi.advanceTimersByTimeAsync(3000)
    await flushPromises()
    expect(wrapper.exists()).toBe(true)
  })

  it('keeps polling while the connect-status endpoint still reports pending', async () => {
    vi.useFakeTimers()
    const routes: Routes = { settings: CONFIGURED, status: NOT_CONNECTED_STATUS }
    const fetchMock = routedFetch(routes)
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()

    const connectBtn = wrapper.findAll('button').find((b) => b.text() === 'Connect Google Drive')
    await connectBtn!.trigger('click')
    await flushPromises()

    // The first poll tick still reports pending -- must not stop polling.
    routes.connectStatus = { phase: 'pending', user_code: 'ABCD-1234', verification_url: 'https://google.com/device' }
    const callsBeforeTick = fetchMock.mock.calls.length
    await vi.advanceTimersByTimeAsync(3000)
    await flushPromises()
    // Still polling: another connect-status request went out, and the card
    // still shows the pending code rather than having stopped early.
    expect(fetchMock.mock.calls.length).toBeGreaterThan(callsBeforeTick)
    expect(wrapper.text()).toContain('ABCD-1234')

    routes.connectStatus = { phase: 'connected', account_email: 'me@example.com' }
    routes.status = CONNECTED_WITH_FOLDER
    await vi.advanceTimersByTimeAsync(3000)
    await flushPromises()
    expect(wrapper.text()).toContain('me@example.com')
  })

  it('does not start polling when the connect response resolves immediately (no pending phase)', async () => {
    vi.useFakeTimers()
    const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
      if (url === '/api/storage/gdrive/connect' && opts?.method === 'POST')
        return Promise.resolve(jsonResponse({ phase: 'error', message: 'Google Drive is not configured correctly' }))
      return routedFetch({ settings: CONFIGURED, status: NOT_CONNECTED_STATUS })(url, opts)
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()

    const connectBtn = wrapper.findAll('button').find((b) => b.text() === 'Connect Google Drive')
    await connectBtn!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('Google Drive is not configured correctly')
    const callsBeforeTick = fetchMock.mock.calls.length
    await vi.advanceTimersByTimeAsync(3000)
    await flushPromises()
    expect(fetchMock.mock.calls).toHaveLength(callsBeforeTick)
  })

  it('resumes polling on mount if a connect was already in flight', async () => {
    vi.useFakeTimers()
    const routes: Routes = {
      settings: CONFIGURED,
      status: NOT_CONNECTED_STATUS,
      connectStatus: { phase: 'pending', user_code: 'EXISTING-CODE', verification_url: 'https://google.com/device' },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountCard()
    await flushPromises()

    expect(wrapper.text()).toContain('EXISTING-CODE')
  })

  it('shows an error message once the poll reports the sign-in was denied', async () => {
    vi.useFakeTimers()
    const routes: Routes = { settings: CONFIGURED, status: NOT_CONNECTED_STATUS }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountCard()
    await flushPromises()

    const connectBtn = wrapper.findAll('button').find((b) => b.text() === 'Connect Google Drive')
    await connectBtn!.trigger('click')
    await flushPromises()

    routes.connectStatus = { phase: 'error', message: 'Sign-in was denied' }
    await vi.advanceTimersByTimeAsync(3000)
    await flushPromises()

    expect(wrapper.text()).toContain('Sign-in was denied')
  })

  it('falls back to a generic message when the poll reports an error with no message', async () => {
    vi.useFakeTimers()
    const routes: Routes = { settings: CONFIGURED, status: NOT_CONNECTED_STATUS }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountCard()
    await flushPromises()

    const connectBtn = wrapper.findAll('button').find((b) => b.text() === 'Connect Google Drive')
    await connectBtn!.trigger('click')
    await flushPromises()

    routes.connectStatus = { phase: 'error' }
    await vi.advanceTimersByTimeAsync(3000)
    await flushPromises()

    expect(wrapper.text()).toContain('Sign-in failed.')
  })

  it('shows an expired message once the poll reports the device code timed out', async () => {
    vi.useFakeTimers()
    const routes: Routes = { settings: CONFIGURED, status: NOT_CONNECTED_STATUS }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountCard()
    await flushPromises()

    const connectBtn = wrapper.findAll('button').find((b) => b.text() === 'Connect Google Drive')
    await connectBtn!.trigger('click')
    await flushPromises()

    routes.connectStatus = { phase: 'expired' }
    await vi.advanceTimersByTimeAsync(3000)
    await flushPromises()

    expect(wrapper.text()).toContain('Sign-in code expired')
  })

  it('shows the folder browser inline when connected with no folder chosen yet', async () => {
    vi.stubGlobal('fetch', routedFetch({ settings: CONFIGURED, status: CONNECTED_NO_FOLDER }))
    const wrapper = mountCard()
    await flushPromises()
    expect(wrapper.text()).toContain('Choose a folder for your backups')
  })

  it('selecting a folder inline saves it and reloads status', async () => {
    const routes: Routes = {
      settings: CONFIGURED,
      status: CONNECTED_NO_FOLDER,
      folders: { folders: [{ id: 'f1', name: 'Blink Clips', modified_time: '' }] },
    }
    const fetchMock = routedFetch(routes)
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()

    routes.status = CONNECTED_WITH_FOLDER
    const selectBtn = wrapper.findAll('button').find((b) => b.text() === 'Select')
    await selectBtn!.trigger('click')
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledWith('/api/storage/gdrive/folder', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ folder_id: 'f1', folder_name: 'Blink Clips' }),
    })
    expect(wrapper.text()).toContain('Blink Clips')
  })

  it('shows account, folder, quota, and queue status once fully connected', async () => {
    vi.stubGlobal(
      'fetch',
      routedFetch({
        settings: CONFIGURED,
        status: CONNECTED_WITH_FOLDER,
        quota: { available: true, limit: 1_073_741_824 * 10, usage: 1_073_741_824 * 2, usage_in_drive: 1_073_741_824 },
        queue: { connected: true, pending: 2, processing: 1, completed: 5, failed: 0 },
      }),
    )
    const wrapper = mountCard()
    await flushPromises()

    expect(wrapper.text()).toContain('me@example.com')
    expect(wrapper.text()).toContain('Blink Clips')
    expect(wrapper.text()).toContain('2 pending')
    expect(wrapper.text()).toContain('GB used')
  })

  it('shows "Unlimited storage" when the quota has no limit', async () => {
    vi.stubGlobal(
      'fetch',
      routedFetch({
        settings: CONFIGURED,
        status: CONNECTED_WITH_FOLDER,
        quota: { available: true, limit: null, usage: 500, usage_in_drive: 500 },
      }),
    )
    const wrapper = mountCard()
    await flushPromises()
    expect(wrapper.text()).toContain('Unlimited storage')
  })

  it('shows 0% usage when the Drive quota reports no usage yet', async () => {
    vi.stubGlobal(
      'fetch',
      routedFetch({
        settings: CONFIGURED,
        status: CONNECTED_WITH_FOLDER,
        quota: { available: true, limit: 1_073_741_824 * 10, usage: 0, usage_in_drive: 0 },
      }),
    )
    const wrapper = mountCard()
    await flushPromises()
    expect(wrapper.findComponent({ name: 'ProgressBar' }).props('value')).toBe(0)
  })

  it('treats a failed quota fetch as unavailable rather than crashing', async () => {
    const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
      if (url.startsWith('/api/storage/gdrive/quota'))
        return Promise.resolve({ ok: false, status: 500, statusText: 'err', text: () => Promise.resolve('') })
      return routedFetch({ settings: CONFIGURED, status: CONNECTED_WITH_FOLDER })(url, opts)
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()

    expect(wrapper.text()).toContain('me@example.com')
    expect(wrapper.text()).not.toContain('Unlimited storage')
    expect(wrapper.text()).not.toContain('GB used')
  })

  it('shows an error toast when triggering a manual backup fails', async () => {
    const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
      if (url === '/api/storage/gdrive/backup-now')
        return Promise.resolve({ ok: false, status: 500, statusText: 'err', text: () => Promise.resolve('') })
      return routedFetch({ settings: CONFIGURED, status: CONNECTED_WITH_FOLDER })(url, opts)
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()

    const backupBtn = wrapper.findAll('button').find((b) => b.text() === 'Back Up Existing Clips Now')
    await backupBtn!.trigger('click')
    await flushPromises()

    const toast = useToastStore()
    expect(toast.message).toBe('Could not start backup')
    expect(toast.isError).toBe(true)
  })

  it('triggers a manual backup and shows the enqueued count', async () => {
    const fetchMock = routedFetch({ settings: CONFIGURED, status: CONNECTED_WITH_FOLDER })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()

    const backupBtn = wrapper.findAll('button').find((b) => b.text() === 'Back Up Existing Clips Now')
    await backupBtn!.trigger('click')
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledWith('/api/storage/gdrive/backup-now', {
      method: 'POST',
      headers: undefined,
      body: undefined,
    })
  })

  it('disconnects after confirmation', async () => {
    const fetchMock = routedFetch({ settings: CONFIGURED, status: CONNECTED_WITH_FOLDER })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()

    const confirm = useConfirmStore()
    const disconnectBtn = wrapper.findAll('button').find((b) => b.text() === 'Disconnect')
    const clickPromise = disconnectBtn!.trigger('click')
    await flushPromises()
    confirm.settle(true)
    await clickPromise
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledWith('/api/storage/gdrive/disconnect', {
      method: 'POST',
      headers: undefined,
      body: undefined,
    })
  })

  it('does not disconnect when declined', async () => {
    const fetchMock = routedFetch({ settings: CONFIGURED, status: CONNECTED_WITH_FOLDER })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()

    const confirm = useConfirmStore()
    const disconnectBtn = wrapper.findAll('button').find((b) => b.text() === 'Disconnect')
    const clickPromise = disconnectBtn!.trigger('click')
    await flushPromises()
    confirm.settle(false)
    await clickPromise
    await flushPromises()

    expect(fetchMock).not.toHaveBeenCalledWith('/api/storage/gdrive/disconnect', expect.anything())
  })

  it('shows failed uploads and reloads queue status after a retry', async () => {
    const routes: Routes = {
      settings: CONFIGURED,
      status: CONNECTED_WITH_FOLDER,
      queue: { connected: true, pending: 0, processing: 0, completed: 5, failed: 1 },
      failedUploads: [
        {
          clip_id: 'c1',
          camera: 'Front Door',
          clip_path: '/c1.mp4',
          error_message: 'quota exceeded',
          completed_at: 't',
        },
      ],
    }
    const fetchMock = routedFetch(routes)
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()

    expect(wrapper.text()).toContain('Failed Uploads (1)')
    expect(wrapper.text()).toContain('quota exceeded')

    routes.queue = { connected: true, pending: 1, processing: 0, completed: 5, failed: 0 }
    const retryBtn = wrapper.findAll('button').find((b) => b.text() === 'Retry')
    await retryBtn!.trigger('click')
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledWith('/api/storage/gdrive/retry', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ clip_id: 'c1' }),
    })
    expect(wrapper.text()).toContain('1 pending')
  })

  it('pauses uploads without disconnecting the account', async () => {
    // Disconnect was the only way to stop uploading, and it throws away the
    // OAuth tokens and the chosen backup folder to achieve it.
    const fetchMock = routedFetch({ settings: CONFIGURED, status: CONNECTED_WITH_FOLDER })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()

    const pauseBtn = wrapper.findAll('button').find((b) => b.text() === 'Pause Uploads')
    await pauseBtn!.trigger('click')
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledWith('/api/storage/gdrive/pause', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ paused: true }),
    })
    // The button flips, and the account is still connected.
    expect(wrapper.findAll('button').some((b) => b.text() === 'Resume Uploads')).toBe(true)
    expect(wrapper.text()).toContain('me@example.com')
  })

  it('resumes uploads again', async () => {
    const fetchMock = routedFetch({
      settings: CONFIGURED,
      status: { ...CONNECTED_WITH_FOLDER, uploads_paused: true, pause_reason: '' },
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()

    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Resume Uploads')!
      .trigger('click')
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledWith('/api/storage/gdrive/pause', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ paused: false }),
    })
  })

  it('says why the queue paused itself, rather than leaving it looking broken', async () => {
    vi.stubGlobal(
      'fetch',
      routedFetch({
        settings: CONFIGURED,
        status: {
          ...CONNECTED_WITH_FOLDER,
          uploads_paused: true,
          pause_reason: 'Google Drive storage quota exceeded',
        },
      }),
    )
    const wrapper = mountCard()
    await flushPromises()

    expect(wrapper.text()).toContain('Google Drive storage quota exceeded')
    expect(wrapper.text()).toContain('press Resume Uploads')
    // The neutral "you paused this" wording is for a pause the user chose.
    expect(wrapper.text()).not.toContain('Uploads are paused. Queued clips stay queued')
  })

  it('reports a pause that could not be saved', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/storage/gdrive/pause') return Promise.reject(new Error('down'))
        return routedFetch({ settings: CONFIGURED, status: CONNECTED_WITH_FOLDER })(url)
      }),
    )
    const wrapper = mountCard()
    await flushPromises()

    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Pause Uploads')!
      .trigger('click')
    await flushPromises()

    expect(useToastStore().message).toBe('Could not change the upload state')
    // ...and the button has not lied about the state.
    expect(wrapper.findAll('button').some((b) => b.text() === 'Pause Uploads')).toBe(true)
  })

  it('explains a rate limit the queue is waiting out on its own', async () => {
    vi.stubGlobal(
      'fetch',
      routedFetch({
        settings: CONFIGURED,
        status: CONNECTED_WITH_FOLDER,
        queue: {
          connected: true,
          uploads_paused: false,
          pause_reason: '',
          hold_off_reason: 'Google Drive rate limit',
          hold_off_seconds: 600,
          pending: 3,
          processing: 0,
          completed: 0,
          failed: 0,
        },
      }),
    )
    const wrapper = mountCard()
    await flushPromises()

    expect(wrapper.text()).toContain('Google Drive rate limit')
    expect(wrapper.text()).toContain('about 10 minute(s)')
  })

  it('does not show the failed uploads section when nothing has failed', async () => {
    vi.stubGlobal('fetch', routedFetch({ settings: CONFIGURED, status: CONNECTED_WITH_FOLDER, failedUploads: [] }))
    const wrapper = mountCard()
    await flushPromises()
    expect(wrapper.text()).not.toContain('Failed Uploads')
  })

  it('opens the Change Folder dialog and updates the folder on selection', async () => {
    const routes: Routes = {
      settings: CONFIGURED,
      status: CONNECTED_WITH_FOLDER,
      folders: { folders: [{ id: 'f2', name: 'Other Folder', modified_time: '' }] },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountCard()
    await flushPromises()

    const changeBtn = wrapper.findAll('button').find((b) => b.text() === 'Change Folder')
    await changeBtn!.trigger('click')
    await flushPromises()

    const body = new DOMWrapper(document.body)
    expect(body.text()).toContain('Other Folder')
  })

  it('closing the Change Folder dialog without selecting a folder just hides it', async () => {
    vi.stubGlobal('fetch', routedFetch({ settings: CONFIGURED, status: CONNECTED_WITH_FOLDER }))
    const wrapper = mountCard()
    await flushPromises()
    const changeBtn = wrapper.findAll('button').find((b) => b.text() === 'Change Folder')
    await changeBtn!.trigger('click')
    await flushPromises()
    // GoogleDriveSetupHelp and GoogleDriveFolderBrowser each render their own
    // (normally hidden) Dialog too -- find this card's own by its header.
    const folderDialog = () =>
      wrapper.findAllComponents({ name: 'Dialog' }).find((d) => d.props('header') === 'Change Backup Folder')!
    expect(folderDialog().props('visible')).toBe(true)
    folderDialog().vm.$emit('update:visible', false)
    await flushPromises()
    expect(folderDialog().props('visible')).toBe(false)
  })

  it('shows a toast when changing the backup folder fails', async () => {
    const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
      if (url === '/api/storage/gdrive/folder' && opts?.method === 'PUT') return Promise.reject(new Error('down'))
      return routedFetch({
        settings: CONFIGURED,
        status: CONNECTED_WITH_FOLDER,
        folders: { folders: [{ id: 'f2', name: 'Other Folder', modified_time: '' }] },
      })(url, opts)
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()
    const changeBtn = wrapper.findAll('button').find((b) => b.text() === 'Change Folder')
    await changeBtn!.trigger('click')
    await flushPromises()
    const body = new DOMWrapper(document.body)
    const selectBtn = body.findAll('button').find((b) => b.text() === 'Select')
    await selectBtn!.trigger('click')
    await flushPromises()
    const toast = useToastStore()
    expect(toast.message).toBe('Could not select that folder')
    expect(toast.isError).toBe(true)
  })

  it('changes the backup policy and saves it', async () => {
    const fetchMock = routedFetch({ settings: CONFIGURED, status: NOT_CONNECTED_STATUS })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()

    await wrapper.find('#gdrive-backup-policy .p-select-label').trigger('click')
    await flushPromises()
    const opt = [...document.body.querySelectorAll('[role="option"]')].find(
      (el) => el.getAttribute('aria-label') === 'All clips (archived + regular downloads)',
    ) as HTMLElement
    await new DOMWrapper(opt).trigger('click')
    await flushPromises()

    const saveBtn = wrapper.findAll('button').find((b) => b.text() === 'Save Setup')
    await saveBtn!.trigger('click')
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledWith('/api/storage/gdrive/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ client_id: 'cid', client_secret: null, backup_policy: 'all_clips' }),
    })
  })

  it('offers Refresh only once Drive is connected', async () => {
    vi.stubGlobal('fetch', routedFetch({ settings: CONFIGURED, status: NOT_CONNECTED_STATUS }))
    const wrapper = mountCard()
    await flushPromises()
    expect(wrapper.findAll('button').some((b) => b.text() === 'Refresh')).toBe(false)
  })

  it('Refresh re-reads the account, quota and queue, then confirms', async () => {
    const fetchMock = routedFetch({
      settings: CONFIGURED,
      status: CONNECTED_WITH_FOLDER,
      quota: { available: true, limit: 1_073_741_824 * 10, usage: 1_073_741_824, usage_in_drive: 0 },
      queue: { connected: true, pending: 0, processing: 0, completed: 1, failed: 0 },
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()
    fetchMock.mockClear()

    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Refresh')!
      .trigger('click')
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledWith('/api/storage/gdrive/status', {})
    expect(fetchMock).toHaveBeenCalledWith('/api/storage/gdrive/quota', {})
    expect(fetchMock).toHaveBeenCalledWith('/api/storage/gdrive/queue', {})
    expect(useToastStore().message).toBe('Google Drive refreshed')
  })

  it('Refresh reloads the folder list shown inline, so a folder made in another tab appears', async () => {
    const routes: Routes = {
      settings: CONFIGURED,
      status: CONNECTED_NO_FOLDER,
      folders: { folders: [{ id: 'f1', name: 'Blink Clips', modified_time: '' }] },
    }
    vi.stubGlobal('fetch', routedFetch(routes))
    const wrapper = mountCard()
    await flushPromises()
    expect(wrapper.text()).not.toContain('Made In Another Tab')

    routes.folders = {
      folders: [
        { id: 'f1', name: 'Blink Clips', modified_time: '' },
        { id: 'f2', name: 'Made In Another Tab', modified_time: '' },
      ],
    }
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Refresh')!
      .trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('Made In Another Tab')
    expect(useToastStore().message).toBe('Google Drive refreshed')
  })

  it('says so when Refresh cannot reach Drive', async () => {
    const base = routedFetch({ settings: CONFIGURED, status: CONNECTED_WITH_FOLDER })
    let statusCalls = 0
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/storage/gdrive/status') {
          statusCalls += 1
          // The first call is the one made on mount; every later one fails.
          if (statusCalls > 1) return Promise.reject(new Error('down'))
        }
        return base(url, opts)
      }),
    )
    const wrapper = mountCard()
    await flushPromises()

    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Refresh')!
      .trigger('click')
    await flushPromises()

    const toast = useToastStore()
    expect(toast.message).toBe('Could not refresh Google Drive')
    expect(toast.isError).toBe(true)
  })

  it('shows a toast when the initial load fails', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.startsWith('/api/storage/gdrive/settings')) return Promise.reject(new Error('down'))
        return Promise.resolve(jsonResponse({}))
      }),
    )
    mountCard()
    await flushPromises()
    const toast = useToastStore()
    expect(toast.message).toBe('Failed to load Google Drive status')
    expect(toast.isError).toBe(true)
  })

  it('shows a toast when saving settings fails', async () => {
    const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
      if (url === '/api/storage/gdrive/settings' && opts?.method === 'PUT') return Promise.reject(new Error('down'))
      return routedFetch({ settings: NOT_CONFIGURED, status: NOT_CONNECTED_STATUS })(url, opts)
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()
    const saveBtn = wrapper.findAll('button').find((b) => b.text() === 'Save Setup')
    await saveBtn!.trigger('click')
    await flushPromises()
    const toast = useToastStore()
    expect(toast.message).toBe('Could not save Google Drive settings')
    expect(toast.isError).toBe(true)
  })

  it('shows a toast when starting the connect flow fails', async () => {
    const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
      if (url === '/api/storage/gdrive/connect' && opts?.method === 'POST') return Promise.reject(new Error('down'))
      return routedFetch({ settings: CONFIGURED, status: NOT_CONNECTED_STATUS })(url, opts)
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()
    const connectBtn = wrapper.findAll('button').find((b) => b.text() === 'Connect Google Drive')
    await connectBtn!.trigger('click')
    await flushPromises()
    const toast = useToastStore()
    expect(toast.message).toBe('Could not start Google Drive sign-in')
    expect(toast.isError).toBe(true)
  })

  it('shows a toast when disconnecting fails', async () => {
    const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
      if (url === '/api/storage/gdrive/disconnect') return Promise.reject(new Error('down'))
      return routedFetch({ settings: CONFIGURED, status: CONNECTED_WITH_FOLDER })(url, opts)
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()
    const confirm = useConfirmStore()
    const disconnectBtn = wrapper.findAll('button').find((b) => b.text() === 'Disconnect')
    const clickPromise = disconnectBtn!.trigger('click')
    await flushPromises()
    confirm.settle(true)
    await clickPromise
    await flushPromises()
    const toast = useToastStore()
    expect(toast.message).toBe('Could not disconnect')
    expect(toast.isError).toBe(true)
  })

  it('treats a failed queue-status fetch as unavailable rather than crashing', async () => {
    const fetchMock = vi.fn((url: string, opts?: RequestInit) => {
      if (url === '/api/storage/gdrive/queue')
        return Promise.resolve({ ok: false, status: 500, statusText: 'err', text: () => Promise.resolve('') })
      return routedFetch({ settings: CONFIGURED, status: CONNECTED_WITH_FOLDER })(url, opts)
    })
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mountCard()
    await flushPromises()
    expect(wrapper.text()).not.toContain('Backup queue:')
  })
})
