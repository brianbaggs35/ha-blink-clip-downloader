<script setup lang="ts">
// Quiet hours, home/away, minimum severity and mutes for alerts. The rules are
// read and saved whole; mutes take effect at once.
import { computed, onMounted, ref, useId, watch } from 'vue'
import Button from 'primevue/button'
import Message from 'primevue/message'
import MultiSelect from 'primevue/multiselect'
import ToggleSwitch from 'primevue/toggleswitch'
import { getAlertRules, saveAlertRules } from '../../api/alertRules'
import { describeApiError } from '../../api/client'
import type { AlertPerson, AlertRule, AlertRuleSet, AlertRulesView } from '../../api/types'
import { useAlertMutesStore } from '../../stores/alertMutes'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'
import SettingRow from '../common/SettingRow.vue'
import SettingsCard from '../common/SettingsCard.vue'
import LoadingIndicator from '../layout/LoadingIndicator.vue'
import AlertRuleFields from './AlertRuleFields.vue'
import { copyRules, ruleKey, rulesToSave } from './alertRuleSet'
import HeldAlertsCard from './HeldAlertsCard.vue'
import MuteCard from './MuteCard.vue'

const toast = useToastStore()
const mutes = useAlertMutesStore()
const refresh = useRefreshStore()

const view = ref<AlertRulesView | null>(null)
const draft = ref<AlertRuleSet | null>(null)
const loadFailed = ref(false)
const saving = ref(false)
const peopleId = useId()

const dirty = computed(
  () => !!view.value && !!draft.value && JSON.stringify(draft.value) !== JSON.stringify(view.value.rules),
)

/** Takes the server's answer, keeping edits that are not saved yet. */
function apply(result: AlertRulesView, keepEdits: boolean) {
  const edited = keepEdits && dirty.value
  view.value = result
  if (result.available) {
    mutes.replace(result.mutes)
    if (!edited) draft.value = copyRules(result.rules)
  }
}

let requestSeq = 0

async function load() {
  const seq = ++requestSeq
  loadFailed.value = false
  try {
    const result = await getAlertRules()
    if (seq === requestSeq) apply(result, true)
  } catch {
    // A failed refresh leaves what is on screen.
    if (seq === requestSeq && !view.value) loadFailed.value = true
  }
}

async function save() {
  saving.value = true
  try {
    const result = await saveAlertRules(rulesToSave(draft.value!))
    requestSeq++
    apply(result, false)
    toast.show('Alert rules saved')
  } catch (err) {
    toast.show(describeApiError(err, 'Could not save the alert rules.'), true)
  } finally {
    saving.value = false
  }
}

function discard() {
  draft.value = copyRules(view.value!.rules)
}

function ownRule(camera: string): AlertRule | undefined {
  const key = ruleKey(draft.value!, camera)
  return key === undefined ? undefined : draft.value!.cameras[key]
}

/** Gives a camera a rule of its own, starting from the one it uses now. */
function setOwnRule(camera: string, on: boolean) {
  const rules = draft.value!
  const key = ruleKey(rules, camera)
  if (key !== undefined) delete rules.cameras[key]
  if (on) rules.cameras[camera] = { ...rules.default }
}

function updateRule(camera: string, rule: AlertRule) {
  draft.value!.cameras[ruleKey(draft.value!, camera)!] = rule
}

function stateLabel(person: AlertPerson): string {
  if (person.state === 'home') return 'home'
  if (person.state === 'not_home') return 'away'
  if (['', 'unknown', 'unavailable'].includes(person.state)) return 'unknown'
  return `in ${person.state}`
}

const peopleOptions = computed(() => {
  const people = view.value?.people ?? []
  const options = people.map((p) => ({ label: `${p.name} (${stateLabel(p)})`, value: p.entity_id }))
  for (const id of draft.value!.people) {
    if (!people.some((p) => p.entity_id === id)) options.push({ label: `${id} (not found)`, value: id })
  }
  return options
})

watch(() => refresh.tick, load)
onMounted(load)
</script>

<template>
  <div class="alert-rules" data-testid="alert-rules">
    <Message v-if="loadFailed" severity="error" :closable="false">
      Could not load the alert rules.
      <Button label="Try again" size="small" text @click="load" />
    </Message>
    <LoadingIndicator v-else-if="!view" label="Loading alert rules…" />
    <Message v-else-if="!view.available" severity="info" :closable="false">
      Alert rules are not available right now.
    </Message>

    <template v-else-if="draft">
      <Message v-if="view.load_failed" severity="error" :closable="false" class="rules-note">
        The saved rules could not be read, so every alert is being sent. Set them again and save.
      </Message>
      <Message v-if="!view.alerts_configured" severity="warn" :closable="false" class="rules-note">
        No alert channel is turned on, so there is nothing to hold back yet. Turn one on in the add-on's Configuration
        tab.
      </Message>
      <Message v-if="!view.severity_available" severity="warn" :closable="false" class="rules-note">
        No clip is rated critical while Enhanced Detection and security events are off, so quiet hours, home/away and
        mutes hold every alert.
      </Message>

      <MuteCard :cameras="view.cameras" :phone-button="view.mute_button" />

      <SettingsCard title="When to alert">
        <template #actions>
          <Button label="Discard" size="small" text :disabled="!dirty || saving" @click="discard" />
          <Button label="Save" size="small" :loading="saving" :disabled="!dirty || saving" @click="save" />
        </template>
        <p class="rules-hint">
          These rules only decide whether an alert is sent. Clips are still analyzed and listed, and Home Assistant
          events and entities still update. Quiet hours are read on the add-on's clock, which now says
          {{ view.clock.now }}{{ view.clock.timezone ? ` ${view.clock.timezone}` : '' }}.
        </p>

        <h4>All cameras</h4>
        <AlertRuleFields v-model="draft.default" name="all cameras" :severity-available="view.severity_available" />

        <SettingRow
          label="Who counts as home"
          description="Leave empty to count everyone in Home Assistant."
          :input-id="peopleId"
        >
          <MultiSelect
            v-model="draft.people"
            :input-id="peopleId"
            :options="peopleOptions"
            option-label="label"
            option-value="value"
            placeholder="Everyone"
            display="chip"
            class="rules-people"
          />
        </SettingRow>
        <Message v-if="view.people === null" severity="warn" size="small" :closable="false">
          Home Assistant's people could not be read, so “only when nobody is home” sends every alert.
        </Message>
        <Message v-else-if="!view.people.length" severity="warn" size="small" :closable="false">
          Home Assistant has no people set up, so “only when nobody is home” sends every alert.
        </Message>

        <template v-if="view.cameras.length">
          <h4>Cameras with their own rule</h4>
          <p class="rules-hint">A camera's own rule replaces the rule for all cameras.</p>
          <div v-for="(camera, index) in view.cameras" :key="camera" class="rules-camera">
            <SettingRow :label="camera" :input-id="`${peopleId}-own-${index}`">
              <span class="rules-own-label">Own rule</span>
              <ToggleSwitch
                :input-id="`${peopleId}-own-${index}`"
                :model-value="!!ownRule(camera)"
                @update:model-value="setOwnRule(camera, $event as boolean)"
              />
            </SettingRow>
            <AlertRuleFields
              v-if="ownRule(camera)"
              class="rules-own"
              :model-value="ownRule(camera)!"
              :name="camera"
              :severity-available="view.severity_available"
              @update:model-value="updateRule(camera, $event)"
            />
          </div>
        </template>
        <output v-if="dirty" class="rules-unsaved">You have unsaved changes.</output>
      </SettingsCard>

      <HeldAlertsCard :held="view.held" />
    </template>
  </div>
</template>

<style scoped>
.rules-note {
  margin-bottom: 1.25rem;
}
.rules-hint {
  margin: 0 0 0.5rem;
  color: var(--muted);
  font-size: 0.85rem;
  line-height: 1.5;
}
.alert-rules h4 {
  margin: 1rem 0 0.4rem;
}
.rules-own-label {
  color: var(--muted);
  font-size: 0.85rem;
}
.rules-people {
  width: min(18rem, 100%);
}
.alert-rules .rules-own {
  margin-left: 0.5rem;
  padding-left: 0.75rem;
  border-left: 3px solid var(--border);
}
.rules-unsaved {
  display: block;
  margin: 0.75rem 0 0;
  color: var(--accent-text, var(--accent));
  font-weight: 600;
}
</style>
