<script setup lang="ts">
// Silence alerts for a while. A mute takes effect at once and ends by itself.
import { computed, ref, useId } from 'vue'
import Button from 'primevue/button'
import PvSelect from 'primevue/select'
import { describeApiError } from '../../api/client'
import { fmtTs } from '../../api/constants'
import { useAlertMutesStore } from '../../stores/alertMutes'
import { useToastStore } from '../../stores/toast'
import SettingsCard from '../common/SettingsCard.vue'

const props = defineProps<{
  cameras: string[]
  /** Whether phone alerts carry the mute button. */
  phoneButton: boolean
}>()

const ALL = 'all cameras'
const DURATIONS = [
  { label: '30 minutes', value: 30 },
  { label: '1 hour', value: 60 },
  { label: '4 hours', value: 240 },
  { label: '8 hours', value: 480 },
  { label: '24 hours', value: 1440 },
]

const store = useAlertMutesStore()
const toast = useToastStore()

// PrimeVue's Select reads '' as nothing chosen, and a camera can be named
// anything, so each choice is prefixed.
const EVERY = 'all'
const PREFIX = 'camera:'
const choice = ref(EVERY)
const minutes = ref(60)
const busy = ref(false)
const ids = { camera: useId(), minutes: useId() }

const cameraOptions = computed(() => [
  { label: 'All cameras', value: EVERY },
  ...props.cameras.map((name) => ({ label: name, value: PREFIX + name })),
])
const chosenCamera = computed(() => (choice.value === EVERY ? '' : choice.value.slice(PREFIX.length)))

async function set(target: string, forMinutes: number) {
  busy.value = true
  try {
    await store.set(target, forMinutes)
    toast.show(forMinutes ? `Alerts muted for ${target || ALL}` : `Alerts back on for ${target || ALL}`)
  } catch (err) {
    toast.show(describeApiError(err, 'Could not change the mute.'), true)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <SettingsCard title="Mute alerts" subtitle="Silence a camera, or all of them, for a while.">
    <div class="mute-form">
      <div class="mute-field">
        <label :for="ids.camera">Camera</label>
        <PvSelect
          v-model="choice"
          :input-id="ids.camera"
          :options="cameraOptions"
          option-label="label"
          option-value="value"
        />
      </div>
      <div class="mute-field">
        <label :for="ids.minutes">For</label>
        <PvSelect
          v-model="minutes"
          :input-id="ids.minutes"
          :options="DURATIONS"
          option-label="label"
          option-value="value"
        />
      </div>
      <Button label="Mute" :disabled="busy" @click="set(chosenCamera, minutes)" />
    </div>

    <ul v-if="store.mutes.length" class="mute-list">
      <li v-for="mute in store.mutes" :key="mute.camera">
        <span>
          <strong>{{ mute.camera || 'All cameras' }}</strong> muted until {{ fmtTs(mute.until) }}
        </span>
        <Button
          label="Unmute"
          size="small"
          severity="secondary"
          outlined
          :aria-label="`Unmute ${mute.camera || ALL}`"
          :disabled="busy"
          @click="set(mute.camera, 0)"
        />
      </li>
    </ul>
    <p v-else class="mute-none">Nothing is muted.</p>

    <p v-if="phoneButton" class="mute-none">Phone alerts also have a “Mute this camera 1 h” button.</p>
  </SettingsCard>
</template>

<style scoped>
.mute-form {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 0.75rem;
}
.mute-field {
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
  min-width: 0;
  max-width: 100%;
}
.mute-list {
  list-style: none;
  margin: 1rem 0 0;
  padding: 0;
}
.mute-list li {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  padding: 0.6rem 0;
  border-top: 1px solid var(--border);
  overflow-wrap: anywhere;
}
.mute-none {
  margin: 0.75rem 0 0;
  color: var(--muted);
  font-size: 0.87rem;
}
</style>
