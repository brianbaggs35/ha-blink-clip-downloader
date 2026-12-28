<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import '@videojs/html/video/player'
import '@videojs/html/video/skin'
import Button from 'primevue/button'
import InputText from 'primevue/inputtext'
import Textarea from 'primevue/textarea'
import {
  CLIP_NOTE_MAX,
  clipStreamUrl,
  clipThumbUrl,
  getClip,
  setClipNote,
  setClipTags,
  starClip,
} from '../../api/clips'
import { fmtDur, fmtRelative, fmtSize, fmtTs } from '../../api/constants'
import type { ClipDetail } from '../../api/types'
import { useConfirm } from '../../composables/useConfirm'
import { useConfirmStore } from '../../stores/confirm'
import { usePromptOverlayStore } from '../../stores/promptOverlay'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'
import AppIcon from '../icons/AppIcon.vue'
import LoadingIndicator from '../layout/LoadingIndicator.vue'
import ClipDetectionOverlay from './ClipDetectionOverlay.vue'
import ClipAiPanel from './ClipAiPanel.vue'

const props = defineProps<{
  clipId: string | null
  aiEnabled: boolean
  promptDebugEnabled: boolean
  availableTags?: string[]
  /** Clip-relative seconds to open at, when the caller knows which moment
   *  matters. Used once per clip, on the first metadata load, so the viewer
   *  can still scrub freely afterwards. */
  startAt?: number | null
  /** Turns "Auto-play next clip" on for as long as it is true, to play an
   *  incident's clips one after another. */
  playThrough?: boolean
}>()
const emit = defineEmits<{
  close: []
  nav: [dir: number]
  deleted: [id: string]
  starred: [id: string, starred: boolean]
  noted: [id: string, note: string]
}>()

const toast = useToastStore()
const confirmStore = useConfirmStore()
const promptOverlay = usePromptOverlayStore()
const refresh = useRefreshStore()
const confirm = useConfirm()

// The <video> inside Video.js 10's player and skin. It is a plain media
// element, so playback is driven through the standard media API; the skin
// supplies the controls around it.
const videoEl = ref<HTMLVideoElement | null>(null)
// What goes fullscreen, so the skin's controls come with the picture.
const skinEl = ref<HTMLElement | null>(null)
const modalEl = ref<HTMLElement | null>(null)
let player: HTMLVideoElement | null = null

const clip = ref<ClipDetail | null>(null)
const starred = ref(false)
const currentTags = ref<string[]>([])
// The note box and what the server holds. A difference is unsaved text, which
// is saved when the viewer moves off the clip, so it cannot be lost by closing
// the player or pressing next.
const noteDraft = ref('')
const savedNote = ref('')
const noteChanged = computed(() => noteDraft.value.trim() !== savedNote.value)
const tagInput = ref('')
const tagInputFocused = ref(false)
// Typeahead suggestions for the "Add tag" box: existing tags from other
// clips (passed down from LibraryPage, which already keeps its own copy
// fresh via the shared refresh signal — see saveTags() below) that aren't
// already on this clip, narrowed by whatever's been typed so far.
const tagSuggestions = computed(() => {
  const q = tagInput.value.trim().toLowerCase()
  return (props.availableTags ?? [])
    .filter((t) => !currentTags.value.includes(t))
    .filter((t) => !q || t.toLowerCase().includes(q))
    .slice(0, 8)
})
const showTagSuggestions = computed(() => tagInputFocused.value && tagSuggestions.value.length > 0)
const theater = ref(false)
const showOverlay = ref(false)
const currentTime = ref(0)
// The picture's own size, known once the player has read the clip's metadata.
// The detection boxes are fractions of that frame and are drawn on a box of the
// same shape (the player letterboxes the picture inside its own area).
const videoWidth = ref(0)
const videoHeight = ref(0)
const autoplayNext = ref(false)
const loopClip = ref(false)
// A handful of real Blink clips (source: "snapshot" in particular) download
// as technically-valid but near-static MP4s (e.g. 5 frames across several
// seconds) that some browsers' video decoders refuse to play even though
// the file itself is fine — ffprobe accepts them without complaint. The player
// would show a browser-level "media could not be loaded" error inside its own
// chrome; fall back to the clip's own thumbnail instead of leaking that.
const videoError = ref(false)
// True from the moment a clip is asked for until its own first frame is
// decoded. Until then the modal has nothing real to show — the previous
// version simply rendered a black void where the video would be and no
// title or metadata at all, then reflowed everything downwards once the
// request landed. Both placeholders below are driven by this.
const videoReady = ref(false)
// The clip's thumbnail would not load: the fallback then shows its message on
// black instead of a broken-image icon.
const thumbFailed = ref(false)

/** Label/value pairs for the metadata grid, with `null` values until the
 *  clip's details arrive. The grid renders its six rows either way, so the
 *  actions and tags below it sit where they will stay rather than jumping
 *  down the moment the request resolves. */
const metaRows = computed(() => {
  const c = clip.value
  return [
    { label: 'Camera', value: c ? c.camera : null },
    { label: 'Recorded', value: c ? fmtTs(c.timestamp) : null },
    { label: 'Duration', value: c ? fmtDur(c.duration) || '—' : null },
    { label: 'Size', value: c ? fmtSize(c.size_bytes) || '—' : null },
    { label: 'Source', value: c ? c.source || '—' : null },
    { label: 'Added', value: c ? fmtRelative(c.downloaded_at) : null },
  ]
})

// Drives the optional detection overlay. Tracked here rather than inside the
// overlay so the overlay stays a pure presentational component with nothing to
// mock in its own tests.
function onTimeUpdate() {
  currentTime.value = player!.currentTime
}
function onMetadata() {
  videoWidth.value = player!.videoWidth
  videoHeight.value = player!.videoHeight
}
function onEnded() {
  if (autoplayNext.value) emit('nav', 1)
}
function onVideoError() {
  videoError.value = true
}
// Whichever of these lands first retires the poster placeholder below.
// 'playing' alone would strand it forever when the browser refuses to
// autoplay, which leaves the clip sitting on its big play button —
// ready, just not started.
function onFirstPicture() {
  videoReady.value = true
}

const PLAYER_EVENTS: [string, () => void][] = [
  ['timeupdate', onTimeUpdate],
  ['loadedmetadata', onMetadata],
  ['ended', onEnded],
  ['error', onVideoError],
  ['loadeddata', onFirstPicture],
  ['playing', onFirstPicture],
]

function ensurePlayer(): HTMLVideoElement {
  if (player) return player
  player = videoEl.value!
  player.loop = loopClip.value
  for (const [name, handler] of PLAYER_EVENTS) player.addEventListener(name, handler)
  return player
}

// Rapid prev/next navigation (clicks or arrow keys) can fire load() again
// before an earlier call's getClip() resolves, with no inherent ordering —
// whichever response arrives last would otherwise overwrite the player/
// metadata regardless of which clip is actually selected by then. Mirrors
// LibraryPage.vue's requestSeq pattern.
let requestSeq = 0

async function load(id: string) {
  const seq = ++requestSeq
  videoError.value = false
  videoReady.value = false
  videoWidth.value = 0
  videoHeight.value = 0
  thumbFailed.value = false
  // A clip's title, metadata, star and tags belong to that clip alone.
  // Leaving the previous one's on screen while this one loads showed the
  // wrong values outright — and, for the star, would have toggled *from*
  // them, writing the previous clip's state onto this one.
  clip.value = null
  currentTags.value = []
  starred.value = false
  noteDraft.value = ''
  savedNote.value = ''
  try {
    const c = await getClip(id)
    if (seq !== requestSeq) return
    clip.value = c
    currentTags.value = [...(c.tags || [])]
    starred.value = c.starred
    noteDraft.value = c.note || ''
    savedNote.value = c.note || ''
    const p = ensurePlayer()
    p.src = clipStreamUrl(id)
    // Seeking before the source reports a duration is silently ignored, so
    // it waits for metadata — `once`, so a viewer who scrubs elsewhere and
    // lets the clip loop is not yanked back to the same second every time.
    const at = props.startAt
    if (at != null && at > 0) {
      p.addEventListener(
        'loadedmetadata',
        () => {
          if (seq !== requestSeq) return
          p.currentTime = at
        },
        { once: true },
      )
    }
    p.load()
    p.play()?.catch(() => {})
  } catch {
    if (seq === requestSeq) toast.show('Failed to load clip', true)
  }
}

watch(
  () => props.clipId,
  (id, previous) => {
    // Before load() clears the box for the next clip.
    if (previous) saveNoteIfChanged(previous)
    if (id) {
      void load(id)
    } else if (player) {
      player.pause()
      player.removeAttribute('src')
      player.load()
    }
  },
)

function downloadName(): string {
  if (!clip.value) return 'clip.mp4'
  return `${clip.value.camera}_${(clip.value.timestamp || '').replace(/[:.]/g, '-')}.mp4`
}

/** Save the note of *id*, which may no longer be the clip on screen. */
async function saveNote(id: string, note: string) {
  let saved: string
  try {
    saved = (await setClipNote(id, note)).note
  } catch {
    // The text stays in the box if the clip is still open, to try again.
    toast.show('Could not save the note', true)
    return
  }
  emit('noted', id, saved)
  if (props.clipId !== id) return
  savedNote.value = saved
  // Leave anything typed while the request was away.
  if (noteDraft.value.trim() === note.trim()) noteDraft.value = saved
}

function saveNoteIfChanged(id: string) {
  if (noteChanged.value) void saveNote(id, noteDraft.value)
}

async function toggleStar() {
  if (!props.clipId) return
  const next = !starred.value
  try {
    await starClip(props.clipId, next)
  } catch {
    // Without this the click simply did nothing: no star, no message, no
    // hint that the request had failed at all.
    toast.show('Could not update the star', true)
    return
  }
  starred.value = next
  toast.show(next ? 'Starred ★' : 'Unstarred')
  emit('starred', props.clipId, next)
}

async function handleDelete() {
  // Captured before the await: the modal can be showing a different clip by
  // the time the dialog is answered (prev/next, or another tab opening one
  // through the clip-viewer store), and deleting a clip the prompt never
  // named is not recoverable.
  const id = props.clipId
  if (!id) return
  if (!(await confirm('Delete this clip permanently?'))) return
  if (props.clipId !== id) return
  // Nothing to save on a clip that is going away.
  noteDraft.value = savedNote.value
  emit('deleted', id)
}

async function copyPath() {
  const path = clip.value?.file_path
  if (!path) return
  try {
    await navigator.clipboard.writeText(path)
    toast.show('File path copied')
  } catch {
    toast.show(path, true)
  }
}

function toggleTheater() {
  theater.value = !theater.value
}

/** Persist the tag list, restoring *previous* if the request fails.
 *
 *  Both callers edit `currentTags` first so the chip appears or disappears
 *  immediately. Leaving that optimistic edit in place after a failed save
 *  was the worst version of this: the tag looked saved, was not, and
 *  vanished on the next reload with nothing ever having said so. */
async function saveTags(previous: string[]) {
  if (!props.clipId) return
  try {
    await setClipTags(props.clipId, currentTags.value)
  } catch {
    currentTags.value = previous
    toast.show('Could not save tags', true)
    return
  }
  // The Library tab's tag filter dropdown lists every distinct tag in use —
  // bump the shared refresh signal so it picks up a newly-added or just-
  // removed tag without the user having to reload the page.
  refresh.bump()
}

async function addTag(raw: string) {
  const v = raw
    .trim()
    .toLowerCase()
    .replace(/\s+/g, '-')
    .replace(/[^a-z0-9_-]/g, '')
  if (v && !currentTags.value.includes(v)) {
    const previous = [...currentTags.value]
    currentTags.value.push(v)
    await saveTags(previous)
  }
}

async function onTagInputKeydown(e: KeyboardEvent) {
  if (e.key !== 'Enter') return
  const v = tagInput.value
  tagInput.value = ''
  await addTag(v)
}

async function selectTagSuggestion(tag: string) {
  tagInput.value = ''
  await addTag(tag)
}

async function removeTag(tag: string) {
  const id = props.clipId
  if (!(await confirm(`Remove tag "${tag}" from this clip?`))) return
  // Same reason handleDelete captures its id: currentTags has already been
  // reloaded for whichever clip is showing now, so saving it would edit
  // that clip's tags instead of the one the prompt named.
  if (props.clipId !== id) return
  const previous = [...currentTags.value]
  currentTags.value = currentTags.value.filter((t) => t !== tag)
  await saveTags(previous)
}

// Playing through an incident turns auto-play on; the person's own choice comes
// back afterwards.
let ownAutoplay = false
watch(
  () => props.playThrough,
  (on, before) => {
    if (on) ownAutoplay = autoplayNext.value
    if (on || before) autoplayNext.value = on || ownAutoplay
  },
  { immediate: true },
)

watch(loopClip, (val) => {
  if (player) player.loop = val
})

/** True while something is stacked on top of the clip modal.
 *
 *  Both keyboard paths below defer to it: Escape belongs to whatever is on
 *  top, and the playback/navigation shortcuts would otherwise drive the
 *  modal *behind* an open dialog — ArrowUp/ArrowDown swapping the clip out
 *  from under a "Delete this clip permanently?" prompt that named the
 *  previous one being the case that actually cost something.
 */
function overlayOnTop(): boolean {
  return promptOverlay.open || confirmStore.open
}

/** A text box has focus, so the keys are text, not the player's. */
function isTyping(target: HTMLElement): boolean {
  return target.tagName === 'INPUT' || target.tagName === 'TEXTAREA'
}

function onEscape(target: HTMLElement, isTextInput: boolean) {
  // Escape blurs a focused input (the tag/note/feedback-note fields) rather
  // than being silently swallowed, matching the typical "Escape blurs the
  // input" convention instead of doing nothing.
  if (isTextInput) {
    target.blur()
    return
  }
  // That Escape closed a dialog on top, which is all it was for.
  if (escapeClosesOverlay) return
  if (props.clipId) emit('close')
}

const OWN_KEYS = new Set([' ', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'f', 'F', 'm', 'M', 'l', 'L'])

/** Fullscreen for the whole skin, so the controls come with the picture.
 *  Leaving asks the browser, not the skin: the skin only learns it is
 *  fullscreen from the `fullscreenchange` event, which comes a moment after,
 *  and a second F in that gap asked to enter again instead of leaving.
 *  Entering presses the skin's own Fullscreen button, which decides what
 *  goes fullscreen (its inner container, not the `<video-skin>` host), so its
 *  label and state stay right. Without one (a layout that hides it) the host
 *  goes fullscreen directly. */
function toggleFullscreen() {
  const leaving = Boolean(document.fullscreenElement)
  if (!leaving) {
    const button = skinEl.value!.shadowRoot?.querySelector<HTMLElement>('media-fullscreen-button')
    if (button) {
      button.click()
      return
    }
  }
  const action = leaving ? document.exitFullscreen() : skinEl.value!.requestFullscreen()
  action.catch(() => toast.show('Fullscreen not available', true))
}

/** Escape, on the way back up (bubbling): whatever has focus gets to handle it
 *  first. Capturing it with the playback keys below blurred a focused field
 *  before its own Escape handler ran, which committed an edit the handler
 *  was about to cancel (the Security Assistant's chat rename). */
function onEscapeKey(e: KeyboardEvent) {
  if (e.key !== 'Escape') return
  // That Escape closed an open dropdown, which is all it was for.
  if (escapeClosesDropdown) return
  const target = e.target as HTMLElement
  onEscape(target, isTyping(target))
}

// What a person activates with Space. A control in this list that has focus
// does its own thing on Space, and the modal's play/pause must not run as well:
// it toggled playback *and* the button, which for the player's own Play/Pause
// button cancelled out, so Space on it could not resume a paused clip.
const SPACE_ACTIVATES = [
  'button',
  'a[href]',
  'select',
  'summary',
  '[role="button"]',
  '[role="menuitem"]',
  '[role="menuitemradio"]',
  '[role="menuitemcheckbox"]',
  '[role="switch"]',
  '[role="checkbox"]',
  '[role="tab"]',
  '[role="option"]',
].join(',')

/** True when the focused element is a control that Space activates. Looked up
 *  through the composed path because the skin's controls are in shadow DOM,
 *  where `event.target` is retargeted to the skin itself. */
function spaceActivatesFocusedControl(e: KeyboardEvent): boolean {
  // Only controls in the modal: focus stays on the card that opened it, behind
  // the modal, and Space there is still the modal's play/pause.
  if (!modalEl.value!.contains(e.target as Node)) return false
  const origin = e.composedPath()[0]
  return origin instanceof Element && origin.closest(SPACE_ACTIVATES) !== null
}

/** True when an arrow key was pressed on a slider in the modal (the player's
 *  Volume and Seek sliders). A slider moves its own value with the arrows, so
 *  they are not the modal's seek and previous/next there: without this the
 *  Volume slider could not be changed from the keyboard, and Up and Down on it
 *  swapped the clip out instead. Looked up through the composed path for the
 *  same reason as spaceActivatesFocusedControl(). */
function sliderOwnsArrow(e: KeyboardEvent): boolean {
  if (!e.key.startsWith('Arrow') || !modalEl.value!.contains(e.target as Node)) return false
  const origin = e.composedPath()[0]
  return origin instanceof Element && origin.closest('[role="slider"], input[type="range"]') !== null
}

/** The dropdown (`role="combobox"`, e.g. the face report's person picker) that has
 *  focus in the modal, if any. Focus stays on it while its list is open, and the
 *  list is teleported out of the modal, so the focused element is the one to ask. */
function focusedDropdown(e: KeyboardEvent): Element | null {
  if (!modalEl.value!.contains(e.target as Node)) return null
  // Inside the modal, so the target is an element (never the document or a text node).
  return (e.composedPath()[0] as Element).closest('[role="combobox"]')
}

/** True when a dropdown has focus: it moves through its options with the arrows,
 *  finds one by typing its first letters (F, M and L among them) and opens on
 *  Space, so none of the modal's own keys apply. Without this the arrows swapped
 *  the clip out from under the report being filed and the dropdown never opened. */
function dropdownOwnsKey(e: KeyboardEvent): boolean {
  return OWN_KEYS.has(e.key) && focusedDropdown(e) !== null
}

/** Set, on the way down, when this Escape is about to close an open dropdown
 *  rather than being the modal's. By the time Escape reaches the modal on the way
 *  back up the dropdown has closed itself, so it cannot be asked then. */
let escapeClosesDropdown = false
/** Likewise, set when a dialog is on top: that Escape is the dialog's, and the
 *  shell's own handler may have closed it before this component's bubbling
 *  handler runs (the two register in whichever order they were mounted). */
let escapeClosesOverlay = false

/** The playback and navigation keys, on the way down (capturing; see OWN_KEYS). */
function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape') {
    escapeClosesDropdown = focusedDropdown(e)?.getAttribute('aria-expanded') === 'true'
    escapeClosesOverlay = overlayOnTop()
  }
  const target = e.target as HTMLElement
  if (isTyping(target)) return
  if (overlayOnTop()) return
  if (!props.clipId || !player) return
  if (e.key === ' ' && spaceActivatesFocusedControl(e)) return
  if (sliderOwnsArrow(e) || dropdownOwnsKey(e)) return
  // The skin binds some of the same keys to its own actions while the player has
  // focus (Up and Down are volume there, L seeks). They keep their meaning here,
  // and the skin never sees them.
  if (OWN_KEYS.has(e.key)) e.stopPropagation()
  switch (e.key) {
    case ' ':
      e.preventDefault()
      if (player.paused) player.play()?.catch(() => {})
      else player.pause()
      break
    case 'ArrowLeft':
      e.preventDefault()
      player.currentTime = Math.max(0, player.currentTime - 10)
      break
    case 'ArrowRight':
      e.preventDefault()
      player.currentTime = Math.min(player.duration || 0, player.currentTime + 10)
      break
    case 'f':
    case 'F':
      toggleFullscreen()
      break
    case 'm':
    case 'M':
      player.muted = !player.muted
      break
    case 'ArrowUp':
      e.preventDefault()
      emit('nav', -1)
      break
    case 'ArrowDown':
      e.preventDefault()
      emit('nav', 1)
      break
    case 'l':
    case 'L':
      loopClip.value = !loopClip.value
      toast.show(loopClip.value ? 'Loop ON' : 'Loop OFF')
      break
  }
}

onMounted(() => {
  // Capturing, so this runs before the player's own key bindings (see OWN_KEYS).
  document.addEventListener('keydown', onKeydown, true)
  document.addEventListener('keydown', onEscapeKey)
  // Normally clipId starts null and load() is driven entirely by the watch
  // above, but if this component is ever mounted with clipId already set,
  // the watch (which only reacts to changes) would miss it — videoEl isn't
  // bound to the DOM until after mount, so this can't happen inside setup().
  if (props.clipId) void load(props.clipId)
})
onUnmounted(() => {
  document.removeEventListener('keydown', onKeydown, true)
  document.removeEventListener('keydown', onEscapeKey)
  if (props.clipId) saveNoteIfChanged(props.clipId)
  if (player) {
    for (const [name, handler] of PLAYER_EVENTS) player.removeEventListener(name, handler)
    player.pause()
  }
})
</script>

<template>
  <!-- .self on the Escape handler, exactly like the click one beside it:
       Escape raised from *inside* the modal is already handled by the
       document-level onKeydown above, which has guards this backdrop does
       not (a focused text input blurs instead of closing; an open confirm
       dialog or prompt overlay takes precedence). Without .self a bubbled
       Escape would reach here first and close the modal unconditionally,
       losing all three. -->
  <div class="modal-bg" :class="{ open: !!clipId }" @click.self="emit('close')" @keydown.escape.self="emit('close')">
    <div ref="modalEl" class="modal" :class="{ theater }">
      <button type="button" class="modal-close" title="Close (Esc)" aria-label="Close" @click="emit('close')">
        <AppIcon name="close" />
      </button>
      <div class="video-wrap" :class="{ 'video-wrap-loading': !videoReady && !videoError }">
        <!-- Hidden, not removed, when the clip cannot play: the player element
             and the clip's loading state live on past a failed clip. -->
        <div class="player-wrap" :class="{ 'video-hidden': videoError }">
          <video-player>
            <video-skin ref="skinEl">
              <video ref="videoEl" preload="auto" playsinline></video>
              <!-- Inside the skin, not beside it: the skin is what goes fullscreen,
                   so the boxes come with the picture. -->
              <ClipDetectionOverlay
                v-if="showOverlay && clipId && !videoError"
                :clip-id="clipId"
                :current-time="currentTime"
                :video-width="videoWidth"
                :video-height="videoHeight"
              />
            </video-skin>
          </video-player>
        </div>
        <!-- Stands in for the picture until the first frame is decoded.
             The clip's own thumbnail is almost always already in the
             browser cache (it is what was clicked in the grid), so this
             paints immediately, in the right aspect ratio, instead of the
             black void the modal used to open as. -->
        <div v-if="clipId && !videoReady && !videoError" class="video-poster">
          <img :src="clipThumbUrl(clipId)" alt="" class="video-poster-img" />
          <LoadingIndicator class="video-poster-msg" label="Loading clip…" />
        </div>
        <div v-if="videoError && clipId" class="video-fallback">
          <img
            v-if="!thumbFailed"
            :src="clipThumbUrl(clipId)"
            alt=""
            class="video-fallback-thumb"
            @error="thumbFailed = true"
          />
          <div class="video-fallback-msg">
            <p>Video preview isn't available for this clip.</p>
            <Button as="a" :href="clipStreamUrl(clipId)" :download="downloadName()" size="small" outlined
              >⬇ Download instead</Button
            >
          </div>
        </div>
        <div class="vid-nav">
          <button type="button" class="vid-nav-btn" title="Previous (↑)" @click="emit('nav', -1)">‹</button>
          <button type="button" class="vid-nav-btn" title="Next (↓)" @click="emit('nav', 1)">›</button>
        </div>
      </div>
      <div class="modal-body">
        <div class="modal-title">
          <template v-if="clip">{{ `${clip.camera} — ${fmtTs(clip.timestamp)}` }}</template>
          <span v-else-if="clipId" class="skel skel-title" aria-hidden="true"></span>
        </div>
        <div v-if="clipId" class="meta-grid">
          <template v-for="meta in metaRows" :key="meta.label">
            <div>{{ meta.label }}</div>
            <span v-if="meta.value !== null">{{ meta.value }}</span>
            <span v-else class="skel" aria-hidden="true"></span>
          </template>
        </div>
        <div class="modal-actions">
          <Button
            size="small"
            severity="secondary"
            :outlined="!showOverlay"
            title="Draw the object detector's boxes over the video"
            @click="showOverlay = !showOverlay"
          >
            {{ showOverlay ? '⬚ Boxes on' : '⬚ Boxes' }}
          </Button>
          <Button size="small" outlined :style="starred ? 'color: var(--starred)' : ''" @click="toggleStar">
            {{ starred ? '★ Starred' : '☆ Star' }}
          </Button>
          <Button
            v-if="clipId"
            as="a"
            :href="clipStreamUrl(clipId)"
            :download="downloadName()"
            size="small"
            severity="secondary"
            outlined
            >⬇ Download</Button
          >
          <Button size="small" severity="secondary" outlined @click="copyPath">📋 Path</Button>
          <Button size="small" severity="secondary" outlined title="Theater mode" @click="toggleTheater">
            {{ theater ? '⊡ Normal' : '⊞ Theater' }}
          </Button>
          <Button size="small" severity="danger" style="margin-left: auto" @click="handleDelete">🗑 Delete</Button>
        </div>
        <div>
          <div style="display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; margin-bottom: 0.3rem">
            <div style="position: relative">
              <label for="clip-tag-input" class="sr-only">Add tag</label>
              <InputText
                id="clip-tag-input"
                v-model="tagInput"
                class="tag-input"
                placeholder="Add tag + Enter"
                autocomplete="off"
                @keydown="onTagInputKeydown"
                @focus="tagInputFocused = true"
                @blur="tagInputFocused = false"
              />
              <ul v-if="showTagSuggestions" class="tag-suggestions">
                <li v-for="s in tagSuggestions" :key="s" @mousedown.prevent="selectTagSuggestion(s)">
                  {{ s }}
                </li>
              </ul>
            </div>
            <span class="shortcut-hints" style="font-size: 0.72rem; color: var(--muted)">
              <span class="kbd">Space</span> play &nbsp; <span class="kbd">←→</span> ±10s &nbsp;
              <span class="kbd">F</span> full &nbsp; <span class="kbd">M</span> mute &nbsp;
              <span class="kbd">↑↓</span> prev/next
            </span>
          </div>
          <div class="tag-list">
            <span v-for="tag in currentTags" :key="tag" class="tag-item"
              >{{ tag
              }}<button type="button" class="rm" :aria-label="`Remove tag ${tag}`" @click="removeTag(tag)">
                ×
              </button></span
            >
          </div>
          <form v-if="clip" class="clip-note" @submit.prevent="saveNoteIfChanged(clip.id)">
            <label for="clip-note-input">Note</label>
            <Textarea
              id="clip-note-input"
              v-model="noteDraft"
              rows="2"
              auto-resize
              fluid
              :maxlength="CLIP_NOTE_MAX"
              placeholder="Add a short note about this clip"
              @keydown.ctrl.enter.prevent="saveNoteIfChanged(clip.id)"
              @keydown.meta.enter.prevent="saveNoteIfChanged(clip.id)"
            />
            <div class="clip-note-actions">
              <span v-if="noteDraft.length >= CLIP_NOTE_MAX - 50" class="clip-note-count">
                {{ noteDraft.length }} / {{ CLIP_NOTE_MAX }}
              </span>
              <Button type="submit" size="small" outlined :disabled="!noteChanged">Save note</Button>
            </div>
          </form>
          <div class="modal-options">
            <label><input v-model="autoplayNext" type="checkbox" /> Auto-play next clip</label>
            <label><input v-model="loopClip" type="checkbox" /> Loop</label>
          </div>
          <ClipAiPanel
            v-if="aiEnabled && clipId"
            :key="clipId"
            :clip-id="clipId"
            :prompt-debug-enabled="promptDebugEnabled"
          />
        </div>
      </div>
    </div>
  </div>
</template>
