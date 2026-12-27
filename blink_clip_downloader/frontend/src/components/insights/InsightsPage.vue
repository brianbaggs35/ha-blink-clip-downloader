<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import Avatar from 'primevue/avatar'
import AvatarGroup from 'primevue/avatargroup'
import Button from 'primevue/button'
import Column from 'primevue/column'
import DataTable from 'primevue/datatable'
import Message from 'primevue/message'
import Tag from 'primevue/tag'
import ToggleSwitch from 'primevue/toggleswitch'
import { getAiStatus, getCameraConfigs, updateCameraConfigs } from '../../api/ai'
import { listAssets } from '../../api/assets'
import { listFaces } from '../../api/faces'
import type { AiStatus, CameraConfig, FacesResponse, ProtectedAsset } from '../../api/types'
import { getVehicleSettings } from '../../api/vehicle'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'
import LoadingIndicator from '../layout/LoadingIndicator.vue'
import type { TabName } from '../layout/tabs'
import { plural } from '../backup/words'
import { aiSummary, enrolledPeople, initials, listed, setupSteps } from './insightsFigures'

const emit = defineEmits<{ navigate: [tab: TabName] }>()

const refresh = useRefreshStore()
const toast = useToastStore()

const loading = ref(true)
const failed = ref(false)
const saving = ref(false)
const status = ref<AiStatus | null>(null)
const configs = ref<CameraConfig[]>([])
const carDescription = ref('')
const faces = ref<FacesResponse | null>(null)
const assets = ref<ProtectedAsset[]>([])

// A slow earlier answer must not paint over a newer one, or over a switch that
// is being saved.
let requestSeq = 0

async function load() {
  const seq = ++requestSeq
  let missing = false
  const part = async <T,>(request: Promise<T>, apply: (value: T) => void) => {
    try {
      const value = await request
      if (seq === requestSeq) apply(value)
    } catch {
      missing = true
    }
  }
  await Promise.all([
    part(getAiStatus(), (value) => (status.value = value)),
    part(getCameraConfigs(), (value) => (configs.value = value)),
    part(getVehicleSettings(), (value) => (carDescription.value = value.car_description)),
    part(listFaces(), (value) => (faces.value = value)),
    part(listAssets(), (value) => (assets.value = value.assets)),
  ])
  if (seq !== requestSeq) return
  failed.value = missing
  loading.value = false
}

onMounted(load)
watch(
  () => refresh.tick,
  () => {
    if (!saving.value) void load()
  },
)

type Flag = 'auto_analyze' | 'is_car_camera'

async function setFlag(config: CameraConfig, flag: Flag, value: boolean) {
  // Shown at once, and put back below if it cannot be saved.
  config[flag] = value
  saving.value = true
  requestSeq++
  const wanted = config.camera.toLowerCase()
  try {
    // The whole list is replaced on save, so change one field of a fresh copy.
    const saved = await updateCameraConfigs((latest) => {
      if (!latest.some((c) => c.camera.toLowerCase() === wanted)) throw new Error('The camera is gone')
      return latest.map((c) => (c.camera.toLowerCase() === wanted ? { ...c, [flag]: value } : c))
    })
    configs.value = saved.configs
    toast.show(`${config.camera} saved`)
  } catch {
    // A switch only ever flips, so the old value is the other one.
    config[flag] = !value
    toast.show('Could not save that change', true)
    await load()
  } finally {
    saving.value = false
    loading.value = false
  }
}

const faceRecognition = computed(() => faces.value?.available !== false)
const photos = computed(() => faces.value?.faces ?? [])
const people = computed(() => enrolledPeople(photos.value))
const household = computed(() => enrolledPeople(photos.value.filter((face) => face.approved)))

const steps = computed(() =>
  setupSteps({
    status: status.value,
    configs: configs.value,
    carDescription: carDescription.value,
    people: faceRecognition.value ? people.value : null,
  }),
)
const done = computed(() => steps.value.filter((step) => step.done).length)

const peopleLine = computed(() => {
  if (!faceRecognition.value) return 'Not available on this device'
  if (!people.value.length) return 'Nobody added yet'
  return plural(household.value.length, 'household member')
})

const vehicleLine = computed(() => {
  const description = carDescription.value.trim()
  if (!description) return 'No vehicle described yet'
  const cameras = configs.value.filter((c) => c.is_car_camera).map((c) => c.camera)
  return cameras.length ? `${description} · ${listed(cameras)}` : description
})

const assetLine = computed(() => {
  if (!assets.value.length) return 'Nothing marked yet'
  const cameras = [...new Set(assets.value.map((asset) => asset.camera))]
  return `${assets.value.length} marked · ${listed(cameras)}`
})

const ai = computed(() => aiSummary(status.value))

// With no camera chosen, the protected vehicle is looked for on all of them.
const watchedEverywhere = computed(
  () => Boolean(carDescription.value.trim()) && !configs.value.some((c) => c.is_car_camera),
)
</script>

<template>
  <div class="insights">
    <header class="ins-between ins-head">
      <div>
        <h2>Insights</h2>
        <p class="ins-note">Everything the AI knows about your home</p>
      </div>
      <Button label="Test on a clip" icon="pi pi-play" severity="secondary" outlined @click="emit('navigate', 'ai')" />
    </header>

    <div v-if="loading" class="ins-loading"><LoadingIndicator /></div>
    <template v-else>
      <Message v-if="failed" severity="error" :closable="false">Some of this page could not be loaded.</Message>

      <section class="ins-box" aria-labelledby="ins-setup">
        <div class="ins-between ins-wrap">
          <h3 id="ins-setup">Set-up: {{ done }} of {{ steps.length }} done</h3>
          <span class="ins-note">Finishing it makes alerts more accurate</span>
        </div>
        <ol class="ins-steps">
          <li v-for="(step, index) in steps" :key="step.key">
            <button
              type="button"
              class="ins-step"
              :class="{ done: step.done }"
              :data-step="step.key"
              @click="emit('navigate', step.tab)"
            >
              <span class="ins-mark" aria-hidden="true">
                <i v-if="step.done" class="pi pi-check" />
                <template v-else>{{ index + 1 }}</template>
              </span>
              <span>{{ step.title }}</span>
              <span class="sr-only">{{ step.done ? ', done' : ', to do' }}</span>
            </button>
          </li>
        </ol>
      </section>

      <div class="ins-cards">
        <section class="ins-box ins-card" data-card="people">
          <div class="ins-between">
            <span class="ins-icon" aria-hidden="true"><i class="pi pi-users" /></span>
            <AvatarGroup v-if="faceRecognition && people.length">
              <Avatar v-for="name in people.slice(0, 3)" :key="name" :label="initials(name)" shape="circle" />
              <Avatar v-if="people.length > 3" :label="`+${people.length - 3}`" shape="circle" />
            </AvatarGroup>
          </div>
          <div class="ins-body">
            <h3>People</h3>
            <p class="ins-note">Faces that can clear a clip</p>
          </div>
          <div class="ins-foot">
            <span>{{ peopleLine }}</span>
            <Button
              v-if="faceRecognition"
              label="Add person"
              text
              size="small"
              @click="emit('navigate', 'biometrics')"
            />
          </div>
        </section>

        <section class="ins-box ins-card" data-card="vehicles">
          <div class="ins-between">
            <span class="ins-icon" aria-hidden="true"><i class="pi pi-car" /></span>
          </div>
          <div class="ins-body">
            <h3>Vehicles</h3>
            <p class="ins-note">The car the AI watches over</p>
          </div>
          <div class="ins-foot">
            <span :title="vehicleLine">{{ vehicleLine }}</span>
            <Button label="Edit zone" text size="small" @click="emit('navigate', 'vehicles')" />
          </div>
        </section>

        <section class="ins-box ins-card" data-card="assets">
          <div class="ins-between">
            <span class="ins-icon" aria-hidden="true"><i class="pi pi-box" /></span>
          </div>
          <div class="ins-body">
            <h3>Assets</h3>
            <p class="ins-note">Doors, gates and parcel spots</p>
          </div>
          <div class="ins-foot">
            <span :title="assetLine">{{ assetLine }}</span>
            <Button label="Mark asset" text size="small" @click="emit('navigate', 'assets')" />
          </div>
        </section>

        <section class="ins-box ins-card" data-card="ai">
          <div class="ins-between">
            <span class="ins-icon" aria-hidden="true"><i class="pi pi-sparkles" /></span>
            <Tag :value="ai.state" :severity="ai.severity" />
          </div>
          <div class="ins-body">
            <h3>AI model</h3>
            <p class="ins-note">Which AI looks at your clips</p>
          </div>
          <div class="ins-foot">
            <span :title="ai.model">{{ ai.model }}</span>
            <Button label="Change" text size="small" @click="emit('navigate', 'ai')" />
          </div>
        </section>
      </div>

      <section class="ins-box" aria-labelledby="ins-cameras">
        <h3 id="ins-cameras">What each camera does</h3>
        <p v-if="!configs.length" class="ins-note">
          No cameras found yet. They appear once a clip has been downloaded.
        </p>
        <DataTable v-else :value="configs" data-key="camera" class="ins-table">
          <Column header="Camera">
            <template #body="{ data }">
              <b>{{ data.camera }}</b>
              <div v-if="data.description" class="ins-note">{{ data.description }}</div>
            </template>
          </Column>
          <Column header="AI analysis">
            <template #body="{ data }">
              <ToggleSwitch
                :model-value="data.auto_analyze !== false"
                :disabled="saving"
                :aria-label="`AI analysis for ${data.camera}`"
                @update:model-value="(value: boolean) => setFlag(data, 'auto_analyze', value)"
              />
            </template>
          </Column>
          <Column header="Watch the car">
            <template #body="{ data }">
              <ToggleSwitch
                :model-value="data.is_car_camera"
                :disabled="saving"
                :aria-label="`Watch the car on ${data.camera}`"
                @update:model-value="(value: boolean) => setFlag(data, 'is_car_camera', value)"
              />
            </template>
          </Column>
          <Column>
            <template #header><span class="sr-only">Edit</span></template>
            <template #body="{ data }">
              <Button
                icon="pi pi-pencil"
                severity="secondary"
                text
                rounded
                :aria-label="`Edit ${data.camera}'s description`"
                @click="emit('navigate', 'ai')"
              />
            </template>
          </Column>
        </DataTable>
        <p v-if="configs.length && watchedEverywhere" class="ins-note">
          No camera is chosen, so your car is watched for on all of them.
        </p>
      </section>
    </template>
  </div>
</template>

<style scoped>
.insights {
  width: 100%;
  max-width: 1200px;
  margin: 0 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 0.9rem;
  padding: var(--page-gutter);
  padding-bottom: 3rem;
}
/* The page scrolls; its parts keep their own height. */
.insights > * {
  flex: none;
}
.ins-between {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.6rem;
}
.ins-head,
.ins-wrap {
  flex-wrap: wrap;
}
.insights h2,
.insights p {
  margin: 0;
}
.ins-loading {
  padding: 2rem;
}
.ins-note {
  color: var(--muted);
  font-size: 0.82rem;
}
.ins-box {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 0.9rem 1rem;
  min-width: 0;
}
.ins-box h3 {
  margin: 0;
  font-size: 0.95rem;
  font-weight: 700;
}
.ins-steps {
  list-style: none;
  margin: 0.7rem 0 0;
  padding: 0;
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(150px, 100%), 1fr));
  gap: 0.5rem;
}
.ins-step {
  width: 100%;
  min-height: 44px;
  display: flex;
  align-items: center;
  gap: 0.55rem;
  padding: 0.4rem 0.6rem;
  background: transparent;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  color: var(--text);
  font: inherit;
  font-size: 0.85rem;
  text-align: left;
  cursor: pointer;
}
.ins-step:hover {
  background: var(--card-hover);
}
.ins-mark {
  flex: none;
  display: grid;
  place-items: center;
  width: 1.6rem;
  height: 1.6rem;
  border-radius: 50%;
  border: 1px solid var(--border);
  font-size: 0.78rem;
  font-weight: 700;
}
.ins-step.done .ins-mark {
  background: var(--p-primary-600);
  border-color: var(--p-primary-600);
  color: #fff;
}
.ins-cards {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0.9rem;
}
.ins-card {
  display: flex;
  flex-direction: column;
  gap: 0.7rem;
}
.ins-card > .ins-between {
  min-height: 2rem;
}
.ins-body {
  flex: 1;
}
.ins-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.3rem;
  border-top: 1px solid var(--border);
  padding-top: 0.5rem;
  font-size: 0.78rem;
}
/* A link's padding would indent it when it drops under the text. */
.ins-foot :deep(.p-button) {
  padding-inline: 0;
  margin-inline-start: auto;
}
.ins-foot > span {
  min-width: 0;
  overflow-wrap: anywhere;
}
.ins-icon {
  display: grid;
  place-items: center;
  width: 2rem;
  height: 2rem;
  border-radius: 0.6rem;
  background: var(--card-hover);
  color: var(--accent-text);
}
.ins-card :deep(.p-avatar) {
  background: var(--p-primary-600);
  color: #fff;
  font-size: 0.66rem;
  font-weight: 700;
}
/* Overlap a little: enough to read as a group without hiding a letter. */
.ins-card :deep(.p-avatar + .p-avatar) {
  margin-inline-start: -0.25rem;
}
.ins-table {
  margin-top: 0.5rem;
}
.ins-table :deep(tr),
.ins-table :deep(th),
.ins-table :deep(td) {
  background: transparent;
}
.ins-table b {
  font-size: 0.85rem;
}
@media (max-width: 900px) {
  .ins-cards {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 600px) {
  .ins-cards {
    gap: 0.6rem;
  }
  .ins-box {
    padding: 0.7rem 0.75rem;
  }
  .ins-table :deep(th),
  .ins-table :deep(td) {
    padding: 0.5rem 0.2rem;
    font-size: 0.75rem;
  }
}
</style>
