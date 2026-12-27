<script setup lang="ts">
// Suspicious clips recorded close together, shown as one incident each with its
// clips in order. Takes the Security Events tab's filters.
import { computed, onMounted, ref, watch } from 'vue'
import Button from 'primevue/button'
import Message from 'primevue/message'
import Tag from 'primevue/tag'
import Timeline from 'primevue/timeline'
import { clipThumbUrl } from '../../api/clips'
import { getIncidents } from '../../api/incidents'
import type { Incident, IncidentClip } from '../../api/types'
import { useClipViewerStore } from '../../stores/clipViewer'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'
import LoadingIndicator from '../layout/LoadingIndicator.vue'
import { severityColor, severityLabel, severityTag } from './severity'

const PAGE_SIZE = 20
/** The most incidents the server sends at once. */
const MAX_PAGE = 100
/** The clips an incident shows before it is asked for the rest. */
const SHOWN = 5

const props = defineProps<{ camera: string | null; severity: string | null; period: string | null }>()

const clipViewer = useClipViewerStore()
const refresh = useRefreshStore()
const toast = useToastStore()

const loading = ref(true)
const reloading = ref(false)
const loadingMore = ref(false)
const failed = ref(false)
const incidents = ref<Incident[]>([])
const total = ref(0)
const truncated = ref(false)
const opened = ref<Record<string, boolean>>({})
const thumbFailed = ref<Record<string, boolean>>({})

const hasMore = computed(() => incidents.value.length < total.value)
const filtered = computed(() => props.camera !== null || props.severity !== null || props.period !== null)

function query(offset: number, limit = PAGE_SIZE) {
  return {
    limit,
    offset,
    camera: props.camera ?? undefined,
    severity: props.severity ?? undefined,
    period: props.period ?? undefined,
  }
}

// Only the newest request may apply its result.
let requestSeq = 0

async function load(limit = PAGE_SIZE) {
  const seq = ++requestSeq
  if (!incidents.value.length) loading.value = true
  reloading.value = true
  failed.value = false
  try {
    const result = await getIncidents(query(0, limit))
    if (seq !== requestSeq) return
    incidents.value = result.incidents
    total.value = result.total
    truncated.value = result.truncated
  } catch {
    if (seq === requestSeq) failed.value = true
  } finally {
    if (seq === requestSeq) {
      loading.value = false
      reloading.value = false
      loadingMore.value = false
    }
  }
}

async function loadMore() {
  const seq = ++requestSeq
  loadingMore.value = true
  try {
    const page = await getIncidents(query(incidents.value.length))
    if (seq !== requestSeq) return
    // A new incident between the two requests shifts the pages by one.
    const seen = new Set(incidents.value.map((incident) => incident.id))
    incidents.value = [...incidents.value, ...page.incidents.filter((incident) => !seen.has(incident.id))]
    total.value = page.total
  } catch {
    if (seq === requestSeq) toast.show('Failed to load more incidents', true)
  } finally {
    if (seq === requestSeq) loadingMore.value = false
  }
}

/** Load again as many as are shown, so that what "Load more" added stays. */
function reload() {
  return load(Math.min(Math.max(incidents.value.length, PAGE_SIZE), MAX_PAGE))
}

watch(
  () => [props.camera, props.severity, props.period],
  () => load(),
)
watch(() => refresh.tick, reload)
onMounted(() => load())

function open(incident: Incident, clipId: string, playThrough: boolean) {
  clipViewer.requestOpen(
    clipId,
    null,
    incident.clips.map((clip) => clip.clip_id),
    playThrough,
  )
}

function shown(incident: Incident): IncidentClip[] {
  return opened.value[incident.id] ? incident.clips : incident.clips.slice(0, SHOWN)
}

function time(timestamp: string): string {
  return new Date(timestamp).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

function heading(incident: Incident): string {
  const day = new Date(incident.started_at).toLocaleDateString(undefined, {
    weekday: 'long',
    month: 'short',
    day: 'numeric',
  })
  const clock = (value: string) => new Date(value).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
  const from = clock(incident.started_at)
  const to = clock(incident.ended_at)
  return from === to ? `${day}, ${from}` : `${day}, ${from} to ${to}`
}

function count(number: number, noun: string): string {
  return `${number} ${noun}${number === 1 ? '' : 's'}`
}
</script>

<template>
  <div class="incidents" data-testid="incidents">
    <LoadingIndicator v-if="loading" label="Loading incidents…" />
    <Message v-else-if="failed" severity="error" :closable="false">
      Failed to load the incidents.
      <Button label="Try again" size="small" text @click="load()" />
    </Message>
    <div v-else-if="!incidents.length" class="incidents-empty">
      <h3>{{ filtered ? 'No incidents match these filters' : 'No incidents yet' }}</h3>
      <p v-if="!filtered">They appear once the AI flags a clip as suspicious.</p>
    </div>

    <template v-else>
      <article
        v-for="incident in incidents"
        :key="incident.id"
        class="incident"
        :style="{ '--sev': severityColor(incident.severity) }"
      >
        <header class="incident-head">
          <div class="incident-title">
            <h3>{{ heading(incident) }}</h3>
            <p class="incident-cameras">
              {{ count(incident.clips.length, 'clip') }} from {{ incident.cameras.join(', ') }}
            </p>
          </div>
          <Tag
            v-if="incident.severity"
            :value="severityLabel(incident.severity)"
            :severity="severityTag(incident.severity)"
          />
          <Button
            :label="incident.clips.length > 1 ? 'Play in order' : 'View clip'"
            icon="pi pi-play"
            size="small"
            severity="secondary"
            outlined
            @click="open(incident, incident.clips[0].clip_id, incident.clips.length > 1)"
          />
        </header>

        <Timeline :value="shown(incident)" class="incident-timeline">
          <template #opposite="{ item }">
            <span class="incident-time">{{ time(item.timestamp) }}</span>
          </template>
          <template #content="{ item }">
            <button type="button" class="incident-clip" @click="open(incident, item.clip_id, false)">
              <img
                v-if="!thumbFailed[item.clip_id]"
                :src="clipThumbUrl(item.clip_id)"
                loading="lazy"
                alt=""
                @error="thumbFailed[item.clip_id] = true"
              />
              <span class="incident-clip-text">
                <span class="incident-clip-camera">{{ item.camera }}</span>
                <span v-if="item.summary" class="incident-clip-summary">{{ item.summary }}</span>
              </span>
            </button>
          </template>
        </Timeline>
        <Button
          v-if="incident.clips.length > SHOWN"
          :label="opened[incident.id] ? 'Show fewer clips' : `Show all ${incident.clips.length} clips`"
          size="small"
          text
          @click="opened[incident.id] = !opened[incident.id]"
        />
      </article>

      <p v-if="truncated" class="incidents-note">
        Only the newest flagged clips are grouped. Pick a shorter period to see everything in it.
      </p>
      <div v-if="hasMore" class="incidents-more">
        <Button
          label="Load more"
          severity="secondary"
          outlined
          :disabled="reloading"
          :loading="loadingMore"
          @click="loadMore"
        />
      </div>
    </template>
  </div>
</template>

<style scoped>
.incidents {
  display: flex;
  flex-direction: column;
  gap: 0.9rem;
}
.incidents-empty {
  text-align: center;
  color: var(--muted);
  padding: 2rem 1rem;
}
.incidents-empty h3 {
  margin: 0 0 0.4rem;
  color: var(--text);
}
.incident {
  background: var(--card);
  border: 1px solid var(--border);
  border-left: 3px solid var(--sev);
  border-radius: var(--radius);
  box-shadow: var(--shadow-sm);
  padding: 0.8rem 0.9rem;
  min-width: 0;
}
.incident-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem 0.8rem;
  margin-bottom: 0.8rem;
}
.incident-title {
  flex: 1 1 14rem;
  min-width: 0;
}
.incident-title h3 {
  margin: 0;
  font-size: 0.98rem;
}
.incident-cameras {
  margin: 0.15rem 0 0;
  font-size: 0.83rem;
  color: var(--muted);
  overflow-wrap: anywhere;
}
/* The times only need the room they take, not half the card. */
.incident-timeline :deep(.p-timeline-event-opposite) {
  flex: 0 0 auto;
  min-width: 0;
  padding-left: 0;
}
.incident-timeline :deep(.p-timeline-event-content) {
  min-width: 0;
  padding-right: 0;
}
.incident-time {
  font-size: 0.76rem;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.incident-clip {
  display: flex;
  gap: 0.7rem;
  align-items: flex-start;
  width: 100%;
  padding: 0 0 0.8rem;
  border: 0;
  background: none;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.incident-clip img {
  flex: 0 0 auto;
  width: 96px;
  height: 54px;
  object-fit: cover;
  border-radius: 8px;
  background: var(--card2);
}
.incident-clip-text {
  display: flex;
  flex-direction: column;
  gap: 0.15rem;
  min-width: 0;
}
.incident-clip-camera {
  font-weight: 600;
  font-size: 0.86rem;
}
.incident-clip:hover .incident-clip-camera,
.incident-clip:focus-visible .incident-clip-camera {
  color: var(--accent-text);
}
.incident-clip-summary {
  font-size: 0.82rem;
  color: var(--text-dim);
  overflow-wrap: anywhere;
}
.incidents-note {
  margin: 0;
  font-size: 0.82rem;
  color: var(--muted);
}
.incidents-more {
  display: flex;
  justify-content: center;
}
@media (max-width: 600px) {
  .incident-clip img {
    display: none;
  }
}
</style>
