<script setup lang="ts">
// Whether clips recorded close together share one alert, and how close.
import { computed, onMounted, ref, useId, watch } from 'vue'
import Button from 'primevue/button'
import InputNumber from 'primevue/inputnumber'
import Message from 'primevue/message'
import ToggleSwitch from 'primevue/toggleswitch'
import { describeApiError } from '../../api/client'
import { getIncidentSettings, saveIncidentSettings } from '../../api/incidents'
import type { IncidentSettings, IncidentSettingsView } from '../../api/types'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'
import SettingRow from '../common/SettingRow.vue'
import SettingsCard from '../common/SettingsCard.vue'
import LoadingIndicator from '../layout/LoadingIndicator.vue'

const toast = useToastStore()
const refresh = useRefreshStore()

const view = ref<IncidentSettingsView | null>(null)
const draft = ref<IncidentSettings | null>(null)
const loadFailed = ref(false)
const saving = ref(false)
const id = useId()

const dirty = computed(
  () => !!view.value && !!draft.value && JSON.stringify(draft.value) !== JSON.stringify(view.value.settings),
)

function apply(result: IncidentSettingsView, keepEdits: boolean) {
  const edited = keepEdits && dirty.value
  view.value = result
  if (!edited) draft.value = { ...result.settings }
}

let requestSeq = 0

async function load() {
  const seq = ++requestSeq
  loadFailed.value = false
  try {
    const result = await getIncidentSettings()
    if (seq === requestSeq) apply(result, true)
  } catch {
    // A failed refresh leaves what is on screen.
    if (seq === requestSeq && !view.value) loadFailed.value = true
  }
}

async function save() {
  saving.value = true
  try {
    const result = await saveIncidentSettings(draft.value!)
    requestSeq++
    apply(result, false)
    toast.show('Incident settings saved')
  } catch (err) {
    toast.show(describeApiError(err, 'Could not save the incident settings.'), true)
  } finally {
    saving.value = false
  }
}

function discard() {
  draft.value = { ...view.value!.settings }
}

watch(() => refresh.tick, load)
onMounted(load)
</script>

<template>
  <div data-testid="incident-settings">
    <Message v-if="loadFailed" severity="error" :closable="false">
      Could not load the incident settings.
      <Button label="Try again" size="small" text @click="load" />
    </Message>
    <LoadingIndicator v-else-if="!view" label="Loading incident settings…" />

    <SettingsCard
      v-else-if="draft"
      title="Incidents"
      subtitle="Clips recorded close together, on any camera, are one incident. Security Events lists them."
    >
      <template #actions>
        <Button label="Discard" size="small" text :disabled="!dirty || saving" @click="discard" />
        <Button label="Save" size="small" :loading="saving" :disabled="!dirty || saving" @click="save" />
      </template>
      <Message v-if="view.load_failed" severity="error" :closable="false">
        The saved settings could not be read, so the defaults are in use. Set them again and save.
      </Message>

      <SettingRow
        label="One alert per incident"
        description="The first clip alerts at once. Later ones update that phone and Home Assistant notification without a sound, unless one is rated more severe. Turn off to be alerted for every clip."
        :input-id="`${id}-enabled`"
      >
        <ToggleSwitch v-model="draft.enabled" :input-id="`${id}-enabled`" />
      </SettingRow>
      <SettingRow
        label="Minutes between clips"
        description="A clip recorded within this long of an incident joins it."
        :input-id="`${id}-gap`"
      >
        <InputNumber
          :model-value="draft.gap_minutes"
          :input-id="`${id}-gap`"
          :min="1"
          :max="30"
          :allow-empty="false"
          show-buttons
          class="incident-minutes"
          @update:model-value="draft.gap_minutes = $event ?? draft.gap_minutes"
        />
      </SettingRow>
      <SettingRow
        label="Longest incident (minutes)"
        description="After this long, the next clip starts a new incident and alerts again."
        :input-id="`${id}-max`"
      >
        <InputNumber
          :model-value="draft.max_minutes"
          :input-id="`${id}-max`"
          :min="1"
          :max="180"
          :allow-empty="false"
          show-buttons
          class="incident-minutes"
          @update:model-value="draft.max_minutes = $event ?? draft.max_minutes"
        />
      </SettingRow>
    </SettingsCard>
  </div>
</template>

<style scoped>
.incident-minutes :deep(input) {
  width: 5.5rem;
}
</style>
