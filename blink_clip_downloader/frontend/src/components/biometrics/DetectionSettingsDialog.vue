<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import InputNumber from 'primevue/inputnumber'
import Message from 'primevue/message'
import Select from 'primevue/select'
import Skeleton from 'primevue/skeleton'
import ToggleSwitch from 'primevue/toggleswitch'
import { describeApiError } from '../../api/client'
import {
  getDetectionSettings,
  saveDetectionSettings,
  type DetectionSettings,
  type DetectionSettingsResponse,
} from '../../api/detectionSettings'
import { useToastStore } from '../../stores/toast'

// How a recognized face may clear a clip, and when a flag or alert is raised.
// Loaded each time the window opens, and only what was changed is saved, so a
// setting nobody touched keeps following the add-on configuration.
const visible = defineModel<boolean>('visible', { required: true })
const emit = defineEmits<{ saved: [] }>()

const toast = useToastStore()

const loaded = ref<DetectionSettingsResponse | null>(null)
const draft = ref<DetectionSettings | null>(null)
const loadFailed = ref(false)
const saving = ref(false)

let loadSeq = 0
async function load() {
  const seq = ++loadSeq
  loaded.value = null
  draft.value = null
  loadFailed.value = false
  try {
    const result = await getDetectionSettings()
    if (seq !== loadSeq) return
    show(result)
  } catch {
    if (seq === loadSeq) loadFailed.value = true
  }
}

function show(result: DetectionSettingsResponse) {
  loaded.value = result
  draft.value = { ...result.settings }
}

watch(
  visible,
  (open) => {
    if (open) void load()
  },
  { immediate: true },
)

const changes = computed<Partial<DetectionSettings>>(() => {
  if (!draft.value || !loaded.value) return {}
  const before = loaded.value.settings
  const entries = Object.entries(draft.value).filter(([key, value]) => before[key as keyof DetectionSettings] !== value)
  return Object.fromEntries(entries)
})
const dirty = computed(() => Object.keys(changes.value).length > 0)
const isDefault = computed(() => {
  const defaults = loaded.value!.defaults
  return (Object.keys(defaults) as (keyof DetectionSettings)[]).every((key) => draft.value![key] === defaults[key])
})

const sightingOptions = computed(() =>
  Array.from({ length: loaded.value!.max_face_sightings }, (_, index) => ({
    value: index + 1,
    label: index === 0 ? '1 frame' : `${index + 1} frames`,
  })),
)

// Everything below is only used by the form, which is shown once both the
// stored settings and the editable copy of them are in.
const form = () => draft.value!
const stored = () => loaded.value!

// The stored value is 0 to 1; people read it as a percentage.
const percent = (fraction: number) => Math.round(fraction * 1000) / 10
// An emptied number box reports null, which is not a setting: the last value
// stays until another is typed.
const confidencePercent = computed({
  get: () => percent(form().alert_min_confidence),
  set: (value: number | null) => {
    if (value !== null) form().alert_min_confidence = value / 100
  },
})
const riskThreshold = computed({
  get: () => form().risk_alert_threshold,
  set: (value: number | null) => {
    if (value !== null) form().risk_alert_threshold = value
  },
})

type OptionBacked = 'ignore_unclear_faces' | 'routine_door_use' | 'alert_min_confidence' | 'risk_alert_threshold'

const differs = (key: OptionBacked) => form()[key] !== stored().defaults[key]

function useAddOnValue(key: OptionBacked) {
  Object.assign(form(), { [key]: stored().defaults[key] })
}

function useDefaults() {
  draft.value = { ...stored().defaults }
}

function addOnValue(key: OptionBacked): string {
  const value = stored().defaults[key]
  if (typeof value === 'boolean') return value ? 'on' : 'off'
  if (key === 'alert_min_confidence') return `${percent(value)}%`
  return value === 0 ? 'off' : String(value)
}

async function save() {
  saving.value = true
  try {
    await saveDetectionSettings(changes.value)
    toast.show('Detection settings saved')
    visible.value = false
    emit('saved')
  } catch (e) {
    toast.show(`Failed to save: ${describeApiError(e, 'check your connection and try again')}`, true)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <Dialog
    v-model:visible="visible"
    modal
    header="Detection settings"
    :style="{ width: 'min(640px, calc(100vw - 2rem))' }"
    class="detection-settings-dialog"
  >
    <Message v-if="loadFailed" severity="error" size="small" :closable="false">
      Couldn't load the settings.
      <Button label="Try again" size="small" text @click="load" />
    </Message>
    <div v-else-if="!draft || !loaded" class="settings-loading">
      <Skeleton v-for="n in 4" :key="n" height="3rem" />
    </div>
    <template v-else>
      <Message v-if="!loaded.analysis_enabled" severity="warn" size="small" :closable="false" class="note">
        AI analysis isn't configured, so these have no effect yet.
      </Message>
      <Message v-else-if="!loaded.face_recognition_enabled" severity="warn" size="small" :closable="false" class="note">
        Face recognition is off in the add-on's Configuration tab, so the face settings have no effect yet.
      </Message>

      <section class="settings-section" aria-labelledby="detection-clearing">
        <h3 id="detection-clearing">Clearing clips</h3>

        <div class="setting">
          <ToggleSwitch v-model="draft.face_bypass_enabled" input-id="setting-face-bypass" />
          <div class="setting-text">
            <label for="setting-face-bypass">Clear a clip when an approved face is recognized</label>
            <p>Off: people are still named, but no flag is cleared, no score lowered, and the AI isn't told.</p>
          </div>
        </div>

        <div class="setting">
          <ToggleSwitch v-model="draft.strict_stranger_check" input-id="setting-strict-check" />
          <div class="setting-text">
            <label for="setting-strict-check">Check who is there at each moment</label>
            <p>
              Everyone seen needs a household face in the same stretch of the clip, so a face at the start can't clear a
              stranger who turns up later. More of your own clips may stay flagged. Off: one face covers people seen one
              at a time.
            </p>
            <p v-if="!loaded.object_detection_enabled" class="setting-warning">
              Enhanced Detection is off in the add-on's Configuration tab, so only faces are checked.
            </p>
          </div>
        </div>

        <div class="setting setting-stacked">
          <div class="setting-text">
            <label id="setting-sightings-label" for="setting-sightings"
              >An approved face must be seen in at least</label
            >
            <p>More frames means fewer clips cleared on a single lucky match.</p>
          </div>
          <Select
            v-model="draft.min_face_sightings"
            input-id="setting-sightings"
            aria-labelledby="setting-sightings-label"
            :options="sightingOptions"
            option-label="label"
            option-value="value"
            :disabled="!draft.face_bypass_enabled"
            class="setting-control"
          />
        </div>

        <div class="setting">
          <ToggleSwitch v-model="draft.ignore_unclear_faces" input-id="setting-ignore-unclear" />
          <div class="setting-text">
            <label for="setting-ignore-unclear">Ignore unclear faces</label>
            <p>A blurred or half-hidden frame beside a recognized person no longer counts as a stranger.</p>
            <p v-if="differs('ignore_unclear_faces')" class="setting-source">
              Changed from the add-on configuration ({{ addOnValue('ignore_unclear_faces') }}).
              <button type="button" class="link-button" @click="useAddOnValue('ignore_unclear_faces')">
                Use that instead
              </button>
            </p>
          </div>
        </div>

        <div class="setting">
          <ToggleSwitch
            v-model="draft.routine_door_use"
            input-id="setting-door-use"
            :disabled="loaded.routine_door_blockers.length > 0 && !draft.routine_door_use"
          />
          <div class="setting-text">
            <label for="setting-door-use">Clear a brief, uncertain trip through a marked door</label>
            <p>Applies whoever it is, when the AI was unsure. Needs a door marked on the Assets tab.</p>
            <p v-if="loaded.routine_door_blockers.length" class="setting-warning">
              Needs {{ loaded.routine_door_blockers.join(', ') }} in the add-on's Configuration tab.
            </p>
            <p v-if="differs('routine_door_use')" class="setting-source">
              Changed from the add-on configuration ({{ addOnValue('routine_door_use') }}).
              <button type="button" class="link-button" @click="useAddOnValue('routine_door_use')">
                Use that instead
              </button>
            </p>
          </div>
        </div>

        <div class="setting">
          <ToggleSwitch v-model="draft.name_people_in_summaries" input-id="setting-names" />
          <div class="setting-text">
            <label for="setting-names">Name recognized people in summaries</label>
            <p>"Alex walked up the path" rather than "A person walked up the path". Names never leave this device.</p>
          </div>
        </div>
      </section>

      <section class="settings-section" aria-labelledby="detection-alerts">
        <h3 id="detection-alerts">Alerts</h3>

        <div class="setting setting-stacked">
          <div class="setting-text">
            <label for="setting-confidence">Send an alert when the AI is at least this sure</label>
            <p>Thumbs up and down on clips still adjust this per camera.</p>
            <p v-if="differs('alert_min_confidence')" class="setting-source">
              Changed from the add-on configuration ({{ addOnValue('alert_min_confidence') }}).
              <button type="button" class="link-button" @click="useAddOnValue('alert_min_confidence')">
                Use that instead
              </button>
            </p>
          </div>
          <InputNumber
            v-model="confidencePercent"
            input-id="setting-confidence"
            :min="0"
            :max="100"
            :max-fraction-digits="1"
            suffix=" %"
            class="setting-control"
          />
        </div>

        <div class="setting setting-stacked">
          <div class="setting-text">
            <label for="setting-risk">Flag a clip anyway at this security score</label>
            <p>
              Out of 100, even when the AI saw nothing wrong. An animal touching your car is flagged too. 0 turns both
              off.
            </p>
            <p v-if="differs('risk_alert_threshold')" class="setting-source">
              Changed from the add-on configuration ({{ addOnValue('risk_alert_threshold') }}).
              <button type="button" class="link-button" @click="useAddOnValue('risk_alert_threshold')">
                Use that instead
              </button>
            </p>
          </div>
          <InputNumber v-model="riskThreshold" input-id="setting-risk" :min="0" :max="100" class="setting-control" />
        </div>
      </section>

      <p class="settings-footnote">Changes apply to clips analyzed from now on.</p>
    </template>

    <template #footer>
      <Button
        v-if="draft"
        label="Use defaults"
        size="small"
        text
        severity="secondary"
        class="defaults-button"
        :disabled="isDefault || saving"
        @click="useDefaults"
      />
      <Button label="Cancel" size="small" text severity="secondary" @click="visible = false" />
      <Button label="Save" size="small" icon="pi pi-check" :disabled="!dirty" :loading="saving" @click="save" />
    </template>
  </Dialog>
</template>

<style scoped>
.settings-loading {
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
}

.note {
  margin-bottom: 0.75rem;
}

.settings-section h3 {
  font-size: 0.95rem;
  margin: 0.25rem 0 0.75rem;
}

.settings-section + .settings-section {
  border-top: 1px solid var(--border);
  margin-top: 0.5rem;
  padding-top: 0.75rem;
}

.setting {
  display: flex;
  gap: 0.75rem;
  align-items: flex-start;
  margin-bottom: 1rem;
}

.setting > .p-toggleswitch {
  flex-shrink: 0;
}

.setting-stacked {
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
}

.setting-stacked .setting-text {
  flex: 1 1 16rem;
}

.setting-text {
  min-width: 0;
}

.setting-text label {
  font-weight: 600;
}

.setting-text p {
  margin: 0.2rem 0 0;
  font-size: 0.82rem;
  color: var(--muted);
}

.setting-text .setting-warning {
  color: var(--text);
  border-left: 3px solid var(--warn);
  padding-left: 0.5rem;
}

.setting-control {
  flex: 0 0 8rem;
}

.setting-control :deep(input) {
  width: 100%;
  min-width: 0;
}

.link-button {
  background: none;
  border: 0;
  padding: 0;
  font: inherit;
  color: var(--text);
  text-decoration: underline;
  cursor: pointer;
}

.settings-footnote {
  font-size: 0.82rem;
  color: var(--muted);
  margin: 0;
}

.defaults-button {
  margin-right: auto;
}
</style>
