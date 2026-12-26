<script setup lang="ts">
// A card holding one group of settings, with a real heading so it can be
// reached by heading navigation. The look can be changed per use with the
// --settings-card-padding, --settings-card-background and
// --settings-card-border custom properties.
import { useId } from 'vue'

defineProps<{ title: string; subtitle?: string }>()

const titleId = useId()
</script>

<template>
  <section class="settings-card" :aria-labelledby="titleId">
    <div class="settings-card-header">
      <div class="settings-card-heading">
        <h3 :id="titleId">{{ title }}</h3>
        <p v-if="subtitle" class="settings-card-subtitle">{{ subtitle }}</p>
      </div>
      <div v-if="$slots.actions" class="settings-card-actions"><slot name="actions" /></div>
    </div>
    <slot />
  </section>
</template>

<style scoped>
.settings-card {
  background: var(--settings-card-background, var(--card));
  border: 1px solid var(--settings-card-border, var(--border));
  border-radius: var(--radius);
  box-shadow: var(--shadow-sm);
  padding: var(--settings-card-padding, 1.25rem);
  margin-bottom: 1.25rem;
  min-width: 0;
}
.settings-card-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.75rem;
  margin-bottom: 0.75rem;
}
.settings-card-heading {
  min-width: 0;
}
.settings-card h3 {
  margin: 0;
}
.settings-card-subtitle {
  margin: 0.25rem 0 0;
  color: var(--muted);
  font-size: 0.87rem;
  line-height: 1.6;
}
.settings-card-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}
</style>
