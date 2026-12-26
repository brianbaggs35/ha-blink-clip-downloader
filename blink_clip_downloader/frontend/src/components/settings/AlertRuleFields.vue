<script setup lang="ts">
// The settings of one rule, used for the rule for all cameras and for each
// camera that has its own.
import { useId } from 'vue'
import InputText from 'primevue/inputtext'
// Not an HTML tag's name: see ArmingScheduleCard.vue.
import PvSelect from 'primevue/select'
import ToggleSwitch from 'primevue/toggleswitch'
import type { AlertRule, AlertSeverity } from '../../api/types'
import SettingRow from '../common/SettingRow.vue'

defineProps<{
  /** Who the rule is for, to tell the groups of fields apart. */
  name: string
  /** Whether clips are given a severity at all. */
  severityAvailable: boolean
}>()
const rule = defineModel<AlertRule>({ required: true })

/** PrimeVue's Select reads an empty value as nothing chosen. */
const ANY = 'any'
const SEVERITY_OPTIONS = [
  { label: 'Any alert', value: ANY },
  { label: 'Noteworthy and up', value: 'noteworthy' },
  { label: 'Suspicious and up', value: 'suspicious' },
  { label: 'Critical only', value: 'critical' },
]

const ids = { quiet: useId(), start: useId(), end: useId(), away: useId(), severity: useId(), critical: useId() }

function update<K extends keyof AlertRule>(key: K, value: AlertRule[K]) {
  rule.value = { ...rule.value, [key]: value }
}

function setSeverity(value: string) {
  update('min_severity', (value === ANY ? '' : value) as AlertSeverity)
}
</script>

<template>
  <fieldset class="rule-fields" :aria-label="`Rule for ${name}`">
    <SettingRow label="Quiet hours" description="Hold alerts between these times." :input-id="ids.quiet">
      <ToggleSwitch
        :input-id="ids.quiet"
        :model-value="rule.quiet_enabled"
        @update:model-value="update('quiet_enabled', $event as boolean)"
      />
    </SettingRow>
    <div v-if="rule.quiet_enabled" class="rule-times">
      <span class="rule-time">
        <label :for="ids.start">From</label>
        <InputText
          :id="ids.start"
          type="time"
          :model-value="rule.quiet_start"
          @update:model-value="update('quiet_start', $event as string)"
        />
      </span>
      <span class="rule-time">
        <label :for="ids.end">until</label>
        <InputText
          :id="ids.end"
          type="time"
          :model-value="rule.quiet_end"
          @update:model-value="update('quiet_end', $event as string)"
        />
      </span>
    </div>
    <SettingRow label="Only when nobody is home" description="Hold alerts while someone is home." :input-id="ids.away">
      <ToggleSwitch
        :input-id="ids.away"
        :model-value="rule.away_only"
        @update:model-value="update('away_only', $event as boolean)"
      />
    </SettingRow>
    <SettingRow
      label="Minimum severity"
      :description="
        severityAvailable
          ? 'Alerts for clips that were given no risk score are not held by this.'
          : 'Has no effect until Enhanced Detection and security events are on.'
      "
      :input-id="ids.severity"
    >
      <PvSelect
        :input-id="ids.severity"
        :model-value="rule.min_severity || ANY"
        :options="SEVERITY_OPTIONS"
        option-label="label"
        option-value="value"
        @update:model-value="setSeverity($event as string)"
      />
    </SettingRow>
    <SettingRow
      label="Critical alerts always get through"
      description="Whatever quiet hours, home/away and mutes say."
      :input-id="ids.critical"
    >
      <ToggleSwitch
        :input-id="ids.critical"
        :model-value="rule.critical_always"
        @update:model-value="update('critical_always', $event as boolean)"
      />
    </SettingRow>
  </fieldset>
</template>

<style scoped>
/* A fieldset for the grouping alone, without the browser's box around it. */
.rule-fields {
  margin: 0;
  padding: 0;
  border: 0;
  min-width: 0;
}
.rule-times {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem 0.75rem;
  padding-bottom: 0.7rem;
}
.rule-time {
  display: flex;
  align-items: center;
  gap: 0.5rem;
}
/* The same width, so the two times line up when a phone stacks them. */
.rule-time label {
  min-width: 2.75rem;
}
</style>
