<script setup lang="ts">
import { onMounted, onUnmounted, reactive, ref, watch, watchEffect } from 'vue'
import AppSidebar from './components/layout/AppSidebar.vue'
import { TAB_NAMES, type TabName } from './components/layout/tabs'
import ToastHost from './components/layout/ToastHost.vue'
import ConfirmDialog from './components/layout/ConfirmDialog.vue'
import HelpOverlay from './components/layout/HelpOverlay.vue'
import TwoFAOverlay from './components/layout/TwoFAOverlay.vue'
import AuthErrorBanner from './components/layout/AuthErrorBanner.vue'
import LibraryPage from './components/library/LibraryPage.vue'
import {
  AiPage,
  AssetsPage,
  AssistantPage,
  AutomationsPage,
  BackupPage,
  BiometricsPage,
  DashboardPage,
  LiveViewPage,
  ModelsPage,
  SecurityFeedPage,
  SecurityPage,
  SettingsPage,
  StatusPage,
  StoragePage,
  SyncModulePage,
  UsagePage,
  VehiclesPage,
  InsightsPage,
} from './components/layout/pages'
import PromptOverlay from './components/layout/PromptOverlay.vue'
import { useThemeStore } from './stores/theme'
import { useAuthStore } from './stores/auth'
import { useDateFilterStore } from './stores/dateFilter'
import { useNavCollapsedStore } from './stores/navCollapsed'
import { useKeyboardShortcuts } from './composables/useKeyboardShortcuts'
import { useClipDeepLink } from './composables/useClipDeepLink'

const activeTab = ref<TabName>(initialTab())
const helpOpen = ref(false)
// Tabs opened so far. Automations and Models stay mounted once opened, so
// what was chosen there survives a visit to another tab.
const opened = reactive(new Set<TabName>())

/** `?tab=<name>&kiosk=1` — how a Home Assistant dashboard embeds one tab of
 * this UI in an iframe card (see the Automations tab's Dashboards builder).
 * Kiosk mode hides the navigation and the embedded page's own headings, so a
 * card shows the content and nothing else; it is a per-URL display mode, not
 * a saved preference, so nothing here is persisted. */
function initialTab(): TabName {
  const params = new URLSearchParams(window.location.search)
  const requested = params.get('tab')
  if (TAB_NAMES.includes(requested as TabName)) return requested as TabName
  // A link to one clip (an alert's) lands on the Library it belongs to.
  return params.has('clip') ? 'library' : 'dashboard'
}

const kiosk = new URLSearchParams(window.location.search).get('kiosk') === '1'
watch(activeTab, (tab) => opened.add(tab), { immediate: true })

const theme = useThemeStore()
const auth = useAuthStore()
const dateFilter = useDateFilterStore()
const nav = useNavCollapsedStore()

// The Status tab's activity-chart drill-down requests a switch to Library
// filtered to a specific day — see stores/dateFilter.ts.
watch(
  () => dateFilter.seq,
  (seq) => {
    if (seq > 0) activeTab.value = 'library'
  },
)

// Theme is applied to <body>, not #app — the whole viewport (including
// fixed-position overlays that render outside #app's flex layout) needs the
// CSS custom properties the .dark/.light classes provide.
watchEffect(() => {
  document.body.classList.toggle('dark', theme.isDark)
  document.body.classList.toggle('light', !theme.isDark)
})

// Same reasoning as the theme classes above — .auth-error-banner is a
// fixed-position overlay outside #app's flex layout that also needs the
// narrower --nav-w this class redefines (see base.css).
watchEffect(() => {
  document.body.classList.toggle('nav-collapsed', nav.collapsed)
})

// Same reasoning as the theme classes: the rules that hide an embedded
// page's own chrome have to reach elements outside #app's flex layout. Not a
// watchEffect like its neighbours — `kiosk` comes from the URL and cannot
// change without a reload.
document.body.classList.toggle('kiosk', kiosk)

useKeyboardShortcuts(helpOpen)
// An alert's "open the clip" link (see composables/useClipDeepLink.ts).
// Registered here rather than in LibraryPage so its onMounted runs after
// the Library's own, whose clip-viewer watcher has to exist to hear it.
useClipDeepLink(() => (activeTab.value = 'library'))

let stopFollowingTheme: (() => void) | undefined
onMounted(() => {
  auth.startPolling()
  stopFollowingTheme = theme.follow()
})
onUnmounted(() => {
  auth.stopPolling()
  stopFollowingTheme?.()
})
</script>

<template>
  <AppSidebar v-if="!kiosk" v-model="activeTab" @help="helpOpen = !helpOpen" />

  <div id="page-dashboard" class="page" :class="{ active: activeTab === 'dashboard' }">
    <DashboardPage v-if="activeTab === 'dashboard'" @navigate="activeTab = $event" />
  </div>
  <div id="page-library" class="page" :class="{ active: activeTab === 'library' }">
    <LibraryPage />
  </div>
  <div id="page-liveview" class="page" :class="{ active: activeTab === 'liveview' }">
    <LiveViewPage v-if="activeTab === 'liveview'" />
  </div>
  <div id="page-securityfeed" class="page" :class="{ active: activeTab === 'securityfeed' }">
    <SecurityFeedPage v-if="activeTab === 'securityfeed'" />
  </div>
  <div id="page-automations" class="page" :class="{ active: activeTab === 'automations' }">
    <AutomationsPage v-if="opened.has('automations')" />
  </div>
  <div id="page-insights" class="page" :class="{ active: activeTab === 'insights' }">
    <InsightsPage v-if="activeTab === 'insights'" @navigate="activeTab = $event" />
  </div>
  <div id="page-syncmodule" class="page" :class="{ active: activeTab === 'syncmodule' }">
    <SyncModulePage v-if="activeTab === 'syncmodule'" />
  </div>
  <div id="page-status" class="page" :class="{ active: activeTab === 'status' }">
    <StatusPage v-if="activeTab === 'status'" />
  </div>
  <div id="page-ai" class="page" :class="{ active: activeTab === 'ai' }">
    <AiPage v-if="activeTab === 'ai'" />
  </div>
  <div id="page-usage" class="page" :class="{ active: activeTab === 'usage' }">
    <UsagePage v-if="activeTab === 'usage'" />
  </div>
  <div id="page-models" class="page" :class="{ active: activeTab === 'models' }">
    <ModelsPage v-if="opened.has('models')" />
  </div>
  <div id="page-security" class="page" :class="{ active: activeTab === 'security' }">
    <SecurityPage v-if="activeTab === 'security'" />
  </div>
  <div id="page-assistant" class="page" :class="{ active: activeTab === 'assistant' }">
    <AssistantPage v-if="activeTab === 'assistant'" />
  </div>
  <div id="page-vehicles" class="page" :class="{ active: activeTab === 'vehicles' }">
    <VehiclesPage v-if="activeTab === 'vehicles'" />
  </div>
  <div id="page-assets" class="page" :class="{ active: activeTab === 'assets' }">
    <AssetsPage v-if="activeTab === 'assets'" />
  </div>
  <div id="page-biometrics" class="page" :class="{ active: activeTab === 'biometrics' }">
    <BiometricsPage v-if="activeTab === 'biometrics'" />
  </div>
  <div id="page-storage" class="page" :class="{ active: activeTab === 'storage' }">
    <StoragePage v-if="activeTab === 'storage'" />
  </div>
  <div id="page-backup" class="page" :class="{ active: activeTab === 'backup' }">
    <BackupPage v-if="activeTab === 'backup'" />
  </div>
  <div id="page-settings" class="page" :class="{ active: activeTab === 'settings' }">
    <SettingsPage v-if="activeTab === 'settings'" />
  </div>

  <HelpOverlay v-model="helpOpen" />
  <PromptOverlay />
  <AuthErrorBanner />
  <TwoFAOverlay />
  <ConfirmDialog />
  <ToastHost />
</template>
