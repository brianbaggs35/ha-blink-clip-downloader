<script setup lang="ts">
// One setting: its name and what it does on the left, its control on the right,
// one above the other when there is no room. Pass the control's id as
// `input-id` to make the name its label; a control that cannot take a label
// uses the slot's `labelId` with aria-labelledby. --setting-row-gap and
// --setting-row-control-width change the layout per use.
import { useId } from 'vue'

defineProps<{ label: string; description?: string; inputId?: string }>()

const labelId = useId()
</script>

<template>
  <div class="setting-row">
    <div class="setting-row-text">
      <label v-if="inputId" :id="labelId" class="setting-row-label" :for="inputId">{{ label }}</label>
      <span v-else :id="labelId" class="setting-row-label">{{ label }}</span>
      <p v-if="description" class="setting-row-description">{{ description }}</p>
    </div>
    <div class="setting-row-control">
      <slot :label-id="labelId" />
    </div>
  </div>
</template>

<style scoped>
.setting-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--setting-row-gap, 0.5rem 1.25rem);
  padding: 0.7rem 0;
  border-top: 1px solid var(--border);
}
.setting-row-text {
  flex: 1 1 14rem;
  min-width: 0;
}
.setting-row-label {
  font-weight: 600;
}
.setting-row-description {
  margin: 0.2rem 0 0;
  color: var(--muted);
  font-size: 0.85rem;
  line-height: 1.5;
}
.setting-row-control {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.5rem;
  min-width: 0;
  max-width: 100%;
  width: var(--setting-row-control-width, auto);
}
</style>
