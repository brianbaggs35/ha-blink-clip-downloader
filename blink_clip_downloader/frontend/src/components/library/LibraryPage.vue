<script setup lang="ts">
import { useBudgetConfirm } from '../../composables/useBudgetConfirm'
import { useVisiblePolling } from '../../composables/useVisiblePolling'
import { readLocal, writeLocal } from '../../localStorage'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import Button from 'primevue/button'
import Chip from 'primevue/chip'
import Message from 'primevue/message'
import Panel from 'primevue/panel'
import ProgressBar from 'primevue/progressbar'
import ScrollTop from 'primevue/scrolltop'
import {
  deleteClip,
  deleteClips,
  exportZip,
  getCameras,
  getStats,
  getTags,
  listClips,
  starClip,
  type ClipFilters,
  type SortOrder,
  type ZipExport,
} from '../../api/clips'
import { analyzeClipNow, getAiStatus } from '../../api/ai'
import { fmtUsedStorage } from '../../api/constants'
import { describeApiError } from '../../api/client'
import { getGDriveStatus } from '../../api/gdrive'
import type { ClipListItem, LibraryStats } from '../../api/types'
import { deleteMessage, evidenceMessage, zipMessage, type BulkMessage } from '../../composables/bulkResults'
import { useConfirm } from '../../composables/useConfirm'
import { useCapabilitiesStore } from '../../stores/capabilities'
import { useClipViewerStore } from '../../stores/clipViewer'
import { useConnectionStore } from '../../stores/connection'
import { useDateFilterStore } from '../../stores/dateFilter'
import { useLibraryStore } from '../../stores/library'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'
import AppIcon from '../icons/AppIcon.vue'
import EmptyState from '../layout/EmptyState.vue'
import LoadingIndicator from '../layout/LoadingIndicator.vue'
import GDriveUploadModal from '../storage/GDriveUploadModal.vue'
import { saveBlob } from '../backup/saveBlob'
import EvidenceExportDialog from './EvidenceExportDialog.vue'
import BulkBar from './BulkBar.vue'
import BulkTagDialog from './BulkTagDialog.vue'
import { LazyClipModal } from './lazyClipModal'
import ClipCard from './ClipCard.vue'
import LibraryFilterFields from './LibraryFilterFields.vue'

const PAGE_SIZE = 48
// How many pages of nothing but shown clips "Load more…" reads past in one go.
const MAX_SHOWN_PAGES = 20

const toast = useToastStore()
const confirm = useConfirm()
const confirmOverBudget = useBudgetConfirm()
const capabilities = useCapabilitiesStore()
const connection = useConnectionStore()
const refresh = useRefreshStore()
const dateFilter = useDateFilterStore()
const clipViewer = useClipViewerStore()
const library = useLibraryStore()
const cameraFilter = computed({
  get: () => library.currentCamera,
  set: (camera: string) => library.selectCamera(camera),
})

// Filters
const search = ref('')
const dateRange = ref('week')
// One day picked on the Status tab's activity chart, `YYYY-MM-DD` in the
// add-on's time zone; '' for none. It and dateRange are never both set.
const dayFilter = ref('')
const sourceFilter = ref('')
const tagFilter = ref('')
const sortOrder = ref<SortOrder>('newest')
const starredOnly = ref(false)
const notifiedOnly = ref(false)
const recognizedOnly = ref(false)

// Mobile-only: collapsed by default so the clip grid gets the vertical
// space back on first load (the reported mobile complaint: the stats/
// filters rows ate over half the viewport before any clip was visible).
// Desktop has plenty of room and keeps its filters always fully visible —
// see the template's .lib-filters-desktop/.lib-filters-mobile split below,
// picked by CSS media query, not this ref (it only controls the mobile
// Panel's own collapse state). Remembered per-browser afterward, same
// simple localStorage-ref shape AppSidebar uses for notifEnabled rather
// than a Pinia store, since nothing outside this page needs to read it.
const FILTERS_COLLAPSED_KEY = 'blink_lib_filters_collapsed'
const filtersCollapsed = ref(readLocal(FILTERS_COLLAPSED_KEY) !== '0')
watch(filtersCollapsed, (collapsed) => {
  writeLocal(FILTERS_COLLAPSED_KEY, collapsed ? '1' : '0')
})

const tags = ref<string[]>([])
const stats = ref<LibraryStats | null>(null)
const clips = ref<ClipListItem[]>([])
const currentPage = ref(0)
const hasMore = ref(false)
const loadingInitial = ref(false)

const selectMode = ref(false)
const selectedIds = ref<Set<string>>(new Set())
const zipping = ref(false)
const deleting = ref(false)
const bulkAnalyzing = ref(false)
const gdriveConnected = ref(false)
const showUploadModal = ref(false)
const showEvidenceDialog = ref(false)
const showTagDialog = ref(false)
// Bulk-analyze runs each clip through the same synchronous analyze-now
// endpoint the per-clip "Analyze Now"/"Re-analyze" buttons use, one at a
// time — not in parallel like bulkStar. Firing many of
// these concurrently would send that many simultaneous requests to the AI
// provider at once with no rate-limit/concurrency protection (unlike the
// background analysis queue, which already throttles). Capped for the same
// reason ZIP export has a cap: a very large selection would otherwise tie
// up the browser tab (and spend real API tokens) for a long time with no
// way to stop partway through.
const BULK_ANALYZE_MAX = 25

const activeClipId = ref<string | null>(null)
// The player is built once the Library has shown, or at once for a clip asked
// for sooner, and then left on. So its code is not part of the first load, but
// is there (with its own Escape handling) before anyone clicks a clip.
const modalNeeded = ref(false)
watch(activeClipId, (id) => {
  if (id) modalNeeded.value = true
})
const aiEnabled = ref(false)
const promptDebugEnabled = ref(false)

const lastTotalCount = ref(0)

const diskPct = computed(() => {
  const disk = stats.value?.disk
  // Both this and diskClass's own null-check below are unreachable in
  // practice: the template only ever reads diskPct/diskClass from inside
  // the same `v-if="stats.disk.quota_bytes"` block that gates the
  // ProgressBar, so a falsy quota_bytes means neither computed's getter
  // is ever invoked. Kept for safety if either is ever read elsewhere.
  /* v8 ignore next */
  /* istanbul ignore next -- see v8-ignore comment above; same dead branch */
  if (!disk?.quota_bytes) return null
  return Math.min(100, (disk.used_bytes / disk.quota_bytes) * 100)
})
const diskClass = computed(() => {
  const pct = diskPct.value
  /* v8 ignore next */
  /* istanbul ignore next -- see v8-ignore comment above; same dead branch */
  if (pct == null) return ''
  if (pct > 90) return 'danger'
  if (pct > 70) return 'warn'
  return ''
})
// `fmtUsedStorage` shows GB (2 decimals) once used storage passes 1GB, the
// same format the Status tab's Storage card uses.
const usedStorageLabel = computed(() => fmtUsedStorage(stats.value?.disk?.used_mb))
// Every range starts at a local midnight, the same instant the server's own
// Today / This week counts start from (database/sql.py's _local_day_bounds),
// so the number on a stat card is the number of clips the matching filter
// lists. "This week" used to start exactly seven days ago, to the minute,
// which hid the clips from the first hours of that day (BCD-61).
const DAYS_BACK: Record<string, number> = { today: 0, yesterday: 1, week: 7, month: 30 }

function sinceDate(range: string): string | null {
  const back = DAYS_BACK[range]
  if (back === undefined) return null
  const d = new Date()
  d.setHours(0, 0, 0, 0)
  d.setDate(d.getDate() - back)
  return d.toISOString()
}

function untilDate(range: string): string | null {
  // Only 'yesterday' is a bounded single-day range — today/week/month all
  // mean "since X ago through now", so they intentionally have no upper
  // bound. Without this, selecting "Yesterday" returned everything from
  // yesterday-midnight onward (including today and beyond), not just
  // yesterday.
  if (range !== 'yesterday') return null
  const d = new Date()
  d.setDate(d.getDate() - 1)
  d.setHours(23, 59, 59, 999)
  return d.toISOString()
}

const DATE_RANGE_LABELS: Record<string, string> = {
  today: 'today',
  yesterday: 'yesterday',
  week: 'in the last 7 days',
  month: 'in the last 30 days',
}

const dayLabel = computed(() =>
  // Noon, so the label names the same day in every browser time zone.
  new Date(`${dayFilter.value}T12:00:00`).toLocaleDateString(undefined, {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  }),
)

const SEARCH_SCOPES: Record<string, string> = {
  today: 'from today',
  yesterday: 'from yesterday',
  week: 'from the last 7 days',
  month: 'from the last 30 days',
}

/** Said while a search is limited by a date range. The Library opens on This
 *  week, so an older clip would otherwise just seem not to exist. */
const searchScope = computed(() => (search.value.trim() ? (SEARCH_SCOPES[dateRange.value] ?? '') : ''))
// With nothing to search for there is no best match to sort by.
watch(search, (text) => {
  if (!text.trim() && sortOrder.value === 'relevance') sortOrder.value = 'newest'
})

const filtersActive = computed(
  () =>
    !!search.value.trim() ||
    !!dayFilter.value ||
    !!dateRange.value ||
    !!sourceFilter.value ||
    !!tagFilter.value ||
    starredOnly.value ||
    notifiedOnly.value ||
    recognizedOnly.value ||
    library.currentCamera !== 'all',
)

/** Every clip the Library can list: saved ones plus those moved into a monthly ZIP. */
function libraryClipCount(): number {
  return (stats.value?.total_count ?? 0) + (stats.value?.archived_count ?? 0)
}

/** Why the grid is empty, said out loud when the library itself is not: a
 *  date or other filter that matches nothing looks exactly like lost clips
 *  (BCD-61), so it names the filter, how many clips exist and how far back
 *  the newest one is. `null` means the library really is empty. */
const emptyReason = computed(() => {
  const total = libraryClipCount()
  if (!filtersActive.value || total <= 0) return null
  const parts = [`Nothing matches the current filters, but your library holds ${total.toLocaleString()} clips.`]
  const range = dayFilter.value ? `on ${dayLabel.value}` : DATE_RANGE_LABELS[dateRange.value]
  if (range) parts.push(`There are none ${range}.`)
  const newest = stats.value?.newest_clip_at
  if (newest) {
    const when = new Date(newest)
    if (!Number.isNaN(when.getTime())) parts.push(`The newest one is from ${when.toLocaleString()}.`)
  }
  return parts.join(' ')
})

/** Set when the untouched default range (This week) came back empty and the
 *  Library widened itself to all time, so the clips shown are older than the
 *  range the page says it is on (BCD-61). */
const widenedNotice = ref('')
// Picking a date range replaces a day picked on the chart.
watch(dateRange, (range) => {
  if (!range) return
  widenedNotice.value = ''
  dayFilter.value = ''
})

/** The Library opens on This week. When that is empty but the library is
 *  not, show what is there rather than an empty grid that reads as lost
 *  clips. Only the untouched default does this: a range or filter someone
 *  chose is theirs, and keeps the explanation instead. */
function widenEmptyDefaultRange() {
  const onlyTheDefault =
    dateRange.value === 'week' &&
    !search.value.trim() &&
    !sourceFilter.value &&
    !tagFilter.value &&
    !starredOnly.value &&
    !notifiedOnly.value &&
    !recognizedOnly.value &&
    library.currentCamera === 'all'
  if (!onlyTheDefault || clips.value.length || libraryClipCount() <= 0) return
  widenedNotice.value =
    'There are no clips from the last 7 days, so older clips are shown. Pick a date range to narrow them.'
  dateRange.value = ''
}

function clearDates() {
  dateRange.value = ''
  dayFilter.value = ''
}

function clearFilters() {
  search.value = ''
  clearDates()
  sourceFilter.value = ''
  tagFilter.value = ''
  starredOnly.value = false
  notifiedOnly.value = false
  recognizedOnly.value = false
  library.selectCamera('all')
}

/** Where the next page starts in the server's list: after the clips shown that
 *  still match. Counting pages instead skipped a clip for each one deleted and
 *  repeated one for each that had arrived since (BCD-316). */
function shownCount(): number {
  return clips.value.filter((c) => !starredOnly.value || c.starred).length
}

function buildFilters(offset: number): ClipFilters {
  // Archived clips are listed too: a month moving into its ZIP must never make
  // the Library look empty (BCD-61). They play from the ZIP.
  const filters: ClipFilters = {
    limit: PAGE_SIZE,
    offset,
    sort: sortOrder.value,
    includeArchived: true,
  }
  if (library.currentCamera !== 'all') filters.camera = library.currentCamera
  if (search.value.trim()) filters.search = search.value.trim()
  // A picked day is sent as a date: only the server knows the add-on's time
  // zone, which the activity chart counted it in.
  if (dayFilter.value) filters.date = dayFilter.value
  const since = sinceDate(dateRange.value)
  if (since) filters.since = since
  const until = untilDate(dateRange.value)
  if (until) filters.until = until
  if (starredOnly.value) filters.starred = true
  if (notifiedOnly.value) filters.notified = true
  if (recognizedOnly.value) filters.recognized = true
  if (sourceFilter.value) filters.source = sourceFilter.value
  if (tagFilter.value) filters.tag = tagFilter.value
  return filters
}

// Multiple independent triggers (debounced filters, the camera watch,
// refresh.tick, dateFilter.seq) can call loadClips
// concurrently with no inherent ordering — whichever request's promise
// resolves last would otherwise win regardless of which was fired most
// recently. requestSeq is a monotonically increasing token: each call
// captures its own value at start, and only applies its result if it's
// still the most recently fired request by the time it resolves.
let requestSeq = 0

/** `result`, a first page just fetched, followed by what "Load more…" had
 *  already added below it (BCD-62). Null when the two no longer meet: more
 *  than a page of clips arrived, so keeping the old ones would leave a hole. */
function mergeFirstPage(result: ClipListItem[]): ClipListItem[] | null {
  const shownAt = new Map(clips.value.map((c, i) => [c.id, i]))
  // Everything shown after the last clip of the new page still follows it.
  // What was above it and is not in the page has been deleted.
  const last = result.reduce((at, c) => Math.max(at, shownAt.get(c.id) ?? -1), -1)
  if (last < 0) return null
  const fresh = new Set(result.map((c) => c.id))
  return result.concat(clips.value.slice(last + 1).filter((c) => !fresh.has(c.id)))
}

/** Reads the first page into the list. False when the page counter is to stay
 *  as it is: a newer load has started, or a refresh was merged in place. */
async function loadFirstPage(seq: number, silent: boolean): Promise<boolean> {
  const result = await listClips(buildFilters(0))
  if (seq !== requestSeq) return false
  // A background refresh swaps the first page in place; the page counter and
  // the button stay as they were.
  const merged = silent && currentPage.value > 0 ? mergeFirstPage(result) : null
  clips.value = merged ?? result
  if (merged) return false
  hasMore.value = result.length === PAGE_SIZE
  return true
}

/** Adds the clips that follow the ones shown. False when a newer load has
 *  started. */
async function loadNextPage(seq: number): Promise<boolean> {
  const shown = new Set(clips.value.map((c) => c.id))
  let offset = shownCount()
  // A page of nothing but shown clips means a page or more has arrived since,
  // so read on, or the button would fetch the same ones for ever. Bounded, so
  // that a server answering every offset alike cannot spin the page.
  for (let tries = 0; ; tries++) {
    const result = await listClips(buildFilters(offset))
    if (seq !== requestSeq) return false
    const added = result.filter((c) => !shown.has(c.id))
    const full = result.length === PAGE_SIZE
    if (added.length || !full || tries === MAX_SHOWN_PAGES) {
      clips.value = clips.value.concat(added)
      hasMore.value = full
      return true
    }
    offset += PAGE_SIZE
  }
}

async function loadClips(page: number, silent = false) {
  const seq = ++requestSeq
  if (page === 0 && !silent) {
    loadingInitial.value = true
    clips.value = []
  }
  try {
    const moved = page > 0 ? await loadNextPage(seq) : await loadFirstPage(seq, silent)
    currentPage.value = moved ? page : currentPage.value
  } catch {
    if (seq === requestSeq && !silent) toast.show('Failed to load clips', true)
  } finally {
    if (seq === requestSeq) loadingInitial.value = false
  }
}

async function loadCameras() {
  try {
    library.setCameras(await getCameras())
  } catch {
    /* non-fatal — mirrors the pre-Vue UI's console.warn-only handling */
  }
}

function notificationsOn(): boolean {
  return readLocal('blink_notif') === '1' && 'Notification' in window && Notification.permission === 'granted'
}

function checkNewClipsNotification(total: number) {
  if (lastTotalCount.value > 0 && total > lastTotalCount.value && notificationsOn()) {
    const n = total - lastTotalCount.value
    new Notification(`🎥 ${n} new Blink clip${n > 1 ? 's' : ''}`, {
      body: 'New clips are available in your library.',
      tag: 'blink-new-clips',
    })
  }
  lastTotalCount.value = total
}

async function loadStats() {
  try {
    const s = await getStats()
    stats.value = s
    if (typeof s.connected === 'boolean') connection.setConnected(s.connected)
    checkNewClipsNotification(s.total_count || 0)
  } catch {
    /* non-fatal */
  }
}

async function loadTags() {
  try {
    tags.value = await getTags()
  } catch {
    /* non-fatal */
  }
}

async function loadAiStatus() {
  try {
    const s = await getAiStatus()
    aiEnabled.value = s.enabled ?? false
    promptDebugEnabled.value = s.prompt_debug_enabled ?? false
  } catch {
    /* non-fatal */
  }
}

async function loadGDriveStatus() {
  try {
    const s = await getGDriveStatus()
    gdriveConnected.value = s.connected ?? false
  } catch {
    /* non-fatal */
  }
}

async function loadAll(silent = false) {
  await Promise.all([loadStats(), loadCameras(), loadClips(0, silent), loadAiStatus(), loadGDriveStatus(), loadTags()])
}

const refreshing = ref(false)
async function refreshLibrary() {
  refreshing.value = true
  try {
    // silent: true — same reasoning as the 60s auto-refresh and the
    // cross-tab refresh.tick watcher below: swap the list in place rather
    // than clearing the grid and jumping scroll position back to the top.
    await loadAll(true)
    toast.show('Library refreshed')
  } finally {
    refreshing.value = false
  }
}

let debounceTimer: ReturnType<typeof setTimeout>
watch(
  [search, dateRange, dayFilter, sourceFilter, tagFilter, sortOrder, starredOnly, notifiedOnly, recognizedOnly],
  () => {
    clearTimeout(debounceTimer)
    debounceTimer = setTimeout(() => loadClips(0), 380)
  },
)
// The Recognized stat/filter above are hidden once face recognition reports
// itself unavailable (same guard as the Biometrics tab in AppSidebar) - if
// that happens while the filter is checked, clear it too rather than
// leaving clips silently filtered by a now-invisible criterion.
watch(
  () => capabilities.faceRecognitionAvailable,
  (available) => {
    if (available === false) recognizedOnly.value = false
  },
)
watch(
  () => library.currentCamera,
  () => loadClips(0),
)
// silent: true — refresh.tick fires for reasons that never change which
// clips exist or how they're ordered (e.g. AI feedback submitted from a
// clip's own panel, elsewhere in the app bumping this same shared signal —
// see ClipAiPanel.vue). Clearing the grid to empty and repopulating it, as
// a foreground reload does, collapses the page's scroll height and back to
// the top the instant clips.value is emptied — jarring and pointless when
// nothing the grid displays actually changed. A silent reload fetches in
// the background and swaps the list in place once ready, so browsing
// (including scroll position) is never interrupted — the same reasoning
// the 60s auto-refresh below already applies by skipping loadClips entirely.
watch(
  () => refresh.tick,
  () => loadAll(true),
)
/** Show exactly what one bar of the activity chart counted: every clip of
 *  that day, so the other filters are cleared. The day then stays through
 *  Load more, sorting, further filtering and refreshes until it is removed. */
async function showDay(date: string) {
  clearFilters()
  widenedNotice.value = ''
  dayFilter.value = date
  // Load now rather than after the filter watcher's debounce, which has
  // been scheduled by the time nextTick resolves.
  await nextTick()
  clearTimeout(debounceTimer)
  void loadClips(0)
}
watch(
  () => dateFilter.seq,
  () => {
    if (dateFilter.date) void showDay(dateFilter.date)
  },
)
watch(
  () => clipViewer.seq,
  () => {
    // clipViewer's sole action (requestOpen) always sets clipId to a real
    // clip id before bumping seq, so a falsy clipId here is unreachable —
    // see stores/clipViewer.ts.
    /* v8 ignore next */
    /* istanbul ignore next -- see v8-ignore comment above; same dead branch */
    if (clipViewer.clipId) {
      openModal(clipViewer.clipId, clipViewer.startAt, clipViewer.playlist, clipViewer.playThrough)
    }
  },
)

function onCardClick(clip: ClipListItem) {
  if (selectMode.value) toggleSelect(clip.id)
  else openModal(clip.id)
}

// Clicking a card's own checkbox (rather than the "Select" button first)
// is the more discoverable way most users expect to start a multi-select —
// it must work whether or not selectMode is already on, unlike the card
// body click above which only toggles selection once already in that mode.
function onCardCheck(clip: ClipListItem) {
  if (!selectMode.value) selectMode.value = true
  toggleSelect(clip.id)
}

function toggleSelectMode(on: boolean) {
  selectMode.value = on
  selectedIds.value = new Set()
}
function toggleSelect(id: string) {
  const next = new Set(selectedIds.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  selectedIds.value = next
}
function selectAllVisible() {
  selectedIds.value = new Set(clips.value.map((c) => c.id))
}

async function bulkStar(starred: boolean) {
  if (!selectedIds.value.size) return
  const ids = [...selectedIds.value]
  // Per-clip, not Promise.all's all-or-nothing: one failed request used to
  // reject the whole batch, so the clips that *were* starred showed no
  // toast, the selection stayed open and the grid never reloaded — leaving
  // the successful half invisible until a manual refresh.
  const results = await Promise.all(
    ids.map((id) =>
      starClip(id, starred).then(
        () => true,
        () => false,
      ),
    ),
  )
  const done = results.filter(Boolean).length
  if (done) toast.show(`${starred ? 'Starred' : 'Unstarred'} ${done} clip(s)`)
  if (done < ids.length) {
    toast.show(`Could not ${starred ? 'star' : 'unstar'} ${ids.length - done} clip(s)`, true)
  }
  toggleSelectMode(false)
  void loadClips(0)
  void loadStats()
}
function onTagged({ tagged, missing }: { tagged: string[]; missing: string[] }) {
  showTagDialog.value = false
  if (tagged.length) toast.show(`Tagged ${tagged.length} clip(s)`)
  if (missing.length) toast.show(`${missing.length} clip(s) are no longer in the library`, true)
  toggleSelectMode(false)
  void loadClips(0)
  void loadTags()
}
// Long enough to read a message that says what was left out, and why.
const PARTIAL_TOAST_MS = 8000

function showBulkMessage({ text, isError }: BulkMessage) {
  toast.show(text, isError, isError ? PARTIAL_TOAST_MS : undefined)
}

/** Reload every page that was showing, so a clip that stays selected is still there. */
async function reloadShownPages() {
  const lastPage = currentPage.value
  for (let page = 0; page <= lastPage; page++) {
    const expected = requestSeq + 1
    await loadClips(page)
    // Something else (a filter, another camera) asked for the list meanwhile.
    if (requestSeq !== expected) return
  }
}

async function bulkDelete() {
  if (!selectedIds.value.size || deleting.value) return
  if (!(await confirm(`Delete ${selectedIds.value.size} clip(s) permanently?`))) return
  deleting.value = true
  try {
    const result = await deleteClips([...selectedIds.value])
    showBulkMessage(deleteMessage(result))
    // Whatever could not be deleted stays selected, ready to try again.
    const gone = new Set([...result.deleted, ...result.missing])
    selectedIds.value = new Set([...selectedIds.value].filter((id) => !gone.has(id)))
    if (selectedIds.value.size) {
      void reloadShownPages()
    } else {
      toggleSelectMode(false)
      void loadClips(0)
    }
    void loadStats()
  } finally {
    deleting.value = false
  }
}
async function bulkZip() {
  if (!selectedIds.value.size) return
  zipping.value = true
  try {
    const result = await exportZip([...selectedIds.value])
    saveBlob(result.blob, 'blink-clips.zip')
    showBulkMessage(zipMessage(result))
  } catch (error) {
    const reason = describeApiError(error, '')
    toast.show(reason ? `ZIP export failed: ${reason}` : 'ZIP export failed', true, PARTIAL_TOAST_MS)
  } finally {
    zipping.value = false
  }
}
async function bulkAnalyze() {
  if (!selectedIds.value.size) return
  const allIds = [...selectedIds.value]
  const ids = allIds.slice(0, BULK_ANALYZE_MAX)
  const capped = allIds.length > BULK_ANALYZE_MAX
  const question = capped
    ? `Analyze the first ${BULK_ANALYZE_MAX} of ${allIds.length} selected clips with AI? This uses real API tokens and may take a while.`
    : `Analyze ${ids.length} clip(s) with AI? This uses real API tokens and may take a while.`
  if (!(await confirm(question)) || !(await confirmOverBudget())) return

  bulkAnalyzing.value = true
  let succeeded = 0
  try {
    await ids.reduce<Promise<void>>(
      (previous, id) =>
        previous
          .then(() => analyzeClipNow(id))
          .then(() => {
            succeeded++
          })
          .catch(() => {
            // One clip failing (e.g. a transient provider error) must not abort
            // the rest of the batch.
          }),
      Promise.resolve(),
    )
    toast.show(`Analyzed ${succeeded}/${ids.length} clip(s)`, succeeded < ids.length)
  } finally {
    bulkAnalyzing.value = false
    toggleSelectMode(false)
    void loadClips(0)
  }
}

function onEvidenceExported(result: ZipExport) {
  showEvidenceDialog.value = false
  showBulkMessage(evidenceMessage(result))
}

function bulkUploadToDrive() {
  if (!selectedIds.value.size) return
  showUploadModal.value = true
}

function onUploadComplete() {
  showUploadModal.value = false
  toggleSelectMode(false)
}

// Clip-relative seconds the modal should start at, set only when whoever
// asked for the clip knows which moment matters (the Security tab opens a
// clip at the second its event was measured at). Cleared on every other way
// of opening one, and on prev/next, so it can never leak onto a clip it was
// not meant for.
const startAt = ref<number | null>(null)
// The clips Previous and Next move through instead of the grid's, when
// whoever opened the clip named some (an incident), and whether they play on.
const playlist = ref<string[] | null>(null)
const playThrough = ref(false)

function openModal(id: string, at: number | null = null, list: string[] | null = null, through = false) {
  startAt.value = at
  playlist.value = list
  playThrough.value = through
  activeClipId.value = id
}
function closeModal() {
  activeClipId.value = null
  startAt.value = null
  playlist.value = null
  playThrough.value = false
}
// Next on the last clip loaded reads the following page first. One at a time,
// so a held key does not ask for several.
let loadingNext = false
async function loadThenStep(from: string) {
  if (loadingNext || !hasMore.value) return
  loadingNext = true
  await loadClips(currentPage.value + 1)
  loadingNext = false
  // The viewer may have moved on or been closed while the page was on its way.
  if (activeClipId.value !== from) return
  const next = clips.value[clips.value.findIndex((c) => c.id === from) + 1]
  if (next) activeClipId.value = next.id
}
function onNav(dir: number) {
  startAt.value = null
  if (!activeClipId.value) return
  if (playlist.value) {
    const at = playlist.value.indexOf(activeClipId.value)
    const id = at < 0 ? undefined : playlist.value[at + dir]
    if (id) activeClipId.value = id
    return
  }
  const idx = clips.value.findIndex((c) => c.id === activeClipId.value)
  // The modal can be showing a clip that is not in this list at all — the
  // Security tab and the AI tab's suspicious feed both open clips here
  // without touching the Library's own filters. Stepping from "not in the
  // list" would otherwise land on index 0 and teleport to the top of the
  // library, which reads as the modal jumping to a random clip.
  if (idx < 0) return
  const next = idx + dir
  if (next >= 0 && next < clips.value.length) activeClipId.value = clips.value[next].id
  else if (dir > 0) void loadThenStep(activeClipId.value)
}
async function onDeleted(id: string) {
  const idx = clips.value.findIndex((c) => c.id === id)
  try {
    await deleteClip(id)
  } catch {
    toast.show('Failed to delete clip', true)
    return
  }
  toast.show('Clip deleted')
  if (idx !== -1) clips.value = clips.value.filter((c) => c.id !== id)
  if (playlist.value) {
    const at = playlist.value.indexOf(id)
    const rest = playlist.value.filter((other) => other !== id)
    playlist.value = rest
    const next = rest[at] ?? rest.at(-1)
    if (next) activeClipId.value = next
    else closeModal()
    return
  }
  if (idx >= 0 && idx < clips.value.length) activeClipId.value = clips.value[idx].id
  // idx-1 >= 0 here means idx-1 is always a valid index into the
  // just-filtered (one shorter) array, so `?.id` can never actually be
  // undefined -- the `?? null` fallback is unreachable in practice.
  /* v8 ignore start */
  /* istanbul ignore start -- see v8-ignore comment above; same dead branch, "ignore next" doesn't take effect before an else-if */
  else if (idx - 1 >= 0) activeClipId.value = clips.value[idx - 1]?.id ?? null
  /* istanbul ignore stop */
  /* v8 ignore stop */
  else closeModal()
}
function onStarred(id: string, starred: boolean) {
  const clip = clips.value.find((c) => c.id === id)
  // Only adjust the count if this clip's starred state is actually
  // changing — ClipModal's toggleStar() always fires this on click
  // regardless of the previous value, and double-counting (or the count
  // drifting when clicked twice back to back) would be worse than the
  // stale-count bug this is fixing.
  if (clip && clip.starred !== starred && stats.value) {
    stats.value.starred_count += starred ? 1 : -1
  }
  if (clip) clip.starred = starred
}

// Auto-refresh every 60s when the modal is closed, mirroring the pre-Vue
// UI's interval — only stats/cameras, never the grid, so browsing isn't
// interrupted mid-scroll. A hidden page still checks the stats when browser
// notifications are on, since that is when "new clips" is worth saying.
const poll = useVisiblePolling(
  () => {
    if (activeClipId.value) return
    void loadStats()
    if (!document.hidden) void loadCameras()
  },
  60_000,
  { whileHidden: notificationsOn },
)
onMounted(() => {
  void loadAll()
    .then(widenEmptyDefaultRange)
    .finally(() => (modalNeeded.value = true))
  poll.start()
})
onUnmounted(() => {
  clearTimeout(debounceTimer)
})
</script>

<template>
  <div class="lib-page">
    <div class="lib-stats-row">
      <div class="lib-stat">
        <span class="lib-stat-label">Today</span>
        <span class="lib-stat-value">{{ stats?.today_count ?? 0 }}</span>
      </div>
      <div class="lib-stat">
        <span class="lib-stat-label">This week</span>
        <span class="lib-stat-value">{{ stats?.week_count ?? 0 }}</span>
      </div>
      <div class="lib-stat">
        <span class="lib-stat-label-row">
          <span class="lib-stat-icon lib-stat-icon-star" aria-hidden="true">★</span>
          <span class="lib-stat-label lib-stat-label-hideable">Starred</span>
        </span>
        <span class="lib-stat-value">{{ stats?.starred_count ?? 0 }}</span>
      </div>
      <div v-if="capabilities.faceRecognitionAvailable !== false" class="lib-stat">
        <span class="lib-stat-label-row">
          <span class="lib-stat-icon" aria-hidden="true">👤</span>
          <span class="lib-stat-label lib-stat-label-hideable">Recognized</span>
        </span>
        <span class="lib-stat-value">{{ stats?.recognized_count ?? 0 }}</span>
      </div>
      <div class="lib-stat lib-stat-storage" :title="stats?.disk ? `${stats.disk.free_gb} GB free on disk` : undefined">
        <span class="lib-stat-label-row">
          <span class="lib-stat-icon" aria-hidden="true">💾</span>
          <span class="lib-stat-label">Storage</span>
        </span>
        <span class="lib-stat-value lib-stat-storage-value">
          {{ usedStorageLabel }}<template v-if="stats?.disk?.quota_bytes"> / {{ stats.disk.quota_gb }} GB</template>
        </span>
        <ProgressBar
          v-if="stats?.disk?.quota_bytes"
          class="lib-stat-storage-bar"
          :value="diskPct || 0"
          :show-value="false"
          :pt="{
            value: {
              style:
                diskClass === 'danger'
                  ? 'background:var(--danger)'
                  : diskClass === 'warn'
                    ? 'background:var(--warn)'
                    : undefined,
            },
          }"
        />
      </div>
    </div>

    <!-- Desktop: plain, always-fully-visible row — desktop has plenty of
         vertical room, so it keeps exactly the original filters layout
         with no collapse affordance. Hidden on narrow viewports via CSS
         (see .lib-filters-desktop in base.css's @media(max-width:600px)
         block), not v-if, so both this and the mobile Panel below share
         the same live refs via LibraryFilterFields' v-models regardless of
         which one is actually visible. -->
    <div class="lib-filters lib-filters-desktop">
      <LibraryFilterFields
        v-model:search="search"
        v-model:camera="cameraFilter"
        v-model:date-range="dateRange"
        v-model:source-filter="sourceFilter"
        v-model:tag-filter="tagFilter"
        v-model:sort-order="sortOrder"
        v-model:starred-only="starredOnly"
        v-model:notified-only="notifiedOnly"
        v-model:recognized-only="recognizedOnly"
        :cameras="library.cameras"
        :tags="tags"
        :show-recognized="capabilities.faceRecognitionAvailable !== false"
      />
      <Button
        size="small"
        :severity="selectMode ? 'primary' : 'secondary'"
        :outlined="!selectMode"
        @click="toggleSelectMode(!selectMode)"
      >
        {{ selectMode ? 'Selecting…' : 'Select' }}
      </Button>
      <Button
        size="small"
        severity="secondary"
        outlined
        :loading="refreshing"
        :disabled="refreshing"
        title="Refresh library"
        aria-label="Refresh library"
        @click="refreshLibrary"
      >
        <template #icon><AppIcon name="refresh" /></template>
      </Button>
    </div>

    <!-- Mobile only (see .lib-filters-mobile in base.css): the same fields
         wrapped in a collapsible Panel, collapsed by default, to give the
         clip grid its vertical space back — see filtersCollapsed above.
         Select/Refresh live in the panel's header (#icons slot) instead of
         the filter row itself, so they stay reachable without expanding. -->
    <Panel
      v-model:collapsed="filtersCollapsed"
      toggleable
      header="Search &amp; Filters"
      class="lib-filters-panel lib-filters-mobile"
    >
      <template #icons>
        <Button
          size="small"
          :severity="selectMode ? 'primary' : 'secondary'"
          :outlined="!selectMode"
          @click="toggleSelectMode(!selectMode)"
        >
          {{ selectMode ? 'Selecting…' : 'Select' }}
        </Button>
        <Button
          size="small"
          severity="secondary"
          outlined
          :loading="refreshing"
          :disabled="refreshing"
          title="Refresh library"
          aria-label="Refresh library"
          @click="refreshLibrary"
        >
          <template #icon><AppIcon name="refresh" /></template>
        </Button>
      </template>
      <div class="lib-filters">
        <LibraryFilterFields
          v-model:search="search"
          v-model:camera="cameraFilter"
          v-model:date-range="dateRange"
          v-model:source-filter="sourceFilter"
          v-model:tag-filter="tagFilter"
          v-model:sort-order="sortOrder"
          v-model:starred-only="starredOnly"
          v-model:notified-only="notifiedOnly"
          v-model:recognized-only="recognizedOnly"
          :cameras="library.cameras"
          :tags="tags"
          :show-recognized="capabilities.faceRecognitionAvailable !== false"
          id-suffix="-m"
        />
      </div>
    </Panel>

    <!-- The phone's filters are folded away, so a chosen camera is named here. -->
    <div v-if="library.currentCamera !== 'all'" class="lib-day-filter lib-camera-chip">
      <Chip :label="`Camera: ${library.currentCamera}`" removable>
        <template #removeicon>
          <button type="button" class="lib-day-remove" aria-label="Show all cameras" @click="cameraFilter = 'all'">
            ✕
          </button>
        </template>
      </Chip>
    </div>

    <div v-if="dayFilter" class="lib-day-filter">
      <Chip :label="`Showing ${dayLabel}`" removable>
        <template #removeicon>
          <button type="button" class="lib-day-remove" aria-label="Clear date filter" @click="dayFilter = ''">✕</button>
        </template>
      </Chip>
    </div>

    <div v-if="searchScope && clips.length" class="lib-search-scope" data-testid="search-scope">
      <span>Searching only clips {{ searchScope }}.</span>
      <Button text size="small" label="Search all time" @click="dateRange = ''" />
    </div>

    <GDriveUploadModal
      v-if="showUploadModal"
      :clip-ids="[...selectedIds]"
      @close="showUploadModal = false"
      @uploaded="onUploadComplete"
    />

    <BulkTagDialog
      v-if="showTagDialog"
      :clip-ids="[...selectedIds]"
      :available-tags="tags"
      @close="showTagDialog = false"
      @tagged="onTagged"
    />
    <EvidenceExportDialog
      v-if="showEvidenceDialog"
      :clip-ids="[...selectedIds]"
      @close="showEvidenceDialog = false"
      @exported="onEvidenceExported"
    />

    <BulkBar
      v-if="selectMode"
      :count="selectedIds.size"
      :total="clips.length"
      :zipping="zipping"
      :deleting="deleting"
      :analyzing="bulkAnalyzing"
      :ai-enabled="aiEnabled"
      :gdrive-enabled="gdriveConnected"
      @star="bulkStar(true)"
      @unstar="bulkStar(false)"
      @tag="showTagDialog = true"
      @delete="bulkDelete"
      @zip="bulkZip"
      @evidence="showEvidenceDialog = true"
      @analyze="bulkAnalyze"
      @upload="bulkUploadToDrive"
      @cancel="toggleSelectMode(false)"
      @select-all="selectAllVisible"
    />

    <main class="lib-main">
      <div id="clip-grid" class="clip-grid">
        <div v-if="loadingInitial" style="grid-column: 1 / -1; padding: 2.5rem">
          <LoadingIndicator label="Loading clips…" />
        </div>
        <div v-else-if="!clips.length" style="grid-column: 1 / -1">
          <EmptyState title="No clips found">
            <template v-if="emptyReason">{{ emptyReason }}</template>
            <template v-else>Try adjusting filters or tap Sync to fetch new clips.</template>
          </EmptyState>
          <div v-if="emptyReason" class="empty-actions">
            <Button v-if="dateRange || dayFilter" size="small" label="Show all time" @click="clearDates" />
            <Button outlined size="small" label="Clear all filters" @click="clearFilters" />
          </div>
        </div>
        <template v-else>
          <Message
            v-if="widenedNotice"
            severity="info"
            :closable="false"
            data-testid="widened-notice"
            style="grid-column: 1 / -1"
            >{{ widenedNotice }}</Message
          >
          <ClipCard
            v-for="c in clips"
            :key="c.id"
            :clip="c"
            :selected="selectedIds.has(c.id)"
            @click="onCardClick(c)"
            @check="onCardCheck(c)"
          />
        </template>
      </div>
      <div class="load-more-row">
        <Button v-if="hasMore" outlined size="small" @click="loadClips(currentPage + 1)">Load more…</Button>
      </div>
      <ScrollTop target="parent" :threshold="400" icon="pi pi-arrow-up" />
    </main>
  </div>

  <!-- Teleported to <body>: this component renders inside #page-library,
       which is display:none while another tab is active (see .page/.page.active
       in base.css) — the modal must stay visible when opened from elsewhere,
       e.g. the AI tab's suspicious-activity feed via clipViewer.requestOpen(). -->
  <Teleport to="body">
    <LazyClipModal
      v-if="modalNeeded"
      :clip-id="activeClipId"
      :start-at="startAt"
      :play-through="playThrough"
      :ai-enabled="aiEnabled"
      :prompt-debug-enabled="promptDebugEnabled"
      :available-tags="tags"
      @close="closeModal"
      @nav="onNav"
      @deleted="onDeleted"
      @starred="onStarred"
    />
  </Teleport>
</template>
