<script setup lang="ts">
// The add-on's own settings. Each group is a self-contained section that loads
// and saves itself, so adding one is a line here.
import PageIntro from '../layout/PageIntro.vue'
import AlertRulesSection from './AlertRulesSection.vue'
import IncidentSettingsSection from './IncidentSettingsSection.vue'
</script>

<template>
  <div class="settings-page">
    <h2>Settings</h2>
    <PageIntro>
      What the add-on does day to day. Changes apply as soon as you save them, without a restart. Your Blink sign-in, AI
      provider and alert channels stay on the add-on's Configuration tab in Home Assistant.
    </PageIntro>

    <AlertRulesSection />
    <IncidentSettingsSection />
  </div>
</template>

<style scoped>
.settings-page {
  padding: var(--page-gutter);
  padding-bottom: 3rem;
  max-width: 900px;
  /* Flex items default to min-width:auto and would not shrink on a phone. */
  min-width: 0;
  width: 100%;
}
</style>
