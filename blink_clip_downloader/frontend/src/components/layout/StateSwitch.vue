<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import ToggleSwitch from 'primevue/toggleswitch'

// A switch for a setting that lives on the add-on, where asking for a change
// does not make it so. PrimeVue's ToggleSwitch keeps its own copy of the value
// and only takes the bound one back when that changes, so a change that was
// refused or cancelled left it showing what was clicked. This one shows what
// was asked for only while the request is on its way, and what is true the rest
// of the time.
const props = defineProps<{
  checked: boolean
  /** A request is on its way. */
  busy?: boolean
}>()
const emit = defineEmits<{ change: [checked: boolean] }>()

const asked = ref<boolean | null>(null)

watch(
  () => props.busy,
  (busy) => {
    if (!busy) asked.value = null
  },
)

async function onChange(value: boolean) {
  asked.value = value
  emit('change', value)
  await nextTick()
  // Nothing was sent (a question is open, or the change was turned down here).
  if (!props.busy) asked.value = null
}
</script>

<template>
  <ToggleSwitch :model-value="asked ?? checked" :disabled="busy" @update:model-value="onChange($event as boolean)" />
</template>
