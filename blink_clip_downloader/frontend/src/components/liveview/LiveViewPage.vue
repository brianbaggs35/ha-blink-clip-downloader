<script lang="ts">
// Module scope — survives across this component's own mount/unmount cycles,
// unlike anything declared inside <script setup> below (which re-executes
// fresh on every mount, so it can't remember what a previous mount did).
// Lets a fresh mount wait for a stop request the PREVIOUS mount just issued
// to actually land server-side before trusting a status check — see
// onMounted/onUnmounted below for why that ordering matters.
let pendingStop: Promise<unknown> | null = null
// The newest start asked for by any mount. A start that lands after the tab was
// left and reopened must not stop the session a newer request for the same
// camera has joined.
let latestStart = { number: 0, camera: '' }
</script>

<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
import '@videojs/html/live-video/player'
import '@videojs/html/live-video/skin'
import '@videojs/html/media/hlsjs-video'
import type { HlsJsVideoElement } from '@videojs/html/media/hlsjs-video'
import Button from 'primevue/button'
import Message from 'primevue/message'
import SelectButton from 'primevue/selectbutton'
import {
  getLiveViewCameras,
  getLiveViewStatus,
  liveViewPlaylistUrl,
  sendLiveViewHeartbeat,
  startLiveView,
  stopLiveView,
} from '../../api/liveview'
import type { LiveViewStatus } from '../../api/types'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'
import LoadingIndicator from '../layout/LoadingIndicator.vue'
import PageIntro from '../layout/PageIntro.vue'

// Two independent timers while a session is active: a status poll (drives
// the starting -> live transition, surfaces errors, and detects the server
// ending the session on its own — idle timeout, hard cap, or another tab
// switching cameras) and a heartbeat ping (keeps it alive; see
// LiveViewManager's idle_timeout in live_view.py).
const STATUS_POLL_INTERVAL_MS = 4000
// A session that is still starting is a user watching a spinner, and the
// answer arrives within a few seconds — so poll far more often until it
// does, then settle back. On a 4s interval the tab could sit on "starting"
// for almost four seconds after the stream was already playable, which on
// a Blink live view (they run about 30 seconds) is a tenth of the whole
// session spent looking at a loading indicator for no reason.
const STARTING_POLL_INTERVAL_MS = 500
const HEARTBEAT_INTERVAL_MS = 15000
// How many times a playback failure may re-source the same session before
// the error is treated as the stream's final answer — see the player's
// 'error' handler in ensurePlayer().
const MAX_PLAYBACK_RETRIES = 3

const toast = useToastStore()
const refresh = useRefreshStore()

const loadingCameras = ref(true)
const cameras = ref<string[]>([])
const selectedCamera = ref<string | null>(null)
const status = ref<LiveViewStatus>({ active: false })
const starting = ref(false)
const sessionFailureCount = ref(0)
const playbackError = ref<string | null>(null)
// Why the last session ended. Kept here because the add-on drops an ended
// session, and its message with it, within seconds.
const endedReason = ref<string | null>(null)

// The <hlsjs-video> element: a native media element (play, pause, error,
// the usual events) that plays the playlist through hls.js.
const videoEl = ref<HlsJsVideoElement | null>(null)
let player: HlsJsVideoElement | null = null
// Tracks which session_id the player's source was last set for — NOT the
// same as "session_id changed since last status", since the common case is
// the *same* session transitioning starting -> live with no id change at
// all. Sourcing only on an id change would miss that transition entirely.
let sourcedSessionId: string | null = null
// Set once onUnmounted has run — checked after every await in an
// in-flight async handler so its continuation can't act on a dead
// component instance (see selectCamera/onMounted below).
let unmounted = false
// The same flag, read through a call: the check after `await pendingStop` in
// onMounted is not dead (the tab can be left while that stop is in flight),
// but a bare read of the variable looks unchanged since the check above it to
// anything that does not model an await suspending the function.
function isUnmounted(): boolean {
  return unmounted
}
// Bumped by both selectCamera() and stop() so an in-flight
// startLiveView() call can tell, once it resolves, whether it's still the
// most recent request — a later selectCamera() (fast camera-switching) or
// an explicit stop() press must both win over an older, slower one that
// only just now finished starting.
let selectGeneration = 0

let statusTimer: ReturnType<typeof setTimeout> | undefined
let heartbeatTimer: ReturnType<typeof setInterval> | undefined
let cameraLoadSeq = 0

// hls.js is asked for explicitly everywhere but Safari. Chromium ships its own
// built-in HLS player now, so `canPlayType('application/vnd.apple.mpegurl')`
// answers "maybe" there, and an engine that trusts it hands the stream straight
// to that native player. It cannot play live_view.py's live MPEG-TS playlist and
// fails the whole source with MEDIA_ERR_SRC_NOT_SUPPORTED, over a stream that
// was working perfectly (confirmed by the real, playable `liveview` clip the
// same session leaves in the library). Safari's own HLS support is genuinely
// the better path there, and the only one that works at all on iOS, where
// Media Source Extensions (and so hls.js) are unavailable.
function isSafari(): boolean {
  return /^((?!chrome|android|crios|fxios).)*safari/i.test(navigator.userAgent)
}

function onPlayerError() {
  if (unmounted || starting.value || !status.value.active) return
  // Only an error from the stream loaded for the session on screen is that
  // session's failure. Anything else is a stream already dropped (see
  // unloadSource) reporting late, or a session not yet loaded at all.
  if (!sourcedSessionId || sourcedSessionId !== status.value.session_id) return
  if (sessionFailureCount.value < 1) {
    toast.show('Live view playback error', true)
  }
  sessionFailureCount.value++
  const detail = player?.error?.message?.trim()
  playbackError.value = detail
    ? `Live view playback failed: ${detail}`
    : 'Live view playback failed. The stream could not be decoded by this browser.'
  // A live HLS source can fail for reasons that clear themselves a
  // segment or two later — a segment rotated out from under a slow
  // request, a playlist read in the instant ffmpeg was rewriting it.
  // A source the player has errored on is not retried, and nothing else
  // re-sources this player while the session id stays the same, so a
  // two-second blip would otherwise leave a dead player for the rest of
  // the session. Forgetting what was sourced lets the next status poll
  // load the same session again; bounded, so a genuinely unplayable
  // stream still settles on showing the error instead of looping.
  if (sessionFailureCount.value <= MAX_PLAYBACK_RETRIES && status.value.state === 'live') {
    sourcedSessionId = null
  }
}

// Whatever went wrong has resolved itself — don't leave a stale error
// banner sitting above a picture that is now playing.
function onPlaying() {
  playbackError.value = null
}

function ensurePlayer(): HlsJsVideoElement {
  if (player) return player
  const el = videoEl.value!
  el.addEventListener('error', onPlayerError)
  el.addEventListener('playing', onPlaying)
  player = el
  return el
}

/** Start playback once the source just assigned for *sessionId* has loaded.
 *
 * Not straight after the assignment: <hlsjs-video> loads a new source a
 * microtask later, and that load resets the element, so a play() made before it
 * is dropped. Playback was then left to the autoplay attribute, which waits for
 * data at the current position, and hls.js can start a live stream at 0 while
 * its first segment begins later (ffmpeg's stream copy keeps the camera's own
 * timestamps). hls.js skips that gap only while playing, so a stream with 2 s
 * keyframes sat paused at 0:00 with 25 s buffered. Checked against the session
 * still being the one on screen, so it cannot restart a stream the person has
 * stopped or switched away from in the meantime. */
function playOnceLoaded(p: HlsJsVideoElement, sessionId: string) {
  p.addEventListener(
    'loadedmetadata',
    () => {
      if (unmounted || !status.value.active || sourcedSessionId !== sessionId) return
      p.play()?.catch(() => {})
    },
    { once: true },
  )
}

/** Drop the stream of a session that has ended or is being replaced.
 *
 * Pausing is not enough: a paused hls.js live source keeps reloading its
 * playlist, which 404s once the session is gone, and the error it ends with a
 * few seconds later landed on whichever camera was starting next. Clearing the
 * source tears down the hls.js engine (and empties a native player). */
function unloadSource() {
  sourcedSessionId = null
  if (player) {
    player.pause()
    player.source = null
  }
}

function stopTimers() {
  clearTimeout(statusTimer)
  clearInterval(heartbeatTimer)
  statusTimer = undefined
  heartbeatTimer = undefined
}

async function sendHeartbeat() {
  const id = status.value.session_id
  if (!id) return
  try {
    await sendLiveViewHeartbeat(id)
  } catch {
    // Best-effort — the next status poll notices if the session already ended.
  }
}

async function pollStatus() {
  // Both stop() and selectCamera() bump selectGeneration, so a poll issued
  // before either one can tell that its answer is now about a session the
  // user has already left. Without this, a status poll still in flight when
  // Stop is pressed resolves afterwards, re-sources the player from the
  // playlist of a session the server has just torn down, and the stream the
  // user stopped appears to come back — the same "async outlives the thing
  // it describes" shape this file has had to fix before.
  const generation = selectGeneration
  try {
    const s = await getLiveViewStatus()
    if (unmounted || generation !== selectGeneration) return
    applyStatus(s)
  } catch {
    // Transient network hiccup — the next poll retries.
  }
}

/** Chain the next status poll, at a rate that depends on what we are
 * waiting for. A self-scheduling timeout rather than an interval, because
 * the gap has to change the moment the session goes live. */
function scheduleStatusPoll(generation: number) {
  const interval =
    status.value.active && status.value.state === 'live' ? STATUS_POLL_INTERVAL_MS : STARTING_POLL_INTERVAL_MS
  const handle: ReturnType<typeof setTimeout> = setTimeout(async () => {
    await pollStatus()
    // Stop the chain if this poll's session has been stopped, switched
    // away from, or unmounted while the request was in flight. No guard
    // is needed *before* the poll: every selectGeneration bump is
    // followed synchronously by stopTimers(), so a pending timeout is
    // always cleared before it could fire with a stale generation.
    //
    // `statusTimer !== handle` is what catches the server ending the
    // session under us, which is how a Blink live view normally ends.
    // applyStatus() calls stopTimers() on an inactive status, but by then
    // this timeout has already fired, so its clearTimeout is a no-op and
    // only the handle it left behind says so. Without this the chain
    // re-armed itself against a session that no longer exists — and since
    // an inactive status is not `live`, it re-armed at the *starting*
    // interval, leaving the tab polling twice a second for as long as it
    // stayed open.
    if (unmounted || generation !== selectGeneration || statusTimer !== handle) return
    scheduleStatusPoll(generation)
  }, interval)
  statusTimer = handle
}

function startTimers() {
  stopTimers()
  scheduleStatusPoll(selectGeneration)
  heartbeatTimer = setInterval(sendHeartbeat, HEARTBEAT_INTERVAL_MS)
}

function applyStatus(reported: LiveViewStatus) {
  let s = reported
  // An errored session is over: remember why and treat it as gone, rather than
  // polling it until the add-on tears it down.
  if (s.state === 'error') {
    endedReason.value = s.error || 'Live view stopped unexpectedly.'
    s = { active: false }
  } else if (s.active) {
    endedReason.value = null
  }
  const previousSessionId = status.value.session_id
  status.value = s

  if (s.active && s.camera) selectedCamera.value = s.camera

  if (s.active && s.state === 'live' && s.session_id && s.session_id !== sourcedSessionId) {
    if (s.session_id !== previousSessionId) {
      playbackError.value = null
      sessionFailureCount.value = 0
    }
    sourcedSessionId = s.session_id
    const p = ensurePlayer()
    // Assigning a source also clears a previous error, so a retry after a
    // playback failure does not load behind the error.
    p.source = {
      src: liveViewPlaylistUrl(s.session_id),
      type: 'application/vnd.apple.mpegurl',
      preferPlayback: isSafari() ? 'native' : 'mse',
    }
    playOnceLoaded(p, s.session_id)
  }

  if (!s.active) {
    unloadSource()
    // The picker allows no empty choice, so clicking the option that is
    // already selected does nothing. Left selected, the camera whose session
    // the server just ended (or refused to start) could not be picked again.
    selectedCamera.value = null
    playbackError.value = null
    stopTimers()
    starting.value = false
  }
}

async function loadCameras() {
  const seq = ++cameraLoadSeq
  loadingCameras.value = true
  try {
    const res = await getLiveViewCameras()
    if (seq !== cameraLoadSeq) return
    cameras.value = res.cameras
    // Only while nothing is active: applyStatus() is the sole owner of
    // selectedCamera whenever a session is running (it follows the active
    // session's camera name, including through a rename, on its own 4s
    // poll) -- nulling it out here too would race that poll and could
    // briefly blank the picker's highlighted selection even though the
    // stream itself is still playing uninterrupted.
    if (!status.value.active && selectedCamera.value && !cameras.value.includes(selectedCamera.value)) {
      selectedCamera.value = null
    }
  } catch {
    if (seq === cameraLoadSeq) toast.show('Failed to load cameras', true)
  } finally {
    if (seq === cameraLoadSeq) loadingCameras.value = false
  }
}

/** Make the page match what the server has running after a start that failed.
 *
 * The server stops the old session before starting the new one, so usually
 * nothing is left. A request that never reached it leaves the old stream
 * running, which has to be shown and kept alive again. */
async function resumeAfterFailedStart(generation: number) {
  // A status that can't be read counts as nothing running: the server ends a
  // session nobody sends heartbeats for.
  const s = await getLiveViewStatus().catch((): LiveViewStatus => ({ active: false }))
  if (unmounted || generation !== selectGeneration) return
  applyStatus(s)
  if (!status.value.active) return
  startTimers()
  // Heartbeats stopped for the whole failed attempt, so don't wait for the next.
  void sendHeartbeat()
}

async function selectCamera(camera: string | null) {
  if (!camera) return
  const generation = ++selectGeneration
  sessionFailureCount.value = 0
  playbackError.value = null
  endedReason.value = null
  // The backend tears down whatever session was previously active as soon
  // as a *different* camera is requested, even if this new start attempt
  // goes on to fail — so a still-running poll/heartbeat timer for the old
  // session can only poll/heartbeat a session that's already gone, or
  // race applyStatus() into flipping `starting` back off mid-switch.
  stopTimers()
  // ...and the old session's stream with them.
  unloadSource()
  selectedCamera.value = camera
  starting.value = true
  const request = { number: latestStart.number + 1, camera: camera.toLowerCase() }
  latestStart = request
  try {
    const s = await startLiveView(camera)
    if (unmounted || generation !== selectGeneration) {
      // Superseded while the start request was in flight — either we
      // navigated away (onUnmounted already ran, with nothing yet to
      // stop), a newer selectCamera() call is now in charge, or stop()
      // was pressed. Either way we're the only thing that knows this
      // particular session exists, so tear it down now rather than
      // leaking a live session with no heartbeats until the backend's
      // idle timeout eventually notices. Except when a newer request (from
      // this page or a reopened one) asked for the same camera: the server
      // answers both with this one session, and that request now owns it.
      const joinedByNewer = latestStart.number !== request.number && latestStart.camera === request.camera
      if (!joinedByNewer) void stopLiveView(s.session_id)
      return
    }
    applyStatus(s)
    if (status.value.active) startTimers()
  } catch (err) {
    if (!unmounted && generation === selectGeneration) {
      // Unselected so the same camera can be tried again (see applyStatus).
      selectedCamera.value = null
      toast.show(err instanceof Error ? err.message : 'Failed to start live view', true)
      await resumeAfterFailedStart(generation)
    }
  } finally {
    if (generation === selectGeneration) starting.value = false
  }
}

async function stop() {
  selectGeneration++ // invalidate any in-flight selectCamera() call
  // If that in-flight call is what set `starting`, its own finally block
  // will see itself superseded and (correctly) leave `starting` alone —
  // so this is the only place left that will ever clear it.
  starting.value = false
  const id = status.value.session_id
  stopTimers()
  status.value = { active: false }
  // Unselected so the stopped camera can be started again (see applyStatus).
  selectedCamera.value = null
  playbackError.value = null
  unloadSource()
  try {
    await stopLiveView(id)
  } catch {
    if (!unmounted) toast.show('Failed to stop live view', true)
  }
}

onMounted(async () => {
  await loadCameras()
  if (unmounted) return
  if (pendingStop) {
    // A previous mount of this same tab (quickly navigating away and back)
    // may still have a stop request in flight from onUnmounted below.
    // Wait for it to actually land before trusting a status check, or this
    // mount can "adopt" a session that's a moment away from being torn
    // down server-side — leaving the camera picker stuck showing it as
    // selected even though it's about to stop (or has already stopped, but
    // this status check raced ahead of that).
    await pendingStop
    pendingStop = null
    if (isUnmounted()) return
  }
  try {
    // Adopt an already-active session (e.g. started from another browser
    // tab) instead of presenting an empty picker while it's running.
    const s = await getLiveViewStatus()
    if (unmounted) return
    if (s.active) {
      applyStatus(s)
      if (status.value.active) startTimers()
    }
  } catch {
    // Picker is still usable even if this initial check fails.
  }
})
watch(() => refresh.tick, loadCameras)

onUnmounted(() => {
  unmounted = true
  stopTimers()
  if (status.value.session_id) {
    pendingStop = stopLiveView(status.value.session_id).catch(() => {})
  }
  player?.removeEventListener('error', onPlayerError)
  player?.removeEventListener('playing', onPlaying)
  player?.pause()
})
</script>

<template>
  <div class="liveview-page">
    <h2>Live View</h2>
    <PageIntro>
      Watch a live stream from one of your Blink cameras, right in the browser. Only one camera streams at a time —
      picking a different camera switches the stream, and the session stops automatically after a period of inactivity
      or when you navigate away.
    </PageIntro>

    <div v-if="loadingCameras" style="padding: 1rem"><LoadingIndicator /></div>
    <Message v-else-if="!cameras.length" severity="info" size="small" :closable="false">
      No cameras found — make sure Blink is connected and your account has at least one camera.
    </Message>
    <div v-else class="camera-picker">
      <SelectButton
        :model-value="selectedCamera"
        :options="cameras"
        :allow-empty="false"
        class="camera-toggle"
        aria-label="Choose a camera"
        @update:model-value="selectCamera"
      />
      <Button v-if="status.active" size="small" severity="secondary" @click="stop">■ Stop</Button>
    </div>

    <Message v-if="endedReason" severity="error" size="small" :closable="false" class="status-banner">
      {{ endedReason }}
    </Message>
    <Message v-else-if="playbackError" severity="error" size="small" :closable="false" class="status-banner">
      {{ playbackError }}
    </Message>

    <div class="player-area">
      <!--
        The player element is created once and never toggled with
        v-if/v-else, only the wrapper's class: tearing it out on a re-render
        would end the stream it is playing. Hidden whenever `starting` is true
        or state isn't actually "live" yet — not just "active", and not just
        the absence of `starting`. `status` stays stale (still whatever the
        *previous* camera was reporting) for the whole in-flight duration of a
        selectCamera() call, so keying visibility only off `status` left an
        empty video box — or the old camera's still-playing stream, when
        switching cameras — visible side by side with the "Starting live
        view…" placeholder below.
      -->
      <div class="player-wrap" :class="{ 'video-hidden': starting || !(status.active && status.state === 'live') }">
        <live-video-player>
          <live-video-skin>
            <hlsjs-video ref="videoEl" muted autoplay playsinline></hlsjs-video>
          </live-video-skin>
        </live-video-player>
      </div>
      <div v-if="starting || status.state === 'starting'" class="player-placeholder">
        <LoadingIndicator label="Starting live view…" />
      </div>
      <div v-else-if="!status.active" class="player-placeholder muted-note">
        Select a camera above to start watching.
      </div>
    </div>
  </div>
</template>

<style scoped>
.liveview-page {
  padding: var(--page-gutter);
  padding-bottom: 3rem;
  max-width: 900px;
  /* Flex items default to min-width:auto, refusing to shrink below their
     content's natural width — on a narrow (mobile) viewport that pushed
     this whole page wider than the screen instead of wrapping its text,
     the same fix VehiclesPage/StoragePage already have. */
  min-width: 0;
  width: 100%;
}

.camera-picker {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  flex-wrap: wrap;
  margin-bottom: 1rem;
}

/* The class lands on the SelectButton's own root, so it is styled directly:
   with many cameras, or a narrow phone, the choices wrap. */
.camera-toggle {
  flex-wrap: wrap;
  row-gap: 0.4rem;
  max-width: 100%;
}

.status-banner {
  margin-bottom: 1rem;
}

.player-area {
  position: relative;
  background: #000;
  border-radius: 8px;
  overflow: hidden;
  /* Stable box from first render, whether idle, starting, or live — Video.js
     only computes its own fluid/aspect-ratio sizing once ensurePlayer()
     initializes it, so without this the box visibly jumps size the moment
     a camera is selected. Matches SecurityFeedPage.vue's tiles, the same
     fix for the same class of problem. */
  aspect-ratio: 16 / 9;
  display: flex;
  align-items: center;
  justify-content: center;
}

.player-placeholder {
  padding: 2rem 1rem;
  text-align: center;
  width: 100%;
}

.muted-note {
  color: var(--muted);
  font-size: 0.85rem;
}

/* The player area is black in both themes, so its note is light in both. */
.player-placeholder.muted-note {
  color: #a5a5b0;
}
</style>
